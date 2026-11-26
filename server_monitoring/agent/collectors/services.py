"""Service health: Redis, background jobs, MariaDB, per-site availability and backups.

Runs every couple of minutes in its own thread. Everything is a read:
Redis INFO / LLEN / ZCARD / HGET, SHOW GLOBAL STATUS, an HTTP GET of /api/method/ping,
a TLS handshake, and a directory listing of the backups folder.

Connection details come from the bench's own config files; no port or service name is
assumed. Job payloads and command lines are never read, so no business data or secrets
can end up in a report.
"""

import datetime
import http.client
import json
import os
import socket
import ssl
import time
from urllib.parse import urlparse

import psutil

from .storage import _read_json, discover_sites

REDIS_TIMEOUT = 3
BACKUP_LIST_LIMIT = 12
DB_STATUS = (
	"Threads_connected", "Threads_running", "Max_used_connections", "Slow_queries", "Questions", "Uptime",
	"Aborted_connects", "Innodb_buffer_pool_pages_total", "Innodb_buffer_pool_pages_free",
	"Innodb_buffer_pool_pages_dirty", "Innodb_row_lock_waits", "Innodb_deadlocks",
)  # fmt: skip
DB_VARIABLES = ("max_connections", "innodb_buffer_pool_size", "slow_query_log", "long_query_time", "version")


def _iso_to_epoch(value) -> int | None:
	try:
		return int(datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp())
	except (TypeError, ValueError):
		return None


# ------------------------------------------------------------------ Redis and RQ
def _redis_client(url: str):
	import redis

	return redis.Redis.from_url(url, socket_timeout=REDIS_TIMEOUT, socket_connect_timeout=REDIS_TIMEOUT, decode_responses=True)


def redis_instance(role: str, url: str | None) -> dict:
	"""INFO for one configured Redis. The URL may hold a password, so only host:port is reported."""
	result = {"role": role, "ok": False, "error": None}
	if not url:
		result["error"] = "not configured"
		return result
	parsed = urlparse(url)
	result["address"] = f"{parsed.hostname}:{parsed.port}" if parsed.hostname else "socket"
	try:
		info = _redis_client(url).info()
	except Exception as e:
		result["error"] = f"unreachable ({type(e).__name__})"
		return result
	result.update(
		ok=True,
		version=info.get("redis_version"),
		used_memory=info.get("used_memory"),
		max_memory=info.get("maxmemory") or None,  # 0 means "no limit"
		clients=info.get("connected_clients"),
		uptime=info.get("uptime_in_seconds"),
		ops_per_sec=info.get("instantaneous_ops_per_sec"),
		evicted_keys=info.get("evicted_keys"),
		last_save_ok=info.get("rdb_last_bgsave_status") == "ok",
	)
	return result


def background_jobs(queue_url: str | None) -> dict:
	"""Queue depth, failures and workers, read straight from RQ's Redis keys."""
	result = {"ok": False, "error": None, "queues": [], "workers": [], "long_running": []}
	if not queue_url:
		result["error"] = "redis_queue not configured"
		return result
	try:
		r = _redis_client(queue_url)
		now = time.time()
		for key in sorted(r.smembers("rq:queues")):
			name = key.split("rq:queue:", 1)[-1]
			result["queues"].append(
				{
					"name": name.rsplit(":", 1)[-1],  # drop the bench prefix
					"pending": r.llen(key),
					"started": r.zcard(f"rq:wip:{name}"),
					"failed": r.zcard(f"rq:failed:{name}"),
				}
			)
		for key in sorted(r.smembers("rq:workers")):
			w = r.hgetall(key)
			if not w:
				continue
			heartbeat = _iso_to_epoch(w.get("last_heartbeat"))
			worker = {
				"name": key.rsplit(":", 1)[-1][:12],
				"state": w.get("state") or "unknown",
				"queues": [q.rsplit(":", 1)[-1] for q in (w.get("queues") or "").split(",") if q],
				"pid": int(w["pid"]) if (w.get("pid") or "").isdigit() else None,
				"heartbeat_age": int(now - heartbeat) if heartbeat else None,
				"since": _iso_to_epoch(w.get("birth")),
			}
			result["workers"].append(worker)
			job_id = w.get("current_job")
			if job_id and worker["state"] == "busy":
				# Only timing and the queue are read. The job's arguments stay in Redis.
				started, origin = r.hmget(f"rq:job:{job_id}", "started_at", "origin")
				started = _iso_to_epoch(started)
				if started:
					result["long_running"].append(
						{
							"worker": worker["name"],
							"queue": (origin or "").rsplit(":", 1)[-1],
							# Frappe job ids start with the site name; that much is useful and harmless.
							"site": job_id.split("::", 1)[0] if "::" in job_id else None,
							"running_for": int(now - started),
						}
					)
		result["ok"] = True
	except Exception as e:
		result["error"] = f"unreachable ({type(e).__name__})"
	return result


def scheduler_process_running() -> bool:
	"""Is a `bench schedule` process alive? Command lines are inspected locally only."""
	for proc in psutil.process_iter(["cmdline"]):
		try:
			cmd = proc.info["cmdline"] or []
		except psutil.Error:
			continue
		if "schedule" in cmd and any("frappe" in part or part.endswith("bench") for part in cmd):
			return True
	return False


# ------------------------------------------------------------------ MariaDB
def _connect(conf: dict, common: dict):
	import pymysql

	name = conf["db_name"]
	kwargs = {"user": conf.get("db_user") or name, "password": conf.get("db_password") or "", "database": name,
		"connect_timeout": 5, "read_timeout": 15, "write_timeout": 15}  # fmt: skip
	socket_path = conf.get("db_socket") or common.get("db_socket")
	if socket_path:
		kwargs["unix_socket"] = socket_path
	else:
		kwargs["host"] = conf.get("db_host") or common.get("db_host") or "127.0.0.1"
		kwargs["port"] = int(conf.get("db_port") or common.get("db_port") or 3306)
	return pymysql.connect(**kwargs)


def site_database(conf: dict, common: dict, want_server_status: bool) -> tuple[dict, dict | None]:
	"""Connectivity + scheduler state for one site, and optionally server-wide status.

	SHOW GLOBAL STATUS/VARIABLES are readable by any account; no extra privilege is used.
	"""
	site = {"ok": False, "error": None, "connect_ms": None, "scheduler_enabled": None, "last_scheduler_run": None}
	server = None
	if (conf.get("db_type") or "mariadb") != "mariadb":
		site["error"] = "unsupported database type"
		return site, None
	started = time.monotonic()
	try:
		connection = _connect(conf, common)
	except Exception as e:
		site["error"] = f"connection failed ({type(e).__name__})"
		return site, None
	try:
		with connection.cursor() as cur:
			cur.execute("SET SESSION TRANSACTION READ ONLY")
			cur.execute("SELECT 1")
			site.update(ok=True, connect_ms=round((time.monotonic() - started) * 1000, 1))
			try:
				cur.execute("SELECT value FROM tabSingles WHERE doctype = 'System Settings' AND field = 'enable_scheduler'")
				row = cur.fetchone()
				site["scheduler_enabled"] = bool(row and str(row[0]) == "1") and not conf.get("pause_scheduler")
				cur.execute("SELECT UNIX_TIMESTAMP(MAX(last_execution)) FROM `tabScheduled Job Type` WHERE stopped = 0")
				row = cur.fetchone()
				site["last_scheduler_run"] = int(row[0]) if row and row[0] else None
			except Exception:
				pass  # an unusual schema should not fail the connectivity check
			if want_server_status:
				server = {}
				marks = ",".join(["%s"] * len(DB_STATUS))
				cur.execute(f"SHOW GLOBAL STATUS WHERE Variable_name IN ({marks})", DB_STATUS)
				server["status"] = {k: v for k, v in cur.fetchall()}
				marks = ",".join(["%s"] * len(DB_VARIABLES))
				cur.execute(f"SHOW GLOBAL VARIABLES WHERE Variable_name IN ({marks})", DB_VARIABLES)
				server["variables"] = {k: v for k, v in cur.fetchall()}
	except Exception as e:
		site.update(ok=False, error=f"query failed ({type(e).__name__})")
	finally:
		connection.close()
	return site, server


# ------------------------------------------------------------------ HTTP availability
def _cert_expiry(host: str, port: int, timeout: float) -> int | None:
	try:
		context = ssl.create_default_context()
		with socket.create_connection((host, port), timeout=timeout) as sock:
			with context.wrap_socket(sock, server_hostname=host) as tls:
				return int(ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"]))
	except Exception:
		return None


def check_site(site_name: str, conf: dict, timeout: float = 10) -> dict:
	"""GET /api/method/ping and classify the outcome.

	`failure` separates where it broke: "dns", "network" (no TCP/timeout), "tls"
	(certificate/handshake), or "application" (the server answered, but not with a
	healthy ping). A network failure and an application error are never conflated.
	"""
	base = conf.get("host_name") or f"https://{site_name}"
	parsed = urlparse(base if "://" in base else f"https://{base}")
	host, https = parsed.hostname or site_name, parsed.scheme != "http"
	port = parsed.port or (443 if https else 80)
	result = {"url": f"{'https' if https else 'http'}://{host}", "ok": False, "failure": None, "detail": None,
		"status": None, "response_ms": None, "dns_ms": None, "cert_expires": None}  # fmt: skip

	started = time.monotonic()
	try:
		socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
	except socket.gaierror:
		result.update(failure="dns", detail="host name did not resolve")
		return result
	result["dns_ms"] = round((time.monotonic() - started) * 1000, 1)

	connection = (
		http.client.HTTPSConnection(host, port, timeout=timeout, context=ssl.create_default_context())
		if https
		else http.client.HTTPConnection(host, port, timeout=timeout)
	)
	started = time.monotonic()
	try:
		connection.request("GET", "/api/method/ping", headers={"User-Agent": "server-monitor-agent", "Accept": "application/json"})
		response = connection.getresponse()
		body = response.read(2048)
		result["response_ms"] = round((time.monotonic() - started) * 1000, 1)
		result["status"] = response.status
		if response.status == 200 and b"pong" in body:
			result["ok"] = True
		else:
			result.update(failure="application", detail=f"HTTP {response.status}")
	except ssl.SSLCertVerificationError as e:
		result.update(failure="tls", detail=(e.verify_message or "certificate not valid")[:80])
	except ssl.SSLError:
		result.update(failure="tls", detail="TLS handshake failed")
	except (TimeoutError, socket.timeout):
		result.update(failure="network", detail=f"no response within {int(timeout)}s")
	except OSError as e:
		result.update(failure="network", detail=type(e).__name__)
	except http.client.HTTPException as e:
		result.update(failure="application", detail=type(e).__name__)
	finally:
		connection.close()
	if https and result["failure"] not in ("dns", "network"):
		result["cert_expires"] = _cert_expiry(host, port, timeout)
	return result


# ------------------------------------------------------------------ backups
def site_backups(site_path: str) -> dict:
	"""What is in private/backups, newest first. Files are listed, never opened or moved.

	A database backup counts as suspect when it is implausibly small or does not start
	with the gzip magic bytes (2 bytes are read from the newest one only).
	"""
	folder = os.path.join(site_path, "private", "backups")
	files = []
	try:
		for entry in os.scandir(folder):
			if not entry.is_file(follow_symlinks=False):
				continue
			name = entry.name
			kind = (
				"database" if "-database.sql" in name
				else "private files" if "-private-files.tar" in name
				else "public files" if "-files.tar" in name
				else "config" if name.endswith("site_config_backup.json")
				else "other"
			)  # fmt: skip
			stat = entry.stat(follow_symlinks=False)
			files.append({"name": name[:160], "kind": kind, "size": stat.st_size, "mtime": int(stat.st_mtime)})
	except OSError:
		return {"readable": False, "files": [], "count": 0, "total_size": 0}
	files.sort(key=lambda f: f["mtime"], reverse=True)
	databases = [f for f in files if f["kind"] == "database"]
	latest_files = next((f for f in files if f["kind"] in ("private files", "public files")), None)
	suspect = None
	if databases:
		newest = databases[0]
		if newest["size"] < 1024:
			suspect = "newest database backup is smaller than 1 KB"
		elif newest["name"].endswith(".gz"):
			try:
				with open(os.path.join(folder, newest["name"]), "rb") as f:
					if f.read(2) != b"\x1f\x8b":
						suspect = "newest database backup is not a valid gzip file"
			except OSError:
				suspect = "newest database backup could not be read"
	# Typical spacing between database backups, from the gaps actually observed.
	gaps = sorted(a["mtime"] - b["mtime"] for a, b in zip(databases, databases[1:]))
	return {
		"readable": True,
		"count": len(files),
		"total_size": sum(f["size"] for f in files),
		"latest_database": databases[0]["mtime"] if databases else None,
		"latest_database_size": databases[0]["size"] if databases else None,
		"latest_files": latest_files["mtime"] if latest_files else None,
		"interval": gaps[len(gaps) // 2] if gaps else None,
		"suspect": suspect,
		"files": files[:BACKUP_LIST_LIMIT],
	}


# ------------------------------------------------------------------ report
def collect(bench_path: str, skip_http: tuple | list = (), http_timeout: float = 10) -> dict:
	started = time.time()
	common = _read_json(os.path.join(bench_path, "sites", "common_site_config.json"))
	redis_urls = {"cache": common.get("redis_cache"), "queue": common.get("redis_queue")}
	instances, seen = [], {}
	for role, url in redis_urls.items():
		if url and url in seen:  # one server doing both jobs is reported once
			seen[url]["role"] += f" + {role}"
			continue
		instance = redis_instance(role, url)
		instances.append(instance)
		if url:
			seen[url] = instance

	sites, db_server = [], None
	for site in discover_sites(bench_path):
		db, server = site_database(site["conf"], common, want_server_status=db_server is None)
		db_server = db_server or server
		sites.append(
			{
				"name": site["name"],
				"http": None if site["name"] in skip_http else check_site(site["name"], site["conf"], http_timeout),
				"db": db,
				"maintenance_mode": bool(site["conf"].get("maintenance_mode")),
				"backups": site_backups(site["path"]),
			}
		)
	return {
		"ts": int(started),
		"duration": round(time.time() - started, 1),
		"redis": instances,
		"jobs": background_jobs(redis_urls["queue"]),
		"scheduler_running": scheduler_process_running(),
		"database": db_server,
		"sites": sites,
	}
