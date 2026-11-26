"""Bench operations: create a site, get an app from GitHub, install an app on a site.

These change the bench, so they are switched off unless this machine's agent config has
`"allow_bench_changes": true` (on top of `"allow_actions": true`). The central site cannot
switch them on, cannot widen the list of GitHub owners, and never sees the database root
password: those live only in the agent's config file (mode 0600).

Every input is checked against a strict pattern here, whatever the central site already
checked. Commands are argument lists, never shell strings built from request text, and
passwords reach child processes on stdin, never on a command line (`ps` shows those).

Long operations run on their own thread; `Log` keeps the last lines of output so the
central site can show progress while they run.
"""

import ast
import codecs
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import tomllib

from .collectors.storage import discover_sites

OPERATIONS = ("new_site", "get_app", "install_app")

SITE_RE = re.compile(r"^(?=.{4,190}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")
APP_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
REPO_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$")
BRANCH_RE = re.compile(r"^(?!-)(?!.*\.\.)(?!.*//)[A-Za-z0-9._/-]{1,100}(?<![./])$")
GITHUB_URL_RE = re.compile(r"^(?:https://github\.com/|git@github\.com:)([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")

NEW_SITE_TIMEOUT = 40 * 60
GET_APP_TIMEOUT = 40 * 60
INSTALL_APP_TIMEOUT = 60 * 60
BACKUP_TIMEOUT = 30 * 60
HERE = os.path.dirname(os.path.abspath(__file__))


class OpError(Exception):
	"""A refusal or failure with a message fit for the person who asked."""


# ----- inputs -----
def parse_github_url(url) -> tuple[str, str, str]:
	"""(owner, repo, clone url) for a github.com https or ssh URL, or OpError."""
	match = GITHUB_URL_RE.match(url.strip()) if isinstance(url, str) else None
	if not match:
		raise OpError("only github.com repositories are accepted, as https://github.com/<owner>/<repo> or git@github.com:<owner>/<repo>.git")
	owner, repo = match.groups()
	if not OWNER_RE.match(owner) or not REPO_RE.match(repo) or repo in (".", ".."):
		raise OpError("the owner or repository name has characters GitHub does not allow")
	clone = f"git@github.com:{owner}/{repo}.git" if url.strip().startswith("git@") else f"https://github.com/{owner}/{repo}"
	return owner, repo, clone


def owner_allowed(owner: str, allowed) -> bool:
	return owner.lower() in {str(o).lower() for o in (allowed or [])}


# ----- bench facts -----
def bench_apps(bench_path: str) -> list[dict]:
	"""Apps listed in sites/apps.txt, with the checked-out branch and version string."""
	try:
		with open(os.path.join(bench_path, "sites", "apps.txt")) as f:
			names = [n.strip() for n in f.read().split("\n")]
	except OSError:
		return []
	apps = []
	for name in names:
		if not APP_RE.match(name or ""):
			continue
		app_dir = os.path.join(bench_path, "apps", name)
		branch = version = None
		try:
			with open(os.path.join(app_dir, ".git", "HEAD")) as f:
				head = f.read().strip()
			branch = head[16:] if head.startswith("ref: refs/heads/") else head[:10]
		except OSError:
			pass
		try:
			with open(os.path.join(app_dir, name, "__init__.py")) as f:
				found = re.search(r"""__version__\s*=\s*["']([^"']{1,40})["']""", f.read())
			version = found.group(1) if found else None
		except OSError:
			pass
		apps.append({"name": name, "branch": branch, "version": version})
	return apps


def info(cfg, bench_path: str) -> dict:
	"""What the central site may offer for this server. Never includes the password itself."""
	enabled = bool(getattr(cfg, "allow_bench_changes", False))
	return {
		"bench_ops": enabled,
		"site_creation": enabled and bool(getattr(cfg, "db_root_password", None)),
		"github_owners": sorted({str(o) for o in (getattr(cfg, "github_owners", None) or []) if OWNER_RE.match(str(o))}) if enabled else [],
		"apps": bench_apps(bench_path),
	}


def _required_apps(app_dir: str, package: str) -> list[str]:
	"""required_apps from hooks.py, read as text: the app's code is never imported here."""
	try:
		with open(os.path.join(app_dir, package, "hooks.py")) as f:
			tree = ast.parse(f.read())
	except (OSError, SyntaxError, ValueError):
		return []
	for node in tree.body:
		if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "required_apps" for t in node.targets):
			try:
				value = ast.literal_eval(node.value)
			except ValueError:
				return []
			# "frappe/erpnext" style entries name a repo; the app is the last part.
			return [str(v).rsplit("/", 1)[-1] for v in value if isinstance(v, str)]
	return []


def _package_name(app_dir: str) -> str | None:
	"""The app's name the way bench reads it: pyproject.toml, else setup.py."""
	try:
		with open(os.path.join(app_dir, "pyproject.toml"), "rb") as f:
			name = tomllib.load(f).get("project", {}).get("name")
		if name:
			return str(name)
	except (OSError, tomllib.TOMLDecodeError):
		pass
	try:
		with open(os.path.join(app_dir, "setup.py")) as f:
			tree = ast.parse(f.read())
	except (OSError, SyntaxError, ValueError):
		return None
	for node in ast.walk(tree):
		if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "setup":
			for kw in node.keywords:
				if kw.arg == "name" and isinstance(kw.value, ast.Constant):
					return str(kw.value.value)
	return None


# ----- running commands -----
class Log:
	"""Last lines of output, with every secret replaced before it is stored.

	`add` takes whole messages. `feed` takes raw pipe output, which arrives in arbitrary
	pieces (uv writes one line in several writes): it holds back an unfinished line until
	its end arrives, so a line is never split in two. `flush` releases the remainder."""

	def __init__(self, secrets=(), max_lines: int = 300):
		self.lines: list[str] = []
		self.secrets = [s for s in secrets if s]
		self.max_lines = max_lines
		self.lock = threading.Lock()
		self.version = 0
		self.partial = ""

	def _clean(self, text: str) -> str:
		text = ANSI_RE.sub("", text)
		for secret in self.secrets:
			text = text.replace(secret, "********")
		return text

	def _store(self, pieces):
		with self.lock:
			for line in pieces:
				line = line.rstrip()
				if line:
					self.lines.append(line[:400])
			del self.lines[: -self.max_lines]
			self.version += 1

	def add(self, text: str):
		self._store(self._clean(text).replace("\r", "\n").split("\n"))

	def feed(self, text: str):
		pieces = (self.partial + text).replace("\r", "\n").split("\n")
		self.partial = pieces.pop()
		if len(self.partial) > 4000:  # a "line" that never ends: store it anyway
			pieces.append(self.partial)
			self.partial = ""
		if pieces:
			# Secrets and escape codes are removed from whole lines only, never from fragments.
			self._store(self._clean("\n".join(pieces)).split("\n"))

	def flush(self):
		if self.partial:
			self._store([self._clean(self.partial)])
			self.partial = ""

	def text(self, max_chars: int = 30000) -> str:
		with self.lock:
			return "\n".join(self.lines)[-max_chars:]


def _env(bench_path: str) -> dict:
	home = os.path.expanduser("~")
	path = [os.path.join(bench_path, "env", "bin"), os.path.join(home, ".local", "bin"), "/usr/local/bin", "/usr/bin", "/bin"]
	env = {k: v for k, v in os.environ.items() if k in ("HOME", "USER", "LANG", "LC_ALL", "TZ", "SSH_AUTH_SOCK", "MYSQL_UNIX_PORT")}
	env.update({
		"HOME": home,
		"PATH": os.pathsep.join(path),
		"GIT_TERMINAL_PROMPT": "0",  # never wait for a username or password
		"GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new",
		"CI": "1",
		"PYTHONUNBUFFERED": "1",
	})  # fmt: skip
	return env


def run(command: list[str], log: Log, cwd: str, timeout: int, env: dict, stdin_data: str | None = None) -> int:
	"""Run with output streamed into `log`. On timeout the whole process group is killed."""
	log.add("$ " + " ".join(command))
	try:
		proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL,
			stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)  # fmt: skip
	except OSError as e:
		raise OpError(f"could not start {os.path.basename(command[0])} ({type(e).__name__})")
	if stdin_data is not None:
		try:
			proc.stdin.write(stdin_data.encode())
			proc.stdin.close()
		except OSError:
			pass
	timed_out = threading.Event()
	timer = threading.Timer(timeout, _kill, (proc, timed_out))
	timer.start()
	try:
		decoder = codecs.getincrementaldecoder("utf-8")("replace")  # a character can span two reads too
		for chunk in iter(lambda: proc.stdout.read1(4096), b""):
			log.feed(decoder.decode(chunk))
		log.feed(decoder.decode(b"", final=True))
		log.flush()
		code = proc.wait()
	finally:
		timer.cancel()
		proc.stdout.close()
	if timed_out.is_set():
		raise OpError(f"stopped after {timeout // 60} minutes without finishing")
	return code


def _kill(proc, flag: threading.Event):
	flag.set()
	try:
		os.killpg(proc.pid, signal.SIGTERM)
		time.sleep(10)
		os.killpg(proc.pid, signal.SIGKILL)
	except OSError:
		pass


def _bench_python() -> str:
	"""The interpreter of the `bench` command (its pipx venv), read from its first line."""
	path = shutil.which("bench", path=os.path.join(os.path.expanduser("~"), ".local", "bin") + os.pathsep + "/usr/local/bin:/usr/bin")
	if not path:
		raise OpError("the bench command was not found on this server")
	try:
		with open(path, "rb") as f:
			first = f.readline(512).decode(errors="replace").strip()
	except OSError:
		raise OpError("the bench command could not be read")
	python = first[2:].strip().split()[0] if first.startswith("#!") else ""
	if not os.path.isabs(python) or not os.access(python, os.X_OK):
		raise OpError("the bench command's Python could not be found")
	return python


# ----- operations -----
def new_site(cfg, bench_path: str, params: dict, log: Log) -> str:
	site = params.get("site")
	apps = params.get("apps") or []
	password = params.get("admin_password")
	if not isinstance(site, str) or not SITE_RE.match(site):
		raise OpError("not a valid site name")
	if not getattr(cfg, "db_root_password", None):
		raise OpError("site creation needs db_root_password in the agent's config file")
	if not isinstance(password, str) or len(password) < 8:
		raise OpError("the administrator password is missing or shorter than 8 characters")
	known = {a["name"] for a in bench_apps(bench_path)}
	if not isinstance(apps, list) or any(not isinstance(a, str) or a not in known for a in apps):
		raise OpError("an app that is not on this bench was asked for")
	if site in known:
		raise OpError("a site cannot have the same name as an app")
	if os.path.lexists(os.path.join(bench_path, "sites", site)):
		raise OpError("a site with this name already exists on this server")
	log.secrets += [cfg.db_root_password, password]
	apps = [a for a in dict.fromkeys(apps) if a != "frappe"]
	payload = json.dumps({"site": site, "db_root_password": cfg.db_root_password, "admin_password": password, "apps": apps})
	helper = os.path.join(HERE, "helpers", "new_site.py")
	python = os.path.join(bench_path, "env", "bin", "python")
	code = run([python, "-I", helper], log, os.path.join(bench_path, "sites"), NEW_SITE_TIMEOUT, _env(bench_path), payload)
	if code != 0:
		left = os.path.lexists(os.path.join(bench_path, "sites", site))
		raise OpError(f"site creation failed (exit code {code})" + ("; a partly created site folder was left behind, check the output before removing it with bench drop-site" if left else ""))
	return f"site {site} created" + (f" with {', '.join(apps)}" if apps else "")


def get_app(cfg, bench_path: str, params: dict, log: Log, state_dir: str) -> str:
	owner, repo, clone_url = parse_github_url(params.get("repo"))
	branch = params.get("branch")
	if not owner_allowed(owner, getattr(cfg, "github_owners", None)):
		raise OpError(f"GitHub owner '{owner}' is not in this agent's github_owners list")
	if not isinstance(branch, str) or not BRANCH_RE.match(branch):
		raise OpError("not a valid branch name")
	if os.path.lexists(os.path.join(bench_path, "apps", repo)):
		raise OpError(f"apps/{repo} already exists on this bench; updating an app is not supported here")
	env = _env(bench_path)

	# 1. Look before installing: a shallow copy outside the bench, used only for checks.
	check_dir = os.path.join(state_dir, "get-app-check")
	shutil.rmtree(check_dir, ignore_errors=True)
	try:
		log.add(f"Checking {owner}/{repo} at {branch} before installing")
		if run(["git", "clone", "--depth", "1", "--single-branch", "--branch", branch, "--", clone_url, check_dir], log, state_dir, 10 * 60, env) != 0:
			raise OpError("the repository or branch could not be cloned (private repositories need this server's SSH key on GitHub)")
		name = _package_name(check_dir)
		if not name or not APP_RE.match(name):
			raise OpError("this is not a Frappe app: no valid app name in pyproject.toml or setup.py")
		if not os.path.isfile(os.path.join(check_dir, name, "hooks.py")):
			raise OpError(f"this is not a Frappe app: {name}/hooks.py is missing")
		present = {a["name"] for a in bench_apps(bench_path)}
		if name in present or os.path.lexists(os.path.join(bench_path, "apps", name)):
			raise OpError(f"an app called {name} is already on this bench")
		missing = [a for a in _required_apps(check_dir, name) if a not in present]
		if missing:
			raise OpError(f"{name} needs {', '.join(missing)}, which is not on this bench; get that first")
		_check_dependencies(bench_path, check_dir, name, log, env)
	finally:
		shutil.rmtree(check_dir, ignore_errors=True)

	# 2. Install with bench's own code, but without its automatic restart of every process.
	helper = os.path.join(HERE, "helpers", "get_app.py")
	payload = json.dumps({"url": clone_url, "branch": branch})
	code = run([_bench_python(), "-I", helper], log, bench_path, GET_APP_TIMEOUT, env, payload)
	installed = name in {a["name"] for a in bench_apps(bench_path)}
	if code != 0 or not installed:
		raise OpError(f"getting the app failed (exit code {code})" + ("" if installed else f"; apps/{repo} may be left half-installed, check the output"))
	return f"{name} ({branch}) added to the bench; restart the web workers before installing it on a site"


def _check_dependencies(bench_path: str, app_dir: str, name: str, log: Log, env: dict):
	"""Refuse an app whose install would remove or change a package the bench already has:
	every site on the bench shares that environment."""
	python = os.path.join(bench_path, "env", "bin", "python")
	# bench installs apps with uv, so the check uses uv too and sees the same resolution.
	uv = shutil.which("uv", path=env["PATH"])
	if not uv:
		raise OpError("uv was not found on this server; it is needed to check the app's dependencies")
	check = Log(max_lines=2000)
	code = run([uv, "pip", "install", "--dry-run", "-e", app_dir, "--python", python], check, bench_path, 10 * 60, env)
	for line in check.lines[-40:]:
		log.add(line)
	if code != 0:
		raise OpError("the app's Python dependencies could not be resolved against this bench")
	# uv lists what it would remove as " - name==version" (an upgrade is a removal plus an install).
	changed = [line.strip()[2:] for line in check.lines if line.lstrip().startswith("- ")]
	changed = [c for c in changed if c.split("==")[0].replace("-", "_").lower() != name]
	if changed:
		raise OpError("refused: installing it would replace " + ", ".join(changed[:8]) + (" and more" if len(changed) > 8 else "") + ", which the running sites use")
	log.add("Dependency check passed: no installed package would be changed")


def install_app(cfg, bench_path: str, params: dict, log: Log) -> str:
	site, app = params.get("site"), params.get("app")
	if not isinstance(site, str) or site not in {s["name"] for s in discover_sites(bench_path)}:
		raise OpError("not a site on this server")
	if not isinstance(app, str) or app == "frappe" or app not in {a["name"] for a in bench_apps(bench_path)}:
		raise OpError("not an app on this bench")
	python = os.path.join(bench_path, "env", "bin", "python")
	cwd, env = os.path.join(bench_path, "sites"), _env(bench_path)
	base = [python, "-m", "frappe.utils.bench_helper", "frappe", "--site", site]
	log.add(f"Backing up the database of {site} first")
	if run(base + ["backup"], log, cwd, BACKUP_TIMEOUT, env) != 0:
		raise OpError("the backup before installing failed, so the app was not installed")
	code = run(base + ["install-app", app], log, cwd, INSTALL_APP_TIMEOUT, env)
	if code != 0:
		raise OpError(f"installing {app} failed (exit code {code}); a database backup from just before is in the site's backups folder")
	return f"{app} installed on {site}"


def execute(cfg, bench_path: str, state_dir: str, operation: str, params, log: Log) -> tuple[bool, str]:
	if not getattr(cfg, "allow_bench_changes", False):
		return False, "bench operations are switched off in this agent's config (allow_bench_changes)"
	if operation not in OPERATIONS or not isinstance(params, dict):
		return False, "unknown operation"
	try:
		if operation == "new_site":
			return True, new_site(cfg, bench_path, params, log)
		if operation == "get_app":
			return True, get_app(cfg, bench_path, params, log, state_dir)
		return True, install_app(cfg, bench_path, params, log)
	except OpError as e:
		log.add(f"Stopped: {e}")
		return False, str(e)
	except Exception as e:  # report, never crash the agent
		log.add(f"Failed unexpectedly ({type(e).__name__})")
		return False, f"failed ({type(e).__name__})"
