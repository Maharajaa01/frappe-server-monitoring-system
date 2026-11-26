"""Storage reports from agents: discovered sites, per-site sizes, bench breakdown.

Same authentication as the metrics endpoint. The report is rebuilt field by field from
validated values; nothing from it is executed, used as a path, or stored unchecked.
"""

import hashlib
import json
import re
import time

import frappe
from frappe.utils import now_datetime

from server_monitoring.api.auth import _authenticate, _num, _rate_limit, _Rejected, _text, _to_system_datetime

SITE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,253}$")
MAX_SITES = 500
# Frappe's numeric columns are NOT NULL, so "could not be measured" is stored as -1 and
# turned back into None by the dashboard API. A real size is never negative.
NOT_MEASURED = -1
SIZE_FIELDS = (
	"database_size", "db_data_length", "db_index_length", "db_data_free", "db_physical_size", "db_table_count",
	"private_files_size", "public_files_size", "backup_size", "logs_size", "other_files_size",
	"site_directory_size", "total_site_storage",
)  # fmt: skip


def _rows(value, name_key: str, limit: int) -> list[dict]:
	"""A list of {name/path, size} rows, cleaned."""
	rows = []
	for row in (value if isinstance(value, list) else [])[:limit]:
		if isinstance(row, dict) and _text(row.get(name_key), 500) and _num(row.get("size")) is not None:
			rows.append({name_key: _text(row[name_key], 500), "size": row["size"]})
	return rows


def _tables(value) -> list[dict]:
	tables = []
	for t in (value if isinstance(value, list) else [])[:25]:
		if isinstance(t, dict) and _text(t.get("name"), 64):
			tables.append({"name": _text(t["name"], 64)} | {k: _num(t.get(k)) or 0 for k in ("rows", "data", "index", "free")})
	return tables


def _clean_site(raw) -> dict | None:
	if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or not SITE_NAME_RE.match(raw["name"]):
		return None
	files = raw.get("files") if isinstance(raw.get("files"), dict) else {}
	db = raw.get("db") if isinstance(raw.get("db"), dict) else {}
	backup = raw.get("backup") if isinstance(raw.get("backup"), dict) else {}
	apps = []
	for app in (db.get("apps") if isinstance(db.get("apps"), list) else [])[:100]:
		if isinstance(app, dict) and _text(app.get("app"), 64):
			apps.append({"app": _text(app["app"], 64), "version": _text(app.get("version"), 32) or ""})
	versions = {a["app"]: a["version"] for a in apps}
	db_ok = db.get("ok") is True
	data, index = _num(db.get("data")), _num(db.get("index"))
	logical = (data or 0) + (index or 0) if db_ok else None
	directory = _num(files.get("total"))
	last_backup = _num(backup.get("database"), 1_000_000_000, 4_000_000_000)
	site = {
		"site_name": raw["name"],
		"database_name": _text(raw.get("db_name"), 64),
		"database_status": "OK" if db_ok else (_text(db.get("error"), 100) or "Not measured"),
		"frappe_version": versions.get("frappe"),
		"erpnext_version": versions.get("erpnext"),
		"installed_applications": json.dumps(apps),
		"database_size": logical,
		"db_data_length": data if db_ok else None,
		"db_index_length": index if db_ok else None,
		"db_data_free": _num(db.get("free")) if db_ok else None,
		"db_physical_size": _num(db.get("physical")),
		"db_table_count": int(_num(db.get("tables"), 0, 1e7) or 0) if db_ok else None,
		"private_files_size": _num(files.get("private_files")),
		"public_files_size": _num(files.get("public_files")),
		"backup_size": _num(files.get("backups")),
		"logs_size": _num(files.get("logs")),
		"other_files_size": _num(files.get("other")),
		"site_directory_size": directory,
		# Unknown stays unknown: no total is invented when either half is missing.
		"total_site_storage": directory + logical if directory is not None and logical is not None else None,
		"last_backup_time": _to_system_datetime(last_backup) if last_backup else None,
		"backup_file_count": int(_num(backup.get("count"), 0, 1e7) or 0),
		"largest_files": json.dumps(_rows(raw.get("largest_files"), "path", 10)),
		"largest_tables": json.dumps(_tables(db.get("top_tables"))),
	}
	for field in SIZE_FIELDS:
		if site[field] is None:
			site[field] = NOT_MEASURED
	return site


def _upsert_site(server: str, bench_name: str | None, site: dict, collected_at):
	name = site["site_name"]
	values = {**site, "server": server, "removed": 0, "refresh_requested": 0, "last_storage_scan": collected_at}
	if bench_name:
		values["bench_name"] = bench_name
	existing_server = frappe.db.get_value("Monitored Site", name, "server")
	if existing_server and existing_server != server:
		return False  # a site name already owned by another server is not overwritten
	if existing_server:
		frappe.db.set_value("Monitored Site", name, values, update_modified=False)
	else:
		frappe.get_doc({"doctype": "Monitored Site", **values}).insert(ignore_permissions=True)

	# One history row per site per scan; the deterministic name makes a retry harmless.
	snapshot_name = hashlib.sha1(f"{name}|{collected_at}".encode()).hexdigest()[:20]
	if not frappe.db.exists("Site Storage Snapshot", snapshot_name):
		doc = frappe.get_doc(
			{"doctype": "Site Storage Snapshot", "site": name, "server": server, "collected_at": collected_at}
			| {field: site[field] for field in SIZE_FIELDS}
		)
		doc.name = snapshot_name
		doc.flags.name_set = True
		doc.insert(ignore_permissions=True)
	return True


def _clean_bench(raw: dict, report: dict) -> dict:
	bench = raw if isinstance(raw, dict) else {}
	tmp = report.get("tmp") if isinstance(report.get("tmp"), dict) else {}
	return {
		"ts": int(report["ts"]),
		"duration": _num(report.get("duration"), 0, 86400),
		"complete": report.get("complete") is True,
		"bench": {
			"name": _text(bench.get("name"), 140),
			"total": _num(bench.get("total")),
			"top": _rows(bench.get("top"), "name", 50),
			"apps": _rows(bench.get("apps"), "name", 200),
			"largest_files": _rows(bench.get("largest_files"), "path", 25),
			"largest_folders": _rows(bench.get("largest_folders"), "path", 25),
		},
		"tmp": {"size": _num(tmp.get("size")), "complete": tmp.get("complete") is True},
	}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def ingest_storage():
	"""Accept a storage report (full bench scan or a single-site rescan)."""
	try:
		_rate_limit("storage", 30)
		return _ingest_storage()
	except _Rejected as e:
		frappe.db.rollback()
		frappe.local.response["http_status_code"] = e.status
		return {"error": e.reason}


def _ingest_storage():
	agent, body = _authenticate()
	try:
		report = json.loads(body).get("report")
	except (ValueError, AttributeError):
		raise _Rejected(400, "body is not valid JSON")
	if not isinstance(report, dict) or report.get("kind") not in ("full", "site"):
		raise _Rejected(400, "invalid report")
	ts = _num(report.get("ts"), 1_500_000_000, time.time() + 300)
	sites = report.get("sites")
	if ts is None or not isinstance(sites, list) or len(sites) > MAX_SITES:
		raise _Rejected(400, "invalid report")
	if not frappe.db.get_value("Server", agent.server, "enabled"):
		return {"stored": 0}

	report["ts"] = ts
	collected_at = _to_system_datetime(ts)
	full = report["kind"] == "full"
	bench = _clean_bench(report.get("bench"), report) if full else None
	bench_name = bench["bench"]["name"] if bench else None

	seen, stored = [], 0
	for raw in sites:
		site = _clean_site(raw)
		if site and _upsert_site(agent.server, bench_name, site, collected_at):
			seen.append(site["site_name"])
			stored += 1

	if full:
		# A site missing from a complete listing is gone from this server. Its record and
		# history are kept; it is only flagged.
		for name in frappe.get_all("Monitored Site", filters={"server": agent.server, "removed": 0}, pluck="name"):
			if name not in seen:
				frappe.db.set_value("Monitored Site", name, {"removed": 1, "refresh_requested": 0}, update_modified=False)
		frappe.db.set_value(
			"Server",
			agent.server,
			{
				"storage_snapshot": json.dumps(bench, separators=(",", ":")),
				"last_storage_scan": collected_at,
				"storage_scan_requested": 0,
			},
			update_modified=False,
		)
	frappe.db.set_value("Monitoring Agent", agent.name, "last_heartbeat", now_datetime(), update_modified=False)
	return {"stored": stored}
