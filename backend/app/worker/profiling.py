"""Celery signal handlers for opt-in continuous profiling (app.core.profiling)."""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def start_worker_profiling(**_kwargs) -> None:
    """worker_process_init: runs in each task child, after fork."""
    try:
        from app.core.profiling import setup_profiling

        setup_profiling("worker")
    except Exception as exc:  # noqa: BLE001 - a task child must still start
        logger.warning("worker_profiling_start_failed", extra={"error_type": type(exc).__name__})


def stop_worker_profiling(**_kwargs) -> None:
    """worker_process_shutdown: send the last samples before the child exits."""
    try:
        from app.core.profiling import shutdown_profiling

        shutdown_profiling()
    except Exception as exc:  # noqa: BLE001 - preserve Celery shutdown
        logger.warning("worker_profiling_stop_failed", extra={"error_type": type(exc).__name__})
