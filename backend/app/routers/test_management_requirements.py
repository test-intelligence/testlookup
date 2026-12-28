"""Requirement records, the coverage matrix and the look-up in the project's tracker (TM-7).

Behind the flag of the links, ``test_case_requirement_traceability``: off,
every route answers 404 with one sentence, after the project-access check.
Every member reads. Adding, changing, retiring and deleting a requirement, and
choosing where keys are looked up, need ``requirement.write``. Linking one to a test case is the older route,
``POST /cases/{case_id}/requirements``.
"""
from __future__ import annotations

import uuid
from typing import Optional, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_active_user, require_permission, resolve_project_scope, resolve_release_query_scope
from app.core.permissions import Permission
from app.core.test_library_vocab import TRACEABILITY_NEEDS_PROJECT, TRACEABILITY_OFF
from app.db.postgres import get_db
from app.models.postgres import Requirement, User
from app.models.schemas import (
    RequirementCreate,
    RequirementLookupChoice,
    RequirementLookupQueued,
    RequirementLookupRequest,
    RequirementLookupSettings,
    RequirementMatrixResponse,
    RequirementRead,
    RequirementUpdate,
)
from app.routers.test_management_shared import get_or_404
from app.services import requirement_lookup_service as lookup
from app.services import requirement_matrix_service as matrices
from app.services import requirement_service as requirements
from app.services import requirement_vocab as vocab
from app.services.requirement_traceability_service import traceability_enabled
from app.services.test_plan_run_service import runs_enabled

router = APIRouter()
logger = structlog.get_logger(__name__)


async def _project(db: AsyncSession, project_id: uuid.UUID, user: User) -> None:
    await resolve_project_scope(db, user, str(project_id))
    if not await traceability_enabled(db, project_id=project_id, user=user):
        raise HTTPException(status_code=404, detail=TRACEABILITY_OFF)


async def require_requirement_access(
    requirement_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> Requirement:
    """Dependency: load a Requirement, enforce project access, then the project's flag."""
    row = await get_or_404(db, Requirement, requirement_id, vocab.NOT_FOUND)
    await _project(db, row.project_id, current_user)
    return cast(Requirement, row)


@router.get("/traceability/matrix", response_model=RequirementMatrixResponse)
async def get_requirement_matrix(
    project_id: Optional[uuid.UUID] = Query(None),
    release_id: Optional[uuid.UUID] = Query(None),
    baseline_id: Optional[uuid.UUID] = Query(None),
    q: Optional[str] = Query(None, max_length=200),
    coverage: Optional[str] = Query(None, max_length=20),
    result: Optional[str] = Query(None, max_length=20),
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=vocab.PAGE_SIZE_MAX),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """The project's requirements with the test cases that link each one and what came of them.

    ``coverage`` says what the links alone say (``verified``,
    ``partly_verified``, ``related_only``, ``no_link``); ``result`` what closed
    test plan runs say (``verified``, ``partly_verified``, ``failed``,
    ``blocked``, ``not_run``, ``not_covered``). ``release_id`` counts only the
    runs of that release. ``baseline_id`` takes the links as they were frozen
    and only results recorded against the frozen versions. The totals in
    ``summary`` are those of every requirement, whatever the filters.
    """
    if project_id is None:
        raise HTTPException(status_code=422, detail=TRACEABILITY_NEEDS_PROJECT)
    await _project(db, project_id, current_user)
    if release_id is not None:
        await resolve_release_query_scope(db, str(release_id), current_user)
    return await matrices.matrix(
        db, project_id, release_id=release_id, baseline_id=baseline_id, q=q, coverage=coverage or None,
        result=result or None, page=page, size=size,
        with_results=await runs_enabled(db, project_id=project_id, user=current_user),
    )


def _queue_lookup(project_id: uuid.UUID) -> Optional[str]:
    """Queue a look-up of the project's keys; None when the task queue is down."""
    try:
        from app.worker.tasks import look_up_requirements  # noqa: PLC0415

        return str(look_up_requirements.apply_async(kwargs={"project_id": str(project_id)}).id)
    except Exception as exc:  # noqa: BLE001 - the hourly look-up does it later
        logger.warning("requirement_lookup_not_queued", project_id=str(project_id), error_type=type(exc).__name__)
        return None


@router.get("/traceability/look-up", response_model=RequirementLookupSettings)
async def get_requirement_lookup(
    project_id: Optional[uuid.UUID] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Where the project's requirement keys are looked up, how the last look-up went, and what can be chosen."""
    if project_id is None:
        raise HTTPException(status_code=422, detail=TRACEABILITY_NEEDS_PROJECT)
    await _project(db, project_id, current_user)
    return await lookup.lookup_settings(db, project_id)


# activity: none - a project setting; the audit log has who changed it and what it was.
@router.put("/traceability/look-up", response_model=RequirementLookupSettings)
async def set_requirement_lookup(
    payload: RequirementLookupChoice,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.REQUIREMENT_WRITE)),
):
    """Choose Jira, GitHub or GitLab, or null for nowhere. A tracker that is not connected answers 409 with why.

    The first look-up is queued at once. After that the keys are looked up
    every hour, each one at most once a day.
    """
    await _project(db, payload.project_id, current_user)
    if payload.tracker is not None:
        if payload.tracker not in vocab.TRACKERS:
            raise HTTPException(status_code=422, detail=vocab.TRACKER_INVALID)
        reason = await lookup.unavailable_reason(db, payload.project_id, payload.tracker)
        if reason is not None:
            raise HTTPException(status_code=409, detail=reason)
    changed = await lookup.choose_tracker(db, payload.project_id, payload.tracker, current_user)
    await db.commit()
    if changed and payload.tracker is not None:
        _queue_lookup(payload.project_id)
    return await lookup.lookup_settings(db, payload.project_id)


# activity: none - it reads the tracker again; no requirement changes.
@router.post("/traceability/look-up", response_model=RequirementLookupQueued, status_code=status.HTTP_202_ACCEPTED)
async def look_up_requirements_now(
    payload: RequirementLookupRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.REQUIREMENT_WRITE)),
):
    """Look the project's keys up again now, also those that were looked up today."""
    await _project(db, payload.project_id, current_user)
    tracker = await lookup.tracker_of(db, payload.project_id)
    if tracker is None:
        raise HTTPException(status_code=409, detail=vocab.LOOKUP_OFF)
    reason = await lookup.unavailable_reason(db, payload.project_id, tracker)
    if reason is not None:
        raise HTTPException(status_code=409, detail=reason)
    task_id = _queue_lookup(payload.project_id)
    if task_id is None:
        raise HTTPException(
            status_code=503,
            detail="The task queue is unavailable, so nothing was looked up. Try again later.",
        )
    return {"queued": True, "task_id": task_id}


async def _read(db: AsyncSession, row: Requirement) -> dict:
    return requirements.requirement_facts(row, created_by_name=await requirements.creator_name(db, row))


# activity: none - a requirement is planning data; the audit log has who changed it and how. Linking a test case to one is in the feed.
@router.post("/requirements", response_model=RequirementRead, status_code=status.HTTP_201_CREATED)
async def create_requirement(
    payload: RequirementCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.REQUIREMENT_WRITE)),
):
    """Add a requirement. 409 when the project has one with this key, whatever its capitals."""
    await _project(db, payload.project_id, current_user)
    row = await requirements.create(db, payload.project_id, current_user, payload)
    await db.commit()
    return await _read(db, row)


@router.get("/requirements/{requirement_id}", response_model=RequirementRead)
async def get_requirement(
    requirement_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    requirement: Requirement = Depends(require_requirement_access),
):
    """One requirement, with its description."""
    return await _read(db, requirement)


# activity: none - a requirement is planning data; the audit log has who changed it and how. Linking a test case to one is in the feed.
@router.patch("/requirements/{requirement_id}", response_model=RequirementRead)
async def update_requirement(
    requirement_id: uuid.UUID,
    payload: RequirementUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.REQUIREMENT_WRITE)),
    requirement: Requirement = Depends(require_requirement_access),
):
    """Change the title, description or link, or retire (``status`` ``retired``) and restore it.

    A retired requirement keeps its links and counts nowhere.
    """
    row = await requirements.change(db, requirement, payload.model_dump(exclude_unset=True), current_user)
    await db.commit()
    return await _read(db, row)


# activity: none - a requirement is planning data; the audit log has who changed it and how. Linking a test case to one is in the feed.
@router.delete("/requirements/{requirement_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_requirement(
    requirement_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.REQUIREMENT_WRITE)),
    requirement: Requirement = Depends(require_requirement_access),
):
    """Delete a requirement that no test case links; 409 otherwise."""
    await requirements.remove(db, requirement, current_user)
    await db.commit()
