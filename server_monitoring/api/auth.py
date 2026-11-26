"""Authentication and value validation shared by every agent-facing endpoint.

Agents have no Frappe session. Each request is authenticated by an HMAC signature over
its body (see agent/signing.py), bounded in time and single-use.
"""

import datetime
import time

import frappe
from frappe.utils import convert_utc_to_system_timezone
from frappe.utils.password import get_decrypted_password

from server_monitoring.agent import signing

MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_CLOCK_SKEW_SECONDS = 300


class _Rejected(Exception):
	"""Request refused. Carried to ingest(), which answers with a bare status code.

	Raising a Frappe exception instead would put a traceback in the response body when
	developer_mode is on, which is more than an unauthenticated caller should see.
	"""

	def __init__(self, status: int, reason: str):
		self.status, self.reason = status, reason


def _rate_limit(scope: str, limit: int, seconds: int = 60):
	"""Per-IP request cap, applied before any signature work.

	frappe.rate_limiter.rate_limit is not used here: it reads the counter, then
	increments it, and if the key expires in between the increment recreates it with no
	expiry. A client that calls about once per window (exactly what an agent does) hits
	that sooner or later and is then refused until the cache is cleared. Here the
	increment is atomic and a counter without an expiry is always given one.
	"""
	key = frappe.cache.make_key(f"server_monitoring:rl:{scope}:{frappe.local.request_ip}")
	count = frappe.cache.incr(key)
	if count == 1 or frappe.cache.ttl(key) < 0:
		frappe.cache.expire(key, seconds)
	if count > limit:
		raise _Rejected(429, "too many requests")


def _deny():
	# One message for every failure so a caller cannot tell which check failed.
	raise _Rejected(401, "invalid agent credentials")


def _authenticate() -> tuple[frappe._dict, bytes]:
	request = frappe.request
	if (request.content_length or 0) > MAX_BODY_BYTES:
		raise _Rejected(413, "payload too large")
	body = request.get_data()
	agent_id = request.headers.get(signing.HEADER_AGENT, "")
	nonce = request.headers.get(signing.HEADER_NONCE, "")
	signature = request.headers.get(signing.HEADER_SIGNATURE, "")
	try:
		timestamp = int(request.headers.get(signing.HEADER_TIMESTAMP, ""))
	except ValueError:
		_deny()
	if not (
		signing.AGENT_ID_RE.match(agent_id) and signing.NONCE_RE.match(nonce) and signing.SIGNATURE_RE.match(signature)
	):
		_deny()
	if abs(time.time() - timestamp) > MAX_CLOCK_SKEW_SECONDS:
		_deny()

	agent = frappe.db.get_value("Monitoring Agent", agent_id, ["name", "server", "enabled"], as_dict=True)
	secret = None
	if agent and agent.enabled:
		secret = get_decrypted_password("Monitoring Agent", agent_id, "secret", raise_exception=False)
	# Verify against a throwaway key when the agent is unknown, so timing is the same either way.
	if not signing.verify(secret or frappe.generate_hash(length=32), agent_id, timestamp, nonce, body, signature):
		_deny()
	if not secret:
		_deny()

	# A valid signature is single-use within the clock-skew window.
	nonce_key = f"server_monitoring:nonce:{agent_id}:{nonce}"
	if frappe.cache.get_value(nonce_key):
		_deny()
	frappe.cache.set_value(nonce_key, 1, expires_in_sec=2 * MAX_CLOCK_SKEW_SECONDS)
	return agent, body


def _num(value, low=0.0, high=1e15):
	"""A finite number inside [low, high], or None. bool is rejected on purpose."""
	if isinstance(value, bool) or not isinstance(value, int | float):
		return None
	if value != value or value < low or value > high:
		return None
	return value


def _text(value, limit=140):
	return value[:limit] if isinstance(value, str) else None


def _to_system_datetime(epoch: float) -> datetime.datetime:
	utc = datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).replace(tzinfo=None)
	return convert_utc_to_system_timezone(utc).replace(tzinfo=None)

