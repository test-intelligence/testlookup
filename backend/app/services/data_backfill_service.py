"""The stored state of a data backfill or a parity check (TM-9 M2): cursor, report, outcome.

A backfill calls :func:`begin`, then :func:`advance` with each piece of work it
commits, in the same transaction as that work, so the cursor never runs ahead
of the data. One that was stopped is still ``running``: the next :func:`begin`
returns that row, and the work goes on after its cursor. Stages only: the
caller commits.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import DataBackfill

RUNNING, FINISHED, FAILED = "running", "finished", "failed"
#: How many entries a list in a report holds, and how many runs of a nightly check are kept.
SAMPLE_LIMIT, KEEP = 200, 60


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def begin(db: AsyncSession, name: str, report: Optional[dict[str, Any]] = None) -> DataBackfill:
    """The unfinished run of this backfill, or a new one that starts with ``report``."""
    unfinished = (
        await db.execute(
            select(DataBackfill).where(DataBackfill.name == name, DataBackfill.state == RUNNING)
            .order_by(DataBackfill.started_at.desc()).limit(1)
        )
    ).scalar_one_or_none()
    if unfinished is not None:
        return unfinished
    run = DataBackfill(id=uuid.uuid4(), name=name, state=RUNNING, report=dict(report or {}))
    db.add(run)
    await db.flush()
    return run


async def _load(db: AsyncSession, run_id: uuid.UUID) -> DataBackfill:
    statement = (
        select(DataBackfill).where(DataBackfill.id == run_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    return (await db.execute(statement)).scalar_one()


def added_up(report: dict[str, Any], add: dict[str, Any]) -> dict[str, Any]:
    """``report`` with ``add`` counted in: numbers are summed, lists joined up to :data:`SAMPLE_LIMIT`."""
    total = dict(report)
    for key, value in add.items():
        if isinstance(value, list):
            total[key] = [*total.get(key, []), *value][:SAMPLE_LIMIT]
        else:
            total[key] = total.get(key, 0) + value
    return total


async def advance(db: AsyncSession, run_id: uuid.UUID, *, cursor: Optional[str] = None, add: dict[str, Any]) -> None:
    """The work up to ``cursor`` is done. ``add`` is counted in under the row's lock, so two tasks never lose one.

    A backfill that finds what is left by itself has no cursor."""
    run = await _load(db, run_id)
    if cursor is not None:
        run.cursor = max(run.cursor or "", cursor)
    run.report = added_up(run.report, add)
    run.updated_at = _now()


async def finish(
    db: AsyncSession, run_id: uuid.UUID, *, add: Optional[dict[str, Any]] = None, failed_when: Optional[str] = None,
    report: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Close the run and answer its report; it failed when the report's count ``failed_when`` is not zero.

    ``report`` is the whole answer of a check that counted nothing on the way.

    A run that another task closed stays as it is: two tasks on one run count what is left once."""
    run = await _load(db, run_id)
    if run.state != RUNNING:
        return dict(run.report)
    report = added_up(run.report, add or {}) if report is None else report
    failed = int(report.get(failed_when, 0)) if failed_when else 0
    run.state = FAILED if failed else FINISHED
    run.error = f"{failed} could not be processed; the next run tries them again." if failed else None
    run.report = report
    run.updated_at = run.finished_at = _now()
    return report


async def fail(db: AsyncSession, run_id: uuid.UUID, error: str) -> None:
    """Close a run that an error ended. What it committed stays; the next run goes on from there."""
    run = await _load(db, run_id)
    if run.state == RUNNING:
        run.state, run.error = FAILED, error
        run.updated_at = run.finished_at = _now()


async def store(db: AsyncSession, name: str, report: dict[str, Any]) -> DataBackfill:
    """Keep the answer of a check that ran in one go."""
    run = DataBackfill(id=uuid.uuid4(), name=name, state=FINISHED, report=report, finished_at=_now())
    db.add(run)
    await db.flush()
    return run


async def prune(db: AsyncSession, name: str, *, keep: int = KEEP) -> None:
    """Keep the newest ``keep`` finished runs of one name."""
    newest = (
        select(DataBackfill.id).where(DataBackfill.name == name)
        .order_by(DataBackfill.started_at.desc(), DataBackfill.id).limit(keep)
    )
    await db.execute(
        delete(DataBackfill).where(
            DataBackfill.name == name, DataBackfill.state != RUNNING, DataBackfill.id.not_in(newest),
        ).execution_options(synchronize_session=False)
    )


async def recent(db: AsyncSession, name: Optional[str] = None, *, limit: int = 20) -> list[DataBackfill]:
    statement = select(DataBackfill).order_by(DataBackfill.started_at.desc()).limit(limit)
    if name:
        statement = statement.where(DataBackfill.name == name)
    return list((await db.execute(statement)).scalars().all())
