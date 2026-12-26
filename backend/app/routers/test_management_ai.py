from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ai_request_limit import refuse_past_the_generation_limit
from app.core.deps import get_current_active_user, require_role, resolve_project_scope
from app.core.deps import AI_GENERATE, uses_ai
from app.db.postgres import get_db
from app.models.postgres import User, UserRole
from app.models.schemas import (
    AICoverageAnalysisRequest,
    AICoverageAnalysisResponse,
    AIGenerateTestCasesRequest,
    AIGenerateTestCasesResponse,
    CaseGapReviewRequest,
    CaseDescription,
    AITaskEnqueueResponse,
    AITaskStatusResponse,
    AIReviewTestCaseResponse,
)
from app.services.test_management_ai_service import (
    analyze_case_coverage,
    enqueue_ai_case_generation,
    enqueue_case_requirements,
    generate_ai_cases,
    get_ai_task_status_for_caller,
    review_test_case_with_ai,
)

router = APIRouter()

# W28 (the API role gap): generating cases and the AI review write the case or
# its record, so they take the TESTER floor as a parameter (the decorator
# lines, and their activity-coverage baseline keys, are unchanged). The
# coverage analysis and the task status only read.


@router.post("/cases/ai-generate", response_model=AIGenerateTestCasesResponse)
@uses_ai(AI_GENERATE)
async def ai_generate_cases(
    payload: AIGenerateTestCasesRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
):
    # Tenant guard — caller must be a member of the target project before we
    # persist AI-generated cases into it (matches the /plans/ai-create pattern).
    await resolve_project_scope(db, current_user, str(payload.project_id))
    await refuse_past_the_generation_limit(current_user)
    result = await generate_ai_cases(db, payload, current_user)
    await db.commit()
    return result


# activity: none — the worker audits each new draft after the model checks.
@router.post("/cases/ai-missing/async", response_model=AITaskEnqueueResponse)
@uses_ai(AI_GENERATE)
async def ai_missing_cases_async(
    payload: CaseGapReviewRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
):
    from app.services.case_gap_review import enqueue

    await resolve_project_scope(db, current_user, str(payload.project_id))
    await refuse_past_the_generation_limit(current_user)
    return await enqueue(db, payload, current_user)


# activity: none — extraction previews requirements without changing any project data.
@router.post("/cases/ai-requirements/async", response_model=AITaskEnqueueResponse)
@uses_ai(AI_GENERATE)
async def ai_requirements_async(
    payload: CaseDescription,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
):
    await resolve_project_scope(db, current_user, str(payload.project_id))
    await refuse_past_the_generation_limit(current_user)
    return await enqueue_case_requirements(payload, current_user)


@router.post("/cases/ai-generate/async", response_model=AITaskEnqueueResponse)
@uses_ai(AI_GENERATE)
async def ai_generate_cases_async(
    payload: AIGenerateTestCasesRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
):
    # Verify access before queueing — the worker runs without request context.
    await resolve_project_scope(db, current_user, str(payload.project_id))
    await refuse_past_the_generation_limit(current_user)
    return await enqueue_ai_case_generation(payload, current_user)


@router.get("/cases/ai-task/{task_id}", response_model=AITaskStatusResponse)
async def get_ai_task_status(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    # 404 unless an AI enqueue recorded this id and the caller queued it or
    # can access its project: the result backend holds every task's result.
    return await get_ai_task_status_for_caller(db, task_id, current_user)


@router.post("/cases/{case_id}/ai-review", response_model=AIReviewTestCaseResponse)
@uses_ai(AI_GENERATE)
async def ai_review_case(
    case_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
):
    await refuse_past_the_generation_limit(current_user)
    result = await review_test_case_with_ai(db, case_id, current_user)
    await db.commit()
    return result


@router.post("/cases/ai-coverage", response_model=AICoverageAnalysisResponse)
@uses_ai(AI_GENERATE)
async def ai_coverage_analysis(
    payload: AICoverageAnalysisRequest,
    db: AsyncSession = Depends(get_db),
    # It writes nothing, but it is a model call charged to the project, so it
    # takes the QA_ENGINEER floor (a VIEWER started it before).
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
):
    # Tenant guard — coverage analysis reads the project's existing cases and
    # sends their titles/objectives to the LLM; block cross-project access.
    await resolve_project_scope(db, current_user, str(payload.project_id))
    await refuse_past_the_generation_limit(current_user)
    return await analyze_case_coverage(db, payload)
