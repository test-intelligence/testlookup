"""The report of one test plan run (TM-5 X8): progress and outcome, by suite, person and environment. Reads only.

* **Progress and results** are the run's counts.
* **By suite** and **by person**: the same counts, split. A person's row has the
  newest results they recorded and how many cases are still theirs to run.
* **By environment**: the run and the ones started together with it.
* **Burndown**: how many of the run's cases had no result yet, over time. A
  case leaves it with its first result; a repeat does not bring it back. It is
  drawn against the cases the run holds now, so one added later counts from
  the start.
* **Failed and blocked**: those cases with their newest result.
* **Signatures**: the electronic signatures the run was closed with.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Sequence

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import TestPlanRun, TestPlanRunItem, TestPlanRunResult, User
from app.services import test_plan_run_vocab as vocab
from app.services import test_signature_vocab as signature_vocab
from app.services.test_plan_run_assignee_service import name_column
from app.services.test_plan_run_read_service import item_facts, items_with_result, run_detail
from app.services.test_plan_run_store import run_counts
from app.services.test_signature_service import signatures_of

_RUN, _ITEM, _RESULT = TestPlanRun, TestPlanRunItem, TestPlanRunResult
_HOUR, _DAY = timedelta(hours=1), timedelta(days=1)


async def run_report(db: AsyncSession, run: TestPlanRun, *, now: Optional[datetime] = None) -> dict[str, Any]:
    head = await run_detail(db, run.id)
    suites = await _by_suite(db, run.id)
    problems, total = await _failed_and_blocked(db, run.id)
    moment = now or datetime.now(timezone.utc)
    return {
        "run": head,
        "generated_at": moment,
        "suites": suites[:vocab.REPORT_SUITES], "suites_total": len(suites),
        **await _by_person(db, run.id),
        "environments": await _by_environment(db, run),
        "burndown": burndown(
            await _first_results(db, run.id), total=head["counts"]["total"], started_at=run.created_at,
            ended_at=run.closed_at or moment,
        ),
        "problems": problems, "problems_total": total,
        "signatures": await signatures_of(db, signature_vocab.PLAN_RUN, run.id),
    }


def _tally(rows: Sequence[Any], key: str) -> dict[Any, dict[str, int]]:
    """Rows of (key, status, cases) as counts per key, in the order the keys come."""
    split: dict[Any, dict[str, int]] = {}
    for row in rows:
        entry = split.setdefault(getattr(row, key), {"total": 0, **dict.fromkeys(vocab.ITEM_STATUSES, 0)})
        entry[row.status] += int(row.cases)
        entry["total"] += int(row.cases)
    return split


async def _by_suite(db: AsyncSession, run_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(_ITEM.suite_name, _ITEM.status, func.count().label("cases"))
            .where(_ITEM.run_id == run_id).group_by(_ITEM.suite_name, _ITEM.status)
            .order_by(func.lower(_ITEM.suite_name).nulls_last())
        )
    ).all()
    return [{"suite_name": suite, "counts": counts} for suite, counts in _tally(rows, "suite_name").items()]


async def _by_person(db: AsyncSession, run_id: uuid.UUID) -> dict[str, Any]:
    """Who recorded what and who still has cases to run; and how many cases nobody has to run."""
    recorded = (
        await db.execute(
            select(_ITEM.executed_by_id, _ITEM.status, func.count().label("cases"))
            .where(_ITEM.run_id == run_id, _ITEM.status != vocab.NOT_RUN)
            .group_by(_ITEM.executed_by_id, _ITEM.status)
        )
    ).all()
    assigned = (
        await db.execute(
            select(
                _ITEM.assigned_to_id, func.count().label("cases"),
                func.count().filter(_ITEM.status == vocab.NOT_RUN).label("to_do"),
            )
            .where(_ITEM.run_id == run_id).group_by(_ITEM.assigned_to_id)
        )
    ).all()
    results = _tally(recorded, "executed_by_id")
    theirs = {row.assigned_to_id: (int(row.cases), int(row.to_do)) for row in assigned}
    people = {one for one in {*results, *theirs} if one is not None}
    names = {
        row.id: row.name for row in (
            await db.execute(select(User.id, name_column(User).label("name")).where(User.id.in_(people)))
        ).all()
    } if people else {}
    rows = [_person(one, names.get(one), results.get(one), theirs.get(one)) for one in people]
    if None in results:     # the account is gone, the results are not
        rows.append(_person(None, None, results[None], None))
    rows.sort(key=lambda row: (row["name"] is None, (row["name"] or "").lower(), str(row["user_id"])))
    return {"people": rows, "unassigned_to_do": theirs.get(None, (0, 0))[1]}


def _person(
    user_id: Optional[uuid.UUID], name: Optional[str], recorded: Optional[dict[str, int]],
    assigned: Optional[tuple[int, int]],
) -> dict[str, Any]:
    results = recorded or {}
    return {
        "user_id": user_id, "name": name, "recorded": results.get("total", 0),
        **{status: results.get(status, 0) for status in vocab.RESULT_STATUSES},
        "assigned": assigned[0] if assigned else 0, "to_do": assigned[1] if assigned else 0,
    }


async def _by_environment(db: AsyncSession, run: TestPlanRun) -> list[dict[str, Any]]:
    """The run, and the runs that were started together with it."""
    together = _RUN.matrix_id == run.matrix_id if run.matrix_id is not None else _RUN.id == run.id
    runs = (await db.execute(select(_RUN).where(together).order_by(_RUN.number))).scalars().all()
    counts = await run_counts(db, [one.id for one in runs])
    return [
        {
            "run_id": one.id, "number": one.number, "name": one.name, "state": one.state,
            "environment_name": one.environment_name, "counts": counts[one.id],
        }
        for one in runs
    ]


async def _failed_and_blocked(db: AsyncSession, run_id: uuid.UUID) -> tuple[list[dict[str, Any]], int]:
    """Failed first, then blocked, each in the run's order; at most ``REPORT_CASES``, and how many there are."""
    wanted = (_ITEM.run_id == run_id, _ITEM.status.in_((vocab.FAILED, vocab.BLOCKED)))
    total = int(await db.scalar(select(func.count()).select_from(_ITEM).where(*wanted)) or 0)
    rows = (
        await db.execute(
            items_with_result().where(*wanted)
            .order_by(case((_ITEM.status == vocab.FAILED, 0), else_=1), _ITEM.order_index, _ITEM.case_title, _ITEM.id)
            .limit(vocab.REPORT_CASES)
        )
    ).all()
    return [item_facts(row) for row in rows], total


# ── burndown ─────────────────────────────────────────────────────────────────


async def _first_results(db: AsyncSession, run_id: uuid.UUID) -> list[tuple[datetime, int]]:
    """How many cases got their first result in each hour, oldest first."""
    hour = func.date_trunc("hour", _RESULT.recorded_at).label("hour")
    rows = (
        await db.execute(
            select(hour, func.count().label("cases"))
            .join(_ITEM, _ITEM.id == _RESULT.run_item_id)
            .where(_ITEM.run_id == run_id, _RESULT.number == 1)
            .group_by(hour).order_by(hour)
        )
    ).all()
    return [(row.hour, int(row.cases)) for row in rows]


def _step(span: timedelta) -> timedelta:
    """Hours for a run of up to two days, else days, in steps that keep the chart to ``BURNDOWN_POINTS``."""
    unit = _HOUR if span <= 2 * _DAY else _DAY
    steps = -(-span // unit)
    return unit * max(1, -(-steps // vocab.BURNDOWN_POINTS))


def burndown(
    first_results: Sequence[tuple[datetime, int]], *, total: int, started_at: datetime, ended_at: datetime,
) -> list[dict[str, Any]]:
    """Points of ``{at, remaining}``: the run's start with every case left, then the end of each step.

    ``first_results`` are cases per hour (``_first_results``). An hour counts
    once it is over, so a point never shows a result from after it; the last
    point is the end and has all of them.
    """
    if not total:
        return []
    # an imported run can hold results from before it was made
    start = min([started_at, *(hour for hour, _cases in first_results if hour + _HOUR <= started_at)])
    end = max(started_at, ended_at)
    points = [{"at": start, "remaining": total}]
    step = _step(end - start)
    unit = _HOUR if step < _DAY else _DAY
    at = start.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    if unit == _DAY:
        at = at.replace(hour=0)
    waiting = list(first_results)
    remaining = total
    while (at := at + step) < end:
        while waiting and waiting[0][0] + _HOUR <= at:
            remaining -= waiting.pop(0)[1]
        points.append({"at": at, "remaining": remaining})
    points.append({"at": end, "remaining": remaining - sum(cases for _hour, cases in waiting)})
    return points
