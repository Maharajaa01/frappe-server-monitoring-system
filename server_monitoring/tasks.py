"""Scheduled jobs. All of them touch monitoring telemetry only."""

import frappe
from frappe.utils import add_days, add_to_date, now_datetime

from server_monitoring.server_monitoring.doctype.monitoring_settings.monitoring_settings import get_settings


def mark_stale_agents():
	"""Flip agents (and their servers) to Offline once their heartbeat is overdue."""
	cutoff = add_to_date(now_datetime(), seconds=-get_settings()["heartbeat_timeout_seconds"])
	stale = frappe.get_all(
		"Monitoring Agent", filters={"status": "Online", "last_heartbeat": ("<", cutoff)}, fields=["name", "server"]
	)
	for agent in stale:
		frappe.db.set_value("Monitoring Agent", agent.name, "status", "Offline", update_modified=False)
		frappe.db.set_value(
			"Server", agent.server, {"status": "Offline", "agent_status": "Offline"}, update_modified=False
		)


def purge_old_metrics():
	"""Apply the retention settings to telemetry tables, in chunks to keep transactions short."""
	settings = get_settings()
	# Table names are fixed here; only the cutoff is a parameter.
	for table, days in (
		("tabServer Metrics", settings["metrics_retention_days"]),
		("tabSite Storage Snapshot", settings["storage_retention_days"]),
		("tabSite Health Check", settings["health_retention_days"]),
		("tabService Metrics", settings["health_retention_days"]),
	):
		cutoff = add_days(now_datetime(), -days)
		while True:
			column = "checked_at" if table == "tabSite Health Check" else "collected_at"
			frappe.db.sql(f"DELETE FROM `{table}` WHERE {column} < %s LIMIT 5000", cutoff)
			deleted = frappe.db.sql("SELECT ROW_COUNT()")[0][0]
			frappe.db.commit()
			if deleted < 5000:
				break
