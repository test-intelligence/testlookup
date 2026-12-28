"""Read test plan runs: a plan's runs, one run, its items and the results of one item (TM-5). Reads only."""
from __future__ import annotations

import uuid
from itertools import chain
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import and_, case, func, literal, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.postgres import (
    ManagedTestCase,
    TestCaseVersion,
    TestPlan,
    TestPlanItem,
    TestPlanRun,
    TestPlanRunItem,
    TestPlanRunResult,
    TestPlanRunStepResult,
    User,
)
from app.services import test_plan_run_vocab as vocab
from app.services.shared_step_service import named_in, named_of
from app.services.shared_step_vocab import link_keys, link_of
from app.services.sql_utils import like_contains
from app.services.test_case_file_service import files_in, files_of
from app.services.test_evidence_service import file_rules, files_of_results
from app.services.test_plan_run_assignee_service import name_column, record_refusal, records_for_others
from app.services.test_plan_run_import_service import plan_needs_import
from app.services.test_plan_run_service import results_of, version_steps
from app.services.test_plan_run_store import run_counts
from app.services.test_run_defect_service import defects_of_results

_RUN, _ITEM, _RESULT, _STEP = TestPlanRun, TestPlanRunItem, TestPlanRunResult, TestPlanRunStepResult


def _pages(total: int, size: int) -> int:
    return -(-total // size)


def _heads() -> Any:
    author, closer = aliased(User), aliased(User)
    other = aliased(_RUN)
    return (
        select(
            _RUN, TestPlan.name.label("plan_name"), name_column(author).label("created_by"),
            name_column(closer).label("closed_by"),
            select(func.max(other.number)).where(other.plan_id == _RUN.plan_id)
            .correlate(_RUN).scalar_subquery().label("newest"),
        )
        .join(TestPlan, TestPlan.id == _RUN.plan_id)
        .outerjoin(author, author.id == _RUN.created_by_id)
        .outerjoin(closer, closer.id == _RUN.closed_by_id)
    )


def _head(row: Any, counts: dict[str, int]) -> dict[str, Any]:
    run = row[0]
    return {
        "id": run.id, "project_id": run.project_id, "plan_id": run.plan_id, "plan_name": row.plan_name,
        "number": run.number, "name": run.name, "state": run.state, "source": run.source,
        "current": run.number == row.newest, "plan_version": run.plan_version,
        "release_id": run.release_id, "release_name": run.release_name, "build": run.build, "counts": counts,
        "environment_id": run.environment_id, "environment_name": run.environment_name, "matrix_id": run.matrix_id,
        "created_by_id": run.created_by_id, "created_by_name": row.created_by, "created_at": run.created_at,
        "closed_by_id": run.closed_by_id, "closed_by_name": row.closed_by, "closed_at": run.closed_at,
    }


async def list_runs(db: AsyncSession, plan: TestPlan, *, page: int, size: int) -> dict[str, Any]:
    """The plan's runs, newest first. ``older_results`` says the plan has results no run holds yet."""
    total = int(await db.scalar(select(func.count()).select_from(_RUN).where(_RUN.plan_id == plan.id)) or 0)
    rows = (
        await db.execute(
            _heads().where(_RUN.plan_id == plan.id).order_by(_RUN.number.desc())
            .offset((page - 1) * size).limit(size)
        )
    ).all()
    counts = await run_counts(db, [row[0].id for row in rows])
    return {
        "items": [_head(row, counts[row[0].id]) for row in rows],
        "total": total, "page": page, "size": size, "pages": _pages(total, size),
        "older_results": await plan_needs_import(db, plan.id),
    }


async def run_detail(db: AsyncSession, run_id: uuid.UUID) -> dict[str, Any]:
    """One run, with how many cases its plan gained since and whether anything was recorded in it."""
    row = (await db.execute(_heads().where(_RUN.id == run_id))).first()
    if row is None:
        raise HTTPException(status_code=404, detail=vocab.NOT_FOUND)
    counts = (await run_counts(db, [run_id]))[run_id]
    held = select(_ITEM.test_case_id).where(_ITEM.run_id == run_id)
    new_cases = await db.scalar(
        select(func.count()).select_from(TestPlanItem)
        .where(TestPlanItem.plan_id == row[0].plan_id, TestPlanItem.test_case_id.not_in(held))
    )
    results = await db.scalar(select(func.sum(_ITEM.result_count)).where(_ITEM.run_id == run_id))
    return {**_head(row, counts), "new_cases": int(new_cases or 0), "result_count": int(results or 0)}


def items_with_result() -> Any:
    """Run items with the newest result of each and the case's current version."""
    steps = (
        select(func.count()).where(_STEP.result_id == _RESULT.id, _STEP.status == vocab.FAILED)
        .correlate(_RESULT).scalar_subquery()
    )
    assignee = aliased(User)
    return (
        select(
            _ITEM, ManagedTestCase.version.label("current_version"), name_column(User).label("executed_by"),
            name_column(assignee).label("assigned_to"),
            _RESULT.notes, _RESULT.duration_minutes, _RESULT.case_version.label("ran_version"),
            steps.label("failed_steps"),
        )
        .outerjoin(ManagedTestCase, ManagedTestCase.id == _ITEM.test_case_id)
        .outerjoin(_RESULT, and_(_RESULT.run_item_id == _ITEM.id, _RESULT.number == _ITEM.result_count))
        .outerjoin(User, User.id == _ITEM.executed_by_id)
        .outerjoin(assignee, assignee.id == _ITEM.assigned_to_id)
    )


def item_facts(row: Any) -> dict[str, Any]:
    item = row[0]
    return {
        "id": item.id, "run_id": item.run_id, "plan_item_id": item.plan_item_id, "test_case_id": item.test_case_id,
        "case_title": item.case_title, "suite_name": item.suite_name, "case_version": item.case_version,
        "current_version": row.current_version, "status": item.status, "result_count": item.result_count,
        "executed_by_id": item.executed_by_id, "executed_by_name": row.executed_by, "executed_at": item.executed_at,
        "notes": row.notes, "duration_minutes": row.duration_minutes, "ran_version": row.ran_version,
        "failed_steps": int(row.failed_steps or 0),
        "assigned_to_id": item.assigned_to_id, "assigned_to_name": row.assigned_to, "assigned_at": item.assigned_at,
    }


def _assigned(assigned_to: str, user_id: uuid.UUID) -> Any:
    """The case filter by assignee: ``me``, ``none`` or a user id."""
    if assigned_to == vocab.NOBODY:
        return _ITEM.assigned_to_id.is_(None)
    if assigned_to == vocab.MINE:
        return _ITEM.assigned_to_id == user_id
    try:
        return _ITEM.assigned_to_id == uuid.UUID(assigned_to)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=vocab.ASSIGNED_FILTER_INVALID) from exc


async def list_run_items(
    db: AsyncSession, run: TestPlanRun, *, user_id: uuid.UUID, page: int, size: int,
    status: Optional[str] = None, search: Optional[str] = None, assigned_to: Optional[str] = None,
) -> dict[str, Any]:
    """The run's cases in plan order. ``user_id`` is who ``assigned_to="me"`` means."""
    wanted: list[Any] = [_ITEM.run_id == run.id]
    if status:
        if status not in vocab.ITEM_STATUSES:
            raise HTTPException(status_code=422, detail=vocab.STATUS_INVALID)
        wanted.append(_ITEM.status == status)
    if assigned_to:
        wanted.append(_assigned(assigned_to, user_id))
    if search:
        like = like_contains(search)
        wanted.append(or_(_ITEM.case_title.ilike(like, escape="\\"), _ITEM.suite_name.ilike(like, escape="\\")))
    total = int(await db.scalar(select(func.count()).select_from(_ITEM).where(*wanted)) or 0)
    rows = (
        await db.execute(
            items_with_result().where(*wanted).order_by(_ITEM.order_index, _ITEM.case_title, _ITEM.id)
            .offset((page - 1) * size).limit(size)
        )
    ).all()
    return {
        "items": [item_facts(row) for row in rows], "total": total, "page": page, "size": size,
        "pages": _pages(total, size),
    }


async def run_item_detail(
    db: AsyncSession, run: TestPlanRun, run_item_id: uuid.UUID, reader: User,
) -> dict[str, Any]:
    """One case of the run: what to do, step by step, and every result recorded for it, newest first.

    The next case offered is one ``reader`` can go on with.
    """
    row = (await db.execute(items_with_result().where(_ITEM.id == run_item_id, _ITEM.run_id == run.id))).first()
    if row is None:
        raise HTTPException(status_code=404, detail=vocab.ITEM_NOT_FOUND)
    item: TestPlanRunItem = row[0]
    steps = await version_steps(db, item)
    found = await results_of(db, item)
    step_rows = (
        await db.execute(
            select(_STEP).where(_STEP.result_id.in_([result.id for result, _name in found]))
            .order_by(_STEP.step_number)
        )
    ).scalars().all() if found else []
    by_result: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for step in step_rows:
        by_result.setdefault(step.result_id, []).append(
            {"step_number": step.step_number, "status": step.status, "note": step.note}
        )
    files = await files_of_results(db, [result.id for result, _name in found])
    defects = await defects_of_results(db, [result.id for result, _name in found])
    # What `remove` and `unlink` ask of the reader.
    takes_off_others = bool(files or defects) and await records_for_others(db, run.project_id, reader)
    for file in chain.from_iterable(files.values()):
        file["can_remove"] = takes_off_others or file["uploaded_by_id"] == reader.id
    for defect in chain.from_iterable(defects.values()):
        defect["can_remove"] = takes_off_others or defect["linked_by_id"] == reader.id
    return {
        **item_facts(row), "run_state": run.state, "next_not_run_id": await _next_not_run(db, item, reader.id),
        "record_refusal": await record_refusal(db, item, run.project_id, reader), "file_rules": file_rules(),
        **await _what_to_do(db, item),
        "shared_steps": named_of(steps, await named_in(db, [steps])),
        "recorded": steps is not None,
        "steps": [
            {"step_number": number, "action": str(step.get("action") or ""),
             "expected_result": step.get("expected_result") or None, **link_keys(link_of(step))}
            for number, step in enumerate(steps or [], start=1)
        ],
        "results": [
            {
                "id": result.id, "number": result.number, "status": result.status, "notes": result.notes,
                "duration_minutes": result.duration_minutes, "case_version": result.case_version,
                "recorded_by_id": result.recorded_by_id, "recorded_by_name": name,
                "recorded_at": result.recorded_at, "source": result.source, "steps": by_result.get(result.id, []),
                "files": files.get(result.id, []), "defects": defects.get(result.id, []),
            }
            for result, name in found
        ],
    }


async def _what_to_do(db: AsyncSession, item: TestPlanRunItem) -> dict[str, Any]:
    """The text around the steps, and the files, of the version the item is run at."""
    fields = ("objective", "preconditions", "test_data", "expected_result", "file_ids")
    saved = (
        await db.execute(
            select(*(getattr(TestCaseVersion, name) for name in fields))
            .where(TestCaseVersion.test_case_id == item.test_case_id, TestCaseVersion.version == item.case_version)
        )
    ).first()
    if saved is None:
        saved = (
            await db.execute(
                select(*(getattr(ManagedTestCase, name) for name in fields))
                .where(ManagedTestCase.id == item.test_case_id,
                       func.coalesce(ManagedTestCase.version, 1) == item.case_version)
            )
        ).first()
    found = {name: getattr(saved, name, None) if saved is not None else None for name in fields}
    file_ids = found.pop("file_ids")
    return {**found, "files": files_of(file_ids, await files_in(db, [file_ids]))}


async def _next_not_run(db: AsyncSession, item: TestPlanRunItem, user_id: uuid.UUID) -> Optional[uuid.UUID]:
    """The next case without a result: the reader's own first, then nobody's, then the others'.

    Within each, the ones after this case in the list's order, then from the
    list's start.
    """
    here = [literal(value) for value in (item.order_index, item.case_title, item.id)]
    order = (_ITEM.order_index, _ITEM.case_title, _ITEM.id)
    whose = case((_ITEM.assigned_to_id == user_id, 0), (_ITEM.assigned_to_id.is_(None), 1), else_=2)
    later = case((tuple_(*order) > tuple_(*here), 0), else_=1)
    following: Optional[uuid.UUID] = await db.scalar(
        select(_ITEM.id).where(_ITEM.run_id == item.run_id, _ITEM.status == vocab.NOT_RUN, _ITEM.id != item.id)
        .order_by(whose, later, *order).limit(1)
    )
    return following
