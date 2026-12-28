"""Shared steps: steps written once and used in many test cases (TM-6 L2).

Behind the project's ``test_case_shared_steps`` flag: off, every route answers
404 with one sentence, after the project-access check. Every member reads;
QA_ENGINEER adds, changes and removes them, as with templates.

A test case takes them through the older routes: a step with
``shared_block_id`` and ``shared_block_version`` when a case or a template is
saved, and ``POST /cases/bulk`` with ``update_shared_steps`` to take cases to
the newest version.
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_active_user, human_case_decision, require_role, resolve_project_scope
from app.db.postgres import get_db
from app.models.postgres import SharedStepBlock, User, UserRole
from app.models.schemas import (
    SharedStepsCreate,
    SharedStepsDeleteResponse,
    SharedStepsDetailResponse,
    SharedStepsListResponse,
    SharedStepsUpdate,
    SharedStepsVersionResponse,
)
from app.routers.test_management_shared import require_shared_steps_access
from app.services import shared_step_service as service
from app.services import shared_step_vocab as vocab

router = APIRouter()


async def _project(db: AsyncSession, project_id: Optional[uuid.UUID], user: User) -> uuid.UUID:
    if project_id is None:
        raise HTTPException(status_code=422, detail=vocab.NEEDS_PROJECT)
    await resolve_project_scope(db, user, str(project_id))
    await service.require_shared_steps(db, project_id, user)
    return project_id


@router.get("/shared-steps", response_model=SharedStepsListResponse)
async def list_shared_steps(
    project_id: Optional[uuid.UUID] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """The project's shared steps by name, with how many test cases have them and how many an older version."""
    wanted = await _project(db, project_id, current_user)
    return {"project_id": wanted, "items": await service.listed(db, wanted), "max_blocks": vocab.MAX_BLOCKS}


# activity: none - shared steps are no case; the audit log has who added them.
@router.post("/shared-steps", response_model=SharedStepsDetailResponse, status_code=status.HTTP_201_CREATED)
@human_case_decision("shared_steps_edit")
async def create_shared_steps(
    payload: SharedStepsCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
):
    """Add shared steps, at version 1. At most 500 per project, with at most 50 steps each."""
    await _project(db, payload.project_id, current_user)
    block = await service.create(
        db, payload.project_id, current_user, name=payload.name, description=payload.description,
        steps=[step.model_dump() for step in payload.steps],
    )
    await db.commit()
    await db.refresh(block)
    return await service.detail(db, block)


@router.get("/shared-steps/{block_id}", response_model=SharedStepsDetailResponse)
async def get_shared_steps(
    block: SharedStepBlock = Depends(require_shared_steps_access),
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """The steps as they are now, and the test cases that have them."""
    return await service.detail(db, block)


@router.get("/shared-steps/{block_id}/versions", response_model=list[SharedStepsVersionResponse])
async def list_shared_steps_versions(
    limit: int = Query(200, ge=1, le=200),
    block: SharedStepBlock = Depends(require_shared_steps_access),
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """The versions of the steps, the newest first."""
    return await service.versions(db, block, limit)


# activity: none - shared steps are no case; the audit log has what changed.
@router.patch("/shared-steps/{block_id}", response_model=SharedStepsDetailResponse)
@human_case_decision("shared_steps_edit")
async def update_shared_steps(
    payload: SharedStepsUpdate,
    block: SharedStepBlock = Depends(require_shared_steps_access),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
):
    """Change shared steps. Other steps are a new version, which no test case has until it is updated.

    409 when ``expected_version`` is not the current version.
    """
    changed = await service.change(db, block, payload.model_dump(exclude_unset=True), current_user)
    await db.commit()
    return await service.detail(db, changed)


# activity: none - shared steps are no case; the audit log has the ones that went.
@router.delete("/shared-steps/{block_id}", response_model=SharedStepsDeleteResponse)
@human_case_decision("shared_steps_edit")
async def delete_shared_steps(
    block: SharedStepBlock = Depends(require_shared_steps_access),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
):
    """Take shared steps off the list. The test cases that have them keep the steps."""
    gone = await service.remove(db, block, current_user)
    await db.commit()
    return gone
