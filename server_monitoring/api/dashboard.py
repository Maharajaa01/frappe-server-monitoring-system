"""Read-only data for the Server Monitor page.

Every method checks the monitoring role first. The dashboard only ever reads rows the
agent already stored: opening or refreshing it never triggers collection.
"""

import datetime
import json

import frappe
from frappe import _
from frappe.utils import now_datetime

from server_monitoring.permissions import require_monitoring_access
from server_monitoring.server_monitoring.doctype.monitoring_settings.monitoring_settings import get_settings

# range key -> (window in seconds, bucket in seconds). Buckets keep every chart near
# 120-170 points however long the window is.
RANGES = {
	"1h": (3600, 60),
	"6h": (6 * 3600, 180),
	"24h": (24 * 3600, 600),
	"7d": (7 * 86400, 3600),
	"30d": (30 * 86400, 6 * 3600),
}

SERVER_FIELDS = [
	"name", "server_name", "hostname", "ip_address", "enabled", "status", "agent_status", "last_heartbeat",
	"agent_version", "operating_system", "os_version", "kernel", "cpu_model", "cpu_cores", "total_ram_gb",
	"total_disk_gb", "boot_time", "uptime_seconds", "latest_sample_at", "description",
]  # fmt: skip


def _with_freshness(server: dict, timeout: int) -> dict:
	"""Derive liveness from the heartbeat age at read time, so a dead agent is never shown as Online."""
	now = now_datetime()
	server["heartbeat_age"] = (now - server["last_heartbeat"]).total_seconds() if server["last_heartbeat"] else None
	server["sample_age"] = (now - server["latest_sample_at"]).total_seconds() if server["latest_sample_at"] else None
	if server["heartbeat_age"] is None:
		server["live_status"] = "Never Connected"
	elif server["heartbeat_age"] > timeout:
		server["live_status"] = "Offline"
	else:
		server["live_status"] = "Online"
	return server


def _resolve_server(server: str | None) -> str | None:
	if server:
		if not frappe.db.exists("Server", server):
			frappe.throw(_("Server not found"), frappe.DoesNotExistError)
		return server
	return frappe.db.get_value("Server", {"enabled": 1}, "name", order_by="creation asc")


def _clock(site_now=None) -> tuple[int, int]:
	"""(epoch of the site clock, site-timezone offset in seconds).

	The epoch goes through the same UNIX_TIMESTAMP conversion as chart timestamps, so the
	browser can draw a whole window (an outage shows as a gap up to "now") in site time.
	"""
	site_now = site_now or now_datetime()
	now = frappe.db.sql("SELECT UNIX_TIMESTAMP(%s)", site_now)[0][0]
	offset = (site_now - datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)).total_seconds()
	return int(now), round(offset / 60) * 60


@frappe.whitelist()
def get_servers():
	require_monitoring_access()
	timeout = get_settings()["heartbeat_timeout_seconds"]
	servers = frappe.get_all("Server", fields=SERVER_FIELDS, order_by="creation asc", limit_page_length=200)
	return [_with_freshness(s, timeout) for s in servers]


@frappe.whitelist()
def get_overview(server: str | None = None):
	require_monitoring_access()
	settings = get_settings()
	name = _resolve_server(server)
	if not name:
		return {"server": None, "settings": settings}
	doc = frappe.db.get_value("Server", name, [*SERVER_FIELDS, "latest_snapshot"], as_dict=True)
	snapshot = doc.pop("latest_snapshot")
	return {
		"server": _with_freshness(doc, settings["heartbeat_timeout_seconds"]),
		"snapshot": json.loads(snapshot) if snapshot else None,
		"settings": settings,
		"server_count": frappe.db.count("Server"),
		"sites": _site_totals(name),
	}


@frappe.whitelist()
def get_history(server: str | None = None, range: str = "6h"):
	"""Bucketed averages for the charts. `range` is one of RANGES."""
	require_monitoring_access()
	if range not in RANGES:
		frappe.throw(_("Unknown range"), frappe.ValidationError)
	name = _resolve_server(server)
	window, bucket = RANGES[range]
	if not name:
		return {"range": range, "bucket": bucket, "window": window, "now": 0, "tz_offset": 0, "points": []}
	site_now = now_datetime()
	# `bucket` and `window` come from the RANGES table above, never from the request.
	points = frappe.db.sql(
		"""
		SELECT
			FLOOR(UNIX_TIMESTAMP(collected_at) / %(bucket)s) * %(bucket)s AS t,
			DATE_FORMAT(MIN(collected_at), '%%Y-%%m-%%d %%H:%%i:%%s') AS label,
			ROUND(AVG(cpu_percent), 1) AS cpu, ROUND(MAX(cpu_percent), 1) AS cpu_max,
			ROUND(AVG(mem_percent), 1) AS mem, ROUND(AVG(swap_percent), 1) AS swap,
			ROUND(AVG(disk_percent), 2) AS disk, ROUND(MAX(disk_used)) AS disk_used,
			ROUND(AVG(load_1), 2) AS load_1, ROUND(AVG(load_5), 2) AS load_5, ROUND(AVG(load_15), 2) AS load_15,
			ROUND(AVG(disk_read_bps)) AS disk_read, ROUND(AVG(disk_write_bps)) AS disk_write,
			ROUND(AVG(disk_busy_percent), 1) AS disk_busy,
			ROUND(AVG(net_sent_bps)) AS net_sent, ROUND(AVG(net_recv_bps)) AS net_recv,
			COUNT(*) AS samples
		FROM `tabServer Metrics`
		WHERE server = %(server)s AND collected_at >= %(now)s - INTERVAL %(window)s SECOND
		GROUP BY t ORDER BY t
		""",
		{"server": name, "bucket": bucket, "window": window, "now": site_now},
		as_dict=True,
	)
	now, tz_offset = _clock(site_now)
	return {
		"range": range, "bucket": bucket, "window": window, "now": int(now), "tz_offset": tz_offset, "points": points,
	}


# ---------------------------------------------------------------- sites and storage

SITE_FIELDS = [
	"name", "site_name", "server", "bench_name", "removed", "site_status", "last_successful_check",
	"last_response_time", "frappe_version", "erpnext_version", "database_name", "database_status",
	"database_size", "db_data_length", "db_index_length", "db_data_free", "db_physical_size", "db_table_count",
	"private_files_size", "public_files_size", "backup_size", "logs_size", "other_files_size",
	"site_directory_size", "total_site_storage", "last_storage_scan", "refresh_requested",
	"last_backup_time", "backup_file_count", "http_status", "check_failure", "check_detail", "ssl_expiry",
	"availability_check_enabled", "maintenance_mode", "last_health_check",
]  # fmt: skip
# db_password and every other site_config value never reach the central site at all:
# the agent sends sizes and names only.


SIZE_KEYS = (
	"database_size", "db_data_length", "db_index_length", "db_data_free", "db_physical_size", "db_table_count",
	"private_files_size", "public_files_size", "backup_size", "logs_size", "other_files_size",
	"site_directory_size", "total_site_storage", "total", "db", "files", "backups",
)  # fmt: skip


def _known(row: dict) -> dict:
	"""Stored -1 means "not measured" (see api/storage.py); present it as None."""
	for key in SIZE_KEYS:
		if key in row and row[key] is not None and row[key] < 0:
			row[key] = None
	return row


def _age(value) -> float | None:
	return (now_datetime() - value).total_seconds() if value else None


def _site_rows(server: str | None, include_removed: bool = False) -> list[dict]:
	filters = {}
	if server:
		filters["server"] = server
	if not include_removed:
		filters["removed"] = 0
	rows = frappe.get_all("Monitored Site", filters=filters, fields=SITE_FIELDS, order_by="site_name asc", limit_page_length=1000)
	for row in rows:
		_known(row)
		row["scan_age"] = _age(row["last_storage_scan"])
		row["backup_age"] = _age(row["last_backup_time"])
		row["check_age"] = _age(row.get("last_health_check"))
		if row["last_response_time"] is not None and row["last_response_time"] <= 0:
			row["last_response_time"] = None
	return rows


def _sum(rows: list[dict], *fields) -> float | None:
	"""Sum over rows, or None if nothing has been measured (so the UI shows "not measured", not 0)."""
	values = [row[f] for row in rows for f in fields if row[f] is not None]
	return sum(values) if values else None


def _site_totals(server: str) -> dict:
	rows = _site_rows(server)
	return {
		"count": len(rows),
		"online": sum(1 for r in rows if r["site_status"] == "Online"),
		"offline": sum(1 for r in rows if r["site_status"] == "Offline"),
		"unchecked": sum(1 for r in rows if r["site_status"] == "Not Checked"),
		"database": _sum(rows, "database_size"),
		"attachments": _sum(rows, "private_files_size", "public_files_size"),
		"backups": _sum(rows, "backup_size"),
		"scan_age": _age(frappe.db.get_value("Server", server, "last_storage_scan")),
	}


@frappe.whitelist()
def get_sites(server: str | None = None, include_removed: int | str = 0):
	require_monitoring_access()
	if server and not frappe.db.exists("Server", server):
		frappe.throw(_("Server not found"), frappe.DoesNotExistError)
	return {"sites": _site_rows(server, bool(frappe.utils.cint(include_removed))), "server_count": frappe.db.count("Server")}


@frappe.whitelist()
def get_site_detail(site: str):
	require_monitoring_access()
	# Looked up by primary key only; the value is never used as a path.
	doc = frappe.db.get_value("Monitored Site", site, [*SITE_FIELDS, "installed_applications", "largest_files"], as_dict=True)
	if not doc:
		frappe.throw(_("Site not found"), frappe.DoesNotExistError)
	_known(doc)
	doc["installed_applications"] = json.loads(doc["installed_applications"] or "[]")
	doc["largest_files"] = json.loads(doc["largest_files"] or "[]")
	doc["scan_age"] = _age(doc["last_storage_scan"])
	doc["backup_age"] = _age(doc["last_backup_time"])
	window = 90 * 86400
	site_now = now_datetime()
	history = frappe.db.sql(
		"""
		SELECT UNIX_TIMESTAMP(collected_at) AS t, total_site_storage AS total, database_size AS db,
			site_directory_size AS files, backup_size AS backups
		FROM `tabSite Storage Snapshot`
		WHERE site = %(site)s AND collected_at >= %(now)s - INTERVAL %(window)s SECOND
		ORDER BY collected_at
		LIMIT 2000
		""",
		{"site": doc["name"], "now": site_now, "window": window},
		as_dict=True,
	)
	now, tz_offset = _clock(site_now)
	return {"site": doc, "history": {"points": [_known(p) for p in history], "now": now, "window": window, "tz_offset": tz_offset}}


@frappe.whitelist()
def get_storage(server: str | None = None):
	require_monitoring_access()
	name = _resolve_server(server)
	if not name:
		return {"server": None}
	doc = frappe.db.get_value(
		"Server",
		name,
		["name", "server_name", "latest_snapshot", "storage_snapshot", "last_storage_scan", "storage_scan_requested", "latest_sample_at"],
		as_dict=True,
	)
	latest = json.loads(doc.pop("latest_snapshot") or "{}")
	disks = latest.get("disks") or []
	doc["disk"] = next((d for d in disks if d.get("mount") == "/"), disks[0] if disks else None)
	doc["disk_age"] = _age(doc.pop("latest_sample_at"))
	doc["scan"] = json.loads(doc.pop("storage_snapshot") or "null")
	doc["scan_age"] = _age(doc["last_storage_scan"])
	sites = _site_rows(name)
	return {
		"server": doc,
		"sites": sites,
		"totals": {
			"site_directories": _sum(sites, "site_directory_size"),
			"database": _sum(sites, "database_size"),
			"attachments": _sum(sites, "private_files_size", "public_files_size"),
			"backups": _sum(sites, "backup_size"),
			"logs": _sum(sites, "logs_size"),
		},
		"settings": get_settings(),
	}


@frappe.whitelist(methods=["POST"])
def request_site_refresh(site: str):
	"""Ask the agent to rescan one site. The web process itself runs nothing: it sets a
	flag the agent picks up on its next report (within one sampling interval)."""
	require_monitoring_access()
	if not frappe.db.exists("Monitored Site", {"name": site, "removed": 0}):
		frappe.throw(_("Site not found"), frappe.DoesNotExistError)
	frappe.db.set_value("Monitored Site", site, "refresh_requested", 1, update_modified=False)
	return {"requested": True}


@frappe.whitelist(methods=["POST"])
def request_storage_scan(server: str | None = None):
	"""Ask the agent for a full storage scan now instead of at its next scheduled time."""
	require_monitoring_access()
	name = _resolve_server(server)
	if not name:
		frappe.throw(_("Server not found"), frappe.DoesNotExistError)
	frappe.db.set_value("Server", name, "storage_scan_requested", 1, update_modified=False)
	return {"requested": True}
