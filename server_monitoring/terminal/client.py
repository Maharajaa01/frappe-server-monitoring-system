"""How a web worker reaches the terminal daemon, starting it when it is not running."""

import json
import os
import socket
import subprocess
import time
from pathlib import Path

from server_monitoring.terminal.daemon import SOCKET_PATH


class TerminalError(Exception):
	"""A refusal from the daemon, with a message fit to show."""


def _send(msg: dict, timeout: float) -> dict:
	with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
		s.settimeout(timeout)
		s.connect(str(SOCKET_PATH))
		s.sendall(json.dumps(msg).encode() + b"\n")
		data = b""
		while not data.endswith(b"\n"):
			chunk = s.recv(1 << 20)
			if not chunk:
				break
			data += chunk
	reply = json.loads(data or b"{}")
	if not reply.get("ok"):
		raise TerminalError(reply.get("error") or "The terminal service did not answer.")
	return reply


def _start(bench: Path):
	python = bench / "env" / "bin" / "python"
	log = open(bench / "logs" / "server-monitor-terminal.log", "ab")
	proc = subprocess.Popen(
		[str(python), "-m", "server_monitoring.terminal", "--bench", str(bench)],
		cwd=str(bench / "sites"), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
		start_new_session=True, close_fds=True, env={**os.environ, "PYTHONPATH": str(bench / "apps" / "server_monitoring")},
	)  # fmt: skip
	proc.wait(timeout=10)  # returns at once: the daemon forks away from it
	log.close()


def request(msg: dict, bench: Path, timeout: float = 10, start: bool = False) -> dict:
	"""Send one request. With start=True, start the daemon first if it is not running."""
	try:
		return _send(msg, timeout)
	except (FileNotFoundError, ConnectionRefusedError):
		if not start:
			raise TerminalError("No terminal is running.") from None
	_start(bench)
	for _ in range(30):
		time.sleep(0.1)
		try:
			return _send(msg, timeout)
		except (FileNotFoundError, ConnectionRefusedError):
			continue
	raise TerminalError("The terminal service did not start. See logs/server-monitor-terminal.log on the server.")
