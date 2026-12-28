"""Test plan runs: run a plan many times, share out the cases, report on it (TM-5 X1 to X3, X5, X6, X8).

Behind the project flag ``test_plan_runs``: off, every route answers 404 with
one sentence, after the project-access check. Reading is open to every member.
Starting, editing, closing and deleting a run follow the plan's own floor
(``testplan.write``), recording a result needs ``testplan.execute``.
Assigning cases needs ``testplan.schedule``, and so does reopening a closed
run, with a reason. A case assigned to somebody else takes a result from a QA
engineer or above only.

The path parameter is ``plan_run_id``: a ``run_id`` in this API is an
automated run.
"""
from __future__ import annotations

import uuid
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Header, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    TESTPLAN_EXECUTE_SCOPE,
    get_current_active_user,
    require_permission,
    resolve_project_scope,
    resolve_release_query_scope,
    takes_narrow_scope,
)
from app.core.permissions import Permission
from app.db.postgres import get_db
from app.models.postgres import TestPlan, TestPlanRun, User
from app.models.schemas import (
    MyExecutionListResponse,
    TestPlanRunAssign,
    TestPlanRunAssigned,
    TestPlanRunAssignOptions,
    TestPlanRunCasesAdded,
    TestPlanRunClose,
    TestPlanRunCreate,
    TestPlanRunDetailResponse,
    TestPlanRunItemDetailResponse,
    TestPlanRunItemListResponse,
    TestPlanRunListResponse,
    TestPlanRunReopen,
    TestPlanRunReportResponse,
    TestPlanRunResultCreate,
    TestPlanRunStartedResponse,
    TestPlanRunUpdate,
)
from app.routers.mcp_write_approvals import enforce_execution_approval
from app.routers.test_management_shared import require_plan_access, require_plan_run_access
from app.routers.test_management_signatures import signed_by
from app.services import mcp_test_management_writes as assistant_writes
from app.services import test_plan_run_assignment_service as assignments
from app.services import test_plan_run_read_service as reads
from app.services import test_plan_run_report_service as reports
from app.services import test_plan_run_service as runs
from app.services import test_plan_run_vocab as vocab
from app.services import test_signature_vocab as signature_vocab
from app.services.mcp_write_approval_service import EXECUTION_HEADER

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


@router.post("/plans/{plan_id}/runs", response_model=TestPlanRunStartedResponse, status_code=status.HTTP_201_CREATED)
@takes_narrow_scope(TESTPLAN_EXECUTE_SCOPE)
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

    With ``environment_ids`` one run is started for each environment. The plan
    shows the last of them, which is the one answered; ``started`` has all.
    """
    await runs.require_runs(db, plan.project_id, current_user)
    if payload.release_id is not None:
        await resolve_release_query_scope(db, str(payload.release_id), current_user)
    started = await runs.start_runs(
        db, plan.id, current_user, name=payload.name, release_id=payload.release_id, build=payload.build,
        environment_ids=payload.environment_ids,
    )
    await db.commit()
    return {**await reads.run_detail(db, started[-1].id), "started": [run.id for run in started]}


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
    """Change the name, release, build or environment of an open run. 409 when it is closed."""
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
    payload: Optional[TestPlanRunClose] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_WRITE)),
    run: TestPlanRun = Depends(require_plan_run_access),
    request: Request = None,  # type: ignore[assignment]  # FastAPI supplies it; a direct call has none
):
    """Close the run: it takes no more results and no edits.

    409 when results were recorded after ``expected_digest`` was read; 403
    ``signature_required`` when the project requires a ``signature`` and none
    was sent.
    """
    signing = await signed_by(
        db, request, current_user, payload.signature if payload else None, signature_vocab.CLOSE,
    )
    await runs.close_run(
        db, run, current_user, expected_digest=payload.expected_digest if payload else None, signing=signing,
    )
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
    assigned_to: Optional[str] = Query(None, max_length=36, description='"me", "none" or a user id'),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=vocab.PAGE_SIZE_MAX),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """The run's cases in plan order, each with its newest result."""
    return await reads.list_run_items(
        db, run, user_id=current_user.id, page=page, size=size, status=item_status,
        search=(search or "").strip() or None, assigned_to=assigned_to or None,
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
    return await reads.run_item_detail(db, run, run_item_id, current_user)


@router.post(
    "/plan-runs/{plan_run_id}/items/{run_item_id}/results", response_model=TestPlanRunItemDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
@takes_narrow_scope(TESTPLAN_EXECUTE_SCOPE)
async def record_test_plan_run_result(
    plan_run_id: uuid.UUID,
    run_item_id: uuid.UUID,
    payload: TestPlanRunResultCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_EXECUTE)),
    run: TestPlanRun = Depends(require_plan_run_access),
    mcp_approval_id: Annotated[Optional[uuid.UUID], Header(alias=EXECUTION_HEADER)] = None,
):
    """Record a result, for the case as a whole or step by step. Earlier results are kept.

    Without ``status`` it follows from the steps. A failed step makes the
    result failed; another status then needs ``notes`` (422). 409 when the run
    is closed. 403 when the case is assigned to somebody else and the caller
    is below QA engineer.
    """
    # TM-8 W2: an assistant's proposal that a person approved, recorded exactly as it was approved.
    await enforce_execution_approval(
        db, approval_id=mcp_approval_id, action=assistant_writes.RECORD, user=current_user,
        arguments={"plan_run_id": str(plan_run_id), "run_item_id": str(run_item_id),
                   **payload.model_dump(mode="json", exclude_unset=True)},
    )
    item = await runs.record_run_result(
        db, run, run_item_id, current_user, status=payload.status, notes=payload.notes,
        duration_minutes=payload.duration_minutes,
        steps=[(step.step_number, step.status, step.note) for step in payload.steps],
    )
    await db.commit()
    return await reads.run_item_detail(db, run, item.id, current_user)


# ── assignment (X5) ──────────────────────────────────────────────────────────


@router.get("/plan-runs/{plan_run_id}/assign-options", response_model=TestPlanRunAssignOptions)
async def get_test_plan_run_assign_options(
    plan_run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_SCHEDULE)),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """Who the run's cases can be assigned to, and its suites with how many cases each has."""
    return await assignments.assignment_options(db, run)


@router.post("/plan-runs/{plan_run_id}/assign", response_model=TestPlanRunAssigned)
async def assign_test_plan_run_cases(
    plan_run_id: uuid.UUID,
    payload: TestPlanRunAssign,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_SCHEDULE)),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """Assign cases of an open run to a person, or to nobody: chosen ones, one suite, or all of them.

    The person gets one notification in the app. 409 when the run is closed;
    422 when the person is not an active member who may record results.
    """
    answer = await assignments.assign_cases(
        db, run, current_user, assignee_id=payload.assignee_id, scope=payload.scope,
        run_item_ids=payload.run_item_ids, suite_name=payload.suite_name,
    )
    await db.commit()
    return answer


@router.get("/my-executions", response_model=MyExecutionListResponse)
async def list_my_executions(
    project_id: Optional[uuid.UUID] = None,
    to_do: bool = Query(True, description="Only the cases without a result"),
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=vocab.PAGE_SIZE_MAX),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """The cases of open runs that are assigned to me, the longest assigned first.

    Without ``project_id``, over every project I can open. With test plan runs
    off, ``enabled`` is false and the list is empty.
    """
    pinned, allowed = await resolve_project_scope(db, current_user, str(project_id) if project_id else None)
    return await assignments.my_executions(
        db, current_user, project_id=pinned, allowed=allowed, to_do=to_do, page=page, size=size,
    )


# ── report (X8) ──────────────────────────────────────────────────────────────


@router.get("/plan-runs/{plan_run_id}/report", response_model=TestPlanRunReportResponse)
async def get_test_plan_run_report(
    plan_run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """Progress and results of a run: by suite, person and environment, over time, and what failed or is blocked."""
    return await reports.run_report(db, run)
