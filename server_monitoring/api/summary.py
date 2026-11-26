"""One small call that says whether anything needs attention. Drives the status rail."""

import json

import frappe

from server_monitoring.api.alerts import counts
from server_monitoring.api.dashboard import _age, _resolve_server
from server_monitoring.api.health import _backup_status
from server_monitoring.permissions import require_monitoring_access
from server_monitoring.server_monitoring.doctype.monitoring_settings.monitoring_settings import get_settings


def _item(key, label, state, text, route):
	# state: "ok" | "warn" | "bad" | "unknown"
	return {"key": key, "label": label, "state": state, "text": text, "route": route}


@frappe.whitelist()
def get_status(server: str | None = None):
	require_monitoring_access()
	settings = get_settings()
	name = _resolve_server(server)
	if not name:
		return {"server": None, "items": [], "settings": settings}
	doc = frappe.db.get_value("Server", name, ["name", "server_name", "last_heartbeat", "latest_snapshot", "services_snapshot", "last_services_check"], as_dict=True)
	hb_age = _age(doc.last_heartbeat)
	agent_ok = hb_age is not None and hb_age <= settings["heartbeat_timeout_seconds"]
	items = [
		_item("agent", "Agent", "ok" if agent_ok else "unknown" if hb_age is None else "bad",
			"Reporting" if agent_ok else "Never connected" if hb_age is None else "Not reporting", "/servers")  # fmt: skip
	]
	# When the agent is silent every other reading is old. Say "unknown" rather than repeat stale good news.
	stale = not agent_ok
	sites = frappe.get_all("Monitored Site", filters={"server": name, "removed": 0},
		fields=["site_status", "last_backup_time", "backup_issue"])  # fmt: skip
	offline = sum(1 for s in sites if s.site_status == "Offline")
	online = sum(1 for s in sites if s.site_status == "Online")
	items.append(_item("sites", "Sites", "unknown" if stale or not sites else "bad" if offline else "ok",
		f"{offline} offline" if offline else f"{online} of {len(sites)} online", "/sites"))  # fmt: skip

	bad_backups = 0
	for s in sites:
		s["backup_age"] = _age(s.last_backup_time)
		bad_backups += _backup_status(s, settings["backup_max_age_hours"])[0] != "OK"
	items.append(_item("backups", "Backups", "unknown" if stale or not sites else "bad" if bad_backups else "ok",
		f"{bad_backups} need attention" if bad_backups else "All recent", "/backups"))  # fmt: skip

	services = json.loads(doc.services_snapshot or "null")
	services_age = _age(doc.last_services_check)
	services_stale = stale or services is None or services_age > 3 * settings["services_check_interval_seconds"]
	if services_stale:
		items += [_item("redis", "Redis", "unknown", "No recent check", "/services"), _item("workers", "Workers", "unknown", "No recent check", "/services")]
	else:
		down = [r for r in services["redis"] if not r["ok"]]
		items.append(_item("redis", "Redis", "bad" if down else "ok", f"{len(down)} down" if down else "Up", "/services"))
		jobs = services["jobs"]
		workers = len(jobs["workers"]) if jobs["ok"] else 0
		pending = sum(q["pending"] for q in jobs["queues"]) if jobs["ok"] else 0
		problem = not workers or not services["scheduler_running"]
		items.append(_item("workers", "Workers", "bad" if problem else "warn" if pending >= settings["queue_backlog_jobs"] else "ok",
			"None running" if not workers else "Scheduler stopped" if not services["scheduler_running"] else f"{workers} running, {pending} queued", "/services"))  # fmt: skip

	snapshot = json.loads(doc.latest_snapshot or "{}")
	disk = next((d for d in snapshot.get("disks") or [] if d.get("mount") == "/"), None)
	if disk and disk.get("percent") is not None and not stale:
		pct = disk["percent"]
		state = "bad" if pct >= settings["disk_critical_percent"] else "warn" if pct >= settings["disk_warning_percent"] else "ok"
		items.append(_item("disk", "Disk", state, f"{round(pct)}% used", "/storage"))
	else:
		items.append(_item("disk", "Disk", "unknown", "No recent reading", "/storage"))

	alert_counts = counts()
	active = alert_counts["critical"] + alert_counts["warning"] + alert_counts["information"]
	items.append(_item("alerts", "Alerts", "bad" if alert_counts["critical"] else "warn" if alert_counts["warning"] else "ok",
		f"{active} active" if active else "None active", "/alerts"))  # fmt: skip
	return {
		"server": {"name": doc.name, "server_name": doc.server_name, "heartbeat_age": hb_age},
		"items": items,
		"alerts": alert_counts,
		"settings": settings,
		"server_count": frappe.db.count("Server"),
	}
