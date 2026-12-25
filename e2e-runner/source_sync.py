"""Wait for a knowledge source to sync, and name a failed sync by one fixed word.

The worker runs a failed sync again, five times by default, when the failure can
pass: a fetch that could not connect or timed out, a 429 or 5xx from the
source's host (Jira, Confluence or a URL), and any
error while storing or indexing (``sync_knowledge_source`` in
``backend/app/worker/tasks.py``). While such a retry is queued the source reads
``syncing`` with the reason in ``sync_error``. It reads ``failed`` only when no
retry follows, so a journey takes ``failed`` as final and waits as long as the
worker's retries can take.

The error text never leaves the private diagnostics. The public report carries
one word from ``CATEGORIES`` (``run.py`` prints nothing else from a journey's
sync record).
"""

import re
import time

#: Seconds the worker waits before each retry of a failed sync, as the product
#: ships (``KNOWLEDGE_SYNC_MAX_RETRIES`` and ``knowledge_sync_service.retry_countdown``).
RETRY_DELAYS = (30, 60, 120, 240, 480)
#: Where the application reads one issue on the private Jira fixture.
ISSUE_PATH = "/rest/api/3/issue/"
#: The junit property a journey records a sync observation under, plus the kind.
PROPERTY = "source-sync-"
#: ``retried``: an attempt failed, then the worker's own retry synced the source.
#: ``failed``: the source failed and no retry followed.
KINDS = ("retried", "failed")

CATEGORIES = (
    "queue",
    "reaped",
    "configuration",
    "fetch_name_resolution",
    "fetch_egress_policy",
    "fetch_tls",
    "fetch_timeout",
    "fetch_http_status",
    "fetch_refused",
    "fetch_connection_not_opened",
    "fetch_connection_closed",
    "fetch_connection",
    "fetch_other",
    "name_resolution",
    "tls",
    "database",
    "storage",
    "index_name_resolution",
    "index_timeout",
    "index_connection_refused",
    "index_unreachable",
    "index_connection_closed",
    "index",
    "embedding",
    "redis",
    "timeout",
    "connection_not_opened",
    "connection_closed",
    "connection",
    "unclassified",
)

_NAME_RESOLUTION = r"DNS resolution|name resolution|not known|getaddrinfo|gaierror|did not resolve|nodename nor servname"
_TLS = r"\bSSL\b|\bTLS\b|certificate"
_TIMEOUT = r"timed out|time ?out|deadline"
# A connection that could not be opened, and one the other side closed after it
# was open, point at different faults (nothing listening or no route; a kept
# connection that was dropped), so they are named apart.
_NOT_OPENED = (
    r"refused|all connection attempts failed|unreachable|no route to host"
    r"|cannot connect|could not connect|failed to connect|failed to establish"
)
_CLOSED = r"disconnected|reset by peer|broken pipe|closed|aborted|\bEOF\b"
_CONNECTION = r"connect"

# The Jira connector's own sentences, as it writes them into ``sync_error``.
_FETCH_RULES = (
    ("fetch_timeout", r"^Timeout fetching Jira issue"),
    ("fetch_http_status", r"^Jira API error: HTTP [0-9]{3}$"),
    (
        "fetch_refused",
        r"^Jira authentication failed|^Access denied to issue|^Jira issue \S+ not found$"
        r"|^Jira answered the request for|^Jira issue \S+ is not in the Jira project",
    ),
)
# What follows "Failed to fetch Jira issue KEY: " is the transport's own message.
_FETCH_DETAIL_RULES = (
    ("fetch_name_resolution", _NAME_RESOLUTION),
    (
        "fetch_egress_policy",
        r"blocked address|non-public address|approved DNS answers|could not be verified"
        r"|invalid address|malformed address",
    ),
    ("fetch_tls", _TLS),
    ("fetch_timeout", _TIMEOUT),
    ("fetch_connection_not_opened", _NOT_OPENED),
    ("fetch_connection_closed", _CLOSED),
    ("fetch_connection", _CONNECTION),
)
# Everything else: the step after the fetch (store, index), the queue, the reaper.
_RULES = (
    ("queue", r"^Task queue unavailable$"),
    ("reaped", r"^sync did not finish within"),
    ("configuration", r"not configured"),
    ("name_resolution", _NAME_RESOLUTION),
    ("tls", _TLS),
    ("index", r"chroma|collection|tenant|semantic index"),
    ("database", r"QueuePool|asyncpg|sqlalchemy|psycopg|deadlock"),
    ("storage", r"\bS3\b|bucket|botocore|storage|endpoint URL|NoSuchKey"),
    ("embedding", r"embed|ollama|onnx"),
    ("redis", r"redis"),
    ("timeout", _TIMEOUT),
    ("connection_not_opened", _NOT_OPENED),
    ("connection_closed", _CLOSED),
    ("connection", _CONNECTION),
)
# What follows "ChromaDB: " is its client's own message. A refused connection
# (the host answered, nothing listens) and an address no route leads to (the
# network, or a container that is not there) have different causes.
_INDEX_DETAIL_RULES = (
    ("index_name_resolution", _NAME_RESOLUTION),
    ("index_timeout", _TIMEOUT),
    ("index_connection_refused", r"refused"),
    ("index_unreachable", r"unreachable|no route to host"),
    ("index_connection_closed", _CLOSED),
)
_INDEX_FAILED = re.compile(r"^ChromaDB: (.*)$", re.S)
_FETCH_FAILED = re.compile(r"^Failed to fetch Jira issue \S+: (.*)$", re.S)


def _first(rules, text):
    return next((word for word, pattern in rules if re.search(pattern, text, re.I)), None)


def category(sync_error):
    """One word from ``CATEGORIES`` for a source's ``sync_error``."""
    text = str(sync_error or "").strip()
    fetch = _FETCH_FAILED.match(text)
    if fetch:
        return _first(_FETCH_DETAIL_RULES, fetch[1]) or "fetch_other"
    index = _INDEX_FAILED.match(text)
    if index:
        return _first(_INDEX_DETAIL_RULES, index[1]) or "index"
    return _first(_FETCH_RULES, text) or _first(_RULES, text) or "unclassified"


def refuse_once(issue_key, status):
    """The Jira fixture's fault that answers the next read of one issue with ``status``.

    Posted to ``/_fake/faults``. It matches that issue's path only and is used
    up by one request, so no other issue and no later read is refused.
    """
    return {"method": "GET", "path": re.escape(ISSUE_PATH + issue_key), "status": status, "times": 1}


def issue_reads(requests, issue_key):
    """How many times the application asked the Jira fixture for this issue.

    ``requests`` is the fixture's ``/_fake/requests`` ledger. It records a
    request before it answers, so a refused read is counted too.
    """
    return sum(row["method"] == "GET" and row["path"] == ISSUE_PATH + issue_key for row in requests)


def settle(read, what, *, note=None, seconds=90, clock=time.monotonic, sleep=time.sleep):
    """Read a knowledge source until it is ``synced``, and return it.

    ``read`` returns the source as the API serves it. ``note(kind, word)`` is
    told what happened on the way, with ``kind`` from ``KINDS`` and ``word``
    from ``CATEGORIES``: ``retried`` when an attempt failed and the worker's
    retry synced the source (the word names the first failure), ``failed`` when
    the source ended ``failed``. ``seconds`` is the wait for a sync in which no
    attempt fails; once one did, the worker's retries get their time too.
    """
    started = clock()
    retried_after = None
    while True:
        source = read()
        status, reason = source["sync_status"], source.get("sync_error")
        if status == "synced":
            if retried_after is not None and note is not None:
                note("retried", retried_after)
            return source
        if status == "failed":
            if note is not None:
                note("failed", category(reason))
            # The text is for the private diagnostics; the report gets the word.
            raise AssertionError(f"{what} did not sync ({category(reason)}): {reason}")
        if reason and retried_after is None:
            retried_after = category(reason)
        limit = seconds if retried_after is None else 2 * seconds + sum(RETRY_DELAYS)
        assert clock() - started < limit, f"Timed out waiting for {what} to sync"
        sleep(1)
