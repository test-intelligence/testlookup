"""The rows of a test plan run: create a run, append a result, show the current run on the plan (TM-5).

The rules (who may do what, what a closed run refuses, what the audit trail
says) are in ``test_plan_run_service``; bringing in older results is in
``test_plan_run_import_service``. Both build on what is here.

**Which run a plan shows.** The one with the highest number, its current run.
:func:`mirror_plan` writes that run's results into ``test_plan_items`` and the
plan's counters, which every screen, export and older client reads. So the old
columns stay right with the feature on or off.

**Locking.** Every write takes the plan's row first (``FOR UPDATE``) and holds
it to the end of the request. That one lock orders everything that can happen
to the runs of a plan: two results on one item get two numbers, and a result
and a close cannot pass each other.

Stages only: the caller commits.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Optional, Sequence

from sqlalchemy import and_, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    ManagedTestCase,
    Release,
    TestCaseVersion,
    TestEnvironment,
    TestPlan,
    TestPlanItem,
    TestPlanRun,
    TestPlanRunItem,
    TestPlanRunResult,
    TestPlanRunStepResult,
)
from app.services import test_plan_run_vocab as vocab
from app.services.test_baseline_service import Frozen

_CHUNK = 1000


@dataclass(frozen=True, slots=True)
class PlanCase:
    """One item of a plan, with the version of its case to run and the result the plan shows for it."""

    plan_item_id: uuid.UUID
    order_index: int
    case: Frozen
    status: Optional[str]
    executed_at: Optional[datetime]
    executed_by_id: Optional[uuid.UUID]
    notes: Optional[str]
    duration_minutes: Optional[int]
    executed_case_version: Optional[int]


@dataclass(frozen=True, slots=True)
class NewResult:
    """A result about to be appended to a run item."""

    status: str
    recorded_at: datetime
    recorded_by_id: Optional[uuid.UUID]
    notes: Optional[str] = None
    duration_minutes: Optional[int] = None
    case_version: Optional[int] = None
    source: str = vocab.PERSON
    audit_log_id: Optional[uuid.UUID] = None
    #: ``(step number, status, note)``
    steps: Sequence[tuple[int, str, Optional[str]]] = field(default_factory=tuple)


async def latest_run(db: AsyncSession, plan_id: uuid.UUID) -> Optional[TestPlanRun]:
    """The plan's current run: the one with the highest number, open or closed."""
    statement = (
        select(TestPlanRun).where(TestPlanRun.plan_id == plan_id)
        .order_by(TestPlanRun.number.desc()).limit(1).execution_options(populate_existing=True)
    )
    return (await db.execute(statement)).scalar_one_or_none()


async def plan_cases(db: AsyncSession, plan: TestPlan, *, as_it_ran: bool = False) -> list[PlanCase]:
    """The plan's items in plan order, each with the version to run and how that version reads.

    The version is the one the item is pinned to, else the case's current one.
    ``as_it_ran`` (importing older results) puts the version the recorded
    result ran against before the current one.
    """
    saved, item = TestCaseVersion, TestPlanItem
    wanted = [item.pinned_case_version, ManagedTestCase.version, 1]
    if as_it_ran:
        wanted.insert(1, item.executed_case_version)
    version = func.coalesce(*wanted)
    rows = (
        await db.execute(
            select(
                item.id, item.test_case_id, item.order_index, item.execution_status, item.executed_at,
                item.executed_by_id, item.execution_notes, item.actual_duration_minutes,
                item.executed_case_version, version.label("version"), saved.id.label("saved_id"),
                saved.title.label("saved_title"), saved.status.label("saved_status"),
                saved.suite_name.label("saved_suite"),
                ManagedTestCase.title, ManagedTestCase.status, ManagedTestCase.suite_name,
                func.coalesce(ManagedTestCase.version, 1).label("live_version"),
            )
            .select_from(item)
            .join(ManagedTestCase, ManagedTestCase.id == item.test_case_id)
            .outerjoin(saved, and_(saved.test_case_id == item.test_case_id, saved.version == version))
            .where(item.plan_id == plan.id)
            .order_by(item.order_index, item.created_at, item.id)
        )
    ).all()
    found = []
    for place, row in enumerate(rows):
        recorded = row.saved_id is not None
        status = row.saved_status if recorded else row.status
        found.append(PlanCase(
            plan_item_id=row.id, order_index=place,
            case=Frozen(
                case_id=row.test_case_id, version=int(row.version),
                title=row.saved_title if recorded else row.title,
                status=getattr(status, "value", status),
                suite_name=row.saved_suite if recorded else row.suite_name,
                recorded=recorded, current=int(row.version) == int(row.live_version),
            ),
            status=row.execution_status, executed_at=row.executed_at, executed_by_id=row.executed_by_id,
            notes=row.execution_notes, duration_minutes=row.actual_duration_minutes,
            executed_case_version=row.executed_case_version,
        ))
    return found


async def insert_run(
    db: AsyncSession, plan: TestPlan, *, number: int, name: str, source: str,
    created_by_id: Optional[uuid.UUID] = None, release: Optional[Release] = None, build: Optional[str] = None,
    environment: Optional[TestEnvironment] = None, matrix_id: Optional[uuid.UUID] = None,
    started_at: Optional[datetime] = None,
) -> TestPlanRun:
    run = TestPlanRun(
        id=uuid.uuid4(), project_id=plan.project_id, plan_id=plan.id, number=number, name=name,
        state=vocab.OPEN, source=source, plan_version=plan.version,
        release_id=release.id if release else None, release_name=release.name if release else None,
        build=build, created_by_id=created_by_id, created_at=started_at or datetime.now(timezone.utc),
        environment_id=environment.id if environment else None,
        environment_name=environment.name if environment else None, matrix_id=matrix_id,
    )
    db.add(run)
    await db.flush()
    return run


async def insert_run_items(db: AsyncSession, run: TestPlanRun, cases: Iterable[PlanCase]) -> dict[uuid.UUID, uuid.UUID]:
    """Add the cases to the run, not run yet. Answers ``{plan item: run item}``."""
    ids: dict[uuid.UUID, uuid.UUID] = {}
    values = []
    for item in cases:
        ids[item.plan_item_id] = uuid.uuid4()
        values.append({
            "id": ids[item.plan_item_id], "run_id": run.id, "plan_item_id": item.plan_item_id,
            "test_case_id": item.case.case_id, "case_version": item.case.version, "case_title": item.case.title,
            "suite_name": item.case.suite_name, "order_index": item.order_index,
        })
    for start in range(0, len(values), _CHUNK):
        await db.execute(insert(TestPlanRunItem), values[start:start + _CHUNK])
    return ids


async def append_result(db: AsyncSession, item: TestPlanRunItem, result: NewResult) -> TestPlanRunResult:
    """The item's next result, with its steps. The item then shows it."""
    row = TestPlanRunResult(
        id=uuid.uuid4(), run_item_id=item.id, number=item.result_count + 1, status=result.status,
        notes=result.notes, duration_minutes=result.duration_minutes, case_version=result.case_version,
        recorded_by_id=result.recorded_by_id, recorded_at=result.recorded_at, source=result.source,
        audit_log_id=result.audit_log_id,
    )
    db.add(row)
    item.result_count = row.number
    item.status = result.status
    item.executed_by_id = result.recorded_by_id
    item.executed_at = result.recorded_at
    await db.flush()
    if result.steps:
        await db.execute(insert(TestPlanRunStepResult), [
            {"id": uuid.uuid4(), "result_id": row.id, "step_number": number, "status": status, "note": note}
            for number, status, note in result.steps
        ])
    return row


async def mirror_plan(db: AsyncSession, plan: TestPlan, run: Optional[TestPlanRun]) -> None:
    """Make the plan's items and counters show ``run``'s results; a case the run does not hold is not run.

    The plan items are updated in the database, so an item the caller already
    loaded has to be read again.
    """
    from app.services.test_management_service import recompute_plan_counts  # noqa: PLC0415

    await db.flush()
    item, ran, result = TestPlanItem, TestPlanRunItem, TestPlanRunResult
    run_id = run.id if run is not None else None
    if run_id is not None:
        # A case that was taken out of the plan and put back is a new plan item: tie the two together again.
        await db.execute(
            update(ran)
            .where(ran.run_id == run_id, item.plan_id == plan.id, item.test_case_id == ran.test_case_id,
                   ran.plan_item_id.is_distinct_from(item.id))
            .values(plan_item_id=item.id)
            .execution_options(synchronize_session=False)
        )
    shown = (
        select(
            item.id.label("plan_item_id"), func.coalesce(ran.status, vocab.NOT_RUN).label("status"),
            ran.executed_by_id, ran.executed_at, result.notes, result.duration_minutes, result.case_version,
        )
        .select_from(item)
        .outerjoin(ran, and_(ran.run_id == run_id, ran.test_case_id == item.test_case_id))
        .outerjoin(result, and_(result.run_item_id == ran.id, result.number == ran.result_count))
        .where(item.plan_id == plan.id)
        .subquery()
    )
    await db.execute(
        update(item).where(item.id == shown.c.plan_item_id)
        .values(
            execution_status=shown.c.status, executed_by_id=shown.c.executed_by_id, executed_at=shown.c.executed_at,
            execution_notes=shown.c.notes, actual_duration_minutes=shown.c.duration_minutes,
            executed_case_version=shown.c.case_version,
        )
        .execution_options(synchronize_session=False)
    )
    await recompute_plan_counts(db, plan)


async def run_counts(db: AsyncSession, run_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, dict[str, int]]:
    """Per run, how many items are in each status, and in total."""
    empty = {"total": 0, **dict.fromkeys(vocab.ITEM_STATUSES, 0)}
    counts = {run_id: dict(empty) for run_id in run_ids}
    if not run_ids:
        return counts
    ran = TestPlanRunItem
    rows = (
        await db.execute(
            select(ran.run_id, ran.status, func.count().label("items"))
            .where(ran.run_id.in_(run_ids)).group_by(ran.run_id, ran.status)
        )
    ).all()
    for row in rows:
        entry: Any = counts[row.run_id]
        entry[row.status] = int(row.items)
        entry["total"] += int(row.items)
    return counts
