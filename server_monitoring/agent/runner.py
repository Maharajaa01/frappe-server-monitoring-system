"""Agent main loop: sample on a fixed cadence, spool, deliver with backoff."""

import fcntl
import json
import logging
import os
import random
import signal
import threading
import time

from . import AGENT_VERSION, actions, bench_ops, transport
from .collectors.system import SystemCollector, host_info
from .collectors import services, storage
from .config import AgentConfig, clamp_interval, clamp_scan_interval, clamp_services_interval
from .spool import Spool

log = logging.getLogger("server_monitor_agent")

BATCH_SIZE = 100
MAX_BATCHES_PER_CYCLE = 10  # drain a backlog steadily instead of in one burst
MAX_BACKOFF_SECONDS = 900


class AlreadyRunning(Exception):
	pass


class Agent:
	def __init__(self, cfg: AgentConfig):
		self.cfg = cfg
		self.interval = cfg.sample_interval
		self.stop_event = threading.Event()
		self.failures = 0
		self.next_send_at = 0.0
		os.makedirs(cfg.state_dir, mode=0o700, exist_ok=True)
		# One agent per VPS: a second instance would double every sample.
		self._lock_file = open(os.path.join(cfg.state_dir, "agent.lock"), "w")
		try:
			fcntl.flock(self._lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
		except OSError:
			raise AlreadyRunning("another agent instance holds the lock")
		self.spool = Spool(os.path.join(cfg.state_dir, "spool.db"), cfg.spool_max_rows)
		self.collector = SystemCollector(cfg.top_processes)
		self.bench_path = cfg.bench_path or storage.default_bench_path()
		self.scan_interval = cfg.storage_scan_interval
		self.scan_thread = None
		self.scan_wanted = None  # ("full", None) or ("site", name), set by the server's reply
		self.state_path = os.path.join(cfg.state_dir, "state.json")
		self.pending_storage_path = os.path.join(cfg.state_dir, "pending_storage.json")
		self.services_interval = cfg.services_interval
		self.services_thread = None
		self.last_services_at = 0.0
		self.http_checks_disabled = ()
		self.http_timeout = 10
		self.op_lock = threading.Lock()
		self.op_running = None  # the bench operation in progress: {"id", "log", "sent"}
		self.op_results = []  # finished bench operations not yet reported
		# Reports waiting for delivery: kind -> [file, url, failures, next attempt]
		self.reports = {
			"storage": [self.pending_storage_path, cfg.storage_url, 0, 0.0],
			"services": [os.path.join(cfg.state_dir, "pending_services.json"), cfg.services_url, 0, 0.0],
		}

	def stop(self, *_):
		self.stop_event.set()

	def sample(self):
		try:
			self.spool.add(json.dumps(self.collector.collect(), separators=(",", ":")))
		except Exception:
			# A failed sample must not kill the agent; the gap shows up in the charts.
			log.exception("sample collection failed")

	def flush(self):
		if time.monotonic() < self.next_send_at:
			return
		for _ in range(MAX_BATCHES_PER_CYCLE):
			rows = self.spool.peek(BATCH_SIZE)
			if not rows:
				return
			payload = {
				"agent_version": AGENT_VERSION,
				"host": host_info(),
				"samples": [json.loads(p) for _, p in rows],
				"backlog": max(0, self.spool.count() - len(rows)),
			}
			try:
				reply = transport.post(self.cfg, payload)
			except transport.TransportError as e:
				self.failures += 1
				if e.kind == "rejected":
					# The server will never accept this batch; keeping it would block the queue.
					log.error("batch of %d samples rejected (%s); dropping it", len(rows), e)
					self.spool.delete([i for i, _ in rows])
				delay = min(MAX_BACKOFF_SECONDS, self.interval * 2 ** min(self.failures, 6))
				delay *= random.uniform(0.8, 1.2)
				self.next_send_at = time.monotonic() + delay
				log.warning("delivery failed (%s); %d buffered, retry in %ds", e, self.spool.count(), delay)
				return
			self.spool.delete([i for i, _ in rows])
			if self.failures:
				log.info("delivery recovered after %d failed attempts", self.failures)
			self.failures = 0
			self._apply_remote_config(reply.get("config") or {})

	# ----- storage scans: slow cadence, background thread, never overlapping -----
	def _last_full_scan(self) -> float:
		try:
			with open(self.state_path) as f:
				return float(json.load(f).get("last_full_scan", 0))
		except (OSError, ValueError, TypeError):
			return 0.0

	def _write_private(self, path: str, data: dict):
		tmp = path + ".tmp"
		fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
		with os.fdopen(fd, "w") as f:
			json.dump(data, f, separators=(",", ":"))
		os.replace(tmp, path)  # atomic: the sender never sees a half-written report

	def _scan(self, kind: str, site: str | None):
		try:
			report = storage.scan_all(self.bench_path) if kind == "full" else storage.scan_site(self.bench_path, site)
			if report is None:
				log.warning("requested site is not a site in this bench; ignoring the request")
				return
			# If an earlier report is still undelivered, a full scan supersedes it; a single
			# site rescan does not replace an undelivered full report.
			if kind == "full" or not os.path.exists(self.pending_storage_path):
				self._write_private(self.pending_storage_path, report)
			if kind == "full":
				self._write_private(self.state_path, {"last_full_scan": time.time()})
			log.info("storage scan (%s) took %.1fs, %d site(s)", kind, report["duration"], len(report["sites"]))
		except Exception:
			log.exception("storage scan failed")

	def maybe_scan(self):
		if self.scan_thread and self.scan_thread.is_alive():
			return  # one scan at a time; a request arriving meanwhile stays queued
		wanted, self.scan_wanted = self.scan_wanted, None
		if wanted and wanted[0] == "site" and os.path.exists(self.pending_storage_path):
			return  # an earlier report is still waiting to be delivered; do not pile up rescans
		if not wanted and time.time() - self._last_full_scan() >= self.scan_interval:
			wanted = ("full", None)
		if wanted:
			self.scan_thread = threading.Thread(target=self._scan, args=wanted, name="storage-scan", daemon=True)
			self.scan_thread.start()

	# ----- service checks: every couple of minutes, background thread, never overlapping -----
	def _check_services(self):
		try:
			report = services.collect(self.bench_path, self.http_checks_disabled, self.http_timeout)
			# Only the newest state matters, so an undelivered older report is replaced.
			self._write_private(self.reports["services"][0], report)
		except Exception:
			log.exception("service check failed")

	def maybe_check_services(self):
		if self.services_thread and self.services_thread.is_alive():
			return
		if time.monotonic() - self.last_services_at >= self.services_interval or not self.last_services_at:
			self.last_services_at = time.monotonic()
			self.services_thread = threading.Thread(target=self._check_services, name="service-check", daemon=True)
			self.services_thread.start()

	def flush_reports(self):
		for kind, state in self.reports.items():
			path, url, _failures, next_at = state
			if time.monotonic() < next_at or not os.path.exists(path):
				continue
			try:
				with open(path) as f:
					report = json.load(f)
			except (OSError, ValueError):
				os.unlink(path)
				continue
			try:
				transport.post(self.cfg, {"agent_version": AGENT_VERSION, "report": report}, url)
			except transport.TransportError as e:
				state[2] += 1
				if e.kind == "rejected":
					log.error("%s report rejected (%s); dropping it", kind, e)
					os.unlink(path)
				delay = min(MAX_BACKOFF_SECONDS, self.interval * 2 ** min(state[2], 6))
				state[3] = time.monotonic() + delay
				log.warning("%s report not delivered (%s); retry in %ds", kind, e, delay)
				continue
			state[2] = 0
			try:
				os.unlink(path)
			except OSError:
				pass  # replaced by a newer report while this one was being sent

	# ----- actions: only when this machine's config allows them -----
	def _actions_loop(self):
		"""Ask for requested actions every 20 seconds (every 5 while a bench operation runs).
		Quick actions run here one at a time; bench operations run on their own thread, one
		at a time, and their output is sent with each poll until they finish."""
		results = []
		while not self.stop_event.is_set():
			try:
				with self.op_lock:
					results += self.op_results
					self.op_results = []
				op = self.op_running
				payload = {"agent_version": AGENT_VERSION, "results": results, "busy": bool(op), "bench": bench_ops.info(self.cfg, self.bench_path)}
				if op and op["log"].version != op["sent"]:
					payload["progress"] = [{"id": op["id"], "log": op["log"].text()}]
					op["sent"] = op["log"].version
				reply = transport.post(self.cfg, payload, self.cfg.actions_url)
				results = []
				for request in (reply.get("actions") or [])[:5]:
					if not isinstance(request, dict):
						continue
					action, site = request.get("action"), request.get("site")
					if action in bench_ops.OPERATIONS:
						results += self._start_operation(request)
						continue
					log.info("action requested: %s for %s", action, site)
					ok, detail = actions.execute(self.bench_path, action, site)
					log.info("action %s for %s: %s (%s)", action, site, "ok" if ok else "failed", detail)
					results.append({"id": request.get("id"), "ok": ok, "detail": detail})
				if results:
					continue  # report straight away instead of waiting for the next poll
			except transport.TransportError as e:
				if e.kind != "network":
					log.warning("action poll failed (%s)", e)
				# undelivered results are kept and sent with the next successful poll
			except Exception:
				log.exception("action loop error")
			self.stop_event.wait(5 if self.op_running or self.op_results else 20)

	def _start_operation(self, request: dict) -> list:
		if self.op_running:
			return [{"id": request.get("id"), "ok": False, "detail": "another bench operation is still running on this server"}]
		op = {"id": request.get("id"), "log": bench_ops.Log(), "sent": -1}
		self.op_running = op
		threading.Thread(target=self._run_operation, args=(op, request.get("action"), request.get("params")), name="bench-op", daemon=True).start()
		return []

	def _run_operation(self, op: dict, operation: str, params):
		log.info("bench operation %s started (%s)", operation, op["id"])
		ok, detail = bench_ops.execute(self.cfg, self.bench_path, self.cfg.state_dir, operation, params, op["log"])
		log.info("bench operation %s (%s): %s (%s)", operation, op["id"], "ok" if ok else "failed", detail)
		with self.op_lock:
			self.op_results.append({"id": op["id"], "ok": ok, "detail": detail, "log": op["log"].text()})
			self.op_running = None
		if ok and operation in ("new_site", "install_app"):
			self.scan_wanted = ("full", None)  # show the new site / installed app without waiting hours

	def _apply_remote_config(self, remote: dict):
		if "services_interval" in remote:
			self.services_interval = clamp_services_interval(remote["services_interval"])
		if isinstance(remote.get("http_checks_disabled"), list):
			self.http_checks_disabled = tuple(str(n) for n in remote["http_checks_disabled"][:500])
		if isinstance(remote.get("http_timeout"), int | float):
			self.http_timeout = max(2, min(30, remote["http_timeout"]))
		if "storage_scan_interval" in remote:
			self.scan_interval = clamp_scan_interval(remote["storage_scan_interval"])
		request = remote.get("scan_request")
		if isinstance(request, dict) and not self.scan_wanted:
			sites = request.get("sites")
			if request.get("full"):
				self.scan_wanted = ("full", None)
			elif isinstance(sites, list) and sites and isinstance(sites[0], str):
				self.scan_wanted = ("site", sites[0])  # one per cycle; the rest stay requested
		if "sample_interval" in remote:
			interval = clamp_interval(remote["sample_interval"])
			if interval != self.interval:
				log.info("sampling interval changed by server: %ds -> %ds", self.interval, interval)
				self.interval = interval

	def run(self):
		signal.signal(signal.SIGTERM, self.stop)
		signal.signal(signal.SIGINT, self.stop)
		log.info("agent %s started (id %s, every %ds, %d buffered)", AGENT_VERSION, self.cfg.agent_id, self.interval, self.spool.count())
		if self.cfg.allow_actions:
			log.info("actions are enabled on this agent (clear cache, restart web workers%s)", "; bench changes too" if self.cfg.allow_bench_changes else "")
			threading.Thread(target=self._actions_loop, name="actions", daemon=True).start()
		next_tick = time.monotonic()
		while not self.stop_event.is_set():
			self.sample()
			self.flush()
			self.maybe_scan()
			self.maybe_check_services()
			self.flush_reports()
			next_tick += self.interval
			now = time.monotonic()
			if next_tick < now:  # fell behind (suspend, long stall): skip, do not burst
				next_tick = now + self.interval
			self.stop_event.wait(next_tick - now)
		self.spool.close()
		log.info("agent stopped")
