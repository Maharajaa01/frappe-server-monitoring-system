"""Signed HTTPS delivery to the central site (stdlib only)."""

import json
import secrets
import ssl
import time
import urllib.error
import urllib.request

from . import AGENT_VERSION, signing
from .config import AgentConfig

TIMEOUT_SECONDS = 15


class TransportError(Exception):
	def __init__(self, kind: str, detail: str):
		super().__init__(f"{kind}: {detail}")
		self.kind = kind  # "auth" | "rejected" | "server" | "network"


def post(cfg: AgentConfig, payload: dict, url: str | None = None) -> dict:
	url = url or cfg.ingest_url
	body = json.dumps(payload, separators=(",", ":")).encode()
	timestamp = int(time.time())
	nonce = secrets.token_urlsafe(18)
	headers = {
		"Content-Type": "application/json",
		"Accept": "application/json",
		"User-Agent": f"server-monitor-agent/{AGENT_VERSION}",
		signing.HEADER_AGENT: cfg.agent_id,
		signing.HEADER_TIMESTAMP: str(timestamp),
		signing.HEADER_NONCE: nonce,
		signing.HEADER_SIGNATURE: signing.sign(cfg.secret, cfg.agent_id, timestamp, nonce, body),
	}
	if cfg.site_header:
		headers["X-Frappe-Site-Name"] = cfg.site_header
	request = urllib.request.Request(url, data=body, headers=headers, method="POST")
	context = None
	if url.startswith("https://"):
		context = ssl.create_default_context()
		if not cfg.verify_tls:
			context.check_hostname = False
			context.verify_mode = ssl.CERT_NONE
	try:
		with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS, context=context) as response:
			data = json.loads(response.read().decode() or "{}")
	except urllib.error.HTTPError as e:
		# Response bodies are deliberately not echoed into the log.
		if e.code in (401, 403):
			raise TransportError("auth", f"HTTP {e.code} - check agent_id/secret and the server clock")
		if e.code in (400, 413, 417, 422):
			raise TransportError("rejected", f"HTTP {e.code}")
		raise TransportError("server", f"HTTP {e.code}")
	except (urllib.error.URLError, TimeoutError, OSError, ssl.SSLError) as e:
		raise TransportError("network", type(getattr(e, "reason", e)).__name__)
	except ValueError:
		raise TransportError("server", "response was not JSON")
	message = data.get("message")
	if not isinstance(message, dict):
		raise TransportError("server", "unexpected response shape")
	return message
