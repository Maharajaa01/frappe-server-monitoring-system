import frappe
from frappe.model.document import Document


class ServerMetrics(Document):
	pass


def on_doctype_update():
	# Every dashboard query is "one server, a time window".
	frappe.db.add_index("Server Metrics", ["server", "collected_at"], index_name="server_collected_at")
