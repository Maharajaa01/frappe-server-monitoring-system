import frappe
from frappe.model.document import Document


class SiteHealthCheck(Document):
	pass


def on_doctype_update():
	frappe.db.add_index("Site Health Check", ["site", "checked_at"], index_name="site_checked_at")
