"""Opt-in continuous profiling of the API and the Celery task processes.

Off unless ``PROFILING_ENABLED`` is true, ``PROFILING_SERVER_ADDRESS`` is set
and the image was built with the Pyroscope client
(``--build-arg INSTALL_PROFILING=1``; requirements-profiling.txt). With any of
the three missing, the process starts exactly as before and says why in one
log line.

The client samples this process's own Python stacks and uploads them every ten
seconds. A profile holds function names, file names and line numbers: no
arguments, no local variables, no request or task data. The labels are fixed
per process (role, version, environment), so the series count does not grow
with traffic.

Nothing here may stop a process from starting or stopping: every failure is
logged by type and swallowed.
"""
from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

ROLES = ("api", "worker")

_started_pid: int | None = None
_client: Any = None


def valid_server_address(address: str) -> bool:
    """An http(s) URL with a host and nothing that could carry a credential.

    A user or password in the address would be sent to the server on every
    upload and printed by the client's own logging.
    """
    try:
        parts = urlsplit(address)
        return bool(
            parts.scheme in ("http", "https")
            and parts.hostname
            and parts.username is None  # also None whenever there is no password
            and not parts.query
            and not parts.fragment
        )
    except ValueError:
        return False


def setup_profiling(role: str) -> bool:
    """Start the profiler in this process. True only when it is running.

    Called after fork in every process that serves work: once per API worker
    (app.main is imported in each) and once per Celery task child. A second
    call in the same process does nothing.
    """
    global _started_pid, _client
    from app.core.config import settings  # noqa: PLC0415

    if not settings.PROFILING_ENABLED:
        return False
    if _started_pid == os.getpid():
        return True
    if role not in ROLES:
        logger.warning("profiling_not_started", extra={"reason": "unknown_role"})
        return False
    address = settings.PROFILING_SERVER_ADDRESS.strip()
    if not address:
        logger.warning("profiling_not_started", extra={"reason": "no_server_address"})
        return False
    if not valid_server_address(address):
        logger.warning("profiling_not_started", extra={"reason": "invalid_server_address"})
        return False
    try:
        import pyroscope  # noqa: PLC0415
    except ImportError:
        logger.warning("profiling_not_started", extra={"reason": "client_not_installed"})
        return False
    try:
        pyroscope.configure(
            application_name=f"testlookup-{role}",
            server_address=address,
            sample_rate=settings.PROFILING_SAMPLE_RATE,
            tags={
                "service_version": settings.APP_VERSION,
                "deployment_environment": settings.APP_ENV,
            },
        )
    except Exception as exc:  # noqa: BLE001 - profiling never blocks start-up
        logger.warning("profiling_not_started", extra={"reason": "client_error", "error_type": type(exc).__name__})
        return False
    _started_pid, _client = os.getpid(), pyroscope
    logger.info("profiling_started", extra={"role": role, "sample_rate": settings.PROFILING_SAMPLE_RATE})
    return True


def shutdown_profiling() -> None:
    """Send the last samples and stop. Only the process that started it does so."""
    global _started_pid, _client
    if _client is None or _started_pid != os.getpid():
        return
    client, _client, _started_pid = _client, None, None
    try:
        client.shutdown()
    except Exception as exc:  # noqa: BLE001 - preserve process shutdown
        logger.warning("profiling_shutdown_failed", extra={"error_type": type(exc).__name__})
