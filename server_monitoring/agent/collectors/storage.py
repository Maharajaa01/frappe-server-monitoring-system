"""Site discovery and storage analysis. Read-only.

Expensive by nature (it walks the bench), so it runs on its own slow schedule in a
background thread, never as part of the per-minute sample. Design points:

* One `du` traversal of the bench yields every figure (bench, apps, each site and its
  sub-folders). Nothing is walked twice, so nothing is counted twice, and du counts
  hard links once.
* du reports allocated blocks, i.e. what the files really occupy on disk.
* Database size is read from information_schema with the site's own credentials, which
  are read from site_config.json on this machine and never leave it.
* Paths are built only from names found on disk here. A name supplied by the central
  site is used solely to pick one of those discovered sites.
"""

import json
import os
import re
import shutil
import subprocess
import time

SITE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,253}$")
DU_TIMEOUT = 900
FIND_TIMEOUT = 300
LARGE_FILE_MIN = "+20M"
TOP_N = 25
SITE_PARTS = {
	"private_files": "private/files",
	"public_files": "public/files",
	"backups": "private/backups",
	"logs": "logs",
}


def default_bench_path() -> str:
	# <bench>/apps/server_monitoring/server_monitoring/agent/collectors/storage.py
	return os.path.abspath(os.path.join(os.path.dirname(__file__), *[os.pardir] * 5))


def _polite(cmd: list[str]) -> list[str]:
	"""Run at the lowest CPU and I/O priority so a scan never competes with the sites."""
	prefix = []
	if shutil.which("nice"):
		prefix += ["nice", "-n", "19"]
	if shutil.which("ionice"):
		prefix += ["ionice", "-c", "3"]
	return prefix + cmd


def _run(cmd: list[str], timeout: int) -> tuple[str, bool]:
	"""Returns (stdout, complete). du/find exit non-zero on unreadable entries but still
	print what they could read; that partial result is kept and flagged."""
	try:
		proc = subprocess.run(
			_polite(cmd), capture_output=True, text=True, timeout=timeout, errors="replace", check=False
		)
		return proc.stdout, proc.returncode == 0
	except subprocess.TimeoutExpired as e:
		out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
		return out, False
	except OSError:
		return "", False


def du_tree(path: str, depth: int) -> tuple[dict[str, int], bool]:
	"""{relative path: allocated bytes} for `path` ('' is the root) down to `depth`."""
	out, complete = _run(["du", "-x", "-B1", "-d", str(depth), "--", path], DU_TIMEOUT)
	sizes = {}
	for line in out.splitlines():
		size, _, name = line.partition("\t")
		if size.isdigit() and name:
			sizes[os.path.relpath(name, path) if name != path else ""] = int(size)
	return sizes, complete and "" in sizes


def du_single(path: str) -> int | None:
	"""Size of one directory, or None unless du could read all of it. A partial figure
	(e.g. a data directory owned by another user) would look valid and be wrong."""
	sizes, complete = du_tree(path, 0)
	return sizes.get("") if complete else None


def large_files(path: str) -> list[dict]:
	out, _ = _run(
		["find", path, "-xdev", "-type", "f", "-size", LARGE_FILE_MIN, "-printf", "%s\t%p\n"], FIND_TIMEOUT
	)
	rows = []
	for line in out.splitlines():
		size, _, name = line.partition("\t")
		if size.isdigit() and name:
			rows.append({"path": os.path.relpath(name, path), "size": int(size)})
	rows.sort(key=lambda r: r["size"], reverse=True)
	return rows


def _read_json(path: str) -> dict:
	try:
		with open(path) as f:
			data = json.load(f)
		return data if isinstance(data, dict) else {}
	except (OSError, ValueError):
		return {}


def discover_sites(bench_path: str) -> list[dict]:
	"""A site is a real directory under sites/ whose site_config.json names a database.
	That excludes assets/, logs and the common config files without a deny-list."""
	sites_dir = os.path.join(bench_path, "sites")
	sites = []
	try:
		entries = sorted(os.scandir(sites_dir), key=lambda e: e.name)
	except OSError:
		return sites
	for entry in entries:
		if not SITE_NAME_RE.match(entry.name) or entry.is_symlink() or not entry.is_dir():
			continue
		conf = _read_json(os.path.join(entry.path, "site_config.json"))
		if conf.get("db_name"):
			sites.append({"name": entry.name, "path": entry.path, "conf": conf})
	return sites


def _database(conf: dict, common: dict) -> dict:
	"""Logical size from information_schema plus, where readable, physical size on disk.

	Logical = data_length + index_length as InnoDB reports them (estimates, refreshed by
	the server's statistics). Physical = blocks the schema directory occupies, which also
	holds free space inside tablespaces. The two legitimately differ.
	"""
	result = {"ok": False, "error": None, "tables": None, "data": None, "index": None, "free": None, "physical": None, "apps": [], "top_tables": []}
	if (conf.get("db_type") or "mariadb") != "mariadb":
		result["error"] = "unsupported database type"
		return result
	try:
		import pymysql
	except ImportError:
		result["error"] = "pymysql not available to the agent"
		return result
	name = conf["db_name"]
	kwargs = {
		"user": conf.get("db_user") or name,
		"password": conf.get("db_password") or "",
		"database": name,
		"connect_timeout": 5,
		"read_timeout": 30,
		"write_timeout": 30,
	}
	socket_path = conf.get("db_socket") or common.get("db_socket")
	if socket_path:
		kwargs["unix_socket"] = socket_path
	else:
		kwargs["host"] = conf.get("db_host") or common.get("db_host") or "127.0.0.1"
		kwargs["port"] = int(conf.get("db_port") or common.get("db_port") or 3306)
	try:
		connection = pymysql.connect(**kwargs)
	except Exception as e:
		# Only the exception class: driver messages can echo connection details.
		result["error"] = f"connection failed ({type(e).__name__})"
		return result
	try:
		with connection.cursor() as cur:
			cur.execute("SET SESSION TRANSACTION READ ONLY")
			cur.execute(
				"SELECT COUNT(*), COALESCE(SUM(data_length),0), COALESCE(SUM(index_length),0), COALESCE(SUM(data_free),0)"
				" FROM information_schema.tables WHERE table_schema = %s AND table_type = 'BASE TABLE'",
				(name,),
			)
			tables, data, index, free = cur.fetchone()
			result.update(ok=True, tables=int(tables), data=int(data), index=int(index), free=int(free))
			try:
				cur.execute("SELECT app_name, app_version FROM `tabInstalled Application` ORDER BY idx")
				result["apps"] = [{"app": str(a)[:64], "version": str(v or "")[:32]} for a, v in cur.fetchall()]
			except Exception:
				pass  # not a fatal problem for storage figures
			# Largest tables: sizes are InnoDB's estimates; row counts are approximate.
			cur.execute(
				"SELECT table_name, table_rows, data_length, index_length, data_free FROM information_schema.tables"
				" WHERE table_schema = %s AND table_type = 'BASE TABLE'"
				" ORDER BY (data_length + index_length) DESC LIMIT 25",
				(name,),
			)
			result["top_tables"] = [
				{"name": str(t)[:64], "rows": int(r or 0), "data": int(d or 0), "index": int(i or 0), "free": int(f or 0)}
				for t, r, d, i, f in cur.fetchall()
			]
			cur.execute("SELECT @@datadir")
			datadir = cur.fetchone()[0]
		# The schema directory name is the database name, already validated by MariaDB.
		if datadir and re.fullmatch(r"[A-Za-z0-9_]+", name):
			result["physical"] = du_single(os.path.join(datadir, name))
	except Exception as e:
		result["error"] = f"query failed ({type(e).__name__})"
	finally:
		connection.close()
	return result


def _last_backup(site_path: str) -> dict:
	"""Newest database and files backups by modification time (names are not parsed)."""
	latest = {"database": None, "files": None, "count": 0}
	try:
		for entry in os.scandir(os.path.join(site_path, "private", "backups")):
			if not entry.is_file(follow_symlinks=False):
				continue
			latest["count"] += 1
			kind = "database" if "-database.sql" in entry.name else "files" if "files.tar" in entry.name or "files.tgz" in entry.name else None
			if kind:
				mtime = int(entry.stat(follow_symlinks=False).st_mtime)
				if not latest[kind] or mtime > latest[kind]:
					latest[kind] = mtime
	except OSError:
		pass
	return latest


def _site_report(site: dict, sizes: dict[str, int], files: list[dict], common: dict) -> dict:
	"""`sizes` is keyed relative to the site directory; `files` paths likewise."""
	total = sizes.get("")
	parts = {key: sizes.get(rel, 0) for key, rel in SITE_PARTS.items()}
	return {
		"name": site["name"],
		"db_name": site["conf"]["db_name"],
		"files": {"total": total, **parts, "other": max(0, total - sum(parts.values())) if total is not None else None},
		"db": _database(site["conf"], common),
		"backup": _last_backup(site["path"]),
		"largest_files": files[:10],
	}


def _leaf_folders(sizes: dict[str, int]) -> list[dict]:
	"""Deepest folders du reported, largest first. Listing parents too would just repeat
	the same bytes at every level."""
	parents = {os.path.dirname(p) for p in sizes if p}
	leaves = [{"path": p, "size": s} for p, s in sizes.items() if p and p not in parents]
	leaves.sort(key=lambda r: r["size"], reverse=True)
	return leaves[:TOP_N]


def _under(rows: dict | list, prefix: str):
	"""Re-key du sizes / file rows from bench-relative to `prefix`-relative."""
	if isinstance(rows, dict):
		return {("" if p == prefix else p[len(prefix) + 1 :]): s for p, s in rows.items() if p == prefix or p.startswith(prefix + "/")}
	return [{"path": r["path"][len(prefix) + 1 :], "size": r["size"]} for r in rows if r["path"].startswith(prefix + "/")]


def scan_all(bench_path: str) -> dict:
	"""Full scan: the bench, every site in it, and the system temp directory."""
	started = time.time()
	sizes, complete = du_tree(bench_path, 4)
	files = large_files(bench_path)
	common = _read_json(os.path.join(bench_path, "sites", "common_site_config.json"))
	sites = [
		_site_report(s, _under(sizes, f"sites/{s['name']}"), _under(files, f"sites/{s['name']}"), common)
		for s in discover_sites(bench_path)
	]
	top = sorted(({"name": p, "size": s} for p, s in sizes.items() if p and "/" not in p), key=lambda r: r["size"], reverse=True)
	apps = sorted(
		({"name": p[5:], "size": s} for p, s in sizes.items() if p.startswith("apps/") and p.count("/") == 1),
		key=lambda r: r["size"],
		reverse=True,
	)
	tmp_sizes, tmp_complete = du_tree("/tmp", 0)
	return {
		"kind": "full",
		"ts": int(started),
		"duration": round(time.time() - started, 1),
		"complete": complete,
		"bench": {
			"name": os.path.basename(bench_path.rstrip("/")),
			"total": sizes.get(""),
			"top": top,
			"apps": apps,
			"largest_files": files[:TOP_N],
			"largest_folders": _leaf_folders(sizes),
		},
		# Partial when other users' files under /tmp are unreadable to the agent.
		"tmp": {"size": tmp_sizes.get(""), "complete": tmp_complete},
		"sites": sites,
	}


def scan_site(bench_path: str, site_name: str) -> dict | None:
	"""Rescan one site. `site_name` only selects among sites discovered on disk."""
	site = next((s for s in discover_sites(bench_path) if s["name"] == site_name), None)
	if not site:
		return None
	started = time.time()
	sizes, complete = du_tree(site["path"], 2)
	common = _read_json(os.path.join(bench_path, "sites", "common_site_config.json"))
	report = _site_report(site, sizes, large_files(site["path"]), common)
	return {"kind": "site", "ts": int(started), "duration": round(time.time() - started, 1), "complete": complete, "sites": [report]}
