"""When an authored test case last ran, and how that went: read from its results, never stored.

A case's results are in three places, and all three count:

* ``test_plan_run_results``: recorded in a run of one of its project's plans;
* ``test_plan_items``: the result a plan shows. The runs hold it too, except a
  result from before runs existed that the import has not reached
  (``test_plan_run_import_service``);
* ``test_cases``: the automated results of its automation identity
  (``case_automation_identity``).

The newest one is the case's last run. **A skipped result is not a run**,
wherever it was recorded: nobody ran the case, which is the rule the pass rates
follow too. An item that shows a skipped result is read as not run even when an
older result of it is still only in the audit trail; the import brings that one
in.

Reading keeps this true without a write path or a backfill: imported results
count, an automated run that retention deletes takes its results along, and the
case's ``updated_at``, version and ETag do not move because somebody ran it.
The columns ``managed_test_cases.last_executed_at`` / ``last_execution_status``
are written by nothing; read them here instead.

Every source is held to the case's own project: neither a fingerprint nor a run
item's case id says which project it belongs to. Commit-free and read-only.
"""
from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from itertools import batched
from typing import Any

from sqlalchemy import Select, and_, func, literal, select, true, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    ManagedTestCase,
    TestCase,
    TestPlan,
    TestPlanItem,
    TestPlanRun,
    TestPlanRunItem,
    TestPlanRunResult,
    TestRun,
    TestStatus,
)
from app.services import test_plan_run_vocab as vocab
from app.services.case_automation_identity import automation_fingerprint_expr

#: The results recorded in a plan that count as a run.
PLAN_RUN_STATUSES: tuple[str, ...] = tuple(s for s in vocab.RESULT_STATUSES if s != vocab.SKIPPED)

#: How many cases one lookup asks for. Each binds up to four parameters, and PostgreSQL takes 32,767.
CASES_PER_QUERY = 5_000

_M = ManagedTestCase


@dataclass(frozen=True, slots=True)
class LastRun:
    executed_at: datetime
    #: PASSED | FAILED | BLOCKED | BROKEN | UNKNOWN, in capitals wherever the result came from
    status: str
    #: how many times the case ran
    executions: int


def _columns(executed_at: Any, status: Any, number: Any, row_id: Any) -> list[Any]:
    return [
        _M.id.label("case_id"), executed_at.label("executed_at"), func.upper(status).label("status"),
        number.label("number"), row_id.label("row_id"),
    ]


def _sources(fingerprints: Collection[str] | None = None) -> tuple[Select[Any], ...]:
    """One statement per place a result can be, each tied to a ``managed_test_cases`` row in its WHERE.

    As they are they join that table; with ``.correlate(ManagedTestCase)`` they
    read the enclosing statement's row. ``fingerprints`` are the identities of
    the cases asked for, when they are known.
    """
    result, ran, run = TestPlanRunResult, TestPlanRunItem, TestPlanRun
    item, plan = TestPlanItem, TestPlan
    return (
        select(*_columns(result.recorded_at, result.status, result.number, result.id))
        .select_from(ran)
        .join(run, run.id == ran.run_id)
        .join(result, result.run_item_id == ran.id)
        .where(ran.test_case_id == _M.id, run.project_id == _M.project_id, result.status.in_(PLAN_RUN_STATUSES)),
        select(*_columns(item.executed_at, item.execution_status, literal(0), item.id))
        .select_from(plan)
        .join(item, item.plan_id == plan.id)
        .where(item.test_case_id == _M.id, plan.project_id == _M.project_id,
               item.execution_status.in_(PLAN_RUN_STATUSES), item.executed_at.is_not(None)),
        select(*_columns(TestRun.created_at, TestCase.status, literal(0), TestCase.id))
        .select_from(TestCase)
        .join(TestRun, TestRun.id == TestCase.test_run_id)
        .where(TestCase.test_fingerprint == automation_fingerprint_expr(), TestRun.project_id == _M.project_id,
               TestCase.test_fingerprint.in_(fingerprints) if fingerprints is not None else true(),
               TestCase.status != TestStatus.SKIPPED.value),
    )


def _newest_first(sources: Collection[Select[Any]]) -> Any:
    """The results of ``sources``, each with its ``place`` from the newest (1) within its case.

    Places, not ORDER BY … LIMIT 1: most authored cases have a fingerprint no
    automated test ever had, and for those a LIMIT has the planner walk the
    project's runs from the newest, once per case.
    """
    results = union_all(*sources).subquery("results")
    c = results.c
    newest = func.row_number().over(
        partition_by=c.case_id, order_by=(c.executed_at.desc(), c.number.desc(), c.row_id.asc())
    )
    # A result a plan shows is also in its run, at the same instant: counted once.
    executions = func.dense_rank().over(partition_by=c.case_id, order_by=c.executed_at.asc())
    return select(
        c.case_id, c.executed_at, c.status, newest.label("place"), executions.label("executions")
    ).subquery("placed")


async def last_runs(db: AsyncSession, case_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, LastRun]:
    """The last run of each of these cases; a case that never ran is not in the answer.

    Asked for many cases at once, never per case: nothing indexes a plan's
    items by their case, so each case on its own would read them all.
    """
    ran: dict[uuid.UUID, LastRun] = {}
    for batch in batched(case_ids, CASES_PER_QUERY):
        ran.update(await _last_runs(db, batch))
    return ran


async def _last_runs(db: AsyncSession, case_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, LastRun]:
    wanted = _M.id.in_(case_ids)
    identities = await db.execute(select(automation_fingerprint_expr()).where(wanted))
    # Named, not only joined: the planner cannot estimate the identity expression
    # and would read every automated result there is.
    fingerprints = {fingerprint for fingerprint in identities.scalars() if fingerprint}
    placed = _newest_first([source.where(wanted) for source in _sources(fingerprints)])
    rows = await db.execute(
        select(placed.c.case_id, placed.c.executed_at, placed.c.status, placed.c.executions)
        .where(placed.c.place == 1)
    )
    return {
        case_id: LastRun(executed_at=executed_at, status=status, executions=executions)
        for case_id, executed_at, status, executions in rows.all()
    }


def never_ran() -> Any:
    """SQL: no result of the ``managed_test_cases`` row counts as a run."""
    return and_(*(~source.correlate(_M).exists() for source in _sources()))
