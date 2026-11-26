"""Bench operations, as Frappe Cloud offers them: create a site, get an app from GitHub,
install an app on a site.

Like the site actions, the web process never runs anything: each request is a Site Action
that the server's agent collects, runs and reports on (agent/bench_ops.py). What may be
asked for is bounded by what that agent reports its own config allows; the agent checks
every input again. One bench operation runs at a time per server.
"""

import json
import re

import frappe
from frappe import _
from frappe.utils import now_datetime

from server_monitoring.api.actions import BENCH_OPS, _expire
from server_monitoring.api.dashboard import _age, _resolve_server
from server_monitoring.permissions import require_monitoring_access

# The same patterns the agent applies.
SITE_RE = re.compile(r"^(?=.{4,190}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")
BRANCH_RE = re.compile(r"^(?!-)(?!.*\.\.)(?!.*//)[A-Za-z0-9._/-]{1,100}(?<![./])$")
GITHUB_URL_RE = re.compile(r"^(?:https://github\.com/|git@github\.com:)([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_][A-Za-z0-9_.-]{0,99}?)(?:\.git)?/?$")
INFO_MAX_AGE = 120  # seconds; older than this and the agent is not polling, so nothing is offered
LABEL = {v: k for k, v in BENCH_OPS.items()}


def _info(server: str) -> tuple[dict, float | None]:
	raw, at = frappe.db.get_value("Server", server, ["bench_info", "bench_info_at"])
	try:
		info = json.loads(raw) if raw else {}
	except ValueError:
		info = {}
	return info if isinstance(info, dict) else {}, _age(at)


def _require_info(server: str, need: str) -> dict:
	info, age = _info(server)
	if age is None or age > INFO_MAX_AGE:
		frappe.throw(_("The agent on this server is not collecting requests. Check that it is running with actions allowed."), frappe.ValidationError)
	if not info.get(need):
		frappe.throw(_("The agent's config on this server does not allow this."), frappe.ValidationError)
	return info


def _one_at_a_time(server: str):
	_expire()
	if frappe.db.exists("Site Action", {"server": server, "action": ("in", list(BENCH_OPS.values())), "status": ("in", ["Requested", "Running"])}):
		frappe.throw(_("Another site or app operation is in progress on this server. Wait for it to finish."), frappe.ValidationError)


def _insert(server: str, action: str, target: str, params: dict, site: str | None = None, admin_password: str | None = None) -> dict:
	doc = frappe.get_doc({
		"doctype": "Site Action", "server": server, "site": site, "target": target, "action": BENCH_OPS[action],
		"status": "Requested", "requested_by": frappe.session.user, "requested_at": now_datetime(),
		"params": json.dumps(params, sort_keys=True),
	})  # fmt: skip
	if admin_password:
		doc.admin_password = admin_password  # stored encrypted; deleted when handed to the agent
	doc.insert(ignore_permissions=True)
	return {"name": doc.name, "status": "Requested"}


def _row(row: dict) -> dict:
	row["kind"] = LABEL.get(row.get("action"))
	row["age"] = _age(row.get("requested_at"))
	row["took"] = (row["finished_at"] - row["requested_at"]).total_seconds() if row.get("finished_at") else None
	if "progress_at" in row:
		row["progress_age"] = _age(row.pop("progress_at"))
	return row


@frappe.whitelist()
def get_bench(server: str | None = None):
	"""What can be done on this server's bench, its apps, its sites, and recent operations."""
	require_monitoring_access()
	server = _resolve_server(server)
	if not server:
		return {"server": None}
	_expire()
	info, age = _info(server)
	operations = frappe.get_all("Site Action", filters={"server": server, "action": ("in", list(BENCH_OPS.values()))},
		fields=["name", "site", "target", "action", "status", "requested_by", "requested_at", "finished_at", "detail", "params"],
		order_by="requested_at desc", limit_page_length=15)  # fmt: skip
	for row in operations:
		params = json.loads(row.pop("params") or "{}")
		row["branch"] = params.get("branch")
		row["apps"] = params.get("apps")
		_row(row)
	sites = frappe.get_all("Monitored Site", filters={"server": server, "removed": 0}, fields=["name", "installed_applications"], order_by="name asc")
	# An app fetched since the last web restart is on disk but not loaded by the web workers.
	got = frappe.get_all("Site Action", filters={"server": server, "action": "Get App", "status": "Succeeded"}, fields=["target", "finished_at"], order_by="finished_at desc", limit=1)
	restarts = frappe.get_all("Site Action", filters={"server": server, "action": "Restart Web Workers", "status": ("in", ["Requested", "Running", "Succeeded"])},
		fields=["status", "requested_at"], order_by="requested_at desc", limit=1)  # fmt: skip
	restart_needed = got[0].target if got and not (restarts and restarts[0].requested_at > got[0].finished_at) else None
	return {
		"server": server,
		"ip_address": frappe.db.get_value("Server", server, "ip_address"),
		"agent_live": age is not None and age <= INFO_MAX_AGE,
		"info_age": age,
		"bench_ops": bool(info.get("bench_ops")),
		"site_creation": bool(info.get("site_creation")),
		"github_owners": info.get("github_owners") or [],
		"apps": info.get("apps") or [],
		"sites": [{"name": s.name, "apps": _installed(s.installed_applications)} for s in sites],
		"operations": operations,
		"restart_needed": restart_needed,
		"restart_pending": bool(restarts and restarts[0].status != "Succeeded"),
	}


def _installed(value) -> list[str]:
	try:
		return [a["app"] for a in json.loads(value or "[]") if isinstance(a, dict) and a.get("app")]
	except (ValueError, TypeError):
		return []


@frappe.whitelist()
def get_operation(name: str):
	"""One operation with its output, for following it while it runs."""
	require_monitoring_access()
	_expire()
	row = frappe.db.get_value("Site Action", name, ["name", "site", "target", "action", "status", "requested_by", "requested_at",
		"finished_at", "progress_at", "detail", "log", "params", "server"], as_dict=True)  # fmt: skip
	if not row or row.action not in BENCH_OPS.values():
		frappe.throw(_("Operation not found"), frappe.DoesNotExistError)
	params = json.loads(row.pop("params") or "{}")
	row["branch"], row["apps"] = params.get("branch"), params.get("apps")
	row["ip_address"] = frappe.db.get_value("Server", row.server, "ip_address")
	return _row(row)


@frappe.whitelist(methods=["POST"])
def request_new_site(site_name: str, admin_password: str, apps=None, server: str | None = None):
	require_monitoring_access()
	server = _resolve_server(server)
	site_name = (site_name or "").strip().lower()
	if not SITE_RE.match(site_name):
		frappe.throw(_("Use a full host name such as erp.example.com: lowercase letters, digits, dashes and dots."), frappe.ValidationError)
	if not isinstance(admin_password, str) or len(admin_password) < 8 or len(admin_password) > 128:
		frappe.throw(_("The administrator password must be 8 to 128 characters."), frappe.ValidationError)
	if apps is None:
		apps = []
	elif isinstance(apps, str):
		try:
			apps = json.loads(apps or "[]")
		except ValueError:
			apps = None
	if not isinstance(apps, list) or len(apps) > 30 or not all(isinstance(a, str) for a in apps):
		frappe.throw(_("Invalid list of apps"), frappe.ValidationError)
	info = _require_info(server, "site_creation")
	known = {a.get("name") for a in info.get("apps") or []}
	unknown = [a for a in apps if a not in known]
	if unknown:
		frappe.throw(_("Not on this bench: {0}").format(", ".join(unknown[:5])), frappe.ValidationError)
	if site_name in known:
		frappe.throw(_("A site cannot have the same name as an app."), frappe.ValidationError)
	if frappe.db.exists("Monitored Site", {"name": site_name, "removed": 0}):
		frappe.throw(_("A site with this name already exists."), frappe.ValidationError)
	_one_at_a_time(server)
	apps = [a for a in dict.fromkeys(apps) if a != "frappe"]
	return _insert(server, "new_site", site_name, {"site": site_name, "apps": apps}, admin_password=admin_password)


@frappe.whitelist(methods=["POST"])
def request_get_app(repo: str, branch: str, server: str | None = None):
	require_monitoring_access()
	server = _resolve_server(server)
	repo, branch = (repo or "").strip(), (branch or "").strip()
	match = GITHUB_URL_RE.match(repo)
	if not match:
		frappe.throw(_("Use a GitHub address: https://github.com/owner/repo, or git@github.com:owner/repo.git for a private repository."), frappe.ValidationError)
	if not BRANCH_RE.match(branch):
		frappe.throw(_("Not a valid branch name."), frappe.ValidationError)
	info = _require_info(server, "bench_ops")
	owner, name = match.groups()
	if owner.lower() not in {o.lower() for o in info.get("github_owners") or []}:
		frappe.throw(_("{0} is not an allowed GitHub owner on this server. Allowed: {1}").format(owner, ", ".join(info.get("github_owners") or []) or _("none")), frappe.ValidationError)
	if name in {a.get("name") for a in info.get("apps") or []}:
		frappe.throw(_("{0} is already on this bench.").format(name), frappe.ValidationError)
	_one_at_a_time(server)
	return _insert(server, "get_app", f"{owner}/{name}", {"repo": repo, "branch": branch})


@frappe.whitelist(methods=["POST"])
def request_install_app(site: str, app: str):
	require_monitoring_access()
	row = frappe.db.get_value("Monitored Site", {"name": site, "removed": 0}, ["name", "server", "installed_applications"], as_dict=True)
	if not row:
		frappe.throw(_("Site not found"), frappe.DoesNotExistError)
	info = _require_info(row.server, "bench_ops")
	if app == "frappe" or app not in {a.get("name") for a in info.get("apps") or []}:
		frappe.throw(_("That app is not on this bench."), frappe.ValidationError)
	if app in _installed(row.installed_applications):
		frappe.throw(_("{0} is already installed on {1}.").format(app, site), frappe.ValidationError)
	_one_at_a_time(row.server)
	return _insert(row.server, "install_app", app, {"site": site, "app": app}, site=site)
