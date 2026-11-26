"""Service-health reports from agents: Redis, background jobs, MariaDB, site checks, backups.

Same authentication as the other agent endpoints. The report is rebuilt from validated
values; site names only ever select existing Monitored Site rows of the reporting server.
"""

import hashlib
import json
import time

import frappe

from server_monitoring.api.auth import _authenticate, _num, _rate_limit, _Rejected, _text, _to_system_datetime
from server_monitoring.api.storage import SITE_NAME_RE

NO_VALUE = -1  # numeric columns are NOT NULL; -1 marks "no measurement" (see api/storage.py)
FAILURES = ("dns", "network", "tls", "application")
EPOCH_RANGE = (1_000_000_000, 4_000_000_000)


def _dict(value) -> dict:
	return value if isinstance(value, dict) else {}


def _list(value, limit: int) -> list:
	return value[:limit] if isinstance(value, list) else []


def _int(value, high=1e9) -> int | None:
	number = _num(value, 0, high)
	return int(number) if number is not None else None


def _when(value):
	epoch = _num(value, *EPOCH_RANGE)
	return _to_system_datetime(epoch) if epoch else None


def _clean_redis(raw) -> dict:
	r = _dict(raw)
	return {
		"role": _text(r.get("role"), 32),
		"address": _text(r.get("address"), 80),
		"ok": r.get("ok") is True,
		"error": _text(r.get("error"), 80),
		"version": _text(r.get("version"), 32),
		"used_memory": _num(r.get("used_memory")),
		"max_memory": _num(r.get("max_memory")),
		"clients": _int(r.get("clients")),
		"uptime": _num(r.get("uptime")),
		"ops_per_sec": _num(r.get("ops_per_sec")),
		"evicted_keys": _num(r.get("evicted_keys")),
		"last_save_ok": r.get("last_save_ok") is True,
	}


def _clean_jobs(raw) -> dict:
	j = _dict(raw)
	return {
		"ok": j.get("ok") is True,
		"error": _text(j.get("error"), 80),
		"queues": [
			{"name": _text(q.get("name"), 64), "pending": _int(q.get("pending")) or 0, "started": _int(q.get("started")) or 0, "failed": _int(q.get("failed")) or 0}
			for q in map(_dict, _list(j.get("queues"), 50))
			if _text(q.get("name"), 64)
		],
		"workers": [
			{
				"name": _text(w.get("name"), 32),
				"state": _text(w.get("state"), 20),
				"queues": [_text(q, 64) for q in _list(w.get("queues"), 20) if isinstance(q, str)],
				"pid": _int(w.get("pid")),
				"heartbeat_age": _num(w.get("heartbeat_age"), 0, 1e9),
				"since": _num(w.get("since"), *EPOCH_RANGE),
			}
			for w in map(_dict, _list(j.get("workers"), 200))
		],
		"long_running": [
			{
				"worker": _text(l.get("worker"), 32),
				"queue": _text(l.get("queue"), 64),
				"site": _text(l.get("site"), 140),
				"running_for": _num(l.get("running_for"), 0, 1e9),
			}
			for l in map(_dict, _list(j.get("long_running"), 200))
		],
	}


def _clean_database(raw) -> dict | None:
	if not isinstance(raw, dict):
		return None
	status, variables = _dict(raw.get("status")), _dict(raw.get("variables"))

	def number(source, key):
		try:
			return float(source.get(key))
		except (TypeError, ValueError):
			return None

	return {
		"version": _text(variables.get("version"), 80),
		"slow_query_log": _text(variables.get("slow_query_log"), 8),
		"long_query_time": number(variables, "long_query_time"),
		"max_connections": number(variables, "max_connections"),
		"buffer_pool_size": number(variables, "innodb_buffer_pool_size"),
		"connections": number(status, "Threads_connected"),
		"running": number(status, "Threads_running"),
		"max_used_connections": number(status, "Max_used_connections"),
		"slow_queries": number(status, "Slow_queries"),
		"questions": number(status, "Questions"),
		"uptime": number(status, "Uptime"),
		"aborted_connects": number(status, "Aborted_connects"),
		"pool_pages_total": number(status, "Innodb_buffer_pool_pages_total"),
		"pool_pages_free": number(status, "Innodb_buffer_pool_pages_free"),
		"pool_pages_dirty": number(status, "Innodb_buffer_pool_pages_dirty"),
		"row_lock_waits": number(status, "Innodb_row_lock_waits"),
		"deadlocks": number(status, "Innodb_deadlocks"),
	}


def _site_update(raw: dict, checked_at) -> tuple[dict, dict | None]:
	"""(Monitored Site values, Site Health Check values or None when HTTP was not checked)."""
	http, db, backups = raw.get("http"), _dict(raw.get("db")), _dict(raw.get("backups"))
	values = {
		"last_health_check": checked_at,
		"maintenance_mode": 1 if raw.get("maintenance_mode") is True else 0,
		"database_status": "OK" if db.get("ok") is True else (_text(db.get("error"), 100) or "Not measured"),
		"db_connect_ms": _num(db.get("connect_ms"), 0, 1e7) if db.get("ok") is True else NO_VALUE,
		"scheduler_enabled": 1 if db.get("scheduler_enabled") is True else 0,
		"last_scheduler_run": _when(db.get("last_scheduler_run")),
	}
	if backups.get("readable") is True:
		interval = _num(backups.get("interval"), 0, 1e9)
		size = _num(backups.get("latest_database_size"))
		values.update(
			last_backup_time=_when(backups.get("latest_database")),
			last_files_backup_time=_when(backups.get("latest_files")),
			backup_file_count=_int(backups.get("count")) or 0,
			latest_backup_size=size if size is not None else NO_VALUE,
			backup_interval_hours=round(interval / 3600, 1) if interval else NO_VALUE,
			backup_issue=_text(backups.get("suspect"), 140),
			backup_files=json.dumps(
				[
					{"name": _text(f.get("name"), 160), "kind": _text(f.get("kind"), 20), "size": _num(f.get("size")) or 0, "mtime": _num(f.get("mtime"), *EPOCH_RANGE)}
					for f in map(_dict, _list(backups.get("files"), 12))
					if _text(f.get("name"), 160)
				]
			),
		)
	check = None
	if isinstance(http, dict):
		ok = http.get("ok") is True
		failure = http.get("failure") if http.get("failure") in FAILURES else None
		response = _num(http.get("response_ms"), 0, 1e7)
		values.update(
			site_status="Online" if ok else "Offline",
			http_status=_int(http.get("status"), 999) or 0,
			check_failure=None if ok else (failure or "application"),
			check_detail=None if ok else _text(http.get("detail"), 140),
			last_response_time=response if response is not None else NO_VALUE,
			ssl_expiry=_when(http.get("cert_expires")),
		)
		if ok:
			values["last_successful_check"] = checked_at
		dns = _num(http.get("dns_ms"), 0, 1e7)
		check = {
			"ok": 1 if ok else 0,
			"http_status": values["http_status"],
			"response_ms": values["last_response_time"],
			"dns_ms": dns if dns is not None else NO_VALUE,
			"failure": values["check_failure"],
			"detail": values["check_detail"],
			"db_ok": 1 if db.get("ok") is True else 0,
		}
	else:
		values["site_status"] = "Not Checked"
	return values, check


@frappe.whitelist(allow_guest=True, methods=["POST"])
def ingest_services():
	try:
		_rate_limit("services", 30)
		return _ingest_services()
	except _Rejected as e:
		frappe.db.rollback()
		frappe.local.response["http_status_code"] = e.status
		return {"error": e.reason}


def _ingest_services():
	agent, body = _authenticate()
	try:
		report = json.loads(body).get("report")
	except (ValueError, AttributeError):
		raise _Rejected(400, "body is not valid JSON")
	report = _dict(report)
	ts = _num(report.get("ts"), 1_500_000_000, time.time() + 300)
	if ts is None or not isinstance(report.get("sites"), list) or len(report["sites"]) > 500:
		raise _Rejected(400, "invalid report")
	if not frappe.db.get_value("Server", agent.server, "enabled"):
		return {"stored": 0}

	checked_at = _to_system_datetime(ts)
	previous = frappe.db.get_value("Server", agent.server, "last_services_check")
	if previous and checked_at <= previous:
		return {"stored": 0}  # a delayed duplicate must not overwrite newer state

	redis = [_clean_redis(r) for r in _list(report.get("redis"), 8)]
	jobs = _clean_jobs(report.get("jobs"))
	database = _clean_database(report.get("database"))
	known = set(frappe.get_all("Monitored Site", filters={"server": agent.server, "removed": 0}, pluck="name"))
	online = offline = stored = 0
	for raw in report["sites"]:
		name = raw.get("name") if isinstance(raw, dict) else None
		# Sites are created by the storage scan; a check for a site not yet known is skipped.
		if not isinstance(name, str) or not SITE_NAME_RE.match(name) or name not in known:
			continue
		values, check = _site_update(raw, checked_at)
		frappe.db.set_value("Monitored Site", name, values, update_modified=False)
		stored += 1
		if check:
			online += check["ok"]
			offline += 1 - check["ok"]
			doc = frappe.get_doc({"doctype": "Site Health Check", "site": name, "server": agent.server, "checked_at": checked_at, **check})
			doc.name = hashlib.sha1(f"{name}|{ts}".encode()).hexdigest()[:20]
			doc.flags.name_set = True
			doc.insert(ignore_permissions=True)

	snapshot = {
		"ts": int(ts),
		"redis": redis,
		"jobs": jobs,
		"scheduler_running": report.get("scheduler_running") is True,
		"database": database,
	}
	frappe.db.set_value(
		"Server",
		agent.server,
		{"services_snapshot": json.dumps(snapshot, separators=(",", ":")), "last_services_check": checked_at},
		update_modified=False,
	)

	def memory(role):
		return next((r["used_memory"] for r in redis if r["ok"] and role in (r["role"] or "")), None)

	db = database or {}
	metrics = frappe.get_doc(
		{
			"doctype": "Service Metrics",
			"server": agent.server,
			"collected_at": checked_at,
			"redis_ok": 1 if redis and all(r["ok"] for r in redis) else 0,
			"redis_cache_memory": memory("cache") if memory("cache") is not None else NO_VALUE,
			"redis_queue_memory": memory("queue") if memory("queue") is not None else NO_VALUE,
			"redis_clients": sum(r["clients"] or 0 for r in redis),
			"jobs_pending": sum(q["pending"] for q in jobs["queues"]) if jobs["ok"] else NO_VALUE,
			"jobs_started": sum(q["started"] for q in jobs["queues"]) if jobs["ok"] else NO_VALUE,
			"jobs_failed": sum(q["failed"] for q in jobs["queues"]) if jobs["ok"] else NO_VALUE,
			"workers": len(jobs["workers"]) if jobs["ok"] else NO_VALUE,
			"workers_busy": sum(1 for w in jobs["workers"] if w["state"] == "busy") if jobs["ok"] else NO_VALUE,
			"scheduler_running": 1 if snapshot["scheduler_running"] else 0,
			"db_connections": db.get("connections") if db.get("connections") is not None else NO_VALUE,
			"db_slow_queries": db.get("slow_queries") if db.get("slow_queries") is not None else NO_VALUE,
			"db_questions": db.get("questions") if db.get("questions") is not None else NO_VALUE,
			"sites_online": online,
			"sites_offline": offline,
		}
	)
	metrics.name = hashlib.sha1(f"{agent.server}|svc|{ts}".encode()).hexdigest()[:20]
	metrics.flags.name_set = True
	metrics.insert(ignore_permissions=True)
	return {"stored": stored}
