"""Site actions: clear a site's cache, gracefully restart the web workers; and the bench
operations requested from api/bench.py (new site, get app, install app).

The web process never runs anything. A request is recorded as a Site Action; the agent
on that server, if its own config allows actions, collects it, runs the fixed command and
reports the outcome. Every request keeps who asked, when, and what happened.
"""

import json

import frappe
from frappe import _
from frappe.utils import add_to_date, now_datetime
from frappe.utils.password import get_decrypted_password, remove_encrypted_password

from server_monitoring.api.auth import _authenticate, _rate_limit, _Rejected, _text
from server_monitoring.api.dashboard import _age
from server_monitoring.permissions import require_monitoring_access

ACTIONS = {"clear_cache": "Clear Cache", "restart_web": "Restart Web Workers"}
BENCH_OPS = {"new_site": "New Site", "get_app": "Get App", "install_app": "Install App"}
CODES = {label: code for code, label in {**ACTIONS, **BENCH_OPS}.items()}
PICKUP_MINUTES = 3  # a request the agent has not collected by then is dropped, never run late
RUN_MINUTES = 5
# A bench operation reports output every few seconds; silence this long means the agent died.
SILENT_MINUTES = 5
LOG_CHARS = 30000
RESTART_GAP_SECONDS = 120


def _expire():
	now = now_datetime()
	quick, bench = list(ACTIONS.values()), list(BENCH_OPS.values())
	for status, field, minutes, actions, detail in (
		("Requested", "requested_at", PICKUP_MINUTES, quick + bench, "The agent did not collect it. Actions may be switched off in the agent's config."),
		("Running", "handed_at", RUN_MINUTES, quick, "The agent did not report a result."),
		("Running", "progress_at", SILENT_MINUTES, bench, "The agent stopped reporting progress. Check the server before trying again."),
	):
		filters = {"status": status, "action": ("in", actions), field: ("<", add_to_date(now, minutes=-minutes))}
		for name in frappe.get_all("Site Action", filters=filters, pluck="name"):
			frappe.db.set_value("Site Action", name, {"status": "Expired", "finished_at": now, "detail": detail}, update_modified=False)
			remove_encrypted_password("Site Action", name, "admin_password")


@frappe.whitelist(methods=["POST"])
def request_action(site: str | None = None, action: str = "", server: str | None = None):
	require_monitoring_access()
	if action not in ACTIONS:  # a fixed list; the value is never passed on as a command
		frappe.throw(_("Unknown action"), frappe.ValidationError)
	if site:
		server = frappe.db.get_value("Monitored Site", {"name": site, "removed": 0}, "server")
		if not server:
			frappe.throw(_("Site not found"), frappe.DoesNotExistError)
	elif action != "restart_web" or not server or not frappe.db.exists("Server", server):
		# Only a restart is server-wide; it may be asked for without naming a site.
		frappe.throw(_("Site not found"), frappe.DoesNotExistError)
	_expire()
	label = ACTIONS[action]
	if frappe.db.exists("Site Action", {"site": site, "server": server, "action": label, "status": ("in", ["Requested", "Running"])}):
		frappe.throw(_("This is already in progress for this site"), frappe.ValidationError)
	if action == "restart_web":
		# The web workers are shared by every site on the server: one restart at a time, not in quick succession.
		recent = frappe.db.exists("Site Action", {"server": server, "action": label, "requested_at": (">", add_to_date(now_datetime(), seconds=-RESTART_GAP_SECONDS))})
		if recent:
			frappe.throw(_("The web workers were restarted moments ago. Wait two minutes before doing it again."), frappe.ValidationError)
	doc = frappe.get_doc({"doctype": "Site Action", "site": site or None, "server": server, "action": label, "status": "Requested",
		"requested_by": frappe.session.user, "requested_at": now_datetime()})  # fmt: skip
	doc.insert(ignore_permissions=True)
	return {"name": doc.name, "status": "Requested"}


@frappe.whitelist()
def get_actions(site: str | None = None, limit: int | str = 10):
	require_monitoring_access()
	_expire()
	filters = {"site": site} if site else {}
	rows = frappe.get_all("Site Action", filters=filters, fields=["name", "site", "target", "action", "status", "requested_by", "requested_at", "finished_at", "detail"],
		order_by="requested_at desc", limit_page_length=min(max(frappe.utils.cint(limit), 1), 100))  # fmt: skip
	for row in rows:
		row["age"] = _age(row["requested_at"])
		row["took"] = (row["finished_at"] - row["requested_at"]).total_seconds() if row["finished_at"] else None
	return rows


@frappe.whitelist(allow_guest=True, methods=["POST"])
def poll():
	"""Agent endpoint (signed like the others): hand in results, collect new requests."""
	try:
		_rate_limit("actions", 30)
		return _poll()
	except _Rejected as e:
		frappe.db.rollback()
		frappe.local.response["http_status_code"] = e.status
		return {"error": e.reason}


def _poll():
	agent, body = _authenticate()
	try:
		payload = json.loads(body)
	except ValueError:
		raise _Rejected(400, "body is not valid JSON")
	if not isinstance(payload, dict):
		raise _Rejected(400, "body is not a JSON object")
	now = now_datetime()
	for result in (payload.get("results") if isinstance(payload.get("results"), list) else [])[:20]:
		name = result.get("id") if isinstance(result, dict) else None
		# Only an action that was handed to this agent's server and is still running can be closed.
		if isinstance(name, str) and frappe.db.exists("Site Action", {"name": name, "server": agent.server, "status": "Running"}):
			values = {"status": "Succeeded" if result.get("ok") is True else "Failed", "finished_at": now, "detail": _text(result.get("detail"), 140)}
			if isinstance(result.get("log"), str):
				values["log"] = result["log"][-LOG_CHARS:]
			frappe.db.set_value("Site Action", name, values, update_modified=False)
	for progress in (payload.get("progress") if isinstance(payload.get("progress"), list) else [])[:2]:
		name = progress.get("id") if isinstance(progress, dict) else None
		if isinstance(name, str) and isinstance(progress.get("log"), str) and frappe.db.exists("Site Action", {"name": name, "server": agent.server, "status": "Running"}):
			frappe.db.set_value("Site Action", name, {"log": progress["log"][-LOG_CHARS:], "progress_at": now}, update_modified=False)
	if payload.get("busy"):
		# Keep a running operation alive even when its output has not changed (a long pip resolve).
		for name in frappe.get_all("Site Action", filters={"server": agent.server, "status": "Running", "action": ("in", list(BENCH_OPS.values()))}, pluck="name"):
			frappe.db.set_value("Site Action", name, "progress_at", now, update_modified=False)
	if isinstance(payload.get("bench"), dict):
		_store_bench_info(agent.server, payload["bench"], now)
	_expire()
	if not frappe.db.get_value("Server", agent.server, "enabled"):
		return {"actions": []}
	handed = []
	bench_running = bool(payload.get("busy")) or frappe.db.exists("Site Action", {"server": agent.server, "status": "Running", "action": ("in", list(BENCH_OPS.values()))})
	for row in frappe.get_all("Site Action", filters={"server": agent.server, "status": "Requested"}, fields=["name", "site", "action", "params"], order_by="requested_at asc", limit=5):
		request = {"id": row.name, "action": CODES[row.action], "site": row.site or ""}
		if row.action in BENCH_OPS.values():
			if bench_running:
				continue  # one bench operation at a time; this one waits for the next poll
			bench_running = True
			request["params"] = _params_for_agent(row)
		# Marked Running before it leaves, so it can never be handed out twice.
		frappe.db.set_value("Site Action", row.name, {"status": "Running", "handed_at": now, "progress_at": now}, update_modified=False)
		handed.append(request)
	return {"actions": handed}


def _params_for_agent(row) -> dict:
	try:
		params = json.loads(row.params or "{}")
	except ValueError:
		params = {}
	if row.action == "New Site":
		# The password leaves the database here and is not kept: it exists only for this hand-over.
		params["admin_password"] = get_decrypted_password("Site Action", row.name, "admin_password", raise_exception=False)
		remove_encrypted_password("Site Action", row.name, "admin_password")
	return params


def _store_bench_info(server: str, info: dict, now):
	"""What the agent's config allows and which apps the bench has, as the agent reports it."""
	apps = []
	for app in (info.get("apps") if isinstance(info.get("apps"), list) else [])[:200]:
		if isinstance(app, dict) and isinstance(app.get("name"), str):
			apps.append({"name": _text(app["name"], 64), "branch": _text(app.get("branch"), 100), "version": _text(app.get("version"), 40)})
	clean = {
		"bench_ops": info.get("bench_ops") is True,
		"site_creation": info.get("site_creation") is True,
		"github_owners": [_text(o, 39) for o in (info.get("github_owners") or [])[:50] if isinstance(o, str)],
		"apps": apps,
	}
	stored, at = frappe.db.get_value("Server", server, ["bench_info", "bench_info_at"])
	text = json.dumps(clean, sort_keys=True)
	# The agent reports on every poll; write only on change, or once a minute to show it is current.
	if text != stored or not at or (now - at).total_seconds() > 60:
		frappe.db.set_value("Server", server, {"bench_info": text, "bench_info_at": now}, update_modified=False)
