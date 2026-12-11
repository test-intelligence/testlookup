"""Wait for a knowledge source to sync, and name a failed sync by one fixed word.

The worker writes ``failed`` on a source after every failed attempt, also one
it is about to try again: a fetch that could not connect or timed out, and any
error while storing or indexing, is retried ``RETRY_SECONDS`` later
(``sync_knowledge_source`` in ``backend/app/worker/tasks.py``). So ``failed``
is not final at the moment it is read, and nothing in the API says whether a
retry is pending. A journey gives the source ``RETRY_WAIT`` seconds for that one
retry. A source still ``failed`` after it fails the journey.

The error text never leaves the private diagnostics. The public report carries
one word from ``CATEGORIES`` (``run.py`` prints nothing else from a journey's
sync record).
"""

import re
import time

#: The worker's delay before its first retry of a failed sync.
RETRY_SECONDS = 30
#: How long a journey waits, after it reads ``failed``, for that retry to finish.
RETRY_WAIT = 45
#: The junit property a journey records a sync observation under, plus the kind.
PROPERTY = "source-sync-"
#: ``retried``: failed once, then synced by the worker's own retry.
#: ``failed``: still failed after the wait.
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
_FETCH_FAILED = re.compile(r"^Failed to fetch Jira issue \S+: (.*)$", re.S)


def _first(rules, text):
    return next((word for word, pattern in rules if re.search(pattern, text, re.I)), None)


def category(sync_error):
    """One word from ``CATEGORIES`` for a source's ``sync_error``."""
    text = str(sync_error or "").strip()
    fetch = _FETCH_FAILED.match(text)
    if fetch:
        return _first(_FETCH_DETAIL_RULES, fetch[1]) or "fetch_other"
    return _first(_FETCH_RULES, text) or _first(_RULES, text) or "unclassified"


def settle(read, what, *, note=None, seconds=90, retry_wait=RETRY_WAIT, clock=time.monotonic, sleep=time.sleep):
    """Read a knowledge source until it is ``synced``, and return it.

    ``read`` returns the source as the API serves it. ``note(kind, word)`` is
    told what happened on the way, with ``kind`` from ``KINDS`` and ``word``
    from ``CATEGORIES``: ``retried`` when a failed source was synced by the
    worker's retry, ``failed`` when it was still failed ``retry_wait`` seconds
    after it first read ``failed``.
    """
    started = clock()
    failed_at = None
    first_word = None
    while True:
        source = read()
        status = source["sync_status"]
        now = clock()
        if status == "synced":
            if failed_at is not None and note is not None:
                note("retried", first_word)
            return source
        if status == "failed":
            word = category(source.get("sync_error"))
            if failed_at is None:
                failed_at, first_word = now, word
            if now - failed_at >= retry_wait:
                if note is not None:
                    note("failed", word)
                # The text is for the private diagnostics; the report gets the word.
                raise AssertionError(
                    f"{what} did not sync: still failed {retry_wait} seconds after it first "
                    f"failed ({word}): {source.get('sync_error')}"
                )
        limit = seconds if failed_at is None else failed_at - started + retry_wait + seconds
        assert now - started < limit, f"Timed out waiting for {what} to sync"
        sleep(1)
