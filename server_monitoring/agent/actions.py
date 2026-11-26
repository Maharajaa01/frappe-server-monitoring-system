"""The two things the agent may change, and nothing else.

Monitoring is read-only unless `"allow_actions": true` is set in the agent's own config
file on this machine; the central site cannot switch that on. Even then the agent only
runs the fixed commands below. A request names an action from ACTIONS and a site; the
site must be one this agent discovered on disk. No request text ever reaches a shell.
"""

import os
import signal
import subprocess
import time

import psutil

from .collectors.storage import discover_sites

ACTIONS = ("clear_cache", "restart_web")
CLEAR_CACHE_TIMEOUT = 180


def clear_cache(bench_path: str, site: str) -> tuple[bool, str]:
	"""`bench --site <site> clear-cache`, run through the bench's own Python."""
	if site not in {s["name"] for s in discover_sites(bench_path)}:
		return False, "not a site on this server"
	python = os.path.join(bench_path, "env", "bin", "python")
	command = [python, "-m", "frappe.utils.bench_helper", "frappe", "--site", site, "clear-cache"]
	try:
		result = subprocess.run(command, cwd=os.path.join(bench_path, "sites"), capture_output=True, timeout=CLEAR_CACHE_TIMEOUT, check=False)
	except subprocess.TimeoutExpired:
		return False, f"timed out after {CLEAR_CACHE_TIMEOUT} seconds"
	except OSError as e:
		return False, f"could not start ({type(e).__name__})"
	# The command's output is not forwarded: only whether it worked.
	return (True, "cache cleared") if result.returncode == 0 else (False, f"command exited with code {result.returncode}")


def _web_masters(bench_path: str) -> list[psutil.Process]:
	"""This bench's gunicorn master: runs frappe.app from this bench's env, owned by this
	user, and is not itself the child of such a process."""
	marker = os.path.join(bench_path, "env")
	uid = os.getuid()
	found = {}
	for proc in psutil.process_iter(["pid", "ppid", "cmdline", "uids"]):
		try:
			cmd = proc.info["cmdline"] or []
			if proc.info["uids"].real == uid and any("gunicorn" in part for part in cmd) and "frappe.app:application" in cmd and any(marker in part for part in cmd):
				found[proc.info["pid"]] = proc
		except (psutil.Error, AttributeError):
			continue
	return [p for p in found.values() if p.info["ppid"] not in found]


def restart_web(bench_path: str, site: str) -> tuple[bool, str]:
	"""Graceful reload: gunicorn starts fresh workers and lets the old ones finish their
	requests (SIGHUP). All sites on the bench share these workers."""
	masters = _web_masters(bench_path)
	if len(masters) != 1:
		return False, "no web server process found" if not masters else "more than one web server process found; not touching any"
	master = masters[0]
	before = {c.pid for c in master.children()}
	try:
		os.kill(master.pid, signal.SIGHUP)
	except OSError as e:
		return False, f"could not signal the web server ({type(e).__name__})"
	deadline = time.time() + 45
	while time.time() < deadline:
		time.sleep(2)
		if not master.is_running():
			return False, "the web server stopped; its supervisor should start it again"
		now = {c.pid for c in master.children()}
		if now and not (now & before):
			return True, f"{len(now)} web workers restarted"
	return False, "workers were still being replaced after 45 seconds"


HANDLERS = {"clear_cache": clear_cache, "restart_web": restart_web}


def execute(bench_path: str, action: str, site: str) -> tuple[bool, str]:
	handler = HANDLERS.get(action)
	if not handler or not isinstance(site, str):
		return False, "unknown action"
	try:
		return handler(bench_path, site)
	except Exception as e:  # report, never crash the agent
		return False, f"failed ({type(e).__name__})"
