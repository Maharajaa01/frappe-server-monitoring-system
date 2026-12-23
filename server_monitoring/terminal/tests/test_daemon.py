"""Terminal daemon tests that need no site and do not start Claude (`cat` stands in)."""

import base64
import tempfile
import time
import unittest
from pathlib import Path

from server_monitoring.terminal import daemon


class TestDaemon(unittest.TestCase):
	def setUp(self):
		self.tmp = tempfile.TemporaryDirectory()
		bench = Path(self.tmp.name)
		(bench / "apps" / "good_app").mkdir(parents=True)
		(bench / "outside").mkdir()
		(bench / "apps" / "link_app").symlink_to(bench / "outside")
		self.d = daemon.Daemon(bench)

	def tearDown(self):
		for s in self.d.sessions.values():
			s.kill()
		self.tmp.cleanup()

	def test_app_folder_must_be_a_real_app_folder(self):
		self.assertEqual(self.d.app_dir("good_app").name, "good_app")
		for bad in ("../outside", "good_app/..", "Good", "", None, "a" * 80, "link_app", "missing_app"):
			with self.assertRaises(ValueError, msg=bad):
				self.d.app_dir(bad)

	def test_unknown_requests_and_sessions_are_refused(self):
		with self.assertRaises(ValueError):
			self.d.handle({"op": "exec", "cmd": "id"})
		for sid in ("nope", "x" * 30, None, "../" * 10):
			with self.assertRaises(LookupError):
				self.d.handle({"op": "read", "session": sid})

	def test_output_is_kept_and_replayed_from_any_offset(self):
		s = daemon.Session("good_app", "claude", self.d.app_dir("good_app"), ["/bin/cat"], self.d.env(), 80, 24, "t")
		self.d.sessions[s.id] = s
		self.d.handle({"op": "write", "session": s.id, "data": "hello\r"})
		out, offset = b"", 0
		deadline = time.time() + 5
		while b"hello" not in out and time.time() < deadline:
			r = self.d.handle({"op": "read", "session": s.id, "offset": offset, "wait": 1})
			out += base64.b64decode(r["data"])
			offset = r["offset"]
		self.assertIn(b"hello", out)
		again = self.d.handle({"op": "read", "session": s.id, "offset": 0, "wait": 0})
		self.assertEqual(base64.b64decode(again["data"]), out)  # a reconnecting phone sees the same screen
		self.d.handle({"op": "close", "session": s.id})
		deadline = time.time() + 5
		while time.time() < deadline and not r.get("exited"):
			r = self.d.handle({"op": "read", "session": s.id, "offset": offset, "wait": 1})
			offset = r["offset"]
		self.assertTrue(r["exited"])

	def test_environment_does_not_leak_from_the_web_worker(self):
		import os

		os.environ["FRAPPE_SECRET_TEST"] = "x"
		os.environ["CLAUDE_CODE_SOMETHING"] = "x"
		try:
			env = self.d.env()
		finally:
			del os.environ["FRAPPE_SECRET_TEST"], os.environ["CLAUDE_CODE_SOMETHING"]
		self.assertNotIn("FRAPPE_SECRET_TEST", env)
		self.assertNotIn("CLAUDE_CODE_SOMETHING", env)
		self.assertEqual(env["TERM"], "xterm-256color")
