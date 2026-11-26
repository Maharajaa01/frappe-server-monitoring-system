"""Alert list and the two things a person can do to an alert."""

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

from server_monitoring.api.dashboard import _age
from server_monitoring.permissions import require_monitoring_access

FIELDS = ["name", "title", "message", "level", "status", "alert_type", "server", "site", "first_detected", "last_detected",
	"occurrences", "acknowledged_by", "acknowledged_at", "resolved_at", "resolved_by"]  # fmt: skip


@frappe.whitelist()
def get_alerts(status: str = "active", start: int | str = 0, limit: int | str = 50):
	"""status: "active" (open + acknowledged) or "history" (resolved). Paginated."""
	require_monitoring_access()
	if status not in ("active", "history"):
		frappe.throw(_("Unknown status filter"), frappe.ValidationError)
	filters = {"status": ("in", ["Open", "Acknowledged"])} if status == "active" else {"status": "Resolved"}
	limit = min(max(cint(limit), 1), 200)
	rows = frappe.get_all("Monitoring Alert", filters=filters, fields=FIELDS, order_by="last_detected desc", limit_start=max(cint(start), 0), limit_page_length=limit + 1)
	for row in rows:
		row["age"] = _age(row["first_detected"])
		row["duration"] = (row["resolved_at"] - row["first_detected"]).total_seconds() if row["resolved_at"] and row["first_detected"] else None
	return {"alerts": rows[:limit], "has_more": len(rows) > limit, "counts": counts()}


def counts() -> dict:
	rows = frappe.db.sql("SELECT level, COUNT(*) FROM `tabMonitoring Alert` WHERE status IN ('Open', 'Acknowledged') GROUP BY level")
	by_level = {level: count for level, count in rows}
	return {"critical": by_level.get("Critical", 0), "warning": by_level.get("Warning", 0), "information": by_level.get("Information", 0)}


def _change(name: str, allowed_from: tuple, values: dict):
	status = frappe.db.get_value("Monitoring Alert", name, "status")
	if not status:
		frappe.throw(_("Alert not found"), frappe.DoesNotExistError)
	if status not in allowed_from:
		frappe.throw(_("This alert is already {0}").format(status.lower()), frappe.ValidationError)
	frappe.db.set_value("Monitoring Alert", name, values)
	frappe.get_doc("Monitoring Alert", name).add_comment("Info", _("{0} by {1}").format(values["status"], frappe.session.user))


@frappe.whitelist(methods=["POST"])
def acknowledge(name: str):
	"""Mark as seen. The alert stays active and still resolves by itself when the problem clears."""
	require_monitoring_access()
	_change(name, ("Open",), {"status": "Acknowledged", "acknowledged_by": frappe.session.user, "acknowledged_at": now_datetime()})
	return {"status": "Acknowledged"}


@frappe.whitelist(methods=["POST"])
def resolve(name: str):
	"""Close by hand. If the condition still holds after the cooldown, a new alert is raised."""
	require_monitoring_access()
	_change(name, ("Open", "Acknowledged"), {"status": "Resolved", "resolved_at": now_datetime(), "resolved_by": frappe.session.user})
	return {"status": "Resolved"}
