"""Bench-side helpers for registering an agent. Run from the CLI only (not whitelisted).

    bench --site <admin site> execute server_monitoring.setup.provision.provision_local_agent
"""

import json
import os
import secrets
import socket

import frappe

from server_monitoring.agent.config import DEFAULT_CONFIG_PATH


def provision_local_agent(server_name: str | None = None, url: str | None = None, rotate: bool = False):
	"""Register this machine as a Server with an agent and write the agent config (mode 0600).

	Safe to re-run: an existing config is left alone unless rotate=True.
	"""
	server_name = server_name or socket.gethostname()
	url = url or f"https://{frappe.local.site}"

	if not frappe.db.exists("Server", server_name):
		frappe.get_doc({"doctype": "Server", "server_name": server_name, "hostname": socket.gethostname()}).insert()
	agent_name = frappe.db.get_value("Monitoring Agent", {"server": server_name}, "name")
	created = not agent_name
	agent = (
		frappe.get_doc("Monitoring Agent", agent_name)
		if agent_name
		else frappe.get_doc({"doctype": "Monitoring Agent", "server": server_name}).insert()
	)

	if os.path.exists(DEFAULT_CONFIG_PATH) and not (created or rotate):
		print(f"Agent {agent.name} already provisioned; config kept at {DEFAULT_CONFIG_PATH}. Pass rotate=True to replace the secret.")
		return

	secret = secrets.token_urlsafe(48)
	agent.secret = secret
	agent.save()
	frappe.db.commit()

	os.makedirs(os.path.dirname(DEFAULT_CONFIG_PATH), mode=0o700, exist_ok=True)
	# Create with 0600 from the start so the secret is never world-readable, even briefly.
	fd = os.open(DEFAULT_CONFIG_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
	with os.fdopen(fd, "w") as f:
		json.dump({"url": url, "agent_id": agent.name, "secret": secret, "sample_interval": 60}, f, indent=1)
	os.chmod(DEFAULT_CONFIG_PATH, 0o600)
	print(f"Server '{server_name}', agent {agent.name}. Config written to {DEFAULT_CONFIG_PATH} (secret not shown).")
