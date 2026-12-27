"""A release's test plan runs as evidence for its gate (TM-5 X8, decision D4).

The gate decides on automated results and open defects. The manual side of the
release, its test plan runs, is shown beside the verdict: **advisory**, unless
the project's gate policy says ``manual_runs.blocking``. Then:

* a failed or blocked case in a closed run is a reason for NO_GO;
* a run that is still open, or was closed with cases not run, is a reason the
  gate cannot tell (NOT_EVALUATED);
* a release without a test plan run is judged as before.

Per plan and environment only the newest run of the release speaks: a second
round answers for the first. With ``test_plan_runs`` off there is no evidence,
and a policy that asks for it changes nothing.

Reads only.
"""
from __future__ import annotations

import uuid
from typing import Any, Mapping, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import TestPlan, TestPlanRun
from app.services import test_plan_run_vocab as vocab
from app.services.test_plan_run_store import run_counts

#: The most runs shown and judged. A release with more is "cannot tell" under a blocking policy.
MAX_RUNS = 200
TOO_MANY = "this release has more than 200 plans and environments with a test plan run; not all of them were read"


async def manual_run_evidence(
    db: AsyncSession, release_id: uuid.UUID | str, project_id: Optional[uuid.UUID],
) -> Optional[dict[str, Any]]:
    """The newest run per plan and environment of the release, with its counts; None with the feature off."""
    from app.services import feature_flags  # noqa: PLC0415

    try:
        rid = release_id if isinstance(release_id, uuid.UUID) else uuid.UUID(str(release_id))
    except (TypeError, ValueError):
        return None
    if project_id is None or not await feature_flags.is_enabled(vocab.FLAG, db=db, project_id=project_id):
        return None
    run = TestPlanRun
    place = func.coalesce(func.lower(run.environment_name), "")
    ranked = (
        select(run.id, func.row_number().over(
            partition_by=(run.plan_id, place), order_by=(run.number.desc(), run.id),
        ).label("place"))
        .where(run.release_id == rid, run.project_id == project_id)
        .subquery()
    )
    rows = (
        await db.execute(
            select(run, TestPlan.name.label("plan_name"))
            .join(ranked, ranked.c.id == run.id).join(TestPlan, TestPlan.id == run.plan_id)
            .where(ranked.c.place == 1)
            .order_by(func.lower(TestPlan.name), run.plan_id, place).limit(MAX_RUNS + 1)
        )
    ).all()
    truncated = len(rows) > MAX_RUNS
    rows = rows[:MAX_RUNS]
    policy_id, rules = await _policy(db, project_id)
    blocking = policy_blocks(rules)
    counts = await run_counts(db, [row[0].id for row in rows])
    return {
        "blocking": blocking,
        # the policy that makes them block
        "policy_id": policy_id if blocking else None,
        "truncated": truncated,
        "runs": [
            {
                "run_id": str(row[0].id), "name": row[0].name, "number": row[0].number, "state": row[0].state,
                "plan_id": str(row[0].plan_id), "plan_name": row.plan_name,
                "environment_name": row[0].environment_name,
                "closed_at": row[0].closed_at.isoformat() if row[0].closed_at else None,
                "counts": counts[row[0].id],
            }
            for row in rows
        ],
    }


async def _policy(db: AsyncSession, project_id: uuid.UUID) -> tuple[Optional[str], Optional[Mapping[str, Any]]]:
    from app.services.policy_evaluator_service import resolve_effective_policy  # noqa: PLC0415

    policy, _level = await resolve_effective_policy(project_id, db)
    if policy is None or not isinstance(policy.rules, Mapping):
        return None, None
    return str(policy.id), policy.rules


def policy_blocks(rules: Optional[Mapping[str, Any]]) -> bool:
    """Whether the gate policy makes test plan runs block. Only an explicit ``true`` does."""
    manual = (rules or {}).get("manual_runs")
    return isinstance(manual, Mapping) and manual.get("blocking") is True


def _cases(number: int, word: str) -> str:
    return f"{number:,} {word}"


def judge(evidence: Optional[Mapping[str, Any]]) -> tuple[str, list[str]]:
    """The verdict the manual runs ask for, and why. GO without a reason when they are advisory."""
    if not evidence or not evidence["blocking"]:
        return "GO", []
    blockers: list[str] = []
    unknown: list[str] = []
    for run in evidence["runs"]:
        counts = run["counts"]
        place = f", {run['environment_name']}" if run["environment_name"] else ""
        name = f"test plan \"{run['plan_name']}\" ({run['name']}{place})"
        if run["state"] != vocab.CLOSED:
            unknown.append(f"{name} is still open")
            continue
        bad = [_cases(counts[status], status) for status in (vocab.FAILED, vocab.BLOCKED) if counts[status]]
        if bad:
            blockers.append(f"{name}: {' and '.join(bad)}")
        elif counts[vocab.NOT_RUN]:
            unknown.append(f"{name}: {_cases(counts[vocab.NOT_RUN], 'not run')}")
    if evidence["truncated"]:
        unknown.append(TOO_MANY)
    if blockers:
        return "NO_GO", [*blockers, *unknown]
    return ("NOT_EVALUATED", unknown) if unknown else ("GO", [])
