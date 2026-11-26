"""Configuration from the Vue app: settings, servers and agents.

Every change goes through the document (validation runs, the change lands in the
document's version history), so the audit trail is the same as editing in the desk.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from server_monitoring.api.dashboard import _age
from server_monitoring.permissions import require_monitoring_access
from server_monitoring.server_monitoring.doctype.monitoring_settings.monitoring_settings import get_settings

EDITABLE_TYPES = ("Int", "Float", "Check", "Small Text")


def _settings_fields():
	"""(section label, field) pairs, in form order, read from the DocType itself."""
	section = ""
	for df in frappe.get_meta("Monitoring Settings").fields:
		if df.fieldtype == "Section Break":
			section = df.label or section
		elif df.fieldtype in EDITABLE_TYPES and not df.read_only:
			yield section, df


@frappe.whitelist()
def get_settings_form():
	require_monitoring_access()
	doc = frappe.get_doc("Monitoring Settings")
	sections = {}
	for section, df in _settings_fields():
		value = doc.get(df.fieldname)
		if value is None and df.default is not None:
			value = cint(df.default) if df.fieldtype in ("Int", "Check") else flt(df.default) if df.fieldtype == "Float" else df.default
		sections.setdefault(section, []).append(
			{"name": df.fieldname, "label": df.label, "type": df.fieldtype, "help": df.description or "", "value": value}
		)
	return {"sections": [{"title": title, "fields": fields} for title, fields in sections.items()], "modified": doc.modified, "modified_by": doc.modified_by}


@frappe.whitelist(methods=["POST"])
def save_settings(values: dict | str):
	require_monitoring_access()
	values = frappe.parse_json(values)
	if not isinstance(values, dict):
		frappe.throw(_("Invalid settings"), frappe.ValidationError)
	doc = frappe.get_doc("Monitoring Settings")
	for _section, df in _settings_fields():  # only fields the form offers can be written
		if df.fieldname not in values:
			continue
		value = values[df.fieldname]
		if df.fieldtype == "Int":
			value = cint(value)
		elif df.fieldtype == "Float":
			value = flt(value)
		elif df.fieldtype == "Check":
			value = 1 if cint(value) else 0
		else:
			value = str(value or "").strip()[:1000]
		doc.set(df.fieldname, value)
	doc.save()  # runs the DocType's validation and records a version
	frappe.clear_document_cache("Monitoring Settings", "Monitoring Settings")
	return {"saved": True, "settings": get_settings()}


@frappe.whitelist()
def get_agents():
	require_monitoring_access()
	timeout = get_settings()["heartbeat_timeout_seconds"]
	agents = frappe.get_all(
		"Monitoring Agent",
		fields=["name", "server", "enabled", "last_heartbeat", "agent_version", "last_ip", "spool_backlog"],
		order_by="creation asc",
		limit_page_length=200,
	)
	have_secret = set(frappe.db.sql_list("SELECT name FROM `__Auth` WHERE doctype = 'Monitoring Agent' AND fieldname = 'secret'"))
	for agent in agents:
		age = _age(agent["last_heartbeat"])
		agent["heartbeat_age"] = age
		agent["state"] = "Disabled" if not agent["enabled"] else "Never connected" if age is None else "Online" if age <= timeout else "Offline"
		agent["has_secret"] = agent["name"] in have_secret  # whether one exists; the secret itself is never returned here
	return agents


@frappe.whitelist(methods=["POST"])
def set_agent_enabled(name: str, enabled: int | str):
	require_monitoring_access()
	doc = frappe.get_doc("Monitoring Agent", name)
	doc.enabled = 1 if cint(enabled) else 0
	doc.save()
	return {"enabled": doc.enabled}


@frappe.whitelist(methods=["POST"])
def generate_agent_secret(name: str):
	"""Create or replace an agent's secret. Returned once, here, and never again."""
	require_monitoring_access()
	doc = frappe.get_doc("Monitoring Agent", name)
	return {"agent_id": doc.name, "secret": doc.generate_secret(), "url": f"https://{frappe.local.site}"}


@frappe.whitelist(methods=["POST"])
def save_server(server_name: str, description: str | None = None, enabled: int | str = 1, name: str | None = None):
	"""Register a server (with its agent record) or update an existing one's description and switch."""
	require_monitoring_access()
	description = (description or "").strip()[:500]
	if name:
		doc = frappe.get_doc("Server", name)
		doc.description = description
		doc.enabled = 1 if cint(enabled) else 0
		doc.save()
		return {"name": doc.name, "created": False}
	server_name = (server_name or "").strip()
	if not server_name or len(server_name) > 100 or not all(ch.isalnum() or ch in "-_. " for ch in server_name):
		frappe.throw(_("Give the server a name of letters, digits, spaces, dots, dashes or underscores"), frappe.ValidationError)
	if frappe.db.exists("Server", server_name):
		frappe.throw(_("A server with this name already exists"), frappe.ValidationError)
	doc = frappe.get_doc({"doctype": "Server", "server_name": server_name, "description": description, "enabled": 1}).insert()
	agent = frappe.get_doc({"doctype": "Monitoring Agent", "server": doc.name}).insert()
	return {"name": doc.name, "created": True, "agent": agent.name}
