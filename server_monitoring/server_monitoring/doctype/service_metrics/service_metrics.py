import frappe
from frappe.model.document import Document


class ServiceMetrics(Document):
	pass


def on_doctype_update():
	frappe.db.add_index("Service Metrics", ["server", "collected_at"], index_name="server_collected_at")
