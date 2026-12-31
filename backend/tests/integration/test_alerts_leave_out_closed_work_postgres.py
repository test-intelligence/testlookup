"""The pending-review and failed-work alerts count only what somebody can still act on (issues 1027, 1028).

Real rows in PostgreSQL, dated 2001 so that their age stands out from anything
another module left in a shared database. Requires ``TESTLOOKUP_POSTGRES_TEST_DSN``,
migrated to head.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import metrics

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

LONG_AGO = datetime(2001, 1, 1, tzinfo=timezone.utc)
TWENTY_YEARS = 20 * 365 * 86400


@pytest.fixture
async def world(monkeypatch):
    dsn = os.environ.get("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    from app.db import postgres
    from app.models.postgres import AgentPipelineRun, Project, ReviewRequest, RunDownstreamOutbox, TestRun

    engine = create_async_engine(dsn, pool_size=2, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(postgres, "AsyncSessionLocal", sessions)

    async def _no_dead_letters(*_args):
        return 0

    monkeypatch.setattr("app.services.ingestion_dlq.get_dlq_count", _no_dead_letters)
    monkeypatch.setattr("app.services.ingestion_dlq.get_stream_dlq_count", _no_dead_letters)
    tag = uuid.uuid4().hex[:10]
    project_id, run_id = uuid.uuid4(), uuid.uuid4()
    async with sessions.begin() as db:
        db.add(Project(id=project_id, name=f"closed-{tag}", slug=f"closed-{tag}"))
        await db.flush()
        db.add(TestRun(id=run_id, project_id=project_id, build_number=tag, status="FAILED"))
        await db.flush()
        db.add(AgentPipelineRun(test_run_id=run_id, workflow_type="offline", status="running",
                                started_at=LONG_AGO, created_at=LONG_AGO))
        db.add(ReviewRequest(project_id=project_id, subject_type="pipeline_run", subject_id=tag, test_run_id=run_id,
                             ai_disclaimer_version="v1", created_at=LONG_AGO))
        db.add(RunDownstreamOutbox(run_id=run_id, project_id=project_id, operation="run_notifications",
                                   input_version=tag, status="failed", last_error=f"err_{tag}", created_at=LONG_AGO))
    try:
        yield SimpleNamespace(sessions=sessions, project_id=project_id, error=f"err_{tag}", Project=Project,
                              Outbox=RunDownstreamOutbox)
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(Project).where(Project.id == project_id))
        await engine.dispose()


async def _ages() -> dict[str, bool]:
    """Whether each gauge sees the row of 2001."""
    from app.services.agent_operational_metrics import refresh_agent_operational_metrics
    from app.services.downstream_operational_metrics import refresh_downstream_operational_metrics

    assert await refresh_agent_operational_metrics()
    assert await refresh_downstream_operational_metrics()
    failed = metrics.downstream_outbox_oldest_age_seconds.labels(operation="run_notifications", status="failed")
    return {
        "review": metrics.pending_review_oldest_age_seconds._value.get() > TWENTY_YEARS,
        "pipeline": metrics.agent_in_progress_overdue_seconds._value.get() > TWENTY_YEARS,
        "failed work": failed._value.get() > TWENTY_YEARS,
    }


async def _set_active(world, active: bool) -> None:
    async with world.sessions.begin() as db:
        await db.execute(update(world.Project).where(world.Project.id == world.project_id).values(is_active=active))


async def test_the_work_of_an_archived_project_is_counted_only_after_it_is_restored(world):
    everything = {"review": True, "pipeline": True, "failed work": True}
    assert await _ages() == everything
    await _set_active(world, False)
    assert await _ages() == dict.fromkeys(everything, False)
    await _set_active(world, True)
    assert await _ages() == everything


async def test_dismissed_work_is_kept_but_not_counted_or_requeued(world):
    from app.services.run_downstream_outbox import (
        dismiss_failed_downstream_operations,
        requeue_failed_downstream_operations,
    )

    which = {"operation": "run_notifications", "last_error": world.error}
    async with world.sessions.begin() as db:
        assert len(await dismiss_failed_downstream_operations(db, **which)) == 1
    assert (await _ages())["failed work"], "a dry run changed the row"
    async with world.sessions.begin() as db:
        assert len(await dismiss_failed_downstream_operations(db, **which, dry_run=False)) == 1
    assert not (await _ages())["failed work"]
    async with world.sessions.begin() as db:
        assert await requeue_failed_downstream_operations(db, **which, dry_run=False) == []
        row = (await db.execute(select(world.Outbox).where(world.Outbox.project_id == world.project_id))).scalar_one()
        assert (row.status, row.last_error) == ("failed", world.error)
        assert row.dismissed_at is not None
