"""Bring the results recorded before test plan runs into a run, and check both structures agree (TM-5, TM-9 B1, M4).

Before runs a plan item held one result, and each recording left an audit row
(entity ``test_plan_item``, action ``executed``) with its status, notes, tester
and time. :func:`import_plan_results` makes one open run named "Imported
results" from them: every item of the plan, and for each its results in the
order they were recorded. The plan's items and counters do not change.

A result is imported once: it carries the id of its audit row, which is
unique. A result the audit trail no longer holds (purged, or from an archive
without history) comes from the plan item itself, so only the newest one is
left; the report counts those.

The same function runs from the backfill task and before every write to a
plan's runs, so nothing has to wait for the task.

Stages only: the caller commits.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import and_, exists, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    ManagedTestCase,
    TestCaseAuditLog,
    TestPlan,
    TestPlanItem,
    TestPlanRun,
    TestPlanRunItem,
    TestPlanRunResult,
    User,
)
from app.services import test_plan_run_vocab as vocab
from app.services.test_plan_run_store import (
    NewResult,
    PlanCase,
    insert_run,
    insert_run_items,
    latest_run,
    mirror_plan,
    plan_cases,
)

_A, _I, _R = TestCaseAuditLog, TestPlanItem, TestPlanRunResult
_CHUNK = 1000
#: Names of items the parity report lists.
PARITY_SAMPLE = 20


@dataclass(frozen=True, slots=True)
class Imported:
    run: TestPlanRun
    results: int
    #: results the audit trail no longer held: the item's newest one, from the plan item itself
    latest_only: int


def is_execution_audit() -> tuple[Any, ...]:
    """The audit rows that record a result of a plan item."""
    return (
        _A.entity_type == "test_plan_item", _A.action == "executed",
        _A.new_values["execution_status"].as_string().in_(vocab.RESULT_STATUSES),
    )


def not_in_a_run() -> Any:
    """An audit row whose result no run holds."""
    return ~exists().where(_R.audit_log_id == _A.id)


def _instant(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def _uuid(value: Any) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


async def _audited_results(db: AsyncSession, plan: TestPlan) -> dict[uuid.UUID, list[tuple[NewResult, bool]]]:
    """Per plan item, the results its audit rows record and no run holds, oldest first.

    With each, whether the row names the time of the result (the newest rows
    do; for an older one the time the row was written stands in).
    """
    rows = (
        await db.execute(
            select(_A.id, _A.entity_id, _A.created_at, _A.actor_id, _A.new_values)
            .join(_I, _I.id == _A.entity_id)
            .where(_I.plan_id == plan.id, *is_execution_audit(), not_in_a_run())
            .order_by(_A.created_at, _A.id)
        )
    ).all()
    found: dict[uuid.UUID, list[tuple[NewResult, bool]]] = {}
    for row in rows:
        values = row.new_values if isinstance(row.new_values, dict) else {}
        timed = _instant(values.get("executed_at"))
        duration = values.get("actual_duration_minutes")
        found.setdefault(row.entity_id, []).append((NewResult(
            status=values["execution_status"], recorded_at=timed or row.created_at,
            recorded_by_id=row.actor_id or _uuid(values.get("executed_by_id")),
            notes=values.get("execution_notes"),
            duration_minutes=duration if isinstance(duration, int) else None,
            source=vocab.IMPORT, audit_log_id=row.id,
        ), timed is not None))
    return found


def _shown_result(item: PlanCase) -> Optional[NewResult]:
    """The result the plan item itself holds, or None for one that has not run."""
    if item.status not in vocab.RESULT_STATUSES:
        return None
    return NewResult(
        status=str(item.status), recorded_at=item.executed_at or datetime.now(timezone.utc),
        recorded_by_id=item.executed_by_id, notes=item.notes, duration_minutes=item.duration_minutes,
        case_version=item.executed_case_version, source=vocab.IMPORT,
    )


def _with_the_shown_one(item: PlanCase, audited: list[tuple[NewResult, bool]]) -> tuple[list[NewResult], bool]:
    """The item's results to import, ending with the one the plan shows; and whether that one had no audit row."""
    results = [result for result, _timed in audited]
    shown = _shown_result(item)
    if shown is None:
        return results, False
    if results:
        newest, timed = audited[-1]
        if newest.status == shown.status and (not timed or item.executed_at in (None, newest.recorded_at)):
            # The same result, as the plan item has it: that also knows the version it ran against.
            results[-1] = replace(
                shown, audit_log_id=newest.audit_log_id, recorded_at=item.executed_at or newest.recorded_at,
                recorded_by_id=shown.recorded_by_id or newest.recorded_by_id,
            )
            return results, False
    return [*results, shown], True


async def _known_users(db: AsyncSession, wanted: set[uuid.UUID]) -> set[uuid.UUID]:
    if not wanted:
        return set()
    return set((await db.execute(select(User.id).where(User.id.in_(wanted)))).scalars().all())


async def import_plan_results(db: AsyncSession, plan: TestPlan) -> Optional[Imported]:
    """Put the plan's results that no run holds into a run; None when there are none.

    The caller holds the plan's row lock. A plan without a run gets one named
    "Imported results". One that has a run gets them in its current run: a
    result recorded by an older version of the application while the new one
    was being rolled out. Every write to a plan's runs calls this first, so
    the results of an item always stand in the order they were recorded.
    """
    audited = await _audited_results(db, plan)
    cases = await plan_cases(db, plan, as_it_ran=True)
    run = await latest_run(db, plan.id)
    results: dict[uuid.UUID, list[NewResult]] = {}
    latest_only = 0
    for item in cases:
        found, from_the_item = audited.get(item.plan_item_id, []), False
        listed = [result for result, _timed in found]
        if run is None:
            listed, from_the_item = _with_the_shown_one(item, found)
        latest_only += from_the_item
        if listed:
            results[item.plan_item_id] = listed
    if not results:
        return None
    if run is None:
        # It started when its first result was recorded, not when the results were brought in.
        first = min(result.recorded_at for listed in results.values() for result in listed)
        run = await insert_run(
            db, plan, number=1, name=vocab.IMPORTED_NAME, source=vocab.IMPORT, started_at=first,
        )
        ids = await insert_run_items(db, run, cases)
        held: dict[uuid.UUID, tuple[uuid.UUID, int]] = {item: (run_item, 0) for item, run_item in ids.items()}
    else:
        held = await _held_items(db, run, [item for item in cases if item.plan_item_id in results])
    await _insert_results(db, results, held, {item.plan_item_id: item for item in cases})
    await mirror_plan(db, plan, run)
    return Imported(run=run, results=sum(map(len, results.values())), latest_only=latest_only)


async def _held_items(
    db: AsyncSession, run: TestPlanRun, wanted: list[PlanCase],
) -> dict[uuid.UUID, tuple[uuid.UUID, int]]:
    """Per plan item, the run's item for its case and how many results that has; a missing one is added."""
    ran = TestPlanRunItem
    by_case = {
        row.test_case_id: (row.id, row.result_count)
        for row in (
            await db.execute(
                select(ran.id, ran.test_case_id, ran.result_count)
                .where(ran.run_id == run.id, ran.test_case_id.in_([item.case.case_id for item in wanted]))
            )
        ).all()
    }
    added = await insert_run_items(db, run, [item for item in wanted if item.case.case_id not in by_case])
    return {
        item.plan_item_id: by_case.get(item.case.case_id) or (added[item.plan_item_id], 0) for item in wanted
    }


async def _insert_results(
    db: AsyncSession, results: dict[uuid.UUID, list[NewResult]], held: dict[uuid.UUID, tuple[uuid.UUID, int]],
    cases: dict[uuid.UUID, PlanCase],
) -> None:
    users = await _known_users(
        db, {result.recorded_by_id for found in results.values() for result in found if result.recorded_by_id},
    )
    rows, states = [], []
    for plan_item_id, found in results.items():
        run_item_id, count = held[plan_item_id]
        for number, result in enumerate(found, start=count + 1):
            rows.append({
                "id": uuid.uuid4(), "run_item_id": run_item_id, "number": number,
                "status": result.status, "notes": result.notes, "duration_minutes": result.duration_minutes,
                "case_version": result.case_version,
                "recorded_by_id": result.recorded_by_id if result.recorded_by_id in users else None,
                "recorded_at": result.recorded_at, "source": result.source, "audit_log_id": result.audit_log_id,
            })
        shown = cases[plan_item_id]
        states.append({
            "id": run_item_id, "status": rows[-1]["status"], "result_count": rows[-1]["number"],
            "executed_by_id": rows[-1]["recorded_by_id"],
            # The plan item's own time, also when it has none: the plan must read as it did.
            "executed_at": shown.executed_at if _shown_result(shown) is not None else rows[-1]["recorded_at"],
        })
    for start in range(0, len(rows), _CHUNK):
        await db.execute(insert(_R), rows[start:start + _CHUNK])
    for start in range(0, len(states), _CHUNK):
        await db.execute(update(TestPlanRunItem), states[start:start + _CHUNK])


# ── which plans still need it ────────────────────────────────────────────────


def _has_no_run() -> Any:
    return ~exists().where(TestPlanRun.plan_id == TestPlan.id)


def needs_import() -> Any:
    """A plan (``test_plans`` row) with a result that no run holds."""
    shows_a_result = exists().where(_I.plan_id == TestPlan.id, _I.execution_status.in_(vocab.RESULT_STATUSES))
    audited = (
        exists().where(_I.plan_id == TestPlan.id, _I.id == _A.entity_id, *is_execution_audit(), not_in_a_run())
    )
    return or_(and_(shows_a_result, _has_no_run()), audited)


async def plan_needs_import(db: AsyncSession, plan_id: uuid.UUID) -> bool:
    return bool(await db.scalar(select(exists().where(TestPlan.id == plan_id, needs_import()))))


async def plans_to_import(db: AsyncSession, *, after: Optional[uuid.UUID], limit: int) -> list[uuid.UUID]:
    """The next plans that need it, by id."""
    statement = select(TestPlan.id).where(needs_import()).order_by(TestPlan.id).limit(limit)
    if after is not None:
        statement = statement.where(TestPlan.id > after)
    return list((await db.execute(statement)).scalars().all())


async def pending_import(db: AsyncSession) -> dict[str, int]:
    """What a backfill started now would find: plans, and results recorded in the audit trail."""
    plans = int(await db.scalar(select(func.count()).select_from(TestPlan).where(needs_import())) or 0)
    audited = await db.scalar(
        select(func.count()).select_from(_A).join(_I, _I.id == _A.entity_id)
        .where(*is_execution_audit(), not_in_a_run())
    )
    return {"plans_to_import": plans, "audited_results": int(audited or 0)}


# ── do both structures say the same? ─────────────────────────────────────────


async def parity_report(db: AsyncSession) -> dict[str, Any]:
    """Compare every plan that has a run with its current run (TM-9 M4). Reads only.

    ``items_that_differ``: plan items whose shown result is not the current
    run's. ``results_missing``: audited results of those plans that no run
    holds. Either is drift. ``plans_to_import`` is not: the backfill has not
    reached them.
    """
    ran = TestPlanRunItem
    current = (
        select(TestPlanRun.plan_id, func.max(TestPlanRun.number).label("number"))
        .group_by(TestPlanRun.plan_id).subquery()
    )
    shown = func.coalesce(func.nullif(_I.execution_status, "in_progress"), vocab.NOT_RUN)
    compared = (
        select(_I.id, _I.plan_id, _I.test_case_id, shown.label("plan_shows"),
               func.coalesce(ran.status, vocab.NOT_RUN).label("run_holds"))
        .select_from(_I)
        .join(current, current.c.plan_id == _I.plan_id)
        .join(TestPlanRun, and_(TestPlanRun.plan_id == current.c.plan_id, TestPlanRun.number == current.c.number))
        .outerjoin(ran, and_(ran.run_id == TestPlanRun.id, ran.plan_item_id == _I.id))
        .where(or_(shown != func.coalesce(ran.status, vocab.NOT_RUN), _I.executed_at.is_distinct_from(ran.executed_at)))
        .subquery()
    )
    differ = int(await db.scalar(select(func.count()).select_from(compared)) or 0)
    missing = int(await db.scalar(
        select(func.count()).select_from(_A).join(_I, _I.id == _A.entity_id)
        .where(*is_execution_audit(), not_in_a_run(), _I.plan_id.in_(select(current.c.plan_id)))
    ) or 0)
    sample = (
        await db.execute(
            select(compared.c.plan_id, compared.c.id, compared.c.plan_shows, compared.c.run_holds, ManagedTestCase.title)
            .outerjoin(ManagedTestCase, ManagedTestCase.id == compared.c.test_case_id)
            .order_by(compared.c.plan_id, compared.c.id).limit(PARITY_SAMPLE)
        )
    ).all() if differ else []
    return {
        "plans_with_runs": int(await db.scalar(select(func.count()).select_from(current)) or 0),
        "items_that_differ": differ,
        "results_missing": missing,
        "drift": differ + missing,
        "plans_to_import": (await pending_import(db))["plans_to_import"],
        "sample": [
            {"plan_id": str(row.plan_id), "plan_item_id": str(row.id), "test_case": row.title,
             "plan_shows": row.plan_shows, "run_holds": row.run_holds}
            for row in sample
        ],
    }
