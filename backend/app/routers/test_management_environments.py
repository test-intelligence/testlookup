"""A project's test environments: the list a test plan run is started from (TM-5 X6).

Behind the flag of the runs, ``test_plan_runs``: off, every route answers 404
with one sentence, after the project-access check. Reading is open to every
member. Adding, changing and deleting need ``testplan.schedule``.
"""
from __future__ import annotations

import uuid
from typing import cast

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_active_user, require_permission, resolve_project_scope
from app.core.permissions import Permission
from app.db.postgres import get_db
from app.models.postgres import TestEnvironment, User
from app.models.schemas import (
    TestEnvironmentCreate,
    TestEnvironmentListResponse,
    TestEnvironmentResponse,
    TestEnvironmentUpdate,
)
from app.routers.test_management_shared import get_or_404
from app.services import test_environment_service as environments
from app.services import test_environment_vocab as vocab
from app.services.test_plan_run_service import require_runs

router = APIRouter()


async def _project(db: AsyncSession, project_id: uuid.UUID, user: User) -> None:
    await resolve_project_scope(db, user, str(project_id))
    await require_runs(db, project_id, user)


async def require_environment_access(
    environment_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> TestEnvironment:
    """Dependency: load a TestEnvironment, enforce project access, then the project's flag."""
    environment = await get_or_404(db, TestEnvironment, environment_id, vocab.NOT_FOUND)
    await _project(db, environment.project_id, current_user)
    return cast(TestEnvironment, environment)


@router.get("/environments", response_model=TestEnvironmentListResponse)
async def list_test_environments(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """The project's environments by name, each with how many runs name it."""
    await _project(db, project_id, current_user)
    return {"items": await environments.list_environments(db, project_id)}


# activity: none - the project's list of environments, a setting; the audit log has who changed it and how. A run started on one is in the feed.
@router.post("/environments", response_model=TestEnvironmentResponse, status_code=status.HTTP_201_CREATED)
async def create_test_environment(
    payload: TestEnvironmentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_SCHEDULE)),
):
    """Add an environment. 409 when the project has one with this name, whatever its capitals."""
    await _project(db, payload.project_id, current_user)
    environment = await environments.create_environment(
        db, payload.project_id, current_user, name=payload.name, type=payload.type,
    )
    await db.commit()
    return environments.environment_facts(environment)


# activity: none - the project's list of environments, a setting; the audit log has who changed it and how. A run started on one is in the feed.
@router.patch("/environments/{environment_id}", response_model=TestEnvironmentResponse)
async def update_test_environment(
    environment_id: uuid.UUID,
    payload: TestEnvironmentUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_SCHEDULE)),
    environment: TestEnvironment = Depends(require_environment_access),
):
    """Change the name or the type. Its runs, closed ones too, show the new name."""
    await environments.update_environment(db, environment, payload.model_dump(exclude_unset=True), current_user)
    await db.commit()
    return environments.environment_facts(environment, runs=await environments.runs_of(db, environment.id))


# activity: none - the project's list of environments, a setting; the audit log has who changed it and how. A run started on one is in the feed.
@router.delete("/environments/{environment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_test_environment(
    environment_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.TESTPLAN_SCHEDULE)),
    environment: TestEnvironment = Depends(require_environment_access),
):
    """Take an environment off the list. The runs that named it keep the name."""
    await environments.delete_environment(db, environment, current_user)
    await db.commit()
