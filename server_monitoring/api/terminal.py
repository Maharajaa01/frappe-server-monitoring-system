"""Claude Code terminal in the browser: open `claude` in an app's folder on this bench.

This is a shell on the server, so it sits behind three locks:
1. a signed-in user with the monitoring role and System Manager,
2. a separate terminal password (only its hash is stored), asked again after 15 idle
   minutes and bound to this login session; 5 wrong passwords lock it for everyone for
   15 minutes,
3. what can run is fixed by the daemon: `claude` in apps/<app>, nothing else.

Terminals belong to the daemon (terminal/daemon.py), so they keep running while the
phone is locked and can be picked up again. Every unlock, failure, open and close is
written to logs/server_monitoring.terminal.log.
"""

import re
from pathlib import Path

import frappe
from frappe import _
from frappe.utils import get_bench_path
from frappe.utils.password import check_password, update_password

from server_monitoring.api.dashboard import _resolve_server
from server_monitoring.permissions import require_monitoring_access
from server_monitoring.terminal.client import TerminalError, request

AUTH_DOCTYPE = "Monitoring Settings"
AUTH_NAME = "Monitoring Settings"
AUTH_FIELD = "terminal_password"
UNLOCK_SECONDS = 15 * 60
MAX_FAILURES = 5
LOCKOUT_SECONDS = 15 * 60
MIN_PASSWORD = 10
APP_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")



class TerminalLocked(frappe.ValidationError):
	"""The app shows the password form on this status. Not 401: that means "signed out"
	to the app and would send the person to the login page."""

	http_status_code = 423


class WrongPassword(frappe.ValidationError):
	pass


def _log():
	return frappe.logger("server_monitoring.terminal", allow_site=False, file_count=5)


def _bench() -> Path:
	return Path(get_bench_path()).resolve()


def _require_access():
	require_monitoring_access()
	if "System Manager" not in frappe.get_roles():
		raise frappe.PermissionError(_("The terminal needs the System Manager role."))


# Raw Redis keys, made per site. Failures count for the whole site, not per session or IP:
# a guess from anywhere uses up the same five tries.
def _fail_key() -> str:
	return frappe.cache.make_key("server_monitoring:terminal:failures")


def _unlock_key() -> str:
	return frappe.cache.make_key(f"server_monitoring:terminal:unlocked:{frappe.session.sid}")


def _password_set() -> bool:
	return bool(frappe.db.sql("select 1 from `__Auth` where doctype=%s and name=%s and fieldname=%s and encrypted=0",
		(AUTH_DOCTYPE, AUTH_NAME, AUTH_FIELD)))  # fmt: skip


def _locked_out() -> int:
	"""Seconds left of a lockout, or 0."""
	failures = int(frappe.cache.get(_fail_key()) or 0)
	return max(frappe.cache.ttl(_fail_key()), 1) if failures >= MAX_FAILURES else 0


def _fail(what: str):
	key = _fail_key()
	count = frappe.cache.incr(key)
	if count == 1 or frappe.cache.ttl(key) < 0:
		frappe.cache.expire(key, LOCKOUT_SECONDS)
	_log().warning(f"{what} failed for {frappe.session.user} from {frappe.local.request_ip} ({count}/{MAX_FAILURES})")
	if count >= MAX_FAILURES:
		frappe.throw(_("Too many wrong passwords. The terminal is locked for 15 minutes."), WrongPassword)
	frappe.throw(_("Wrong password. {0} tries left before a 15-minute lock.").format(MAX_FAILURES - count), WrongPassword)


def _check_lockout():
	left = _locked_out()
	if left:
		frappe.throw(_("Too many wrong passwords. Try again in {0} minutes.").format(max(1, round(left / 60))), WrongPassword)


def _is_unlocked() -> bool:
	return bool(frappe.cache.get(_unlock_key()))  # raw get: exists() would prefix the key again


def _require_unlocked(touch: bool = True):
	_require_access()
	if not _password_set() or not _is_unlocked():
		frappe.throw(_("The terminal is locked. Enter the terminal password."), TerminalLocked)
	if touch:  # typing keeps it open; output alone does not
		frappe.cache.expire(_unlock_key(), UNLOCK_SECONDS)


def _call(msg: dict, timeout: float = 10, start: bool = False) -> dict:
	try:
		return request(msg, _bench(), timeout=timeout, start=start)
	except TerminalError as e:
		frappe.throw(str(e), frappe.ValidationError)


def _sessions() -> list[dict]:
	try:
		sessions = request({"op": "list"}, _bench())["sessions"]
	except (TerminalError, OSError):
		return []
	return [s for s in sessions if s.get("owner") == frappe.session.user]


def _own(session: str):
	if not isinstance(session, str) or not any(s["session"] == session for s in _sessions()):
		frappe.throw(_("This terminal is closed."), frappe.DoesNotExistError)


def _bench_apps() -> list[str]:
	apps_dir = _bench() / "apps"
	return sorted(p.name for p in apps_dir.iterdir() if p.is_dir() and APP_RE.match(p.name) and (p / p.name).is_dir())


def _int(value, default: int) -> int:
	try:
		return int(value)
	except (TypeError, ValueError):
		return default


@frappe.whitelist()
def get_status():
	_require_access()
	unlocked = _password_set() and _is_unlocked()
	return {
		"password_set": _password_set(),
		"unlocked": unlocked,
		"locked_out": _locked_out(),
		"apps": _bench_apps(),
		"sessions": _sessions() if unlocked else [],
		"unlock_minutes": UNLOCK_SECONDS // 60,
		"server": _resolve_server(None),  # terminals run on the server that hosts this site
	}


@frappe.whitelist(methods=["POST"])
def set_password(login_password: str, new_password: str):
	"""Set or change the terminal password. Needs this user's login password, so a stolen
	session cookie alone cannot set one."""
	_require_access()
	_check_lockout()
	if not isinstance(new_password, str) or not MIN_PASSWORD <= len(new_password) <= 128:
		frappe.throw(_("The terminal password must be {0} to 128 characters.").format(MIN_PASSWORD), frappe.ValidationError)
	try:
		check_password(frappe.session.user, login_password or "", delete_tracker_cache=False)
	except frappe.AuthenticationError:
		_fail("login password check (set terminal password)")
	update_password(AUTH_NAME, new_password, doctype=AUTH_DOCTYPE, fieldname=AUTH_FIELD)
	frappe.cache.delete(_fail_key())
	frappe.cache.set(_unlock_key(), 1, ex=UNLOCK_SECONDS)
	_log().info(f"terminal password set by {frappe.session.user} from {frappe.local.request_ip}")
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def unlock(password: str):
	_require_access()
	_check_lockout()
	if not _password_set():
		frappe.throw(_("No terminal password is set yet."), frappe.ValidationError)
	try:
		check_password(AUTH_NAME, password or "", doctype=AUTH_DOCTYPE, fieldname=AUTH_FIELD, delete_tracker_cache=False)
	except frappe.AuthenticationError:
		_fail("terminal unlock")
	frappe.cache.delete(_fail_key())
	frappe.cache.set(_unlock_key(), 1, ex=UNLOCK_SECONDS)
	_log().info(f"terminal unlocked by {frappe.session.user} from {frappe.local.request_ip}")
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def lock():
	_require_access()
	frappe.cache.delete(_unlock_key())
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def disable(login_password: str):
	"""Remove the terminal password and stop every terminal."""
	_require_access()
	_check_lockout()
	try:
		check_password(frappe.session.user, login_password or "", delete_tracker_cache=False)
	except frappe.AuthenticationError:
		_fail("login password check (disable terminal)")
	frappe.db.sql("delete from `__Auth` where doctype=%s and name=%s and fieldname=%s", (AUTH_DOCTYPE, AUTH_NAME, AUTH_FIELD))
	frappe.cache.delete(_unlock_key())
	try:
		request({"op": "stop_all"}, _bench())
	except (TerminalError, OSError):
		pass
	_log().info(f"terminal disabled by {frappe.session.user} from {frappe.local.request_ip}")
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
def open_terminal(app: str, mode: str = "claude", cols=80, rows=24):
	_require_unlocked()
	if app not in _bench_apps():
		frappe.throw(_("That app is not on this bench."), frappe.ValidationError)
	reply = _call({"op": "open", "app": app, "mode": "continue" if mode == "continue" else "claude",
		"cols": _int(cols, 80), "rows": _int(rows, 24), "owner": frappe.session.user}, start=True)  # fmt: skip
	_log().info(f"terminal {reply['session'][:6]} opened by {frappe.session.user} for {app} ({mode}) from {frappe.local.request_ip}")
	return {"session": reply["session"]}


@frappe.whitelist(methods=["POST"])
def read(session: str, offset=0, wait=20):
	"""Output from `offset` on. Waits up to `wait` seconds for new output (long poll)."""
	_require_unlocked(touch=False)
	_own(session)
	wait = min(max(_int(wait, 20), 0), 20)
	frappe.db.commit()  # nothing to keep; do not hold a transaction open while waiting
	return _call({"op": "read", "session": session, "offset": max(_int(offset, 0), 0), "wait": wait}, timeout=wait + 10)


@frappe.whitelist(methods=["POST"])
def write(session: str, data: str):
	_require_unlocked()
	_own(session)
	if not isinstance(data, str) or len(data) > 64 * 1024:
		frappe.throw(_("Too much input at once."), frappe.ValidationError)
	_call({"op": "write", "session": session, "data": data})
	return {}


@frappe.whitelist(methods=["POST"])
def resize(session: str, cols, rows):
	_require_unlocked(touch=False)
	_own(session)
	_call({"op": "resize", "session": session, "cols": _int(cols, 80), "rows": _int(rows, 24)})
	return {}


@frappe.whitelist(methods=["POST"])
def close_terminal(session: str):
	_require_unlocked()
	_own(session)
	_call({"op": "close", "session": session})
	_log().info(f"terminal {session[:6]} closed by {frappe.session.user}")
	return {}
