"""Assign the cases of a test plan run, and list the ones assigned to me (TM-5 X5).

One assignment covers chosen cases, one suite of the run, or the whole run,
and names one person or nobody. It writes one audit row, one feed row and, for
the person, one notification in the bell, however many cases it covers.

Stages only; the route commits.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.postgres import (
    NotificationLog,
    Project,
    TestPlan,
    TestPlanRun,
    TestPlanRunItem,
    User,
)
from app.services import test_plan_run_vocab as vocab
from app.services.activity.live_vocab import IN_APP_CHANNEL
from app.services.activity.service import ActorRef, record as record_activity
from app.services.notification.gate_notifications import TITLE_MAX_CHARS, clip
from app.services.test_management_audit_service import audit_event
from app.services.test_plan_run_assignee_service import assignable_people, name_column, shown_name
from app.services.test_plan_run_service import lock_run, runs_enabled

_RUN, _ITEM = TestPlanRun, TestPlanRunItem

#: ``NotificationLog.event_type``; not a ``NotificationEventType``, so it is never mailed or posted.
ASSIGNED_EVENT = "test_plan_run.assigned"
#: Case titles named in the notification.
_NAMED_CASES = 3


def _count(number: int) -> str:
    return "1 test case" if number == 1 else f"{number:,} test cases"


# ── what can be chosen ───────────────────────────────────────────────────────


async def assignment_options(db: AsyncSession, run: TestPlanRun) -> dict[str, Any]:
    """The people who can be assigned, and the run's suites with how many cases each has and has unassigned."""
    rows = (
        await db.execute(
            select(
                _ITEM.suite_name, func.count().label("cases"),
                func.count().filter(_ITEM.assigned_to_id.is_(None)).label("unassigned"),
            )
            .where(_ITEM.run_id == run.id).group_by(_ITEM.suite_name)
            .order_by(func.lower(_ITEM.suite_name).nulls_last())
        )
    ).all()
    return {
        "people": await assignable_people(db, run.project_id),
        "suites": [
            {"suite_name": row.suite_name, "cases": int(row.cases), "unassigned": int(row.unassigned)} for row in rows
        ],
    }


# ── assigning ────────────────────────────────────────────────────────────────


def _covered(run: TestPlanRun, scope: str, run_item_ids: Sequence[uuid.UUID], suite_name: Optional[str]) -> list[Any]:
    """The cases an assignment covers, as conditions."""
    wanted: list[Any] = [_ITEM.run_id == run.id]
    if scope == vocab.BY_CASES:
        if not run_item_ids:
            raise HTTPException(status_code=422, detail=vocab.CHOOSE_CASES)
        wanted.append(_ITEM.id.in_(list(dict.fromkeys(run_item_ids))))
    elif scope == vocab.BY_SUITE:
        wanted.append(_ITEM.suite_name.is_(None) if suite_name is None else _ITEM.suite_name == suite_name)
    return wanted


async def _require_all_found(
    db: AsyncSession, wanted: Iterable[Any], scope: str, run_item_ids: Sequence[uuid.UUID],
) -> None:
    held = int(await db.scalar(select(func.count()).select_from(_ITEM).where(*wanted)) or 0)
    if scope == vocab.BY_CASES and held != len(set(run_item_ids)):
        raise HTTPException(status_code=409, detail=vocab.CASES_NOT_IN_RUN)
    if scope == vocab.BY_SUITE and not held:
        raise HTTPException(status_code=409, detail=vocab.SUITE_NOT_IN_RUN)


async def _assigned_before(db: AsyncSession, wanted: Sequence[Any]) -> str:
    """Who the cases were assigned to, for the audit row: ``Ana (3), nobody (9)``."""
    rows = (
        await db.execute(
            select(name_column(User).label("name"), func.count().label("cases"))
            .select_from(_ITEM).outerjoin(User, User.id == _ITEM.assigned_to_id)
            .where(*wanted).group_by(User.id, User.full_name, User.username)
            .order_by(func.count().desc(), name_column(User))
        )
    ).all()
    return ", ".join(f"{row.name or 'nobody'} ({row.cases})" for row in rows)


async def assign_cases(
    db: AsyncSession, run: TestPlanRun, actor: User, *, assignee_id: Optional[uuid.UUID], scope: str,
    run_item_ids: Sequence[uuid.UUID] = (), suite_name: Optional[str] = None,
) -> dict[str, Any]:
    """Assign the cases to a person, or to nobody. Answers how many changed hands."""
    plan, run = await lock_run(db, run)
    if run.state == vocab.CLOSED:
        raise HTTPException(status_code=409, detail=vocab.CLOSED_NO_ASSIGN.format(name=run.name))
    person: Optional[dict[str, Any]] = None
    if assignee_id is not None:
        found = await assignable_people(db, run.project_id, only=assignee_id)
        if not found:
            raise HTTPException(status_code=422, detail=vocab.NOT_ASSIGNABLE)
        person = found[0]
    wanted = _covered(run, scope, run_item_ids, suite_name)
    await _require_all_found(db, wanted, scope, run_item_ids)
    moving = [*wanted, _ITEM.assigned_to_id.is_distinct_from(assignee_id)]
    before = await _assigned_before(db, moving)
    changed = (
        await db.execute(
            update(_ITEM).where(*moving)
            .values(
                assigned_to_id=assignee_id, assigned_by_id=actor.id if person else None,
                assigned_at=datetime.now(timezone.utc) if person else None,
            )
            .returning(_ITEM.order_index, _ITEM.case_title)
            .execution_options(synchronize_session=False)
        )
    ).all()
    if changed:
        titles = [row.case_title for row in sorted(changed, key=lambda row: (row.order_index, row.case_title))]
        await _record(db, plan, run, actor, person, titles, before, suite_name if scope == vocab.BY_SUITE else None)
    return {"assigned": len(changed), "assignee_id": assignee_id, "assignee_name": person["name"] if person else None}


async def _record(
    db: AsyncSession, plan: TestPlan, run: TestPlanRun, actor: User, person: Optional[dict[str, Any]],
    titles: Sequence[str], before: str, suite_name: Optional[str],
) -> None:
    """The audit row, the feed row and the person's notification."""
    to = person["name"] if person else "nobody"
    facts = {"run": run.name, "plan": plan.name, "assigned_to": to, "test_cases": len(titles), "suite": suite_name}
    where = f"{_count(len(titles))} of \"{run.name}\" of plan \"{plan.name}\""
    audit_id = await audit_event(
        db, "test_plan_run", run.id, plan.project_id, "assigned", actor,
        old_values={"assigned_to": before}, new_values={key: value for key, value in facts.items() if value},
        details=f"{where} assigned to {to}" if person else f"{where} assigned to nobody",
    )
    await record_activity(
        db, project_id=plan.project_id, event_type="test_plan_run.assigned", actor=ActorRef.from_user(actor),
        entity_id=run.id, entity_label=run.name,
        context={"plan": plan.name, "cases": _count(len(titles)), "assignee": to},
    )
    if person and person["id"] != actor.id:
        db.add(_bell(plan, run, actor, person["id"], titles, audit_id))


def _bell(
    plan: TestPlan, run: TestPlanRun, actor: User, user_id: uuid.UUID, titles: Sequence[str], audit_id: uuid.UUID,
) -> NotificationLog:
    """The person's bell entry. ``sent`` on arrival: the delivery relay only takes pending rows, so no e-mail."""
    named = ", ".join(titles[:_NAMED_CASES])
    more = len(titles) - _NAMED_CASES
    place = f"{plan.name}, {run.environment_name}" if run.environment_name else plan.name
    return NotificationLog(
        user_id=user_id, project_id=run.project_id, channel=IN_APP_CHANNEL, event_type=ASSIGNED_EVENT,
        title=clip(f"{shown_name(actor)} assigned you {_count(len(titles))} in {run.name}", TITLE_MAX_CHARS),
        body=f"{clip(place, 220)}: {clip(named, 280)}" + (f" and {more:,} more" if more > 0 else ""),
        status="sent", sent_at=datetime.now(timezone.utc), is_read=False,
        # one per assignment: assigning again tells the person again
        delivery_key=f"{audit_id.hex}{user_id.hex}",
        delivery_metadata={"app_path": f"/test-management?tab=plans&planRun={run.id}", "plan_run_id": str(run.id)},
    )


# ── my executions ────────────────────────────────────────────────────────────


async def my_executions(
    db: AsyncSession, user: User, *, project_id: Optional[uuid.UUID], allowed: Optional[set[uuid.UUID]],
    to_do: bool, page: int, size: int,
) -> dict[str, Any]:
    """The cases of open runs that are assigned to ``user``, the longest assigned first.

    ``to_do`` leaves out the cases that have a result. ``project_id`` /
    ``allowed`` are the caller's resolved scope. ``enabled`` says whether test
    plan runs are on in the project, or, over all projects, in one of those
    that have something for ``user``: a project with the feature off shows
    nothing.
    """
    mine: list[Any] = [_ITEM.assigned_to_id == user.id, _RUN.state == vocab.OPEN, Project.is_active.is_(True)]
    if project_id is not None:
        mine.append(_RUN.project_id == project_id)
    elif allowed is not None:
        mine.append(_RUN.project_id.in_(allowed))
    projects = [project_id] if project_id is not None else list((
        await db.execute(_joined(select(_RUN.project_id)).where(*mine).distinct())
    ).scalars().all())
    enabled = [one for one in projects if await runs_enabled(db, project_id=one, user=user)]
    empty = {"enabled": bool(enabled), "items": [], "total": 0, "to_do": 0, "page": page, "size": size, "pages": 0}
    if not enabled:
        return empty
    mine.append(_RUN.project_id.in_(enabled))
    counted = (
        await db.execute(
            _joined(select(
                func.count().label("every"), func.count().filter(_ITEM.status == vocab.NOT_RUN).label("to_do"),
            )).where(*mine)
        )
    ).one()
    wanted = [*mine, _ITEM.status == vocab.NOT_RUN] if to_do else mine
    total = int(counted.to_do if to_do else counted.every)
    lead = aliased(User)
    rows = (
        await db.execute(
            _joined(select(
                _ITEM, _RUN, TestPlan.name.label("plan_name"), Project.name.label("project_name"),
                name_column(lead).label("assigned_by"),
            ))
            .outerjoin(lead, lead.id == _ITEM.assigned_by_id)
            .where(*wanted)
            .order_by(_ITEM.assigned_at, _RUN.created_at, _RUN.id, _ITEM.order_index, _ITEM.case_title, _ITEM.id)
            .offset((page - 1) * size).limit(size)
        )
    ).all()
    return {
        **empty, "items": [_execution(row) for row in rows], "total": total, "to_do": int(counted.to_do),
        "pages": -(-total // size),
    }


def _joined(statement: Any) -> Any:
    return (
        statement.select_from(_ITEM)
        .join(_RUN, _RUN.id == _ITEM.run_id)
        .join(TestPlan, TestPlan.id == _RUN.plan_id)
        .join(Project, Project.id == _RUN.project_id)
    )


def _execution(row: Any) -> dict[str, Any]:
    item, run = row[0], row[1]
    return {
        "run_item_id": item.id, "case_title": item.case_title, "suite_name": item.suite_name, "status": item.status,
        "run_id": run.id, "run_name": run.name, "run_number": run.number, "plan_id": run.plan_id,
        "plan_name": row.plan_name, "project_id": run.project_id, "project_name": row.project_name,
        "environment_name": run.environment_name, "release_name": run.release_name, "build": run.build,
        "assigned_at": item.assigned_at, "assigned_by_name": row.assigned_by,
    }
