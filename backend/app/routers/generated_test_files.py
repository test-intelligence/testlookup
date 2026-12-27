"""Human review and explicit requests. Verdicts are private to the isolated worker."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import human_case_decision, get_current_active_user, get_db, require_role
from app.models.postgres import ManagedTestCase, User, UserRole
from app.routers.test_management_shared import require_case_access
from app.services import (
    generated_test_files as files,
    pytest_dispatch as jobs,
    pytest_delivery,
    pytest_delivery_approval as delivery,
)

router = APIRouter()
_PATH = "/cases/{case_id}/generated-tests"


@router.get(_PATH, response_model=list[files.FileRead])
async def read_generated_tests(
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    case: ManagedTestCase = Depends(require_case_access),
):
    response.headers["Cache-Control"] = "no-store"
    return await files.for_case(db, case, current_user)


@router.get(_PATH + "/{file_id}/delivery", response_model=delivery.Preview)
async def preview_pytest_delivery(
    file_id: UUID,
    response: Response,
    revision: int = Query(ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
    case: ManagedTestCase = Depends(require_case_access),
):
    response.headers["Cache-Control"] = "no-store"
    return await delivery.review(db, case, current_user, file_id, revision)


@router.post(_PATH + "/{file_id}/delivery", response_model=delivery.Preview)
@human_case_decision("file_delivery")
async def authorize_pytest_delivery(
    file_id: UUID,
    payload: delivery.Approval,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
    case: ManagedTestCase = Depends(require_case_access),
):
    response.headers["Cache-Control"] = "no-store"
    return await delivery.review(
        db, case, current_user, file_id, payload.revision, payload
    )


@router.get(_PATH + "/{file_id}/patch", response_class=Response)
async def download_generated_test_patch(
    file_id: UUID,
    revision: int = Query(ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
    case: ManagedTestCase = Depends(require_case_access),
):
    data = await pytest_delivery.download(db, case, file_id, revision, current_user)
    return Response(
        data,
        media_type="text/x-diff",
        headers={
            "Content-Disposition": f'attachment; filename="testlookup-{file_id}.patch"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get(_PATH + "/job", response_model=jobs.Status)
async def generated_test_job(
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
    case: ManagedTestCase = Depends(require_case_access),
):
    response.headers["Cache-Control"] = "no-store"
    return await jobs.request(db, case, current_user)


@router.post(_PATH + "/job", response_model=jobs.Status, status_code=202)
async def request_generated_test_job(
    payload: jobs.Start,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
    case: ManagedTestCase = Depends(require_case_access),
):
    response.headers["Cache-Control"] = "no-store"
    return await jobs.request(db, case, current_user, payload)


@router.post(_PATH + "/{file_id}/review", response_model=files.FileRead)
@human_case_decision("file_review")
async def review_generated_test(
    file_id: UUID,
    payload: files.Review,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
    case: ManagedTestCase = Depends(require_case_access),
):
    response.headers["Cache-Control"] = "no-store"
    result = await files.review(db, case, file_id, payload, current_user)
    if payload.action == "confirm_with_defect":
        from app.services.cache_service import bump_analytics_epoch

        project = case.project_id
        await db.commit()
        await bump_analytics_epoch(project)
    return result
