"""Read APIs for service health: Redis and jobs, MariaDB, backups, site availability.

Role-gated and read-only, except set_site_check which flips one monitoring switch.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

from server_monitoring.api.dashboard import RANGES, _age, _clock, _known, _resolve_server
from server_monitoring.permissions import require_monitoring_access
from server_monitoring.server_monitoring.doctype.monitoring_settings.monitoring_settings import get_settings


def _server_services(server: str | None):
	name = _resolve_server(server)
	if not name:
		return None, None, None
	doc = frappe.db.get_value("Server", name, ["name", "server_name", "services_snapshot", "last_services_check"], as_dict=True)
	snapshot = json.loads(doc.pop("services_snapshot") or "null")
	doc["check_age"] = _age(doc["last_services_check"])
	# Service data is live operational state: say so when it has stopped arriving.
	doc["stale"] = doc["check_age"] is None or doc["check_age"] > 3 * get_settings()["services_check_interval_seconds"]
	return name, doc, snapshot


def _positive(points: list[dict], keys: tuple) -> list[dict]:
	for point in points:
		for key in keys:
			if point.get(key) is not None and point[key] < 0:
				point[key] = None
	return points


@frappe.whitelist()
def get_services(server: str | None = None, range: str = "6h"):
	"""Redis instances, queues, workers, scheduler, plus history for the charts."""
	require_monitoring_access()
	if range not in RANGES:
		frappe.throw(_("Unknown range"), frappe.ValidationError)
	name, doc, snapshot = _server_services(server)
	if not name:
		return {"server": None}
	window, bucket = RANGES[range]
	site_now = now_datetime()
	points = frappe.db.sql(
		"""
		SELECT FLOOR(UNIX_TIMESTAMP(collected_at) / %(bucket)s) * %(bucket)s AS t,
			MAX(redis_cache_memory) AS cache_memory, MAX(redis_queue_memory) AS queue_memory,
			MAX(redis_clients) AS clients, MAX(jobs_pending) AS pending, MAX(jobs_started) AS started,
			MAX(jobs_failed) AS failed, MIN(workers) AS workers, MAX(workers_busy) AS busy,
			MAX(db_connections) AS connections, MAX(db_slow_queries) AS slow_total, MAX(db_questions) AS questions_total,
			MIN(redis_ok) AS redis_ok, MIN(scheduler_running) AS scheduler_ok
		FROM `tabService Metrics`
		WHERE server = %(server)s AND collected_at >= %(now)s - INTERVAL %(window)s SECOND
		GROUP BY t ORDER BY t
		""",
		{"server": name, "bucket": bucket, "window": window, "now": site_now},
		as_dict=True,
	)
	_positive(points, ("cache_memory", "queue_memory", "pending", "started", "failed", "workers", "busy", "connections", "slow_total", "questions_total"))
	# Cumulative counters -> per-bucket increase. A drop means MariaDB restarted: no value.
	previous = None
	for point in points:
		for total, delta in (("slow_total", "slow_queries"), ("questions_total", "questions")):
			now_value = point[total]
			before = previous[total] if previous else None
			point[delta] = now_value - before if now_value is not None and before is not None and now_value >= before else None
		previous = point
	now, tz_offset = _clock(site_now)
	sites = frappe.get_all(
		"Monitored Site",
		filters={"server": name, "removed": 0},
		fields=["site_name", "scheduler_enabled", "last_scheduler_run", "maintenance_mode"],
		order_by="site_name asc",
	)
	for site in sites:
		site["scheduler_age"] = _age(site["last_scheduler_run"])
	return {
		"server": doc,
		"snapshot": snapshot,
		"sites": sites,
		"history": {"points": points, "now": now, "window": window, "bucket": bucket, "tz_offset": tz_offset},
		"settings": get_settings(),
	}


@frappe.whitelist()
def get_database(server: str | None = None):
	"""MariaDB server status and, per site, size figures and the largest tables."""
	require_monitoring_access()
	name, doc, snapshot = _server_services(server)
	if not name:
		return {"server": None}
	sites = frappe.get_all(
		"Monitored Site",
		filters={"server": name, "removed": 0},
		fields=[
			"name", "site_name", "database_name", "database_status", "db_connect_ms", "database_size", "db_data_length",
			"db_index_length", "db_data_free", "db_table_count", "largest_tables", "last_storage_scan", "last_health_check",
		],  # fmt: skip
		order_by="database_size desc",
	)
	for site in sites:
		_known(site)
		if site["db_connect_ms"] is not None and site["db_connect_ms"] < 0:
			site["db_connect_ms"] = None
		site["largest_tables"] = json.loads(site["largest_tables"] or "[]")
		site["scan_age"] = _age(site["last_storage_scan"])
	return {"server": doc, "database": (snapshot or {}).get("database"), "sites": sites}


def _backup_status(site: dict, max_age_hours: int) -> tuple[str, str]:
	"""(status, reason). Order matters: the most serious applicable state wins."""
	if not site["last_backup_time"]:
		return "Missing", _("No database backup found on the server")
	if site["backup_issue"]:
		return "Suspect", site["backup_issue"]
	if site["backup_age"] > max_age_hours * 3600:
		return "Stale", _("Newest database backup is older than {0} hours").format(max_age_hours)
	return "OK", ""


@frappe.whitelist()
def get_backups(server: str | None = None):
	"""Backup state per site. File names and sizes only: no paths, no download links."""
	require_monitoring_access()
	name = _resolve_server(server)
	if not name:
		return {"server": None}
	settings = get_settings()
	sites = frappe.get_all(
		"Monitored Site",
		filters={"server": name, "removed": 0},
		fields=[
			"name", "site_name", "last_backup_time", "last_files_backup_time", "backup_file_count", "latest_backup_size",
			"backup_interval_hours", "backup_issue", "backup_files", "backup_size", "last_health_check",
		],  # fmt: skip
		order_by="site_name asc",
	)
	for site in sites:
		_known(site)
		for key in ("latest_backup_size", "backup_interval_hours"):
			if site[key] is not None and site[key] < 0:
				site[key] = None
		site["backup_age"] = _age(site["last_backup_time"])
		site["files_backup_age"] = _age(site["last_files_backup_time"])
		site["check_age"] = _age(site["last_health_check"])
		site["backup_files"] = json.loads(site["backup_files"] or "[]")
		site["status"], site["reason"] = _backup_status(site, settings["backup_max_age_hours"])
	now, tz_offset = _clock()
	return {"server": {"name": name}, "sites": sites, "settings": settings, "now": now, "tz_offset": tz_offset}


@frappe.whitelist()
def get_site_health(site: str):
	"""Availability of one site: current state, last 24 h of checks, uptime percentages."""
	require_monitoring_access()
	doc = frappe.db.get_value(
		"Monitored Site",
		site,
		["name", "site_status", "http_status", "check_failure", "check_detail", "last_response_time", "last_successful_check",
			"last_health_check", "ssl_expiry", "availability_check_enabled", "maintenance_mode", "scheduler_enabled",
			"last_scheduler_run", "db_connect_ms", "database_status"],  # fmt: skip
		as_dict=True,
	)
	if not doc:
		frappe.throw(_("Site not found"), frappe.DoesNotExistError)
	for key in ("last_response_time", "db_connect_ms"):
		if doc[key] is not None and doc[key] < 0:
			doc[key] = None
	doc["check_age"] = _age(doc["last_health_check"])
	doc["ssl_days_left"] = -_age(doc["ssl_expiry"]) / 86400 if doc["ssl_expiry"] else None
	doc["scheduler_age"] = _age(doc["last_scheduler_run"])
	site_now = now_datetime()
	window = 86400
	points = frappe.db.sql(
		"""
		SELECT UNIX_TIMESTAMP(checked_at) AS t, IF(response_ms < 0, NULL, response_ms) AS response,
			ok, failure
		FROM `tabSite Health Check`
		WHERE site = %(site)s AND checked_at >= %(now)s - INTERVAL %(window)s SECOND
		ORDER BY checked_at LIMIT 5000
		""",
		{"site": doc["name"], "now": site_now, "window": window},
		as_dict=True,
	)
	uptime = {}
	for label, days in (("24h", 1), ("7d", 7)):
		total, good = frappe.db.sql(
			"SELECT COUNT(*), COALESCE(SUM(ok), 0) FROM `tabSite Health Check` WHERE site = %s AND checked_at >= %s - INTERVAL %s DAY",
			(doc["name"], site_now, days),
		)[0]
		# No checks means unknown, not 100%.
		uptime[label] = {"checks": int(total), "percent": round(float(good) / total * 100, 2) if total else None}
	failures = [p for p in points if not p["ok"]][-20:]
	now, tz_offset = _clock(site_now)
	settings = get_settings()
	return {
		"site": doc,
		"uptime": uptime,
		"failures": failures,
		"history": {"points": points, "now": now, "window": window, "bucket": settings["services_check_interval_seconds"], "tz_offset": tz_offset},
		"settings": settings,
	}


@frappe.whitelist(methods=["POST"])
def set_site_check(site: str, enabled: int | str):
	"""Turn the HTTP check for one site on or off. Recorded in the document's version history."""
	require_monitoring_access()
	doc = frappe.get_doc("Monitored Site", site)
	doc.availability_check_enabled = 1 if cint(enabled) else 0
	if not doc.availability_check_enabled:
		doc.site_status = "Not Checked"
	doc.save()
	return {"enabled": doc.availability_check_enabled}
