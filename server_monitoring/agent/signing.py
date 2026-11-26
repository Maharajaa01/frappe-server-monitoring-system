"""Request signing shared by the agent (signs) and the ingest API (verifies).

Canonical string:  agent_id \n timestamp \n nonce \n sha256(body)
Signature:         hex HMAC-SHA256(secret, canonical)

The timestamp bounds how long a captured request stays valid and the nonce lets the
server reject a replay inside that window. Must stay free of frappe imports.
"""

import hashlib
import hmac
import re

HEADER_AGENT = "X-SM-Agent"
HEADER_TIMESTAMP = "X-SM-Timestamp"
HEADER_NONCE = "X-SM-Nonce"
HEADER_SIGNATURE = "X-SM-Signature"

AGENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
SIGNATURE_RE = re.compile(r"^[0-9a-f]{64}$")


def sign(secret: str, agent_id: str, timestamp: int, nonce: str, body: bytes) -> str:
	canonical = f"{agent_id}\n{int(timestamp)}\n{nonce}\n{hashlib.sha256(body).hexdigest()}"
	return hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()


def verify(secret: str, agent_id: str, timestamp: int, nonce: str, body: bytes, signature: str) -> bool:
	return hmac.compare_digest(sign(secret, agent_id, timestamp, nonce, body), signature or "")
