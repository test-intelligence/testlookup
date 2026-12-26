"""The MCP server's proof that it is the one presenting an OAuth token.

A token issued for the MCP server must be useless anywhere else, the REST API
included. So the API accepts one only together with a proof made with a secret
it shares with the MCP server::

    X-MCP-Resource: https://mcp.example.com/mcp
    X-MCP-Resource-Proof: v1,t=<unix time>,mac=<hex>

The MAC covers the time, the MCP server's address and the token, so a captured
proof is good for one token for a few minutes, and the secret itself never
travels. ``mcp/client.py`` makes the header; ``mcp/tests`` hold the two sides
to the same format.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import time
from typing import Iterable, Optional

RESOURCE_HEADER = "X-MCP-Resource"
PROOF_HEADER = "X-MCP-Resource-Proof"

#: How far the MCP server's clock may be from this one, in either direction.
MAX_SKEW_SECONDS = 300

_PROOF = re.compile(r"v1,t=(\d{1,12}),mac=([0-9a-f]{64})", re.ASCII)


def _mac(shared: str, timestamp: int, resource: str, presented: str) -> str:
    digest = hashlib.sha256(presented.encode("utf-8")).hexdigest()
    message = f"v1\n{timestamp}\n{resource}\n{digest}"
    return hmac.new(shared.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()


def make_proof(shared: str, resource: str, presented: str, *, now: Optional[float] = None) -> str:
    """The header value for ``presented`` (a token) at ``resource``."""
    timestamp = int(time.time() if now is None else now)
    return f"v1,t={timestamp},mac={_mac(shared, timestamp, resource, presented)}"


def proof_is_valid(
    header: Optional[str], *, keys: Iterable[str], resource: str, presented: str, now: Optional[float] = None,
) -> bool:
    """Whether ``header`` proves that a holder of one of ``keys`` sent ``presented`` for ``resource`` just now."""
    match = _PROOF.fullmatch(header or "")
    if match is None:
        return False
    timestamp = int(match.group(1))
    if abs((time.time() if now is None else now) - timestamp) > MAX_SKEW_SECONDS:
        return False
    # Every key is tried, so the time taken does not say which one matched.
    matches = [
        hmac.compare_digest(_mac(key, timestamp, resource, presented), match.group(2)) for key in keys if key
    ]
    return any(matches)
