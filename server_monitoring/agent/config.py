"""Agent configuration: a JSON file readable only by the user running the agent."""

import json
import os
import stat
from dataclasses import dataclass
from urllib.parse import urlparse

from .signing import AGENT_ID_RE

DEFAULT_CONFIG_PATH = os.path.expanduser("~/.config/server-monitor/agent.json")
DEFAULT_STATE_DIR = os.path.expanduser("~/.local/state/server-monitor")
INGEST_METHOD = "/api/method/server_monitoring.api.agent.ingest"
STORAGE_METHOD = "/api/method/server_monitoring.api.storage.ingest_storage"
SERVICES_METHOD = "/api/method/server_monitoring.api.services.ingest_services"
ACTIONS_METHOD = "/api/method/server_monitoring.api.actions.poll"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

MIN_INTERVAL = 10
MAX_INTERVAL = 3600


class ConfigError(Exception):
	pass


@dataclass
class AgentConfig:
	url: str
	agent_id: str
	secret: str
	site_header: str | None = None  # X-Frappe-Site-Name, for loopback URLs on a multi-site bench
	verify_tls: bool = True
	sample_interval: int = 60
	state_dir: str = DEFAULT_STATE_DIR
	spool_max_rows: int = 20000  # ~2 weeks at one sample a minute
	top_processes: int = 8
	bench_path: str | None = None  # default: the bench this app is installed in
	storage_scan_interval: int = 6 * 3600  # seconds; the server may override
	services_interval: int = 120  # Redis, queues, site checks, backups; the server may override
	# Off by default: the agent only reads. True lets it run the fixed actions in agent/actions.py
	# (clear a site's cache, gracefully restart web workers) when an administrator asks.
	allow_actions: bool = False
	# Also off by default, and only honoured together with allow_actions: create sites, get
	# apps from GitHub, install apps on sites (agent/bench_ops.py). The central site cannot
	# turn this on, and the two settings below never leave this machine.
	allow_bench_changes: bool = False
	db_root_password: str | None = None  # MariaDB root password, needed to create sites
	github_owners: list | None = None  # GitHub users/organisations whose repos may be fetched

	@property
	def ingest_url(self) -> str:
		return self.url.rstrip("/") + INGEST_METHOD

	@property
	def storage_url(self) -> str:
		return self.url.rstrip("/") + STORAGE_METHOD

	@property
	def actions_url(self) -> str:
		return self.url.rstrip("/") + ACTIONS_METHOD

	@property
	def services_url(self) -> str:
		return self.url.rstrip("/") + SERVICES_METHOD

	def __repr__(self):  # the secret must never reach a log line or traceback
		return f"AgentConfig(url={self.url!r}, agent_id={self.agent_id!r}, secret=<hidden>)"


def clamp_interval(value) -> int:
	try:
		return max(MIN_INTERVAL, min(MAX_INTERVAL, int(value)))
	except (TypeError, ValueError):
		return 60


def clamp_scan_interval(value) -> int:
	"""Storage scans walk the bench: never more often than every 15 minutes."""
	try:
		return max(900, min(7 * 86400, int(value)))
	except (TypeError, ValueError):
		return 6 * 3600


def clamp_services_interval(value) -> int:
	try:
		return max(30, min(3600, int(value)))
	except (TypeError, ValueError):
		return 120


def validate(raw: dict) -> AgentConfig:
	for key in ("url", "agent_id", "secret"):
		if not isinstance(raw.get(key), str) or not raw[key].strip():
			raise ConfigError(f"config is missing '{key}'")
	parsed = urlparse(raw["url"])
	if parsed.scheme not in ("http", "https") or not parsed.hostname:
		raise ConfigError("'url' must be an http(s) URL")
	# Plain HTTP would put signed monitoring data on the wire unencrypted; it is only
	# tolerated when the request never leaves this machine.
	if parsed.scheme == "http" and parsed.hostname not in LOOPBACK_HOSTS:
		raise ConfigError("'url' must use https (http is allowed only for loopback addresses)")
	if not AGENT_ID_RE.match(raw["agent_id"]):
		raise ConfigError("'agent_id' has an invalid format")
	if len(raw["secret"]) < 32:
		raise ConfigError("'secret' is too short")
	known = AgentConfig.__dataclass_fields__.keys()
	cfg = AgentConfig(**{k: v for k, v in raw.items() if k in known})
	cfg.sample_interval = clamp_interval(cfg.sample_interval)
	cfg.allow_actions = cfg.allow_actions is True  # only a literal true enables it
	cfg.allow_bench_changes = cfg.allow_actions and cfg.allow_bench_changes is True
	if cfg.db_root_password is not None and (not isinstance(cfg.db_root_password, str) or not cfg.db_root_password):
		raise ConfigError("'db_root_password' must be a non-empty string")
	if cfg.github_owners is not None and (not isinstance(cfg.github_owners, list) or not all(isinstance(o, str) for o in cfg.github_owners)):
		raise ConfigError("'github_owners' must be a list of GitHub user or organisation names")
	cfg.storage_scan_interval = clamp_scan_interval(cfg.storage_scan_interval)
	cfg.services_interval = clamp_services_interval(cfg.services_interval)
	cfg.state_dir = os.path.expanduser(cfg.state_dir)
	if cfg.bench_path is not None:
		cfg.bench_path = os.path.abspath(os.path.expanduser(str(cfg.bench_path)))
		if not os.path.isdir(os.path.join(cfg.bench_path, "sites")):
			raise ConfigError("'bench_path' has no sites directory")
	return cfg


def load(path: str | None = None) -> AgentConfig:
	path = path or os.environ.get("SM_AGENT_CONFIG") or DEFAULT_CONFIG_PATH
	try:
		mode = os.stat(path).st_mode
	except FileNotFoundError:
		raise ConfigError(f"config file not found: {path}")
	if mode & (stat.S_IRWXG | stat.S_IRWXO):
		raise ConfigError(f"{path} is readable by other users; run: chmod 600 {path}")
	try:
		with open(path) as f:
			raw = json.load(f)
	except (OSError, ValueError) as e:
		raise ConfigError(f"cannot read {path}: {type(e).__name__}")
	if not isinstance(raw, dict):
		raise ConfigError("config must be a JSON object")
	return validate(raw)
