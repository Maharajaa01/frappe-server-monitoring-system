import frappe
from frappe import _
from frappe.model.document import Document

MIN_SAMPLE_INTERVAL = 10
MAX_SAMPLE_INTERVAL = 3600


class MonitoringSettings(Document):
	def validate(self):
		interval = self.sample_interval_seconds or 60
		if not MIN_SAMPLE_INTERVAL <= interval <= MAX_SAMPLE_INTERVAL:
			frappe.throw(
				_("Sampling interval must be between {0} and {1} seconds").format(
					MIN_SAMPLE_INTERVAL, MAX_SAMPLE_INTERVAL
				)
			)
		if (self.heartbeat_timeout_seconds or 180) < 2 * interval:
			frappe.throw(_("Heartbeat timeout must be at least twice the sampling interval"))
		if self.dashboard_refresh_seconds and self.dashboard_refresh_seconds < 5:
			frappe.throw(_("Dashboard auto-refresh must be 0 (off) or at least 5 seconds"))
		if (self.services_check_interval_seconds or 120) < 30:
			frappe.throw(_("Service and site checks must be at least 30 seconds apart"))
		if not 2 <= (self.http_check_timeout_seconds or 10) <= 30:
			frappe.throw(_("Site check timeout must be between 2 and 30 seconds"))
		if (self.disk_critical_percent or 90) <= (self.disk_warning_percent or 80):
			frappe.throw(_("The critical disk threshold must be above the warning threshold"))
		for field in ("disk_warning_percent", "disk_critical_percent", "ram_warning_percent", "cpu_warning_percent"):
			if self.get(field) and not 1 <= self.get(field) <= 100:
				frappe.throw(_("Percentage thresholds must be between 1 and 100"))
		if (self.storage_scan_interval_minutes or 360) < 15:
			frappe.throw(_("Storage scans walk the whole bench; the interval must be at least 15 minutes"))
		if (self.metrics_retention_days or 30) < 1 or (self.storage_retention_days or 365) < 1:
			frappe.throw(_("Retention must be at least 1 day"))


def get_settings() -> dict:
	"""Settings with defaults applied (a never-saved Single returns empty values)."""
	doc = frappe.get_cached_doc("Monitoring Settings")
	return {
		"sample_interval_seconds": doc.sample_interval_seconds or 60,
		"heartbeat_timeout_seconds": doc.heartbeat_timeout_seconds or 180,
		"dashboard_refresh_seconds": 30 if doc.dashboard_refresh_seconds is None else doc.dashboard_refresh_seconds,
		"metrics_retention_days": doc.metrics_retention_days or 30,
		"storage_scan_interval_minutes": doc.get("storage_scan_interval_minutes") or 360,
		"storage_retention_days": doc.get("storage_retention_days") or 365,
		"services_check_interval_seconds": doc.get("services_check_interval_seconds") or 120,
		"http_check_timeout_seconds": doc.get("http_check_timeout_seconds") or 10,
		"backup_max_age_hours": doc.get("backup_max_age_hours") or 24,
		"ssl_expiry_warning_days": doc.get("ssl_expiry_warning_days") or 14,
		"health_retention_days": doc.get("health_retention_days") or 30,
		"disk_warning_percent": doc.get("disk_warning_percent") or 80,
		"disk_critical_percent": doc.get("disk_critical_percent") or 90,
		"ram_warning_percent": doc.get("ram_warning_percent") or 85,
		"cpu_warning_percent": doc.get("cpu_warning_percent") or 90,
		"cpu_sustained_minutes": doc.get("cpu_sustained_minutes") or 10,
		"queue_backlog_jobs": doc.get("queue_backlog_jobs") or 50,
		"storage_growth_gb_per_day": doc.get("storage_growth_gb_per_day") or 5,
		"alerts_enabled": 1 if doc.get("alerts_enabled") is None else doc.get("alerts_enabled"),
		"alert_cooldown_minutes": doc.get("alert_cooldown_minutes") or 30,
		"alert_email_recipients": doc.get("alert_email_recipients") or "",
	}
