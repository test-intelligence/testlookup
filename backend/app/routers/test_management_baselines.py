"""Baselines: freeze a named set of case versions, read it, compare two (TM-3 V3).

Behind the project flag ``test_baselines``: off, every route answers 404 with
one sentence, after the project-access check. Reading is open to every member.
Freezing needs QA_ENGINEER; deleting needs QA_LEAD and a reason. There is no
route that edits a baseline: a newer one replaces it (``supersedes_id``).
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    get_current_active_user,
    require_role,
    resolve_project_scope,
    resolve_release_query_scope,
)
from app.db.postgres import get_db
from app.models.postgres import TestBaseline, User, UserRole
from app.models.schemas import (
    TestBaselineCompareResponse,
    TestBaselineCreate,
    TestBaselineDelete,
    TestBaselineDetailResponse,
    TestBaselineItemListResponse,
    TestBaselineListResponse,
    TestBaselinePreviewRequest,
    TestBaselinePreviewResponse,
    TestBaselineSource,
)
from app.routers.test_management_shared import require_baseline_access
from app.routers.test_management_signatures import signed_by
from app.services import test_baseline_service as baselines
from app.services import test_baseline_vocab as vocab
from app.services import test_signature_vocab as signature_vocab
from app.services.test_management_service import parse_case_list_filters

router = APIRouter()


async def _source(
    db: AsyncSession, project_id: uuid.UUID, sent: TestBaselineSource, user: User, *, lock: bool = False,
) -> baselines.Source:
    """The request's source, checked: the plan is this project's, the filters are the case list's own."""
    if sent.kind == vocab.PLAN and sent.plan_id is not None:
        return baselines.Source(vocab.PLAN, plan=await baselines.load_plan(db, project_id, sent.plan_id, lock=lock))
    filters, _single = await parse_case_list_filters(
        db, user, project_id=project_id, status=sent.status, test_type=sent.test_type, priority=sent.priority,
        automation=sent.automation or None, requirement=sent.requirement, folder=sent.folder,
        subfolders=sent.subfolders, custom_field=sent.custom_field,
    )
    return baselines.Source(sent.kind, filters=filters, search=sent.search, suite_name=sent.suite_name)


@router.get("/baselines", response_model=TestBaselineListResponse)
async def list_test_baselines(
    project_id: Optional[uuid.UUID] = None,
    release_id: Optional[uuid.UUID] = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=vocab.PAGE_SIZE_MAX),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """The project's baselines, newest first; ``release_id`` keeps those of one release."""
    if project_id is None:
        raise HTTPException(status_code=422, detail=vocab.NEEDS_PROJECT)
    await resolve_project_scope(db, current_user, str(project_id))
    await baselines.require_baselines(db, project_id, current_user)
    if release_id is not None:
        await resolve_release_query_scope(db, str(release_id), current_user)
    return await baselines.list_baselines(db, project_id, page=page, size=size, release_id=release_id)


@router.post("/baselines/preview", response_model=TestBaselinePreviewResponse)
async def preview_test_baseline(
    payload: TestBaselinePreviewRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
):
    """How many cases a baseline taken now would hold, by status. Saves nothing."""
    await resolve_project_scope(db, current_user, str(payload.project_id))
    await baselines.require_baselines(db, payload.project_id, current_user)
    source = await _source(db, payload.project_id, payload.source, current_user)
    return await baselines.preview(db, payload.project_id, source)


@router.post("/baselines", response_model=TestBaselineDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_test_baseline(
    payload: TestBaselineCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
    request: Request = None,  # type: ignore[assignment]  # FastAPI supplies it; a direct call has none
):
    """Freeze the cases the source selects, each at one version: a pinned plan item at its pinned
    version, any other case at its current one.

    422 when nothing matches or more than 20,000 cases do; 409 when the name is
    taken, ``supersedes_id`` names a baseline that was already replaced, or the
    cases are no longer those of ``expected_digest``; 403 ``signature_required``
    when the project requires a ``signature`` and none was sent.
    """
    await resolve_project_scope(db, current_user, str(payload.project_id))
    await baselines.require_baselines(db, payload.project_id, current_user)
    if payload.release_id is not None:
        await resolve_release_query_scope(db, str(payload.release_id), current_user)
    signing = await signed_by(db, request, current_user, payload.signature, signature_vocab.CREATE)
    source = await _source(db, payload.project_id, payload.source, current_user, lock=True)
    baseline = await baselines.create_baseline(
        db, payload.project_id, source, current_user,
        name=payload.name, description=payload.description,
        release_id=payload.release_id, supersedes_id=payload.supersedes_id,
        expected_digest=payload.expected_digest, signing=signing,
    )
    await db.commit()
    await db.refresh(baseline)
    return await baselines.baseline_detail(db, baseline)


@router.get("/baselines/compare", response_model=TestBaselineCompareResponse)
async def compare_test_baselines(
    from_id: uuid.UUID = Query(..., alias="from"),
    to_id: uuid.UUID = Query(..., alias="to"),
    change: Optional[str] = None,
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=vocab.PAGE_SIZE_MAX),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """What differs from one baseline to another: cases added, removed and at another version.

    ``change`` keeps one kind (``added``, ``removed``, ``changed`` or
    ``unchanged``); without it the page lists every difference. For a changed
    case, ``GET /cases/{id}/diff?from=&to=`` says what changed in it.
    """
    before = await require_baseline_access(from_id, db, current_user)
    after = await require_baseline_access(to_id, db, current_user)
    return await baselines.compare_baselines(db, before, after, page=page, size=size, change=change)


@router.get("/baselines/{baseline_id}", response_model=TestBaselineDetailResponse)
async def get_test_baseline(
    baseline_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    baseline: TestBaseline = Depends(require_baseline_access),
):
    """One baseline, how many of its cases changed since, and whether its content still matches its digest."""
    return await baselines.baseline_detail(db, baseline)


@router.get("/baselines/{baseline_id}/items", response_model=TestBaselineItemListResponse)
async def list_test_baseline_items(
    baseline_id: uuid.UUID,
    search: Optional[str] = Query(None, max_length=200),
    state: Optional[str] = None,
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=vocab.PAGE_SIZE_MAX),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    baseline: TestBaseline = Depends(require_baseline_access),
):
    """The frozen cases by title, each with its frozen version and the live case's version and status."""
    return await baselines.baseline_items(
        db, baseline, page=page, size=size, search=(search or "").strip() or None, state=state,
    )


@router.delete("/baselines/{baseline_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_test_baseline(
    baseline_id: uuid.UUID,
    payload: TestBaselineDelete,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
    baseline: TestBaseline = Depends(require_baseline_access),
):
    """Delete a baseline, with a reason. The audit trail keeps its name, size, digest and the reason."""
    await baselines.delete_baseline(db, baseline, payload.reason, current_user)
    await db.commit()
