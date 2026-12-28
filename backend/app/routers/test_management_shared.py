from __future__ import annotations

import uuid
from typing import cast

import structlog
from fastapi import Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_active_user, resolve_project_scope
from app.db.postgres import get_db
from app.models.postgres import (
    ManagedTestCase,
    SharedStepBlock,
    TestBaseline,
    TestCase,
    TestCaseFieldDefinition,
    TestCaseFile,
    TestCaseFolder,
    TestCaseTemplate,
    TestPlan,
    TestPlanRun,
    TestRun,
    User,
)

logger = structlog.get_logger(__name__)


def row(model_instance, schema_class):
    """Map ORM instance to Pydantic schema using from_attributes."""
    return schema_class.model_validate(model_instance)


async def get_or_404(db: AsyncSession, model, entity_id, detail: str):
    instance = await db.get(model, entity_id)
    if not instance:
        raise HTTPException(status_code=404, detail=detail)
    return instance


async def require_case_access(
    case_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> ManagedTestCase:
    """Dependency: load a ManagedTestCase and enforce the caller's project
    access before any ``/cases/{case_id}*`` handler runs.

    The service helpers (``get_*_or_404``) fetch by PK only, so without this
    every by-id endpoint was a cross-tenant IDOR (read/edit/delete/review of
    another project's test case).
    """
    case = await get_or_404(db, ManagedTestCase, case_id, "Test case not found")
    await resolve_project_scope(db, current_user, str(case.project_id))
    return cast(ManagedTestCase, case)


async def require_case_access_for_review_target(
    case_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> ManagedTestCase | TestCase:
    """Authorize both managed IDs and automation IDs for the review shim.

    The service turns an accessible automation-row ID into the documented 400
    guidance. Unknown or inaccessible IDs remain indistinguishable to callers.
    """
    managed = await db.get(ManagedTestCase, case_id)
    if managed is not None:
        await resolve_project_scope(db, current_user, str(managed.project_id))
        return managed

    result = await db.execute(
        select(TestCase, TestRun.project_id)
        .join(TestRun, TestRun.id == TestCase.test_run_id)
        .where(TestCase.id == case_id)
        .limit(1)
    )
    automation_row = result.first()
    if automation_row is None:
        raise HTTPException(status_code=404, detail="Test case not found")
    test_case, project_id = automation_row
    await resolve_project_scope(db, current_user, str(project_id))
    return cast(TestCase, test_case)


async def require_plan_access(
    plan_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> TestPlan:
    """Dependency: load a TestPlan and enforce project access — same rationale
    as ``require_case_access`` for the ``/plans/{plan_id}*`` surface."""
    plan = await get_or_404(db, TestPlan, plan_id, "Test plan not found")
    await resolve_project_scope(db, current_user, str(plan.project_id))
    return cast(TestPlan, plan)


async def require_baseline_access(
    baseline_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> TestBaseline:
    """Dependency: load a TestBaseline, enforce project access, then the project's ``test_baselines`` flag."""
    from app.services.test_baseline_service import require_baselines  # noqa: PLC0415
    from app.services.test_baseline_vocab import NOT_FOUND  # noqa: PLC0415

    baseline = await get_or_404(db, TestBaseline, baseline_id, NOT_FOUND)
    await resolve_project_scope(db, current_user, str(baseline.project_id))
    await require_baselines(db, baseline.project_id, current_user)
    return cast(TestBaseline, baseline)


async def require_field_access(
    field_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> TestCaseFieldDefinition:
    """Dependency: load a custom field, enforce project access, then the project's ``test_case_custom_fields`` flag."""
    from app.services.test_case_field_service import require_fields  # noqa: PLC0415
    from app.services.test_case_field_vocab import NOT_FOUND  # noqa: PLC0415

    field = await get_or_404(db, TestCaseFieldDefinition, field_id, NOT_FOUND)
    await resolve_project_scope(db, current_user, str(field.project_id))
    await require_fields(db, field.project_id, current_user)
    return cast(TestCaseFieldDefinition, field)


async def require_template_access(
    template_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> TestCaseTemplate:
    """Dependency: load a test case template, enforce project access, then the flag it shares with the fields."""
    from app.services.test_case_field_service import require_fields  # noqa: PLC0415
    from app.services.test_case_field_vocab import TEMPLATE_NOT_FOUND  # noqa: PLC0415

    template = await get_or_404(db, TestCaseTemplate, template_id, TEMPLATE_NOT_FOUND)
    await resolve_project_scope(db, current_user, str(template.project_id))
    await require_fields(db, template.project_id, current_user)
    return cast(TestCaseTemplate, template)


async def require_shared_steps_access(
    block_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> SharedStepBlock:
    """Dependency: load shared steps, enforce project access, then the project's ``test_case_shared_steps`` flag.

    Removed ones read as unknown: only the test cases that have them still name them."""
    from app.services.shared_step_service import require_shared_steps  # noqa: PLC0415
    from app.services.shared_step_vocab import NOT_FOUND  # noqa: PLC0415

    block = await get_or_404(db, SharedStepBlock, block_id, NOT_FOUND)
    await resolve_project_scope(db, current_user, str(block.project_id))
    await require_shared_steps(db, block.project_id, current_user)
    if block.archived_at is not None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return cast(SharedStepBlock, block)


async def require_case_file_access(
    file_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> TestCaseFile:
    """Dependency: load a file of a project's test cases, enforce project access, then its ``test_case_files`` flag."""
    from app.services.test_case_file_service import require_files  # noqa: PLC0415
    from app.services.test_case_file_vocab import NOT_FOUND  # noqa: PLC0415

    file = await get_or_404(db, TestCaseFile, file_id, NOT_FOUND)
    await resolve_project_scope(db, current_user, str(file.project_id))
    await require_files(db, file.project_id, current_user)
    return cast(TestCaseFile, file)


async def require_folder_access(
    folder_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> TestCaseFolder:
    """Dependency: load a TestCaseFolder, enforce project access, then the project's ``test_case_folders`` flag."""
    from app.services.test_case_folder_service import require_folders  # noqa: PLC0415
    from app.services.test_case_folder_vocab import NOT_FOUND  # noqa: PLC0415

    folder = await get_or_404(db, TestCaseFolder, folder_id, NOT_FOUND)
    await resolve_project_scope(db, current_user, str(folder.project_id))
    await require_folders(db, folder.project_id, current_user)
    return cast(TestCaseFolder, folder)


async def require_plan_run_access(
    plan_run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> TestPlanRun:
    """Dependency: load a TestPlanRun, enforce project access, then the project's ``test_plan_runs`` flag."""
    from app.services.test_plan_run_service import require_runs  # noqa: PLC0415
    from app.services.test_plan_run_vocab import NOT_FOUND  # noqa: PLC0415

    run = await get_or_404(db, TestPlanRun, plan_run_id, NOT_FOUND)
    await resolve_project_scope(db, current_user, str(run.project_id))
    await require_runs(db, run.project_id, current_user)
    return cast(TestPlanRun, run)


async def paginate_scalars(db: AsyncSession, query, page: int, size: int):
    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    result = await db.execute(query.offset((page - 1) * size).limit(size))
    return result.scalars().all(), total, -(-total // size)


def apply_model_updates(model_instance, values: dict) -> None:
    for field, value in values.items():
        if field == "status":
            raise ValueError("status updates must use the test-case lifecycle service")
        setattr(model_instance, field, value)
