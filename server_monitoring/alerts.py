"""Alert evaluation: turn the monitoring state already stored into Monitoring Alert records.

Runs every two minutes from the scheduler. It only reads telemetry and writes alerts;
nothing here touches a monitored site.

One alert per problem: every condition has a stable key ("disk:<server>",
"site_down:<site>"). While the condition holds, its open alert is updated instead of a
new one being created. When it clears, the alert is resolved automatically. If it comes
back within the cooldown, the same alert is reopened without notifying again.
"""

import frappe
from frappe import _
from frappe.utils import add_to_date, now_datetime

# Field names must not contain "_seen": frappe.get_all silently drops such fields
# (they collide with its optional `_seen` column).
from server_monitoring.permissions import ADMIN_ROLE
from server_monitoring.server_monitoring.doctype.monitoring_settings.monitoring_settings import get_settings

LEVELS = {"Information": 0, "Warning": 1, "Critical": 2}


class _Run:
	"""Collects which conditions were checkable this run and which of them are firing."""

	def __init__(self):
		self.checked = set()
		self.firing = {}

	def check(self, key, firing, level=None, alert_type=None, title=None, message=None, server=None, site=None):
		self.checked.add(key)
		if firing:
			self.firing[key] = {"level": level, "alert_type": alert_type, "title": title, "message": message, "server": server, "site": site}


def _age(value, now):
	return (now - value).total_seconds() if value else None


def _server_conditions(run: _Run, server, settings, now):
	import json

	name = server.name
	hb_age = _age(server.last_heartbeat, now)
	agent_down = hb_age is None or hb_age > settings["heartbeat_timeout_seconds"]
	if server.last_heartbeat:  # a server that never reported is "not set up", not an outage
		run.check(f"agent:{name}", agent_down, "Critical", "Agent heartbeat missing", _("Agent on {0} has stopped reporting").format(name),
			_("No report for {0} minutes. Nothing about this server is current until it returns.").format(int((hb_age or 0) / 60)), name)  # fmt: skip
	if agent_down:
		return False  # without fresh data nothing else can be judged, so nothing else is resolved either

	snapshot = json.loads(server.latest_snapshot or "{}")
	disk = next((d for d in snapshot.get("disks") or [] if d.get("mount") == "/"), None)
	if disk and disk.get("percent") is not None:
		pct = disk["percent"]
		level = "Critical" if pct >= settings["disk_critical_percent"] else "Warning"
		run.check(f"disk:{name}", pct >= settings["disk_warning_percent"], level, "Disk usage",
			_("Disk on {0} is {1}% full").format(name, round(pct)),
			_("{0} GB free of {1} GB.").format(round(disk["free"] / 1024**3, 1), round(disk["total"] / 1024**3, 1)), name)  # fmt: skip

	def average(field, minutes):
		row = frappe.db.sql(
			f"SELECT AVG({field}), COUNT(*) FROM `tabServer Metrics` WHERE server = %s AND collected_at >= %s",
			(name, add_to_date(now, minutes=-minutes)),
		)[0]
		return row[0], row[1]

	ram, samples = average("mem_percent", 5)
	if samples >= 3:
		run.check(f"ram:{name}", ram >= settings["ram_warning_percent"], "Warning", "RAM usage",
			_("RAM on {0} is at {1}%").format(name, round(ram)), _("Average over the last 5 minutes."), name)  # fmt: skip
	minutes = settings["cpu_sustained_minutes"]
	cpu, samples = average("cpu_percent", minutes)
	if samples >= max(3, minutes * 0.6):  # enough of the window must actually be covered
		run.check(f"cpu:{name}", cpu >= settings["cpu_warning_percent"], "Warning", "CPU usage",
			_("CPU on {0} has averaged {1}% for {2} minutes").format(name, round(cpu), minutes), "", name)  # fmt: skip

	# Abnormal growth: compare with the sample closest to 24 hours ago, if history reaches that far.
	then = frappe.db.sql(
		"SELECT disk_used FROM `tabServer Metrics` WHERE server = %s AND collected_at BETWEEN %s AND %s ORDER BY collected_at DESC LIMIT 1",
		(name, add_to_date(now, hours=-25), add_to_date(now, hours=-24)),
	)
	if then and disk and disk.get("used") is not None:
		grown = (disk["used"] - then[0][0]) / 1024**3
		run.check(f"growth:{name}", grown >= settings["storage_growth_gb_per_day"], "Warning", "Abnormal storage growth",
			_("Disk use on {0} grew {1} GB in 24 hours").format(name, round(grown, 1)), "", name)  # fmt: skip

	services_age = _age(server.last_services_check, now)
	if services_age is None or services_age > 3 * settings["services_check_interval_seconds"]:
		return False
	services = json.loads(server.services_snapshot or "{}")
	for redis in services.get("redis") or []:
		role = redis.get("role") or "redis"
		run.check(f"redis:{name}:{role}", not redis.get("ok"), "Critical", "Redis unavailable",
			_("Redis ({0}) on {1} is not reachable").format(role, name), redis.get("error") or "", name)  # fmt: skip
	jobs = services.get("jobs") or {}
	if jobs.get("ok"):
		pending = sum(q.get("pending") or 0 for q in jobs.get("queues") or [])
		run.check(f"workers:{name}", not jobs.get("workers"), "Critical", "No background workers",
			_("No background workers are running on {0}").format(name), _("Queued jobs are not being processed."), name)  # fmt: skip
		run.check(f"queue:{name}", pending >= settings["queue_backlog_jobs"], "Warning", "Queue backlog",
			_("{0} jobs are waiting on {1}").format(pending, name), "", name)  # fmt: skip
	run.check(f"scheduler:{name}", not services.get("scheduler_running"), "Critical", "Scheduler stopped",
		_("The scheduler process is not running on {0}").format(name), _("Scheduled jobs are not being queued."), name)  # fmt: skip
	return True


def _site_conditions(run: _Run, site, settings, now):
	name, server = site.name, site.server
	if site.availability_check_enabled and site.site_status != "Not Checked":
		# Two failed checks in a row, so a single blip does not page anyone.
		recent = frappe.get_all("Site Health Check", filters={"site": name}, fields=["ok"], order_by="checked_at desc", limit=2)
		down = len(recent) == 2 and not any(r.ok for r in recent)
		reasons = {"dns": _("its host name does not resolve"), "network": _("no network response"), "tls": _("TLS or certificate problem"), "application": _("the application returned an error")}
		run.check(f"site_down:{name}", down, "Critical", "Site unavailable", _("{0} is offline").format(name),
			f"{reasons.get(site.check_failure, '')} {site.check_detail or ''}".strip(), server, name)  # fmt: skip
	run.check(f"db_down:{name}", (site.database_status or "OK") != "OK", "Critical", "Database unavailable",
		_("Database of {0} is not reachable").format(name), site.database_status or "", server, name)  # fmt: skip

	backup_age = _age(site.last_backup_time, now)
	failed = not site.last_backup_time or bool(site.backup_issue)
	run.check(f"backup_failure:{name}", failed, "Critical", "Backup failure", _("{0} has no valid database backup").format(name),
		site.backup_issue or _("No database backup was found on the server."), server, name)  # fmt: skip
	if not failed:
		hours = settings["backup_max_age_hours"]
		run.check(f"backup_old:{name}", backup_age > hours * 3600, "Warning", "Backup too old",
			_("Newest backup of {0} is {1} hours old").format(name, int(backup_age / 3600)), _("Limit is {0} hours.").format(hours), server, name)  # fmt: skip

	if site.ssl_expiry:
		days = -_age(site.ssl_expiry, now) / 86400
		level = "Critical" if days < 3 else "Warning"
		title = _("Certificate of {0} has expired").format(name) if days < 0 else _("Certificate of {0} expires in {1} days").format(name, int(days))
		run.check(f"ssl:{name}", days < settings["ssl_expiry_warning_days"], level, "SSL certificate expiring", title, "", server, name)


def _notify(alert, settings):
	"""In-app notification for everyone who may see monitoring; optional email."""
	users = set(frappe.get_all("Has Role", filters={"role": ADMIN_ROLE, "parenttype": "User"}, pluck="parent")) | {"Administrator"}
	subject = f"[{alert.level}] {alert.title}"
	for user in users:
		if not frappe.db.get_value("User", user, "enabled"):
			continue
		frappe.get_doc(
			{"doctype": "Notification Log", "for_user": user, "type": "Alert", "subject": subject,
				"email_content": alert.message or "", "document_type": "Monitoring Alert", "document_name": alert.name,
				"link": "/monitor/alerts"}  # fmt: skip
		).insert(ignore_permissions=True)
	recipients = [a.strip() for a in settings["alert_email_recipients"].split(",") if "@" in a]
	if recipients:
		try:
			frappe.sendmail(recipients=recipients, subject=subject, message=frappe.utils.escape_html(alert.message or alert.title), delayed=True)
		except Exception:
			frappe.log_error(title="Server Monitoring: alert email failed")  # an email problem must not stop alerting
	alert.db_set("last_notified_at", now_datetime(), update_modified=False)


def _sync(run: _Run, settings, now):
	open_alerts = {
		a.alert_key: a
		for a in frappe.get_all("Monitoring Alert", filters={"status": ("in", ["Open", "Acknowledged"])}, fields=["name", "alert_key", "level", "occurrences"])
	}
	created = reopened = resolved = 0
	for key, data in run.firing.items():
		existing = open_alerts.get(key)
		if existing:
			values = {"last_detected": now, "occurrences": (existing.occurrences or 0) + 1, "title": data["title"], "message": data["message"]}
			escalated = LEVELS[data["level"]] > LEVELS.get(existing.level, 0)
			if data["level"] != existing.level:
				values["level"] = data["level"]
			frappe.db.set_value("Monitoring Alert", existing.name, values, update_modified=False)
			if escalated:  # e.g. disk went from Warning to Critical: worth telling people again
				_notify(frappe.get_doc("Monitoring Alert", existing.name), settings)
			continue
		cooldown_start = add_to_date(now, minutes=-settings["alert_cooldown_minutes"])
		recent = frappe.get_all(
			"Monitoring Alert", filters={"alert_key": key, "status": "Resolved", "resolved_at": (">=", cooldown_start)},
			fields=["name", "occurrences"], order_by="resolved_at desc", limit=1,
		)  # fmt: skip
		if recent:
			frappe.db.set_value("Monitoring Alert", recent[0].name,
				{"status": "Open", "last_detected": now, "occurrences": (recent[0].occurrences or 0) + 1, "resolved_at": None, "resolved_by": None,
					"acknowledged_by": None, "acknowledged_at": None, "level": data["level"], "title": data["title"], "message": data["message"]},
				update_modified=False)  # fmt: skip
			reopened += 1
			continue
		alert = frappe.get_doc({"doctype": "Monitoring Alert", "alert_key": key, "status": "Open", "first_detected": now, "last_detected": now, "occurrences": 1, **data})
		alert.insert(ignore_permissions=True)
		_notify(alert, settings)
		created += 1
	for key, existing in open_alerts.items():
		# Only resolve what could be re-checked. Unknown is not the same as fine.
		if key in run.checked and key not in run.firing:
			frappe.db.set_value("Monitoring Alert", existing.name, {"status": "Resolved", "resolved_at": now, "resolved_by": "auto"}, update_modified=False)
			resolved += 1
	return {"created": created, "reopened": reopened, "resolved": resolved, "firing": len(run.firing)}


def evaluate():
	settings = get_settings()
	if not settings["alerts_enabled"]:
		return {"skipped": True}
	now = now_datetime()
	run = _Run()
	servers = frappe.get_all("Server", filters={"enabled": 1},
		fields=["name", "last_heartbeat", "latest_snapshot", "services_snapshot", "last_services_check"])  # fmt: skip
	for server in servers:
		if _server_conditions(run, server, settings, now):
			sites = frappe.get_all("Monitored Site", filters={"server": server.name, "removed": 0},
				fields=["name", "server", "site_status", "availability_check_enabled", "check_failure", "check_detail", "database_status",
					"last_backup_time", "backup_issue", "ssl_expiry"])  # fmt: skip
			for site in sites:
				_site_conditions(run, site, settings, now)
	result = _sync(run, settings, now)
	frappe.db.commit()
	return result
