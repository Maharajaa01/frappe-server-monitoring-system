"""Standalone monitoring agent. One per VPS.

Nothing in this package may import frappe: the agent has to keep sampling while the
bench (web workers, Redis, MariaDB) is down. Run it with `python -m server_monitoring.agent`.
"""

AGENT_VERSION = "0.4.0"
