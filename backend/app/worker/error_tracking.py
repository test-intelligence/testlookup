"""Celery signal handlers for opt-in error tracking (app.core.error_tracking)."""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def start_worker_error_tracking(**_kwargs) -> None:
    """worker_process_init: runs in each task child, after fork."""
    try:
        from app.core.error_tracking import setup_error_tracking

        setup_error_tracking("worker")
    except Exception as exc:  # noqa: BLE001 - a task child must still start
        logger.warning("worker_error_tracking_start_failed", extra={"error_type": type(exc).__name__})


def report_task_failure(sender=None, task_id=None, exception=None, **_kwargs) -> None:
    """task_failure: a task ended in an error it will not retry.

    Only the task's name and id go with the exception. The arguments stay
    here: they can hold project data.
    """
    try:
        if not isinstance(exception, BaseException):
            return
        from app.core.error_tracking import capture_error

        capture_error(exception, task=getattr(sender, "name", None), task_id=task_id)
    except Exception as exc:  # noqa: BLE001 - reporting never changes a task's outcome
        logger.warning("worker_error_tracking_report_failed", extra={"error_type": type(exc).__name__})


def stop_worker_error_tracking(**_kwargs) -> None:
    """worker_process_shutdown: send what is queued before the child exits."""
    try:
        from app.core.error_tracking import shutdown_error_tracking

        shutdown_error_tracking()
    except Exception as exc:  # noqa: BLE001 - preserve Celery shutdown
        logger.warning("worker_error_tracking_stop_failed", extra={"error_type": type(exc).__name__})
