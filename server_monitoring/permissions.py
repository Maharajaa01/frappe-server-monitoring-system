"""Access control shared by every monitoring endpoint."""

import frappe

# Granted to nobody on install. Administrator holds every role implicitly, so access
# is Administrator-only until this role is deliberately assigned to someone.
ADMIN_ROLE = "Server Monitoring Admin"


def require_monitoring_access():
	"""Raise PermissionError unless the session user may see monitoring data."""
	frappe.only_for(ADMIN_ROLE)


def has_app_permission() -> bool:
	return ADMIN_ROLE in frappe.get_roles()
