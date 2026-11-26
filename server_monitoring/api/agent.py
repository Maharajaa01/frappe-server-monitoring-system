"""Ingest endpoint for monitoring agents.

Agents have no Frappe session: the method is reachable by Guest and every request is
authenticated by an HMAC signature over its body (see agent/signing.py). Nothing here
executes anything on behalf of the caller; it only validates numbers and stores them.
"""

import datetime
import hashlib
import json
import time

import frappe
from frappe.utils import now_datetime

from server_monitoring.api.auth import _authenticate, _num, _rate_limit, _Rejected, _text, _to_system_datetime
from server_monitoring.server_monitoring.doctype.monitoring_settings.monitoring_settings import get_settings

MAX_SAMPLES_PER_REQUEST = 200
MAX_FUTURE_SECONDS = 300
GIB = 1024**3


def _clean_sample(raw: dict) -> dict | None:
	"""Rebuild a sample from validated values only. Unknown keys are dropped."""
	if not isinstance(raw, dict):
		return None
	ts = _num(raw.get("ts"), 1_500_000_000, time.time() + MAX_FUTURE_SECONDS)
	if ts is None:
		return None

	def section(key):
		value = raw.get(key)
		return value if isinstance(value, dict) else {}

	cpu, memory, swap, io, net, procs = (
		section("cpu"), section("memory"), section("swap"), section("disk_io"), section("network"), section("processes"),
	)
	load = cpu.get("load") if isinstance(cpu.get("load"), list) else []
	load = [_num(v, 0, 1e5) for v in load[:3]] + [None] * 3
	per_cpu = cpu.get("per_cpu") if isinstance(cpu.get("per_cpu"), list) else []

	disks = []
	for d in (raw.get("disks") if isinstance(raw.get("disks"), list) else [])[:32]:
		if isinstance(d, dict) and _text(d.get("mount")):
			disks.append(
				{
					"mount": _text(d.get("mount")),
					"device": _text(d.get("device")),
					"fstype": _text(d.get("fstype"), 32),
					"total": _num(d.get("total")),
					"used": _num(d.get("used")),
					"free": _num(d.get("free")),
					"percent": _num(d.get("percent"), 0, 100),
				}
			)

	def process_rows(key):
		rows = []
		for p in (procs.get(key) if isinstance(procs.get(key), list) else [])[:20]:
			if isinstance(p, dict):
				rows.append(
					{
						"pid": _num(p.get("pid"), 0, 2**31),
						"name": _text(p.get("name"), 64),
						"user": _text(p.get("user"), 32),
						"cpu": _num(p.get("cpu"), 0, 1e5),
						"rss": _num(p.get("rss")),
						"mem": _num(p.get("mem"), 0, 100),
					}
				)
		return rows

	return {
		"ts": int(ts),
		"cpu": {
			"percent": _num(cpu.get("percent"), 0, 100),
			"per_cpu": [_num(v, 0, 100) for v in per_cpu[:256]],
			"load": load[:3],
		},
		"memory": {k: _num(memory.get(k)) for k in ("total", "available", "used")} | {"percent": _num(memory.get("percent"), 0, 100)},
		"swap": {k: _num(swap.get(k)) for k in ("total", "used")} | {"percent": _num(swap.get("percent"), 0, 100)},
		"disks": disks,
		"disk_io": {
			"read_bps": _num(io.get("read_bps")),
			"write_bps": _num(io.get("write_bps")),
			"busy_percent": _num(io.get("busy_percent"), 0, 100),
		},
		"network": {"sent_bps": _num(net.get("sent_bps")), "recv_bps": _num(net.get("recv_bps"))},
		"uptime": _num(raw.get("uptime"), 0, 1e10),
		"boot_time": _num(raw.get("boot_time"), 0, time.time() + MAX_FUTURE_SECONDS),
		"processes": {"count": _num(procs.get("count"), 0, 1e7), "top_cpu": process_rows("top_cpu"), "top_mem": process_rows("top_mem")},
	}


def _root_disk(sample: dict) -> dict:
	disks = sample["disks"]
	return next((d for d in disks if d["mount"] == "/"), disks[0] if disks else {})


def _store_sample(server: str, sample: dict) -> bool:
	"""Insert one Server Metrics row. Returns False if this sample was already stored."""
	# Deterministic name: a batch retried after a lost response cannot create duplicates.
	name = hashlib.sha1(f"{server}|{sample['ts']}".encode()).hexdigest()[:20]
	if frappe.db.exists("Server Metrics", name):
		return False
	disk = _root_disk(sample)
	doc = frappe.get_doc(
		{
			"doctype": "Server Metrics",
			"server": server,
			"collected_at": _to_system_datetime(sample["ts"]),
			"cpu_percent": sample["cpu"]["percent"],
			"load_1": sample["cpu"]["load"][0],
			"load_5": sample["cpu"]["load"][1],
			"load_15": sample["cpu"]["load"][2],
			"process_count": sample["processes"]["count"],
			"uptime_seconds": sample["uptime"],
			"mem_total": sample["memory"]["total"],
			"mem_used": sample["memory"]["used"],
			"mem_available": sample["memory"]["available"],
			"mem_percent": sample["memory"]["percent"],
			"swap_total": sample["swap"]["total"],
			"swap_used": sample["swap"]["used"],
			"swap_percent": sample["swap"]["percent"],
			"disk_total": disk.get("total"),
			"disk_used": disk.get("used"),
			"disk_free": disk.get("free"),
			"disk_percent": disk.get("percent"),
			"disk_read_bps": sample["disk_io"]["read_bps"],
			"disk_write_bps": sample["disk_io"]["write_bps"],
			"disk_busy_percent": sample["disk_io"]["busy_percent"],
			"net_sent_bps": sample["network"]["sent_bps"],
			"net_recv_bps": sample["network"]["recv_bps"],
		}
	)
	doc.name = name
	doc.flags.name_set = True
	doc.insert(ignore_permissions=True)
	return True


def _update_server(agent: frappe._dict, payload: dict, latest: dict | None):
	host = payload.get("host") if isinstance(payload.get("host"), dict) else {}
	now = now_datetime()
	version = _text(payload.get("agent_version"), 32)
	values = {"status": "Online", "agent_status": "Online", "last_heartbeat": now, "agent_version": version}
	for field in ("hostname", "ip_address", "operating_system", "os_version", "kernel", "cpu_model"):
		if _text(host.get(field)):
			values[field] = _text(host.get(field))
	if _num(host.get("cpu_cores"), 1, 4096):
		values["cpu_cores"] = int(host["cpu_cores"])
	if _num(host.get("total_ram"), 1):
		values["total_ram_gb"] = host["total_ram"] / GIB
	if _num(host.get("total_disk"), 1):
		values["total_disk_gb"] = host["total_disk"] / GIB
	if latest:
		previous = frappe.db.get_value("Server", agent.server, "latest_sample_at")
		collected_at = _to_system_datetime(latest["ts"])
		# A backlog being replayed must not overwrite a newer snapshot.
		if not previous or collected_at >= previous:
			values["latest_sample_at"] = collected_at
			values["latest_snapshot"] = json.dumps(latest, separators=(",", ":"))
			values["uptime_seconds"] = latest["uptime"]
			if latest["boot_time"]:
				values["boot_time"] = _to_system_datetime(latest["boot_time"])
	# Telemetry, not a configuration change: skip the modified stamp and version log.
	frappe.db.set_value("Server", agent.server, values, update_modified=False)
	frappe.db.set_value(
		"Monitoring Agent",
		agent.name,
		{
			"status": "Online",
			"last_heartbeat": now,
			"agent_version": version,
			"last_ip": frappe.local.request_ip,
			"spool_backlog": int(_num(payload.get("backlog"), 0, 1e7) or 0),
		},
		update_modified=False,
	)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def ingest():
	"""Accept a batch of server samples from an authenticated agent."""
	try:
		_rate_limit("ingest", 120)
		return _ingest()
	except _Rejected as e:
		frappe.db.rollback()
		frappe.local.response["http_status_code"] = e.status
		return {"error": e.reason}


def _ingest():
	agent, body = _authenticate()
	try:
		payload = json.loads(body)
	except ValueError:
		raise _Rejected(400, "body is not valid JSON")
	samples = payload.get("samples") if isinstance(payload, dict) else None
	if not isinstance(samples, list) or len(samples) > MAX_SAMPLES_PER_REQUEST:
		raise _Rejected(400, "invalid samples")
	if not frappe.db.get_value("Server", agent.server, "enabled"):
		# Authenticated, but monitoring is switched off for this server: acknowledge and discard.
		return {"accepted": 0, "duplicates": 0, "discarded": len(samples), "config": _agent_config()}

	accepted = duplicates = discarded = 0
	latest = None
	for raw in samples:
		sample = _clean_sample(raw)
		if not sample:
			discarded += 1
			continue
		if _store_sample(agent.server, sample):
			accepted += 1
		else:
			duplicates += 1
		if latest is None or sample["ts"] > latest["ts"]:
			latest = sample
	_update_server(agent, payload, latest)
	return {
		"accepted": accepted,
		"duplicates": duplicates,
		"discarded": discarded,
		"config": _agent_config(agent.server),
	}


def _agent_config(server: str | None = None) -> dict:
	"""Settings pushed to the agent, plus any storage rescans an administrator asked for.

	A request carries site *names* only. The agent matches them against the sites it
	discovered on its own disk, so nothing here can steer it to an arbitrary path.
	"""
	settings = get_settings()
	config = {
		"sample_interval": settings["sample_interval_seconds"],
		"storage_scan_interval": settings["storage_scan_interval_minutes"] * 60,
		"services_interval": settings["services_check_interval_seconds"],
		"http_timeout": settings["http_check_timeout_seconds"],
	}
	if server:
		config["http_checks_disabled"] = frappe.get_all(
			"Monitored Site", filters={"server": server, "availability_check_enabled": 0}, pluck="name", limit=500
		)
	if server:
		full = frappe.db.get_value("Server", server, "storage_scan_requested")
		sites = frappe.get_all(
			"Monitored Site", filters={"server": server, "refresh_requested": 1, "removed": 0}, pluck="name", limit=20
		)
		if full or sites:
			config["scan_request"] = {"full": bool(full), "sites": sites}
	return config
