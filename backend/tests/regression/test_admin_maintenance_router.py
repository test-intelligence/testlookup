"""Regression: admin manual-trigger maintenance endpoints.

Bug pinned (2026-05-18): operators had no way to fire the Phase 4.5
backfill / drain tasks on demand after a deploy — they had to wait
for the next Celery beat tick (hourly for placeholder backfill, 15
min for unassigned failures, 30s for drain).

Fix: ``app/routers/admin_maintenance.py`` added three POST endpoints
under ``/api/v1/admin/maintenance/*``, ADMIN-only.

What this file pins:

  * Each endpoint queues the right Celery task via ``apply_async``.
  * Successful queue returns ``queued=True`` + ``task_id`` +
    ``task_name``.
  * Dispatch failure → 500 (not a silent return).
  * Authorisation gate (``require_role(ADMIN)``) lives on the route
    decorator; the handler itself doesn't enforce it, so we exercise
    the handler with a mocked admin user.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest


def _admin():
    return SimpleNamespace(id=uuid.uuid4(), role="ADMIN", username="root")


class _Session:
    """Stands in for the request's session: keeps what the handler added to it."""

    def __init__(self):
        self.added = []

    def add(self, row):
        self.added.append(row)


@pytest.mark.asyncio
async def test_trigger_placeholder_backfill_queues_celery_task():
    from app.routers.admin_maintenance import trigger_placeholder_backfill

    fake_task = SimpleNamespace(id="celery-task-1")
    with patch("app.worker.tasks.backfill_placeholder_test_cases") as task:
        task.apply_async = MagicMock(return_value=fake_task)
        result = await trigger_placeholder_backfill(
            max_runs_per_project=500, db=_Session(), current_user=_admin(),
        )

    assert result["queued"] is True
    assert result["task_id"] == "celery-task-1"
    assert result["task_name"] == "backfill_placeholder_test_cases"
    task.apply_async.assert_called_once()
    kwargs = task.apply_async.call_args.kwargs
    assert kwargs["kwargs"]["max_runs_per_project"] == 500


@pytest.mark.asyncio
async def test_trigger_unassigned_failures_backfill_queues_celery_task():
    from app.routers.admin_maintenance import trigger_unassigned_failures_backfill

    fake_task = SimpleNamespace(id="celery-task-2")
    with patch("app.worker.tasks.backfill_unassigned_failures") as task:
        task.apply_async = MagicMock(return_value=fake_task)
        result = await trigger_unassigned_failures_backfill(
            max_runs_per_project=200, db=_Session(), current_user=_admin(),
        )

    assert result["queued"] is True
    assert result["task_id"] == "celery-task-2"
    assert result["task_name"] == "backfill_unassigned_failures"


@pytest.mark.asyncio
async def test_trigger_drain_active_live_sessions_queues_celery_task():
    from app.routers.admin_maintenance import trigger_drain_active_sessions

    fake_task = SimpleNamespace(id="celery-task-3")
    with patch("app.worker.tasks.drain_active_live_sessions") as task:
        task.apply_async = MagicMock(return_value=fake_task)
        result = await trigger_drain_active_sessions(db=_Session(), current_user=_admin())

    assert result["queued"] is True
    assert result["task_id"] == "celery-task-3"
    assert result["task_name"] == "drain_active_live_sessions"


@pytest.mark.asyncio
async def test_dispatch_failure_returns_503_not_silent_success():
    """A broken Celery broker must not produce ``queued=True`` —
    operators need the failure surfaced loud. S-D-5: as a plain sentence;
    the broker's own text stays in the log."""
    from app.routers.admin_maintenance import trigger_placeholder_backfill
    from fastapi import HTTPException

    session = _Session()
    with patch("app.worker.tasks.backfill_placeholder_test_cases") as task:
        task.apply_async = MagicMock(side_effect=Exception("broker down"))
        with pytest.raises(HTTPException) as exc:
            await trigger_placeholder_backfill(
                max_runs_per_project=500, db=session, current_user=_admin(),
            )
    assert session.added == [], "a task that was never queued leaves no audit row"
    assert exc.value.status_code == 503
    assert "broker down" not in exc.value.detail
    assert "task queue is unavailable" in exc.value.detail


# -- Each trigger leaves a durable audit row ---------------------------------
#
# The triggers wrote only a log line, and logs rotate. They start work that
# walks every project and writes to it, so who started which task, and with
# which arguments, is now also an access-audit row.


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler", "task", "arguments", "parameters"),
    [
        ("trigger_placeholder_backfill", "backfill_placeholder_test_cases",
         {"max_runs_per_project": 25}, {"max_runs_per_project": 25}),
        ("trigger_unassigned_failures_backfill", "backfill_unassigned_failures",
         {"max_runs_per_project": 7}, {"max_runs_per_project": 7}),
        ("trigger_drain_active_sessions", "drain_active_live_sessions", {}, {}),
    ],
)
async def test_a_trigger_writes_who_started_which_task(handler, task, arguments, parameters):
    from app.routers import admin_maintenance as routes

    admin, session = _admin(), _Session()
    with patch(f"app.worker.tasks.{task}") as queued:
        queued.apply_async = MagicMock(return_value=SimpleNamespace(id="celery-task-9"))
        await getattr(routes, handler)(db=session, current_user=admin, **arguments)

    (row,) = session.added
    assert row.action == routes.MAINTENANCE_TRIGGER_AUDIT_KEY == "admin.maintenance_trigger"
    assert row.actor_user_id == admin.id and row.actor_name == "root"
    assert row.project_id is None and row.target_user_id is None
    assert row.after_value == {"task_name": task, "task_id": "celery-task-9", **parameters}


def test_the_comparison_trigger_records_itself_too():
    import inspect

    from app.routers import admin_maintenance as routes

    source = inspect.getsource(routes.trigger_suite_membership_parity)
    assert "_record_trigger(db, current_user, parity_vocab.TASK_NAME, result.id)" in source
