import frappe
from frappe.model.document import Document


class SiteStorageSnapshot(Document):
	pass


def on_doctype_update():
	frappe.db.add_index("Site Storage Snapshot", ["site", "collected_at"], index_name="site_collected_at")
