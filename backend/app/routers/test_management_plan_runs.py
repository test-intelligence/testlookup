"""Test plan runs: run a plan many times and keep every result (TM-5 X1 to X3).

Behind the project flag ``test_plan_runs``: off, every route answers 404 with
one sentence, after the project-access check. Reading is open to every member.
Starting, editing, closing and deleting a run follow the plan's own floor
(``testplan.write``), recording a result needs ``testplan.execute``, and
reopening a closed run needs ``testplan.schedule`` and a reason.

The path parameter is ``plan_run_id``: a ``run_id`` in this API is an
automated run.
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_active_user, require_permission, resolve_release_query_scope
from app.core.permissions import Permission
from app.db.postgres import get_db
from app.models.postgres import TestPlan, TestPlanRun, User
from app.models.schemas import (
    TestPlanRunCasesAdded,
    TestPlanRunCreate,
    TestPlanRunDetailResponse,
    TestPlanRunItemDetailResponse,
    TestPlanRunItemListResponse,
    TestPlanRunListResponse,
    TestPlanRunReopen,
    TestPlanRunResultCreate,
    TestPlanRunUpdate,
)
from app.routers.test_management_shared import require_plan_access, require_plan_run_access
from app.services import test_plan_run_read_service as reads
from app.services import test_plan_run_service as runs
from app.services import test_plan_run_vocab as vocab

router = APIRouter()


@router.get("/plans/{plan_id}/runs", response_model=TestPlanRunListResponse)
async def list_test_plan_runs(
    plan_id: uuid.UUID,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=vocab.PAGE_SIZE_MAX),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    plan: TestPlan = Depends(require_plan_access),
):
    """The plan's runs, newest first, each with its counts. The newest is the one the plan shows."""
    await runs.require_runs(db, plan.project_id, current_user)
    return await reads.list_runs(db, plan, page=page, size=size)


@router.post("/plans/{plan_id}/runs", response_model=TestPlanRunDetailResponse, status_code=status.HTTP_201_CREATED)
async def start_test_plan_run(
    plan_id: uuid.UUID,
    payload: TestPlanRunCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_WRITE)),
    plan: TestPlan = Depends(require_plan_access),
):
    """Start a run with every case of the plan, each at its pinned version (else its current one).

    The plan then shows this run: its items are not run and its counters start
    again. What the runs before it hold does not change. Results recorded
    before runs existed are put into a run named "Imported results" first.
    """
    await runs.require_runs(db, plan.project_id, current_user)
    if payload.release_id is not None:
        await resolve_release_query_scope(db, str(payload.release_id), current_user)
    run = await runs.start_run(
        db, plan.id, current_user, name=payload.name, release_id=payload.release_id, build=payload.build,
    )
    await db.commit()
    return await reads.run_detail(db, run.id)


@router.get("/plan-runs/{plan_run_id}", response_model=TestPlanRunDetailResponse)
async def get_test_plan_run(
    plan_run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """One run with its counts, and how many cases its plan gained since."""
    return await reads.run_detail(db, run.id)


@router.patch("/plan-runs/{plan_run_id}", response_model=TestPlanRunDetailResponse)
async def update_test_plan_run(
    plan_run_id: uuid.UUID,
    payload: TestPlanRunUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_WRITE)),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """Change the name, the release or the build of an open run. 409 when it is closed."""
    if payload.release_id is not None:
        await resolve_release_query_scope(db, str(payload.release_id), current_user)
    await runs.update_run(db, run, payload.model_dump(exclude_unset=True), current_user)
    await db.commit()
    return await reads.run_detail(db, run.id)


@router.delete("/plan-runs/{plan_run_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_test_plan_run(
    plan_run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_WRITE)),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """Delete a run nothing was recorded in, for example one started by mistake. 409 when it has results."""
    await runs.delete_empty_run(db, run, current_user)
    await db.commit()


@router.post("/plan-runs/{plan_run_id}/close", response_model=TestPlanRunDetailResponse)
async def close_test_plan_run(
    plan_run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_WRITE)),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """Close the run: it takes no more results and no edits."""
    await runs.close_run(db, run, current_user)
    await db.commit()
    return await reads.run_detail(db, run.id)


@router.post("/plan-runs/{plan_run_id}/reopen", response_model=TestPlanRunDetailResponse)
async def reopen_test_plan_run(
    plan_run_id: uuid.UUID,
    payload: TestPlanRunReopen,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_SCHEDULE)),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """Open a closed run again, with a reason. The audit trail keeps the reason."""
    await runs.reopen_run(db, run, payload.reason, current_user)
    await db.commit()
    return await reads.run_detail(db, run.id)


@router.post("/plan-runs/{plan_run_id}/add-new-cases", response_model=TestPlanRunCasesAdded)
async def add_new_cases_to_test_plan_run(
    plan_run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_WRITE)),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """Add the cases the plan gained since the run was started, not run yet."""
    added = await runs.add_new_cases(db, run, current_user)
    await db.commit()
    return {"added": added}


@router.get("/plan-runs/{plan_run_id}/items", response_model=TestPlanRunItemListResponse)
async def list_test_plan_run_items(
    plan_run_id: uuid.UUID,
    item_status: Optional[str] = Query(None, alias="status", max_length=30),
    search: Optional[str] = Query(None, max_length=200),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=vocab.PAGE_SIZE_MAX),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """The run's cases in plan order, each with its newest result."""
    return await reads.list_run_items(
        db, run, page=page, size=size, status=item_status, search=(search or "").strip() or None,
    )


@router.get("/plan-runs/{plan_run_id}/items/{run_item_id}", response_model=TestPlanRunItemDetailResponse)
async def get_test_plan_run_item(
    plan_run_id: uuid.UUID,
    run_item_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """One case of the run: its steps at the run's version, and every result recorded for it."""
    return await reads.run_item_detail(db, run, run_item_id)


@router.post(
    "/plan-runs/{plan_run_id}/items/{run_item_id}/results", response_model=TestPlanRunItemDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def record_test_plan_run_result(
    plan_run_id: uuid.UUID,
    run_item_id: uuid.UUID,
    payload: TestPlanRunResultCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_EXECUTE)),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """Record a result, for the case as a whole or step by step. Earlier results are kept.

    Without ``status`` it follows from the steps. A failed step makes the
    result failed; another status then needs ``notes`` (422). 409 when the run
    is closed.
    """
    item = await runs.record_run_result(
        db, run, run_item_id, current_user, status=payload.status, notes=payload.notes,
        duration_minutes=payload.duration_minutes,
        steps=[(step.step_number, step.status, step.note) for step in payload.steps],
    )
    await db.commit()
    return await reads.run_item_detail(db, run, item.id)
