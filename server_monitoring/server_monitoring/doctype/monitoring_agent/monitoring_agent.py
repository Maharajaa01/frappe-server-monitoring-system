import secrets

import frappe
from frappe import _
from frappe.model.document import Document

from server_monitoring.permissions import ADMIN_ROLE


class MonitoringAgent(Document):
	@frappe.whitelist()
	def generate_secret(self):
		"""Create or rotate this agent's shared secret.

		The plaintext is returned exactly once so it can be copied into the agent's
		config file. Frappe stores it encrypted (Password field); it is never logged.
		"""
		frappe.only_for(ADMIN_ROLE)
		secret = secrets.token_urlsafe(48)
		self.secret = secret
		self.save()
		self.add_comment("Info", _("Shared secret was rotated"))
		return secret
