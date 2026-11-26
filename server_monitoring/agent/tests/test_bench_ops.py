"""Bench operations (new site, get app, install app): input checks, switches, secrets.

Nothing here touches the real bench's sites, apps or database. The dependency check runs
`uv pip install --dry-run` against the bench's environment, which reads and never writes.
Run: ../../env/bin/python -m unittest server_monitoring.agent.tests.test_bench_ops
"""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace

from server_monitoring.agent import bench_ops, config
from server_monitoring.agent.bench_ops import Log, OpError

REAL_BENCH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", ".."))
CFG = dict(url="https://example.com", agent_id="abcdefghij", secret="x" * 40)


def cfg(**kw):
	values = {"allow_bench_changes": True, "db_root_password": "rootpw-Secret-123", "github_owners": ["frappe", "My-Org"]}
	values.update(kw)
	return SimpleNamespace(**values)


def make_bench(root, apps=("frappe", "erpnext"), sites=("one.example.com",)):
	os.makedirs(os.path.join(root, "sites"))
	os.makedirs(os.path.join(root, "logs"))
	with open(os.path.join(root, "sites", "apps.txt"), "w") as f:
		f.write("\n".join(apps))
	with open(os.path.join(root, "sites", "common_site_config.json"), "w") as f:
		json.dump({}, f)
	for app in apps:
		os.makedirs(os.path.join(root, "apps", app, app))
		with open(os.path.join(root, "apps", app, app, "__init__.py"), "w") as f:
			f.write('__version__ = "15.1.0"\n')
		os.makedirs(os.path.join(root, "apps", app, ".git"))
		with open(os.path.join(root, "apps", app, ".git", "HEAD"), "w") as f:
			f.write("ref: refs/heads/version-15\n")
	for site in sites:
		os.makedirs(os.path.join(root, "sites", site))
		with open(os.path.join(root, "sites", site, "site_config.json"), "w") as f:
			json.dump({"db_name": "x"}, f)


class TestInputs(unittest.TestCase):
	def test_github_urls(self):
		self.assertEqual(bench_ops.parse_github_url("https://github.com/frappe/hrms"), ("frappe", "hrms", "https://github.com/frappe/hrms"))
		self.assertEqual(bench_ops.parse_github_url("https://github.com/frappe/hrms.git/"), ("frappe", "hrms", "https://github.com/frappe/hrms"))
		self.assertEqual(bench_ops.parse_github_url("git@github.com:My-Org/private_app.git"), ("My-Org", "private_app", "git@github.com:My-Org/private_app.git"))
		for bad in ["https://gitlab.com/a/b", "http://github.com/a/b", "https://github.com/a/b/tree/main", "https://github.com/a/b;rm -rf ~",
				"https://github.com/-x/b", "https://github.com/a/..", "file:///etc", "https://github.com/a/b --upload-pack=x", None, 5,
				"https://user:token@github.com/a/b", "ext::sh -c id"]:  # fmt: skip
			with self.assertRaises(OpError, msg=repr(bad)):
				bench_ops.parse_github_url(bad)

	def test_owner_allowlist_is_case_insensitive_and_exact(self):
		self.assertTrue(bench_ops.owner_allowed("my-org", ["My-Org"]))
		self.assertFalse(bench_ops.owner_allowed("my-org2", ["My-Org"]))
		self.assertFalse(bench_ops.owner_allowed("frappe", None))

	def test_branch_and_site_patterns(self):
		for good in ["version-15", "main", "release/v1.2", "v15.3.0"]:
			self.assertTrue(bench_ops.BRANCH_RE.match(good), good)
		for bad in ["-upload-pack", "a..b", "a//b", "a b", "a;b", "x/", "x.", "", "a" * 101]:
			self.assertFalse(bench_ops.BRANCH_RE.match(bad), bad)
		for good in ["erp.example.com", "a-b.c-d.example.in", "x1.io"]:
			self.assertTrue(bench_ops.SITE_RE.match(good), good)
		for bad in ["localhost", "Erp.example.com", "-a.example.com", "a.example.com.", "../x.com", "a_b.example.com", "a.b/c.com", "a.example.123"]:
			self.assertFalse(bench_ops.SITE_RE.match(bad), bad)


class TestConfigSwitches(unittest.TestCase):
	def test_bench_changes_need_both_literal_switches(self):
		self.assertFalse(config.validate(dict(CFG)).allow_bench_changes)
		self.assertFalse(config.validate(dict(CFG, allow_bench_changes=True)).allow_bench_changes)  # actions off
		self.assertFalse(config.validate(dict(CFG, allow_actions=True, allow_bench_changes="true")).allow_bench_changes)
		self.assertTrue(config.validate(dict(CFG, allow_actions=True, allow_bench_changes=True)).allow_bench_changes)

	def test_password_and_owner_types(self):
		with self.assertRaises(config.ConfigError):
			config.validate(dict(CFG, db_root_password=""))
		with self.assertRaises(config.ConfigError):
			config.validate(dict(CFG, github_owners="frappe"))
		c = config.validate(dict(CFG, db_root_password="pw-very-secret"))
		self.assertNotIn("pw-very-secret", repr(c))

	def test_disabled_agent_refuses_everything(self):
		log = Log()
		ok, detail = bench_ops.execute(cfg(allow_bench_changes=False), REAL_BENCH, "/tmp", "new_site", {"site": "a.example.com"}, log)
		self.assertFalse(ok)
		self.assertIn("switched off", detail)
		self.assertFalse(bench_ops.execute(cfg(), REAL_BENCH, "/tmp", "drop_site", {}, log)[0])

	def test_info_never_contains_the_password(self):
		with tempfile.TemporaryDirectory() as root:
			make_bench(root)
			info = bench_ops.info(cfg(github_owners=["frappe", "bad owner!"]), root)
			self.assertNotIn("rootpw-Secret-123", json.dumps(info))
			self.assertEqual(info["github_owners"], ["frappe"])
			self.assertTrue(info["site_creation"])
			self.assertEqual(info["apps"][1], {"name": "erpnext", "branch": "version-15", "version": "15.1.0"})
			self.assertFalse(bench_ops.info(cfg(db_root_password=None), root)["site_creation"])
			self.assertEqual(bench_ops.info(cfg(allow_bench_changes=False), root)["github_owners"], [])


class TestLogAndRun(unittest.TestCase):
	def test_secrets_and_escape_codes_are_removed(self):
		log = Log(secrets=["hunter22"])
		log.add("\x1b[32mpassword is hunter22\x1b[0m\rprogress 50%\rprogress 100%\n")
		self.assertEqual(log.lines, ["password is ********", "progress 50%", "progress 100%"])

	def test_streamed_pieces_are_joined_into_whole_lines(self):
		log = Log(secrets=["hunter22"])
		for piece in [" -", " requ", "ests==2.33", ".1\n + requests", "==2.34.2\npass: hun", "ter22\nlast without newline"]:
			log.feed(piece)
		log.flush()
		self.assertEqual(log.lines, [" - requests==2.33.1", " + requests==2.34.2", "pass: ********", "last without newline"])

	def test_log_keeps_only_the_tail(self):
		log = Log(max_lines=3)
		for i in range(10):
			log.add(f"line {i}")
		self.assertEqual(log.lines, ["line 7", "line 8", "line 9"])

	def test_run_streams_reads_stdin_and_times_out(self):
		log = Log()
		code = bench_ops.run([sys.executable, "-c", "import sys; print(sys.stdin.read().upper())"], log, "/tmp", 30, dict(os.environ), "hello")
		self.assertEqual(code, 0)
		self.assertIn("HELLO", log.lines)
		# stdin text is never written into the log's command line
		self.assertNotIn("hello", log.lines[0])
		started = time.time()
		with self.assertRaises(OpError):
			bench_ops.run(["sleep", "30"], Log(), "/tmp", 1, dict(os.environ))
		self.assertLess(time.time() - started, 15)


class TestOperationsRefuse(unittest.TestCase):
	def setUp(self):
		self.root = tempfile.mkdtemp()
		make_bench(self.root)

	def tearDown(self):
		shutil.rmtree(self.root)

	def refuse(self, operation, params, needle, c=None):
		log = Log()
		ok, detail = bench_ops.execute(c or cfg(), self.root, self.root, operation, params, log)
		self.assertFalse(ok, detail)
		self.assertIn(needle, detail)
		return log

	def test_new_site_refusals(self):
		self.refuse("new_site", {"site": "Bad Name", "admin_password": "12345678"}, "not a valid site name")
		self.refuse("new_site", {"site": "one.example.com", "admin_password": "12345678"}, "already exists")
		self.refuse("new_site", {"site": "two.example.com", "admin_password": "short"}, "password")
		self.refuse("new_site", {"site": "two.example.com", "admin_password": "12345678", "apps": ["hrms"]}, "not on this bench")
		self.refuse("new_site", {"site": "two.example.com", "admin_password": "12345678"}, "db_root_password", cfg(db_root_password=None))
		self.assertFalse(os.path.exists(os.path.join(self.root, "sites", "two.example.com")))

	def test_get_app_refusals(self):
		self.refuse("get_app", {"repo": "https://github.com/stranger/app", "branch": "main"}, "not in this agent's github_owners")
		self.refuse("get_app", {"repo": "https://github.com/frappe/hrms", "branch": "--upload-pack=x"}, "branch")
		self.refuse("get_app", {"repo": "https://github.com/frappe/erpnext", "branch": "version-15"}, "already exists")
		self.refuse("get_app", {"repo": "https://gitlab.com/frappe/hrms", "branch": "main"}, "github.com")

	def test_install_app_refusals(self):
		self.refuse("install_app", {"site": "../one.example.com", "app": "erpnext"}, "not a site")
		self.refuse("install_app", {"site": "one.example.com", "app": "hrms"}, "not an app")
		self.refuse("install_app", {"site": "one.example.com", "app": "frappe"}, "not an app")

	def test_new_site_failure_never_logs_passwords(self):
		"""Runs the real helper against a throwaway bench whose database login must fail."""
		python = os.path.join(REAL_BENCH, "env", "bin", "python")
		if not os.path.exists(python):
			self.skipTest("no bench environment")
		# The whole env, so the interpreter still finds its pyvenv.cfg and frappe.
		os.symlink(os.path.join(REAL_BENCH, "env"), os.path.join(self.root, "env"))
		# Point at a port nothing listens on: the helper must fail at the login, not touch MariaDB.
		with open(os.path.join(self.root, "sites", "common_site_config.json"), "w") as f:
			json.dump({"db_host": "127.0.0.1", "db_port": 1}, f)
		log = Log()
		ok, detail = bench_ops.execute(cfg(), self.root, self.root, "new_site", {"site": "two.example.com", "admin_password": "Admin-Pass-987"}, log)
		self.assertFalse(ok)
		self.assertIn("site creation failed", detail)
		text = log.text()
		self.assertNotIn("rootpw-Secret-123", text)
		self.assertNotIn("Admin-Pass-987", text)
		self.assertIn("helpers/new_site.py", text)
		self.assertNotIn("ModuleNotFoundError", text)
		self.assertRegex(text, r"OperationalError|Can't connect|Connection refused")  # failed at the database login


class TestDependencyCheck(unittest.TestCase):
	"""Dry runs against the real bench environment: nothing is installed."""

	def setUp(self):
		if not os.path.exists(os.path.join(REAL_BENCH, "env", "bin", "python")) or not shutil.which("uv", path=bench_ops._env(REAL_BENCH)["PATH"]):
			self.skipTest("needs the bench environment and uv")
		self.app = tempfile.mkdtemp()

	def tearDown(self):
		shutil.rmtree(self.app, ignore_errors=True)

	def write_app(self, deps):
		with open(os.path.join(self.app, "pyproject.toml"), "w") as f:
			f.write(f'[project]\nname = "sm_probe_app"\nversion = "0.0.1"\ndependencies = {json.dumps(deps)}\n'
				'[build-system]\nrequires = ["flit_core >=3.4,<4"]\nbuild-backend = "flit_core.buildapi"\n')  # fmt: skip
		os.makedirs(os.path.join(self.app, "sm_probe_app"), exist_ok=True)
		with open(os.path.join(self.app, "sm_probe_app", "__init__.py"), "w") as f:
			f.write('"""probe"""\n__version__ = "0.0.1"\n')

	def test_app_that_would_downgrade_a_shared_package_is_refused(self):
		from importlib.metadata import version

		self.write_app([f"requests!={version('requests')}"])
		with self.assertRaises(OpError) as caught:
			bench_ops._check_dependencies(REAL_BENCH, self.app, "sm_probe_app", Log(), bench_ops._env(REAL_BENCH))
		self.assertIn("requests==", str(caught.exception))

	def test_app_with_satisfied_dependencies_passes(self):
		self.write_app(["requests"])
		log = Log()
		bench_ops._check_dependencies(REAL_BENCH, self.app, "sm_probe_app", log, bench_ops._env(REAL_BENCH))
		self.assertIn("Dependency check passed", log.text())


if __name__ == "__main__":
	unittest.main()
