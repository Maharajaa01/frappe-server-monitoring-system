"""Agent-side tests. No Frappe site needed:

    cd apps/server_monitoring && ../../env/bin/python -m unittest server_monitoring.agent.tests.test_agent -v
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

from server_monitoring.agent import config, signing
from server_monitoring.agent.collectors.system import SystemCollector, _rate, host_info
from server_monitoring.agent.spool import Spool

SECRET = "s" * 48
BASE = {"url": "https://monitor.example.com", "agent_id": "abc123def4", "secret": SECRET}


class TestSigning(unittest.TestCase):
	def test_round_trip(self):
		sig = signing.sign(SECRET, "abc123def4", 1700000000, "n" * 24, b'{"a":1}')
		self.assertRegex(sig, signing.SIGNATURE_RE)
		self.assertTrue(signing.verify(SECRET, "abc123def4", 1700000000, "n" * 24, b'{"a":1}', sig))

	def test_any_changed_part_fails(self):
		args = [SECRET, "abc123def4", 1700000000, "n" * 24, b'{"a":1}']
		sig = signing.sign(*args)
		for index, other in enumerate(["x" * 48, "zzz999zzz9", 1700000001, "m" * 24, b'{"a":2}']):
			changed = list(args)
			changed[index] = other
			self.assertFalse(signing.verify(*changed, sig), f"part {index} was not covered by the signature")
		self.assertFalse(signing.verify(*args, ""))


class TestConfig(unittest.TestCase):
	def test_https_required_off_loopback(self):
		with self.assertRaises(config.ConfigError):
			config.validate({**BASE, "url": "http://monitor.example.com"})
		self.assertEqual(config.validate({**BASE, "url": "http://127.0.0.1:8000"}).url, "http://127.0.0.1:8000")

	def test_rejects_bad_values(self):
		for bad in ({"secret": "short"}, {"agent_id": "../../etc"}, {"url": "ftp://x"}, {"url": ""}):
			with self.assertRaises(config.ConfigError):
				config.validate({**BASE, **bad})

	def test_interval_is_clamped(self):
		self.assertEqual(config.validate({**BASE, "sample_interval": 1}).sample_interval, config.MIN_INTERVAL)
		self.assertEqual(config.clamp_interval("nonsense"), 60)

	def test_secret_not_in_repr(self):
		self.assertNotIn(SECRET, repr(config.validate(BASE)))

	def test_world_readable_config_refused(self):
		with tempfile.TemporaryDirectory() as d:
			path = os.path.join(d, "agent.json")
			with open(path, "w") as f:
				json.dump(BASE, f)
			os.chmod(path, 0o644)
			with self.assertRaises(config.ConfigError):
				config.load(path)
			os.chmod(path, 0o600)
			self.assertEqual(config.load(path).agent_id, BASE["agent_id"])


class TestSpool(unittest.TestCase):
	def setUp(self):
		self.dir = tempfile.mkdtemp()
		self.spool = Spool(os.path.join(self.dir, "s", "spool.db"), max_rows=5)

	def tearDown(self):
		self.spool.close()
		shutil.rmtree(self.dir)

	def test_fifo_and_delete(self):
		for i in range(3):
			self.spool.add(str(i))
		rows = self.spool.peek(2)
		self.assertEqual([p for _, p in rows], ["0", "1"])
		self.spool.delete([i for i, _ in rows])
		self.assertEqual([p for _, p in self.spool.peek(10)], ["2"])

	def test_bounded_drops_oldest(self):
		for i in range(12):
			self.spool.add(str(i))
		self.assertEqual([p for _, p in self.spool.peek(100)], ["7", "8", "9", "10", "11"])

	def test_survives_restart(self):
		self.spool.add("kept")
		path = os.path.join(self.dir, "s", "spool.db")
		self.spool.close()
		self.spool = Spool(path, max_rows=5)
		self.assertEqual(self.spool.count(), 1)
		self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")


class TestCollector(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.sample = SystemCollector(top_n=5).collect()

	def test_rate_handles_counter_reset(self):
		self.assertEqual(_rate(300, 100, 10), 20)
		self.assertIsNone(_rate(50, 100, 10))
		self.assertIsNone(_rate(50, None, 10))

	def test_shape_and_ranges(self):
		s = self.sample
		self.assertTrue(0 <= s["cpu"]["percent"] <= 100)
		self.assertEqual(len(s["cpu"]["per_cpu"]), host_info()["cpu_cores"])
		self.assertEqual(s["memory"]["used"], s["memory"]["total"] - s["memory"]["available"])
		self.assertLessEqual(len(s["processes"]["top_cpu"]), 5)
		self.assertTrue(any(d["mount"] == "/" for d in s["disks"]))
		json.dumps(s)  # must be serialisable as-is

	def test_no_command_lines_collected(self):
		for row in self.sample["processes"]["top_cpu"] + self.sample["processes"]["top_mem"]:
			self.assertEqual(set(row), {"pid", "name", "user", "cpu", "rss", "mem"})

	def test_root_disk_matches_df(self):
		out = subprocess.run(["df", "-B1", "--output=size,used,avail", "/"], capture_output=True, text=True, check=True)
		size, used, avail = (int(v) for v in out.stdout.splitlines()[1].split())
		root = next(d for d in self.sample["disks"] if d["mount"] == "/")
		self.assertEqual(root["total"], size)
		# used/free move while the test runs; allow 64 MiB of drift.
		self.assertAlmostEqual(root["used"], used, delta=64 * 2**20)
		self.assertAlmostEqual(root["free"], avail, delta=64 * 2**20)

	def test_memory_matches_proc_meminfo(self):
		with open("/proc/meminfo") as f:
			meminfo = {line.split(":")[0]: int(line.split()[1]) * 1024 for line in f}
		self.assertEqual(self.sample["memory"]["total"], meminfo["MemTotal"])
		self.assertAlmostEqual(self.sample["memory"]["available"], meminfo["MemAvailable"], delta=256 * 2**20)
		self.assertEqual(self.sample["swap"]["total"], meminfo["SwapTotal"])


class TestStorage(unittest.TestCase):
	"""Builds a throwaway bench layout; never touches the real one."""

	def setUp(self):
		self.bench = tempfile.mkdtemp()
		sites = os.path.join(self.bench, "sites")
		for folder in ("good.example.com/private/files", "good.example.com/private/backups", "good.example.com/public/files",
				"good.example.com/logs", "assets/frappe", "no-config.example.com", "apps/someapp"):  # fmt: skip
			os.makedirs(os.path.join(self.bench if folder.startswith("apps") else sites, folder))
		with open(os.path.join(sites, "good.example.com", "site_config.json"), "w") as f:
			json.dump({"db_name": "_x", "db_password": "hunter2-not-real", "db_type": "postgres"}, f)
		with open(os.path.join(sites, "common_site_config.json"), "w") as f:
			json.dump({}, f)
		with open(os.path.join(sites, "assets", "site_config.json"), "w") as f:
			f.write("not json")
		os.symlink(os.path.join(sites, "good.example.com"), os.path.join(sites, "link.example.com"))
		for rel, size in (("private/files/a.bin", 300_000), ("public/files/b.bin", 100_000), ("private/backups/20260101_000000-x-database.sql.gz", 50_000)):
			with open(os.path.join(sites, "good.example.com", rel), "wb") as f:
				f.write(os.urandom(size))

	def tearDown(self):
		shutil.rmtree(self.bench)

	def test_discovery_only_real_sites(self):
		from server_monitoring.agent.collectors import storage

		# assets/ (no valid config), a folder without config and a symlink are all ignored
		self.assertEqual([s["name"] for s in storage.discover_sites(self.bench)], ["good.example.com"])

	def test_sizes_match_du_and_never_leak_password(self):
		from server_monitoring.agent.collectors import storage

		report = storage.scan_all(self.bench)
		site = report["sites"][0]
		expected = int(subprocess.run(["du", "-sxB1", os.path.join(self.bench, "sites", "good.example.com")], capture_output=True, text=True).stdout.split()[0])
		files = site["files"]
		self.assertEqual(files["total"], expected)
		self.assertEqual(files["total"], files["private_files"] + files["public_files"] + files["backups"] + files["logs"] + files["other"])
		self.assertGreaterEqual(files["private_files"], 300_000)
		self.assertIsNotNone(site["backup"]["database"])
		self.assertFalse(site["db"]["ok"])  # postgres is reported as unsupported, not guessed
		self.assertIsNone(site["db"]["data"])
		self.assertNotIn("hunter2", json.dumps(report))
		self.assertEqual([a["name"] for a in report["bench"]["apps"]], ["someapp"])

	def test_site_name_cannot_escape_the_bench(self):
		from server_monitoring.agent.collectors import storage

		for name in ("../../etc", "assets", "link.example.com", "good.example.com/../..", ""):
			self.assertIsNone(storage.scan_site(self.bench, name))
		self.assertEqual(storage.scan_site(self.bench, "good.example.com")["sites"][0]["name"], "good.example.com")

	def test_unreadable_directory_is_unknown_not_a_number(self):
		from server_monitoring.agent.collectors import storage

		locked = os.path.join(self.bench, "locked")
		os.makedirs(os.path.join(locked, "inner"))
		os.chmod(locked, 0o000)
		try:
			self.assertIsNone(storage.du_single(locked))
		finally:
			os.chmod(locked, 0o700)


class TestServices(unittest.TestCase):
	def test_failure_classification(self):
		from server_monitoring.agent.collectors import services

		# .invalid never resolves (RFC 2606); port 9 on loopback refuses connections.
		self.assertEqual(services.check_site("no-such-host.invalid", {}, timeout=3)["failure"], "dns")
		refused = services.check_site("x", {"host_name": "http://127.0.0.1:9"}, timeout=3)
		self.assertEqual(refused["failure"], "network")
		self.assertFalse(refused["ok"])
		self.assertIsNone(refused["response_ms"])  # no response is not a response time of zero

	def test_application_error_is_not_a_network_failure(self):
		import http.server
		import threading

		from server_monitoring.agent.collectors import services

		class Handler(http.server.BaseHTTPRequestHandler):
			def do_GET(self):
				ok = self.server.healthy
				self.send_response(200 if ok else 503)
				self.end_headers()
				self.wfile.write(b'{"message":"pong"}' if ok else b"maintenance")

			def log_message(self, *args):
				pass

		server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
		threading.Thread(target=server.serve_forever, daemon=True).start()
		try:
			conf = {"host_name": f"http://127.0.0.1:{server.server_address[1]}"}
			server.healthy = True
			good = services.check_site("x", conf, timeout=3)
			self.assertTrue(good["ok"])
			self.assertEqual(good["status"], 200)
			self.assertGreater(good["response_ms"], 0)
			server.healthy = False
			bad = services.check_site("x", conf, timeout=3)
			self.assertEqual((bad["ok"], bad["failure"], bad["status"]), (False, "application", 503))
		finally:
			server.shutdown()

	def test_backups_listing(self):
		import gzip

		from server_monitoring.agent.collectors import services

		with tempfile.TemporaryDirectory() as site:
			self.assertFalse(services.site_backups(site)["readable"])  # no backups folder at all
			folder = os.path.join(site, "private", "backups")
			os.makedirs(folder)
			empty = services.site_backups(site)
			self.assertEqual((empty["count"], empty["latest_database"]), (0, None))
			for i, hours in enumerate((12, 6, 0)):
				path = os.path.join(folder, f"2026010{i}_000000-x-database.sql.gz")
				with gzip.open(path, "wb") as f:
					f.write(os.urandom(4000))
				stamp = 1_800_000_000 - hours * 3600
				os.utime(path, (stamp, stamp))
			with open(os.path.join(folder, "20260102_000000-x-site_config_backup.json"), "w") as f:
				f.write('{"db_password": "hunter2-not-real"}')
			result = services.site_backups(site)
			self.assertEqual(result["latest_database"], 1_800_000_000)
			self.assertEqual(result["interval"], 6 * 3600)
			self.assertIsNone(result["suspect"])
			self.assertIsNone(result["latest_files"])
			self.assertNotIn("hunter2", json.dumps(result))  # files are listed, never read into the report
			# a truncated newest backup is flagged
			with open(os.path.join(folder, "20260109_000000-x-database.sql.gz"), "wb") as f:
				f.write(b"not gzip at all, but long enough" * 100)
			os.utime(os.path.join(folder, "20260109_000000-x-database.sql.gz"), (1_800_000_100, 1_800_000_100))
			self.assertIn("gzip", services.site_backups(site)["suspect"])

	def test_redis_down_is_reported_not_raised(self):
		from server_monitoring.agent.collectors import services

		down = services.redis_instance("cache", "redis://:s3cret-not-real@127.0.0.1:9")
		self.assertFalse(down["ok"])
		self.assertNotIn("s3cret", json.dumps(down))  # a password in the URL never reaches the report
		self.assertFalse(services.background_jobs("redis://127.0.0.1:9")["ok"])
		self.assertEqual(services.redis_instance("cache", None)["error"], "not configured")


class TestActions(unittest.TestCase):
	def test_only_listed_actions_and_real_sites(self):
		from server_monitoring.agent import actions

		with tempfile.TemporaryDirectory() as bench:
			os.makedirs(os.path.join(bench, "sites", "good.example.com"))
			with open(os.path.join(bench, "sites", "good.example.com", "site_config.json"), "w") as f:
				json.dump({"db_name": "_x"}, f)
			for action in ("rm", "clear-cache; reboot", "", None, "restart"):
				self.assertEqual(actions.execute(bench, action, "good.example.com"), (False, "unknown action"))
			for site in ("../../etc", "nope.example.com", "good.example.com; reboot", "", None):
				ok, detail = actions.execute(bench, "clear_cache", site)
				self.assertFalse(ok, site)
			# nothing that looks like a web server belongs to this empty bench
			self.assertEqual(actions.restart_web(bench, "good.example.com"), (False, "no web server process found"))

	def test_actions_are_off_unless_the_config_says_true(self):
		self.assertFalse(config.validate(BASE).allow_actions)
		self.assertFalse(config.validate({**BASE, "allow_actions": "yes"}).allow_actions)  # only a literal true
		self.assertFalse(config.validate({**BASE, "allow_actions": 1}).allow_actions)
		self.assertTrue(config.validate({**BASE, "allow_actions": True}).allow_actions)

	def test_restart_replaces_workers_and_keeps_serving(self):
		"""Against a throwaway gunicorn with a trivial app, never the bench's own web server."""
		import sys
		import time
		import urllib.request
		from unittest import mock

		import psutil

		from server_monitoring.agent import actions

		gunicorn = os.path.join(os.path.dirname(sys.executable), "gunicorn")
		if not os.path.exists(gunicorn):
			self.skipTest("gunicorn not available")
		with tempfile.TemporaryDirectory() as work:
			with open(os.path.join(work, "tinyapp.py"), "w") as f:
				f.write("def app(environ, start_response):\n\tstart_response('200 OK', [('Content-Type', 'text/plain')])\n\treturn [b'ok']\n")
			sock = os.path.join(work, "s.sock")
			server = subprocess.Popen([gunicorn, "-b", f"unix:{sock}", "-w", "2", "tinyapp:app"], cwd=work, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
			try:
				master = psutil.Process(server.pid)
				for _ in range(50):
					if len(master.children()) == 2:
						break
					time.sleep(0.1)
				before = {c.pid for c in master.children()}
				self.assertEqual(len(before), 2)
				with mock.patch.object(actions, "_web_masters", return_value=[master]):
					ok, detail = actions.restart_web(work, "x")
				self.assertTrue(ok, detail)
				after = {c.pid for c in master.children()}
				self.assertEqual(len(after), 2)
				self.assertFalse(before & after)  # every worker is new
				self.assertTrue(master.is_running())  # the master itself was not killed
				with mock.patch.object(actions, "_web_masters", return_value=[master, master]):
					self.assertFalse(actions.restart_web(work, "x")[0])  # ambiguous: touch nothing
			finally:
				server.terminate()
				server.wait(10)


if __name__ == "__main__":
	unittest.main()
