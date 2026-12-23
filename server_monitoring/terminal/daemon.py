"""Terminal daemon: holds the Claude Code terminals opened from the Server Monitor app.

A web request lives for seconds and gunicorn workers are recycled, so a terminal cannot
belong to one. This process owns the pseudo-terminals instead, and the web workers talk to
it over a Unix socket that only this user can open (directory 0700, socket 0600, peer uid
checked). It imports nothing from Frappe.

Protocol: one JSON object per connection, one JSON reply.
  open   {app, mode, cols, rows, owner}  -> {session}
  read   {session, offset, wait}         -> {data (base64), offset, base, exited, code}
  write  {session, data}                 -> {}
  resize {session, cols, rows}           -> {}
  close  {session}                       -> {}
  list   {}                              -> {sessions: [...]}
  stop_all {}                            -> {}

What it runs is fixed here, not sent by the web side: `claude` (or `claude --continue`) with
its working directory set to apps/<app> of this bench, for an app folder that exists.
"""

import argparse
import base64
import fcntl
import json
import logging
import os
import re
import secrets
import signal
import socket
import socketserver
import struct
import threading
import time
from pathlib import Path

from ptyprocess import PtyProcess

STATE_DIR = Path.home() / ".config" / "server-monitor"
SOCKET_PATH = STATE_DIR / "terminal.sock"
LOCK_PATH = STATE_DIR / "terminal.lock"

APP_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
BUFFER_LIMIT = 2 * 1024 * 1024  # output kept per terminal, for replay when the phone reconnects
READ_CHUNK = 256 * 1024  # most returned by one read
MAX_SESSIONS = 4
MAX_WAIT = 25  # seconds a read may block; below gunicorn's 120 s timeout
CLIENT_IDLE = 4 * 3600  # a terminal nobody has looked at for this long is closed
EXITED_KEEP = 15 * 60  # an ended terminal stays readable this long
DAEMON_IDLE = 15 * 60  # with no terminals for this long the daemon exits
MODES = {"claude": [], "continue": ["--continue"]}

log = logging.getLogger("server-monitor-terminal")


class Session:
	def __init__(self, app: str, mode: str, cwd: Path, argv: list[str], env: dict, cols: int, rows: int, owner: str):
		self.id = secrets.token_urlsafe(18)
		self.app, self.mode, self.owner = app, mode, owner
		self.started = self.last_client = time.time()
		self.ended = None
		self.code = None
		self.buf = bytearray()
		self.base = 0  # stream offset of buf[0]
		self.cond = threading.Condition()
		self.proc = PtyProcess.spawn(argv, cwd=str(cwd), env=env, dimensions=(rows, cols))
		threading.Thread(target=self._pump, daemon=True, name=f"pty-{self.id[:6]}").start()

	@property
	def end(self) -> int:
		return self.base + len(self.buf)

	def _pump(self):
		while True:
			try:
				chunk = os.read(self.proc.fd, 65536)
			except OSError:  # EIO once the child side is closed
				chunk = b""
			if not chunk:
				break
			with self.cond:
				self.buf += chunk
				if len(self.buf) > BUFFER_LIMIT:
					drop = len(self.buf) - BUFFER_LIMIT
					del self.buf[:drop]
					self.base += drop
				self.cond.notify_all()
		try:
			self.proc.wait()
		except Exception:
			pass
		with self.cond:
			self.code = self.proc.exitstatus if self.proc.exitstatus is not None else self.proc.signalstatus
			self.ended = time.time()
			self.cond.notify_all()
		log.info("session %s (%s) ended, code %s", self.id[:6], self.app, self.code)

	def read(self, offset: int, wait: float) -> dict:
		self.last_client = time.time()
		deadline = time.time() + wait
		with self.cond:
			while offset >= self.end and self.ended is None:
				left = deadline - time.time()
				if left <= 0:
					break
				self.cond.wait(left)
			start = max(offset, self.base)
			data = bytes(self.buf[start - self.base : start - self.base + READ_CHUNK])
			return {
				"data": base64.b64encode(data).decode(),
				"offset": start + len(data),
				"base": self.base,
				"exited": self.ended is not None and start + len(data) >= self.end,
				"code": self.code,
			}

	def write(self, data: str):
		self.last_client = time.time()
		if self.ended is None:
			self.proc.write(data.encode())

	def resize(self, cols: int, rows: int):
		self.last_client = time.time()
		if self.ended is None:
			self.proc.setwinsize(rows, cols)

	def kill(self):
		if self.ended is None:
			try:
				self.proc.terminate(force=True)
			except Exception:
				pass

	def describe(self) -> dict:
		return {"session": self.id, "app": self.app, "mode": self.mode, "owner": self.owner, "started": self.started,
			"last_client": self.last_client, "running": self.ended is None, "code": self.code}  # fmt: skip


class Daemon:
	def __init__(self, bench: Path):
		self.bench = bench
		self.apps_dir = (bench / "apps").resolve()
		self.sessions: dict[str, Session] = {}
		self.lock = threading.Lock()
		self.empty_since = time.time()

	def claude_path(self) -> str:
		for candidate in (Path.home() / ".local/bin/claude", Path("/usr/local/bin/claude"), Path("/usr/bin/claude")):
			if os.access(candidate, os.X_OK):
				return str(candidate)
		raise ValueError("Claude Code is not installed for this user (no claude in ~/.local/bin or /usr/local/bin).")

	def env(self) -> dict:
		home = str(Path.home())
		path = os.pathsep.join([f"{home}/.local/bin", str(self.bench / "env" / "bin"), "/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin"])
		env = {"HOME": home, "USER": os.environ.get("USER") or Path(home).name, "LOGNAME": Path(home).name, "SHELL": "/bin/bash",
			"PATH": path, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TERM": "xterm-256color", "COLORTERM": "truecolor"}  # fmt: skip
		# An API key or proxy, if the user keeps them in the environment. Nothing else is passed on:
		# the web worker's environment (and that of whoever started the daemon) stays out.
		for key, value in os.environ.items():
			if key in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"):
				env[key] = value
		return env

	def app_dir(self, app) -> Path:
		if not isinstance(app, str) or not APP_RE.match(app):
			raise ValueError("Not a valid app name.")
		path = (self.apps_dir / app).resolve()
		if path.parent != self.apps_dir or not path.is_dir():
			raise ValueError("That app is not on this bench.")
		return path

	def get(self, msg) -> Session:
		sid = msg.get("session")
		if not isinstance(sid, str) or not SESSION_RE.match(sid) or sid not in self.sessions:
			raise LookupError("This terminal is closed.")
		return self.sessions[sid]

	def handle(self, msg: dict) -> dict:
		op = msg.get("op")
		if op == "open":
			cwd = self.app_dir(msg.get("app"))
			mode = msg.get("mode") if msg.get("mode") in MODES else "claude"
			cols, rows = _size(msg.get("cols"), 20, 400, 80), _size(msg.get("rows"), 5, 200, 24)
			with self.lock:
				if sum(1 for s in self.sessions.values() if s.ended is None) >= MAX_SESSIONS:
					raise ValueError(f"{MAX_SESSIONS} terminals are already open. Close one first.")
				session = Session(msg["app"], mode, cwd, [self.claude_path(), *MODES[mode]], self.env(), cols, rows, str(msg.get("owner") or ""))
				self.sessions[session.id] = session
			log.info("session %s opened: %s in %s for %s", session.id[:6], mode, cwd, session.owner)
			return {"session": session.id}
		if op == "read":
			wait = min(max(float(msg.get("wait") or 0), 0), MAX_WAIT)
			offset = msg.get("offset")
			return self.get(msg).read(offset if isinstance(offset, int) and offset >= 0 else 0, wait)
		if op == "write":
			data = msg.get("data")
			if not isinstance(data, str) or len(data) > 64 * 1024:
				raise ValueError("Invalid input.")
			self.get(msg).write(data)
			return {}
		if op == "resize":
			self.get(msg).resize(_size(msg.get("cols"), 20, 400, 80), _size(msg.get("rows"), 5, 200, 24))
			return {}
		if op == "close":
			session = self.get(msg)
			session.kill()
			log.info("session %s closed by request", session.id[:6])
			return {}
		if op == "list":
			return {"sessions": [s.describe() for s in self.sessions.values()]}
		if op == "stop_all":
			for session in list(self.sessions.values()):
				session.kill()
			log.info("all sessions stopped by request")
			return {}
		raise ValueError("Unknown request.")

	def reap(self):
		while True:
			time.sleep(30)
			now = time.time()
			with self.lock:
				for sid, s in list(self.sessions.items()):
					if s.ended is None and now - s.last_client > CLIENT_IDLE:
						log.info("session %s closed: nobody looked at it for %d s", sid[:6], CLIENT_IDLE)
						s.kill()
					elif s.ended is not None and now - s.ended > EXITED_KEEP:
						del self.sessions[sid]
				if self.sessions:
					self.empty_since = now
				elif now - self.empty_since > DAEMON_IDLE:
					log.info("no terminals for %d s, exiting", DAEMON_IDLE)
					_cleanup()
					os._exit(0)


def _size(value, low, high, default) -> int:
	return value if isinstance(value, int) and low <= value <= high else default


def _cleanup():
	try:
		SOCKET_PATH.unlink()
	except FileNotFoundError:
		pass


class Handler(socketserver.StreamRequestHandler):
	def handle(self):
		# Only this same user may talk to the daemon, whatever the file mode says.
		creds = self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
		_pid, uid, _gid = struct.unpack("3i", creds)
		if uid != os.getuid():
			return
		try:
			msg = json.loads(self.rfile.readline(256 * 1024) or b"{}")
			reply = self.server.daemon_obj.handle(msg if isinstance(msg, dict) else {})
			reply["ok"] = True
		except (ValueError, LookupError) as e:
			reply = {"ok": False, "error": str(e)}
		except Exception as e:  # never kill the daemon over one request
			log.exception("request failed")
			reply = {"ok": False, "error": f"Terminal service error: {type(e).__name__}"}
		self.wfile.write(json.dumps(reply).encode() + b"\n")


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
	daemon_threads = True


def main(argv=None):
	parser = argparse.ArgumentParser(prog="server_monitoring.terminal")
	parser.add_argument("--bench", required=True)
	parser.add_argument("--foreground", action="store_true")
	args = parser.parse_args(argv)
	bench = Path(args.bench).resolve()

	STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
	os.chmod(STATE_DIR, 0o700)
	if not args.foreground:
		# Detach fully so the web worker that started us never has to reap us.
		if os.fork():
			os._exit(0)
		os.setsid()
		if os.fork():
			os._exit(0)
	lock = os.fdopen(os.open(LOCK_PATH, os.O_WRONLY | os.O_CREAT, 0o600), "w")
	try:
		fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
	except BlockingIOError:
		return  # another daemon is running
	logging.basicConfig(
		filename=str(bench / "logs" / "server-monitor-terminal.log"), level=logging.INFO,
		format="%(asctime)s %(levelname)s %(message)s",
	)  # fmt: skip
	_cleanup()
	old = os.umask(0o177)
	server = Server(str(SOCKET_PATH), Handler)
	os.umask(old)
	os.chmod(SOCKET_PATH, 0o600)
	server.daemon_obj = Daemon(bench)
	threading.Thread(target=server.daemon_obj.reap, daemon=True, name="reaper").start()

	def stop(*_):
		for s in list(server.daemon_obj.sessions.values()):
			s.kill()
		_cleanup()
		os._exit(0)

	signal.signal(signal.SIGTERM, stop)
	signal.signal(signal.SIGHUP, signal.SIG_IGN)
	log.info("terminal daemon started, pid %s, bench %s", os.getpid(), bench)
	server.serve_forever()
