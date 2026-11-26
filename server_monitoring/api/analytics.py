"""Growth history, a storage run-out estimate, and tabular reports.

The estimate is a straight line through recent daily disk usage. It is an estimate and
is labelled as one everywhere; with too little history it says so instead of guessing.
"""

import datetime

import frappe
from frappe import _
from frappe.utils import add_days, getdate, now_datetime

from server_monitoring.api.dashboard import _clock, _resolve_server
from server_monitoring.permissions import require_monitoring_access

MIN_DAYS_FOR_ESTIMATE = 3
ESTIMATE_WINDOW_DAYS = 14
GIB = 1024**3


def _slope(points: list[tuple[float, float]]) -> float | None:
	"""Least-squares slope (y per x). None if x has no spread."""
	n = len(points)
	mean_x = sum(x for x, _y in points) / n
	mean_y = sum(y for _x, y in points) / n
	spread = sum((x - mean_x) ** 2 for x, _y in points)
	if not spread:
		return None
	return sum((x - mean_x) * (y - mean_y) for x, y in points) / spread


def estimate_runout(daily: list[dict], disk_total: float | None) -> dict:
	"""daily: [{"day": date, "used": bytes}] oldest first."""
	recent = daily[-ESTIMATE_WINDOW_DAYS:]
	if len(recent) < MIN_DAYS_FOR_ESTIMATE or not disk_total:
		return {"state": "insufficient", "days_of_data": len(recent), "days_needed": MIN_DAYS_FOR_ESTIMATE}
	origin = recent[0]["day"]
	slope = _slope([((p["day"] - origin).days, p["used"]) for p in recent])
	if slope is None:
		return {"state": "insufficient", "days_of_data": len(recent), "days_needed": MIN_DAYS_FOR_ESTIMATE}
	result = {"state": "stable", "bytes_per_day": slope, "days_of_data": len(recent)}
	if slope > 0:
		free = disk_total - recent[-1]["used"]
		days_left = free / slope
		result.update(state="growing", days_left=days_left)
		if days_left < 3650:  # beyond ten years a date would be noise
			result["date"] = str(add_days(recent[-1]["day"], int(days_left)))
	return result


@frappe.whitelist()
def get_growth(server: str | None = None):
	require_monitoring_access()
	name = _resolve_server(server)
	if not name:
		return {"server": None}
	daily = frappe.db.sql(
		"""SELECT DATE(collected_at) AS day, MAX(disk_used) AS used, MAX(disk_total) AS total
		FROM `tabServer Metrics` WHERE server = %s AND disk_total > 0 GROUP BY day ORDER BY day""",
		name, as_dict=True,
	)  # fmt: skip
	disk_total = daily[-1]["total"] if daily else None
	for i, row in enumerate(daily):
		row["change"] = row["used"] - daily[i - 1]["used"] if i else None
	# Per site: the last snapshot of each day (ROW_NUMBER keeps this one query).
	site_days = frappe.db.sql(
		"""SELECT site, day, total, db, files FROM (
			SELECT site, DATE(collected_at) AS day, total_site_storage AS total, database_size AS db, site_directory_size AS files,
				ROW_NUMBER() OVER (PARTITION BY site, DATE(collected_at) ORDER BY collected_at DESC) AS rn
			FROM `tabSite Storage Snapshot` WHERE server = %s AND collected_at >= %s AND total_site_storage >= 0
		) x WHERE rn = 1 ORDER BY site, day""",
		(name, add_days(now_datetime(), -400)), as_dict=True,
	)  # fmt: skip
	sites = {}
	for row in site_days:
		sites.setdefault(row.pop("site"), []).append(row)
	site_rows = []
	today = getdate()
	for site, days in sites.items():
		latest = days[-1]

		def change(span, days=days, latest=latest):
			earlier = [d for d in days if d["day"] <= add_days(today, -span)]
			return latest["total"] - earlier[-1]["total"] if earlier else None  # None: history does not reach that far

		months = {}
		for d in days:
			months[d["day"].strftime("%Y-%m")] = d  # last day seen in each month
		site_rows.append(
			{
				"site": site, "total": latest["total"], "database": latest["db"], "files": latest["files"],
				"change_1d": change(1), "change_7d": change(7), "change_30d": change(30), "days_of_data": len(days),
				"daily": [{"day": str(d["day"]), "total": d["total"], "db": d["db"]} for d in days[-60:]],
				"monthly": [{"month": m, "total": d["total"], "db": d["db"]} for m, d in sorted(months.items())],
			}  # fmt: skip
		)
	site_rows.sort(key=lambda r: r["total"], reverse=True)
	now, tz_offset = _clock()
	return {
		"server": {"name": name},
		"disk_total": disk_total,
		"daily": [{"day": str(r["day"]), "used": r["used"], "change": r["change"]} for r in daily],
		"estimate": estimate_runout(daily, disk_total),
		"sites": site_rows,
		"now": now,
		"tz_offset": tz_offset,
	}


# ------------------------------------------------------------------ reports
def _col(key, label, kind="text"):
	return {"key": key, "label": label, "kind": kind}  # kind: text | bytes | percent | number | datetime | duration | ms


def _server_health(server, start, end):
	rows = frappe.db.sql(
		"""SELECT DATE(collected_at) AS day, ROUND(AVG(cpu_percent), 1) AS cpu_avg, ROUND(MAX(cpu_percent), 1) AS cpu_max,
			ROUND(AVG(mem_percent), 1) AS mem_avg, ROUND(MAX(mem_percent), 1) AS mem_max, ROUND(MAX(swap_percent), 1) AS swap_max,
			ROUND(MAX(disk_percent), 1) AS disk_max, ROUND(MAX(load_1), 2) AS load_max, COUNT(*) AS samples
		FROM `tabServer Metrics` WHERE server = %s AND collected_at BETWEEN %s AND %s GROUP BY day ORDER BY day""",
		(server, start, end), as_dict=True)  # fmt: skip
	return [_col("day", "Day"), _col("cpu_avg", "CPU average", "percent"), _col("cpu_max", "CPU peak", "percent"), _col("mem_avg", "RAM average", "percent"),
		_col("mem_max", "RAM peak", "percent"), _col("swap_max", "Swap peak", "percent"), _col("disk_max", "Disk", "percent"),
		_col("load_max", "Load peak", "number"), _col("samples", "Samples", "number")], rows  # fmt: skip


def _performance(server, start, end):
	rows = frappe.db.sql(
		"""SELECT DATE_FORMAT(collected_at, '%%Y-%%m-%%d %%H:00') AS hour, ROUND(AVG(cpu_percent), 1) AS cpu, ROUND(AVG(mem_percent), 1) AS mem,
			ROUND(AVG(load_1), 2) AS load_1, ROUND(AVG(disk_read_bps)) AS disk_read, ROUND(AVG(disk_write_bps)) AS disk_write,
			ROUND(AVG(net_recv_bps)) AS net_in, ROUND(AVG(net_sent_bps)) AS net_out
		FROM `tabServer Metrics` WHERE server = %s AND collected_at BETWEEN %s AND %s GROUP BY hour ORDER BY hour LIMIT 2000""",
		(server, start, end), as_dict=True)  # fmt: skip
	return [_col("hour", "Hour"), _col("cpu", "CPU", "percent"), _col("mem", "RAM", "percent"), _col("load_1", "Load", "number"),
		_col("disk_read", "Disk read /s", "bytes"), _col("disk_write", "Disk write /s", "bytes"), _col("net_in", "Network in /s", "bytes"),
		_col("net_out", "Network out /s", "bytes")], rows  # fmt: skip


def _site_period(server, start, end):
	"""First and last snapshot of each site inside the period."""
	return frappe.db.sql(
		"""SELECT a.site, a.total_site_storage AS total_start, b.total_site_storage AS total_end, a.database_size AS db_start,
			b.database_size AS db_end, b.private_files_size + b.public_files_size AS attachments, b.backup_size AS backups, b.logs_size AS logs
		FROM (SELECT site, MIN(collected_at) AS first_at, MAX(collected_at) AS last_at FROM `tabSite Storage Snapshot`
			WHERE server = %s AND collected_at BETWEEN %s AND %s AND total_site_storage >= 0 GROUP BY site) p
		JOIN `tabSite Storage Snapshot` a ON a.site = p.site AND a.collected_at = p.first_at
		JOIN `tabSite Storage Snapshot` b ON b.site = p.site AND b.collected_at = p.last_at
		ORDER BY b.total_site_storage DESC""",
		(server, start, end), as_dict=True)  # fmt: skip


def _site_storage(server, start, end):
	rows = _site_period(server, start, end)
	for r in rows:
		r["growth"] = r["total_end"] - r["total_start"]
	return [_col("site", "Site"), _col("total_end", "Total at end", "bytes"), _col("growth", "Change in period", "bytes"), _col("db_end", "Database", "bytes"),
		_col("attachments", "Attachments", "bytes"), _col("backups", "Backups", "bytes"), _col("logs", "Logs", "bytes")], rows  # fmt: skip


def _database_growth(server, start, end):
	rows = _site_period(server, start, end)
	for r in rows:
		r["growth"] = r["db_end"] - r["db_start"]
		r["growth_percent"] = round(r["growth"] / r["db_start"] * 100, 1) if r["db_start"] else None
	return [_col("site", "Site"), _col("db_start", "Database at start", "bytes"), _col("db_end", "Database at end", "bytes"),
		_col("growth", "Change", "bytes"), _col("growth_percent", "Change", "percent")], rows  # fmt: skip


def _resource_consumption(server, start, end):
	rows = _site_period(server, start, end)
	total = sum(r["total_end"] for r in rows) or 1
	for r in rows:
		r["share"] = round(r["total_end"] / total * 100, 1)
	return [_col("site", "Site"), _col("total_end", "Storage", "bytes"), _col("share", "Share of all sites", "percent"),
		_col("db_end", "Database", "bytes"), _col("attachments", "Attachments", "bytes"), _col("backups", "Backups", "bytes")], rows  # fmt: skip


def _backups(server, start, end):
	rows = frappe.get_all("Monitored Site", filters={"server": server, "removed": 0},
		fields=["site_name as site", "last_backup_time", "latest_backup_size", "last_files_backup_time", "backup_interval_hours", "backup_file_count", "backup_size", "backup_issue"],
		order_by="site_name asc")  # fmt: skip
	for r in rows:
		for key in ("latest_backup_size", "backup_interval_hours", "backup_size"):
			if r[key] is not None and r[key] < 0:
				r[key] = None
	return [_col("site", "Site"), _col("last_backup_time", "Newest database backup", "datetime"), _col("latest_backup_size", "Size", "bytes"),
		_col("last_files_backup_time", "Newest files backup", "datetime"), _col("backup_interval_hours", "Typical interval (h)", "number"),
		_col("backup_file_count", "Files kept", "number"), _col("backup_size", "Folder size", "bytes"), _col("backup_issue", "Issue")], rows  # fmt: skip


def _alert_history(server, start, end):
	rows = frappe.db.sql(
		"""SELECT first_detected, level, title, site, status, resolved_at, TIMESTAMPDIFF(SECOND, first_detected, resolved_at) AS duration,
			occurrences, acknowledged_by FROM `tabMonitoring Alert`
		WHERE (server = %s OR server IS NULL) AND first_detected BETWEEN %s AND %s ORDER BY first_detected DESC LIMIT 2000""",
		(server, start, end), as_dict=True)  # fmt: skip
	return [_col("first_detected", "Raised", "datetime"), _col("level", "Level"), _col("title", "Alert"), _col("site", "Site"), _col("status", "Status"),
		_col("resolved_at", "Resolved", "datetime"), _col("duration", "Lasted", "duration"), _col("occurrences", "Times seen", "number"),
		_col("acknowledged_by", "Acknowledged by")], rows  # fmt: skip


REPORTS = {
	"server_health": ("Server health", "Daily CPU, RAM, swap and disk for the server.", _server_health),
	"site_storage": ("Site storage", "Storage per site at the end of the period and how much it changed.", _site_storage),
	"database_growth": ("Database growth", "Logical database size per site at the start and end of the period.", _database_growth),
	"backups": ("Backups", "Current backup state per site. Not affected by the dates.", _backups),
	"performance": ("Performance", "Hourly averages of CPU, RAM, load, disk and network.", _performance),
	"alert_history": ("Alert history", "Alerts raised in the period.", _alert_history),
	"resource_consumption": ("Resource consumption", "Each site's share of storage at the end of the period.", _resource_consumption),
}


@frappe.whitelist()
def list_reports():
	require_monitoring_access()
	return [{"key": key, "title": title, "description": description} for key, (title, description, _fn) in REPORTS.items()]


@frappe.whitelist()
def get_report(report: str, from_date: str | None = None, to_date: str | None = None, server: str | None = None):
	require_monitoring_access()
	if report not in REPORTS:  # the name selects a function from the table above; it is never interpolated
		frappe.throw(_("Unknown report"), frappe.ValidationError)
	try:
		end = getdate(to_date) if to_date else getdate()
		start = getdate(from_date) if from_date else add_days(end, -30)
	except Exception:
		frappe.throw(_("Invalid date"), frappe.ValidationError)
	if start > end or (end - start).days > 400:
		frappe.throw(_("Choose a period of at most 400 days, with the start before the end"), frappe.ValidationError)
	name = _resolve_server(server)
	title, description, builder = REPORTS[report]
	columns, rows = builder(name, datetime.datetime.combine(start, datetime.time.min), datetime.datetime.combine(end, datetime.time.max)) if name else ([], [])
	return {"report": report, "title": title, "description": description, "from_date": str(start), "to_date": str(end),
		"server": name, "columns": columns, "rows": rows, "generated_at": str(now_datetime())[:19]}  # fmt: skip
