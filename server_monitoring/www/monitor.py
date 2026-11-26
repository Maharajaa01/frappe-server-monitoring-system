"""Entry page of the Vue app at /monitor (and every client-side route below it)."""

import frappe

from server_monitoring import __version__
from server_monitoring.permissions import ADMIN_ROLE

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/monitor"
		# 302, not Frappe's default 301: a browser would cache a permanent redirect and keep
		# sending a signed-in person back to the login page.
		raise frappe.Redirect(302)
	if ADMIN_ROLE not in frappe.get_roles():
		# Same answer the API gives: signed in, but not allowed to see infrastructure data.
		raise frappe.PermissionError(frappe._("You do not have access to Server Monitor"))
	csrf_token = frappe.sessions.get_csrf_token()
	frappe.db.commit()  # the token is stored on the session
	context.csrf_token = csrf_token
	# Only what the shell needs to start; all monitoring data comes from the role-checked API.
	context.boot = {"user": frappe.session.user, "site": frappe.local.site, "version": __version__}
	return context
