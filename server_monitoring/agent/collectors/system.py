"""Operating-system metrics via psutil. Read-only; no subprocesses, no recursive scans.

CPU percentages and I/O rates are averages over the time since the previous sample
(psutil's non-blocking mode), so a sample describes its whole interval rather than
one arbitrary second of it.
"""

import os
import platform
import socket
import time

import psutil

# Filesystems that are not real storage and would only add noise or double counting.
SKIP_FSTYPES = {"squashfs", "tmpfs", "devtmpfs", "overlay", "proc", "sysfs", "cgroup", "cgroup2", "efivarfs", "autofs", "iso9660"}
SKIP_NIC_PREFIXES = ("lo", "docker", "veth", "br-", "virbr")


def _rate(current, previous, elapsed):
	"""Per-second rate from two counter readings; None if unknown or the counter reset."""
	if previous is None or elapsed <= 0 or current < previous:
		return None
	return (current - previous) / elapsed


class SystemCollector:
	def __init__(self, top_n: int = 8):
		self.top_n = top_n
		self._prev_time = None
		self._prev_disk = None
		self._prev_net = None
		self._primed = False

	def _prime(self):
		"""psutil's first non-blocking CPU reading is meaningless; take a 1s baseline once."""
		psutil.cpu_percent(interval=None, percpu=True)
		for proc in psutil.process_iter():
			try:
				proc.cpu_percent(None)
			except psutil.Error:
				pass
		self._read_counters()
		time.sleep(1.0)
		self._primed = True

	def _read_counters(self):
		now = time.monotonic()
		disk = psutil.disk_io_counters()
		nics = psutil.net_io_counters(pernic=True)
		net_sent = sum(c.bytes_sent for n, c in nics.items() if not n.startswith(SKIP_NIC_PREFIXES))
		net_recv = sum(c.bytes_recv for n, c in nics.items() if not n.startswith(SKIP_NIC_PREFIXES))
		elapsed = (now - self._prev_time) if self._prev_time is not None else 0
		io = {"read_bps": None, "write_bps": None, "busy_percent": None}
		net = {"sent_bps": None, "recv_bps": None}
		if disk and self._prev_disk:
			io["read_bps"] = _rate(disk.read_bytes, self._prev_disk.read_bytes, elapsed)
			io["write_bps"] = _rate(disk.write_bytes, self._prev_disk.write_bytes, elapsed)
			busy = _rate(getattr(disk, "busy_time", 0), getattr(self._prev_disk, "busy_time", 0), elapsed)
			if busy is not None and hasattr(disk, "busy_time"):
				# busy_time is milliseconds summed over devices; cap for multi-disk hosts.
				io["busy_percent"] = min(100.0, busy / 10.0)
		if self._prev_net:
			net["sent_bps"] = _rate(net_sent, self._prev_net[0], elapsed)
			net["recv_bps"] = _rate(net_recv, self._prev_net[1], elapsed)
		self._prev_time, self._prev_disk, self._prev_net = now, disk, (net_sent, net_recv)
		return io, net

	def _disks(self):
		disks, seen = [], set()
		for part in psutil.disk_partitions(all=False):
			if part.fstype in SKIP_FSTYPES or part.device in seen or part.mountpoint.startswith("/snap"):
				continue
			try:
				usage = psutil.disk_usage(part.mountpoint)
			except OSError:
				continue
			seen.add(part.device)
			disks.append(
				{
					"mount": part.mountpoint,
					"device": part.device,
					"fstype": part.fstype,
					"total": usage.total,
					"used": usage.used,
					"free": usage.free,
					"percent": usage.percent,
				}
			)
		return disks

	def _processes(self):
		rows = []
		for proc in psutil.process_iter(["pid", "name", "username", "memory_info", "memory_percent"]):
			try:
				info = proc.info
				rows.append(
					{
						"pid": info["pid"],
						# Name only. Command lines are never collected: they can carry secrets.
						"name": (info["name"] or "?")[:64],
						"user": (info["username"] or "?")[:32],
						"cpu": round(proc.cpu_percent(None), 1),
						"rss": info["memory_info"].rss if info["memory_info"] else 0,
						"mem": round(info["memory_percent"] or 0.0, 1),
					}
				)
			except psutil.Error:
				continue
		by_cpu = sorted(rows, key=lambda r: r["cpu"], reverse=True)[: self.top_n]
		by_mem = sorted(rows, key=lambda r: r["rss"], reverse=True)[: self.top_n]
		return {"count": len(rows), "top_cpu": by_cpu, "top_mem": by_mem}

	def collect(self) -> dict:
		if not self._primed:
			self._prime()
		per_cpu = psutil.cpu_percent(interval=None, percpu=True)
		io, net = self._read_counters()
		memory = psutil.virtual_memory()
		swap = psutil.swap_memory()
		boot = psutil.boot_time()
		now = time.time()
		return {
			"ts": int(now),
			"cpu": {
				"percent": round(sum(per_cpu) / len(per_cpu), 1) if per_cpu else None,
				"per_cpu": [round(v, 1) for v in per_cpu],
				"load": [round(v, 2) for v in os.getloadavg()],
			},
			"memory": {
				"total": memory.total,
				"available": memory.available,
				# "used" as free(1) reports it: total minus what is available to applications.
				"used": memory.total - memory.available,
				"percent": memory.percent,
			},
			"swap": {"total": swap.total, "used": swap.used, "percent": swap.percent},
			"disks": self._disks(),
			"disk_io": io,
			"network": net,
			"uptime": int(now - boot),
			"boot_time": int(boot),
			"processes": self._processes(),
		}


def _primary_ip():
	"""Address of the default-route interface. connect() on UDP sends no packet."""
	s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
	try:
		s.connect(("192.0.2.1", 9))
		return s.getsockname()[0]
	except OSError:
		return None
	finally:
		s.close()


def _cpu_model():
	try:
		with open("/proc/cpuinfo") as f:
			for line in f:
				if line.lower().startswith("model name"):
					return line.split(":", 1)[1].strip()
	except OSError:
		pass
	return platform.processor() or None


def host_info() -> dict:
	"""Slow-changing facts about the machine, sent with every report (they are tiny)."""
	try:
		os_release = platform.freedesktop_os_release()
	except OSError:
		os_release = {}
	try:
		root_total = psutil.disk_usage("/").total
	except OSError:
		root_total = None
	return {
		"hostname": socket.gethostname(),
		"ip_address": _primary_ip(),
		"operating_system": os_release.get("NAME") or platform.system(),
		"os_version": os_release.get("VERSION") or platform.release(),
		"kernel": platform.release(),
		"cpu_model": _cpu_model(),
		"cpu_cores": psutil.cpu_count(logical=True),
		"total_ram": psutil.virtual_memory().total,
		"total_disk": root_total,
	}
