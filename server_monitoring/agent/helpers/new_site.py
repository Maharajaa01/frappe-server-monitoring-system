"""Create a Frappe site. Run by the agent with the bench's Python, from sites/.

Reads {"site", "db_root_password", "admin_password", "apps"} as JSON on stdin so that no
password appears on a command line. Does what `bench new-site` does, through the same
Frappe function, and adds nothing of its own.
"""

import json
import sys

import frappe
from frappe.installer import _new_site


def main():
	request = json.loads(sys.stdin.read())
	site = request["site"]
	frappe.init(site=site, new_site=True)
	if site in frappe.get_all_apps():
		print(f"Your bench has an app called {site}; choose another name for the site.")
		sys.exit(1)
	try:
		_new_site(
			None,
			site,
			db_root_username="root",
			db_root_password=request["db_root_password"],
			admin_password=request["admin_password"],
			install_apps=list(request.get("apps") or []),
			db_type="mariadb",
		)
	finally:
		frappe.destroy()
	print(f"Site {site} created")


if __name__ == "__main__":
	main()
