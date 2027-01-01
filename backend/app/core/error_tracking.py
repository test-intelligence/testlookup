"""Opt-in error tracking: unhandled API errors and failed tasks, grouped.

Off unless ``ERROR_TRACKING_ENABLED`` is true, ``ERROR_TRACKING_DSN`` is set
and the image was built with the client
(``--build-arg INSTALL_ERROR_TRACKING=1``; requirements-error-tracking.txt).
With any of the three missing, the process starts exactly as before and says
why in one log line.

The receiver is any server that accepts the Sentry event protocol; the
reference profile runs GlitchTip (docs/operations/error-tracking.md).

What one event holds is decided here and nowhere else. The client's framework
integrations are all off, because they collect by reading the request and the
task themselves. An event is built from the two places this application
already handles a failure: the handler for an unhandled API error and Celery's
``task_failure`` signal. It carries the exception type, its message, the stack
(function, file, line and the source lines around it) and a few tags: the
request id a user is told to quote, the trace id, the route template, the
method, the task name. No request body, header, cookie, query string, user,
local variable, task argument or host name.

An exception *message* is sent as written. A message that quotes user data
would carry that data; ``ERROR_TRACKING_SEND_MESSAGES=false`` sends the type
alone.

Nothing here may stop a process from starting, serving or stopping: every
failure is logged by type and swallowed.
"""
from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

ROLES = ("api", "worker")

# Tags an event may carry. Anything else passed to capture_error is dropped, so
# a caller cannot widen what leaves the process by adding a keyword.
ALLOWED_TAGS = ("request_id", "trace_id", "route", "method", "task", "task_id")
_MAX_TAG_LENGTH = 200
# Event sections the client could fill from its own sources. None of them is
# built here; they are removed again before sending in case a later client
# version starts to add one.
_FORBIDDEN_SECTIONS = ("request", "user", "breadcrumbs", "extra", "modules", "threads")

_started_pid: int | None = None
_client: Any = None
_send_messages = True


def valid_dsn(dsn: str) -> bool:
    """``scheme://<public key>@host[:port]/<project id>``, and nothing more.

    A second secret after the key (``key:secret@``) is the retired form that
    could read data back; a query or fragment is not part of a DSN.
    """
    try:
        parts = urlsplit(dsn)
        project = parts.path.rsplit("/", 1)[-1]
        return bool(
            parts.scheme in ("http", "https")
            and parts.hostname
            and parts.username
            and parts.password is None
            and project.isascii()
            and project.isdigit()
            and not parts.query
            and not parts.fragment
        )
    except ValueError:
        return False


def _scrub(event: dict[str, Any], _hint: dict[str, Any]) -> dict[str, Any]:
    """Last step before an event is sent: only what this module put there."""
    for section in _FORBIDDEN_SECTIONS:
        event.pop(section, None)
    event.pop("server_name", None)
    tags = event.get("tags")
    if isinstance(tags, dict):
        event["tags"] = {key: value for key, value in tags.items() if key in ALLOWED_TAGS or key == "role"}
    for exception in (event.get("exception") or {}).get("values") or []:
        if not _send_messages:
            exception["value"] = ""
        for frame in (exception.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    return event


def setup_error_tracking(role: str) -> bool:
    """Start the client in this process. True only when it is running.

    Called after fork in every process that serves work: once per API worker
    and once per Celery task child. A second call in the same process does
    nothing.
    """
    global _started_pid, _client, _send_messages
    from app.core.config import settings  # noqa: PLC0415

    if not settings.ERROR_TRACKING_ENABLED:
        return False
    if _started_pid == os.getpid():
        return True
    if role not in ROLES:
        logger.warning("error_tracking_not_started", extra={"reason": "unknown_role"})
        return False
    dsn = settings.ERROR_TRACKING_DSN.strip()
    if not dsn:
        logger.warning("error_tracking_not_started", extra={"reason": "no_dsn"})
        return False
    if not valid_dsn(dsn):
        # The DSN holds a key: never log it, not even in part.
        logger.warning("error_tracking_not_started", extra={"reason": "invalid_dsn"})
        return False
    try:
        import sentry_sdk  # noqa: PLC0415
    except ImportError:
        logger.warning("error_tracking_not_started", extra={"reason": "client_not_installed"})
        return False
    try:
        sentry_sdk.init(
            dsn=dsn,
            release=f"testlookup@{settings.APP_VERSION}",
            environment=settings.APP_ENV,
            server_name=f"testlookup-{role}",
            sample_rate=settings.ERROR_TRACKING_SAMPLE_RATE,
            # Nothing is collected automatically: see the module docstring.
            default_integrations=False,
            auto_enabling_integrations=False,
            integrations=[],
            max_breadcrumbs=0,
            max_request_body_size="never",
            data_collection={
                "user_info": False,
                "cookies": {"mode": "off"},
                "http_headers": {"request": {"mode": "off"}},
                "http_bodies": [],
                "url_query_params": {"mode": "off"},
                "graphql": {"document": False, "variables": False},
                "gen_ai": {"inputs": False, "outputs": False},
                "mcp": {"inputs": False, "outputs": False},
                "database_query_data": False,
                "queues": False,
                "stack_frame_variables": False,
            },
            before_send=_scrub,
            # Errors only. Traces, sessions and the client's own status
            # reports have their own pipelines here or are not wanted.
            traces_sample_rate=None,
            auto_session_tracking=False,
            send_client_reports=False,
            shutdown_timeout=2,
        )
        sentry_sdk.set_tag("role", role)
    except Exception as exc:  # noqa: BLE001 - error tracking never blocks start-up
        logger.warning(
            "error_tracking_not_started", extra={"reason": "client_error", "error_type": type(exc).__name__}
        )
        return False
    _started_pid, _client = os.getpid(), sentry_sdk
    _send_messages = bool(settings.ERROR_TRACKING_SEND_MESSAGES)
    logger.info("error_tracking_started", extra={"role": role})
    return True


def _current_trace_id() -> str:
    try:
        from opentelemetry import trace  # noqa: PLC0415

        context = trace.get_current_span().get_span_context()
        return f"{context.trace_id:032x}" if context.is_valid else ""
    except Exception:  # noqa: BLE001 - a tag is never worth a failure
        return ""


def capture_error(exc: BaseException, **tags: Any) -> str | None:
    """Report one failure. Returns the event id, or None when nothing was sent.

    Safe to call from any process at any time: it does nothing unless this
    process started the client, and it never raises.
    """
    if _client is None or _started_pid != os.getpid():
        return None
    try:
        tags.setdefault("trace_id", _current_trace_id())
        with _client.new_scope() as scope:
            for key in ALLOWED_TAGS:
                value = tags.get(key)
                if value:
                    scope.set_tag(key, str(value)[:_MAX_TAG_LENGTH])
            event_id = _client.capture_exception(exc)
        return str(event_id) if event_id else None
    except Exception as failure:  # noqa: BLE001 - reporting never replaces the error
        logger.warning("error_tracking_capture_failed", extra={"error_type": type(failure).__name__})
        return None


def shutdown_error_tracking() -> None:
    """Send what is queued and stop. Only the process that started it does so."""
    global _started_pid, _client
    if _client is None or _started_pid != os.getpid():
        return
    client, _client, _started_pid = _client, None, None
    try:
        client.flush(timeout=2)
        client.get_client().close()
    except Exception as exc:  # noqa: BLE001 - preserve process shutdown
        logger.warning("error_tracking_shutdown_failed", extra={"error_type": type(exc).__name__})
