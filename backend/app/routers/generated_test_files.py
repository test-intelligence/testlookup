"""Human review of generated test files. No public authoring or verdict endpoint."""

from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_active_user, get_db, require_role
from app.models.postgres import ManagedTestCase, User, UserRole
from app.routers.test_management_shared import require_case_access
from app.services import generated_test_files as files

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


@router.post(_PATH + "/{file_id}/review", response_model=files.FileRead)
async def review_generated_test(
    file_id: UUID,
    payload: files.Review,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
    case: ManagedTestCase = Depends(require_case_access),
):
    response.headers["Cache-Control"] = "no-store"
    return await files.review(db, case, file_id, payload, current_user)
