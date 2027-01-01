"""TestSuite + CanonicalTestCase HTTP API (Phase 3).

Two route groups served from one file because they share schemas and a
service module:

  * ``/api/v1/suites`` — CRUD for the first-class suite entity introduced in
    migration 0075. The default suite (``is_default=true``) cannot be
    deleted; promote a different suite to default via the dedicated
    ``set-default`` endpoint so the partial-unique index can never reject a
    direct ``is_default`` write race.
  * ``/api/v1/canonical-test-cases`` — read + relink for the project-scoped
    canonical catalog. Moving a case between suites is the primary write;
    delete/create happen via ingestion or the legacy suite_sync path during
    the dual-write window.

Authorization mirrors the rest of the protected API: list/read for any
authenticated user (filtered by ``get_accessible_project_ids``), mutations
gated by ``QA_ENGINEER``. The default-suite promotion is ``QA_LEAD``+ since
it's a project-wide configuration change.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    get_accessible_project_ids,
    get_current_active_user,
    refuse_write_to_unknown_project,
    require_role,
)
from app.core.refusal_wording import NO_PROJECT_ACCESS_DETAIL
from app.db.postgres import get_db
from app.models.postgres import User, UserRole
from app.models.schemas import (
    CanonicalManagedUnlinkRequest,
    CanonicalPromotionResponse,
    CanonicalRetirementConfirmRequest,
    CanonicalTestCaseBulkLinkRequest,
    CanonicalTestCaseBulkLinkResponse,
    CanonicalTestCaseLinkRequest,
    CanonicalTestCaseListResponse,
    CanonicalTestCaseResponse,
    ManagedTestCaseResponse,
    TestSuiteCreate,
    TestSuiteListResponse,
    TestSuiteResponse,
    TestSuiteUpdate,
)
from app.services.activity.service import ActorRef, record as record_activity
from app.services.suite_review_service import copy_suite_owner
from app.services.test_case_lifecycle_service import lifecycle_actions_for
from app.services.test_management_audit_service import audit_event
from app.services.test_management_metrics_service import emit_staged_test_management_metrics
from app.services import test_suite_service as svc
from app.services.run_environment import resolve_environment

router = APIRouter(tags=["Test Suites"])

#: The suite fields ``PATCH /suites/{id}`` can change (``TestSuiteUpdate``);
#: ``suite.updated`` names the ones whose value differs.
_SUITE_EDIT_FIELDS = ("name", "description", "tags")


# ── helpers ────────────────────────────────────────────────────────────────


async def _enforce_project_access(
    db: AsyncSession,
    user: User,
    project_id: uuid.UUID,
) -> None:
    """Raise 403 if the user can't see this project. ADMIN bypasses (returns None)."""
    accessible = await get_accessible_project_ids(db, user)
    if accessible is None:
        return  # ADMIN — sees everything.
    if project_id not in accessible:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=NO_PROJECT_ACCESS_DETAIL)


def _canonical_to_response(
    c,
    *,
    suite_name: Optional[str] = None,
    last_seen_test_case_id: Optional[uuid.UUID] = None,
    last_seen_at: Optional[datetime] = None,
) -> dict:
    return {
        "id": c.id,
        "project_id": c.project_id,
        "test_suite_id": c.test_suite_id,
        "test_suite_name": suite_name,
        "test_fingerprint": c.test_fingerprint,
        "test_name": c.test_name,
        "class_name": c.class_name,
        "status": c.status,
        "source": c.source,
        "first_seen_run_id": c.first_seen_run_id,
        "last_seen_run_id": c.last_seen_run_id,
        # Optional deep-link target: when the caller resolved the per-run
        # TestCase.id that matches this canonical row's fingerprint in its
        # last-seen run, surface it so the UI can navigate directly to
        # ``/runs/<run>/tests/<case>``. Falls back to None when unresolved.
        "last_seen_test_case_id": last_seen_test_case_id,
        # W13 TCL-07: when that run was created (None = unknown: no run id,
        # or the run is not in this canonical's project). Never guessed.
        "last_seen_at": last_seen_at,
        "deleted_at_run_id": c.deleted_at_run_id,
        "managed_test_case_id": c.managed_test_case_id,
        "retirement_confirmed_at": c.retirement_confirmed_at,
        "retirement_confirmed_by_id": c.retirement_confirmed_by_id,
        "retirement_reason": c.retirement_reason,
        "deleted_observed_at": c.deleted_observed_at,
        "review_tag": c.review_tag,
        "tags": c.tags,
        "run_count": None,
        "created_at": c.created_at,
        "updated_at": c.updated_at,
    }


async def _resolve_last_seen_test_case_ids(
    db: AsyncSession,
    canonicals: list,
) -> dict:
    """For each canonical with a ``last_seen_run_id``, find the matching
    per-run ``TestCase.id`` so the UI can deep-link to the test detail page.

    Returns ``{canonical.id: TestCase.id}``. One query for the whole list —
    matches on ``(test_fingerprint, test_run_id)``.
    """
    from sqlalchemy import select, tuple_
    from app.models.postgres import TestCase

    keys: list[tuple[str, uuid.UUID]] = []
    canonical_by_key: dict[tuple[str, str], uuid.UUID] = {}
    for c in canonicals:
        if c.last_seen_run_id and c.test_fingerprint:
            keys.append((c.test_fingerprint, c.last_seen_run_id))
            canonical_by_key[(c.test_fingerprint, str(c.last_seen_run_id))] = c.id
    if not keys:
        return {}
    rows = (
        await db.execute(
            select(TestCase.id, TestCase.test_fingerprint, TestCase.test_run_id).where(
                tuple_(TestCase.test_fingerprint, TestCase.test_run_id).in_(keys)
            )
        )
    ).all()
    result: dict = {}
    for tc_id, fp, tr_id in rows:
        cid = canonical_by_key.get((fp, str(tr_id)))
        if cid is not None:
            result[cid] = tc_id
    return result


async def _resolve_last_seen_run_times(
    db: AsyncSession,
    canonicals: list,
    *,
    project_id: uuid.UUID,
) -> dict:
    """``{run id: run created_at}`` for the canonicals' ``last_seen_run_id``s.

    W13 TCL-07: the suite page's latest-run cell shows a date, not just the
    run's id. Read by RUN id (one statement for the page's distinct run ids)
    rather than through the per-run result, so the time shows even when that
    result was garbage-collected; scoped to the suite's project, so a run id
    naming another project's run resolves to nothing (no date is shown).
    """
    from sqlalchemy import select
    from app.models.postgres import TestRun

    run_ids = {c.last_seen_run_id for c in canonicals if c.last_seen_run_id}
    if not run_ids:
        return {}
    rows = (
        await db.execute(
            select(TestRun.id, TestRun.created_at).where(
                TestRun.id.in_(run_ids),
                TestRun.project_id == project_id,
            )
        )
    ).all()
    return {run_id: created_at for run_id, created_at in rows}


# ── /api/v1/suites ─────────────────────────────────────────────────────────


@router.get("/api/v1/suites", response_model=TestSuiteListResponse)
async def list_suites(
    project_id: Optional[uuid.UUID] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """List test suites. ``project_id`` scopes to one project; otherwise the
    response covers every project the caller can see (ADMIN: all)."""
    accessible = await get_accessible_project_ids(db, current_user)
    if project_id is not None:
        if accessible is not None and project_id not in accessible:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=NO_PROJECT_ACCESS_DETAIL)
        project_ids: Optional[list[uuid.UUID]] = [project_id]
    else:
        project_ids = None if accessible is None else list(accessible)

    items = await svc.list_test_suites(db, project_ids)
    return {"items": items, "total": len(items)}


@router.post(
    "/api/v1/suites",
    response_model=TestSuiteResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(UserRole.QA_ENGINEER))],
)
async def create_suite(
    payload: TestSuiteCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    await _enforce_project_access(db, current_user, payload.project_id)
    await refuse_write_to_unknown_project(db, current_user, payload.project_id)
    suite = await svc.create_test_suite(
        db,
        project_id=payload.project_id,
        name=payload.name,
        description=payload.description,
        tags=payload.tags,
    )

    # If the caller picked an explicit owner, write the TestSuiteOwner
    # row now. ``set_suite_owner`` enforces the QA_LEAD role gate; the
    # 400 propagates back to the client. Skipping this branch leaves
    # the suite to inherit the project's default QA lead via the
    # read-time fallback in ``resolve_suite_owner`` (or to be seeded
    # later by ``_maybe_seed_default_owner`` on next ingest).
    if payload.owner_user_id is not None:
        from app.services.suite_review_service import set_suite_owner
        await set_suite_owner(
            db,
            project_id=payload.project_id,
            suite_name=suite.name,
            owner_user_id=payload.owner_user_id,
        )

    # TM-4 A3: a suite is part of the catalogue, so its creation is in the sealed trail.
    await audit_event(
        db, "test_suite", suite.id, suite.project_id, "created", current_user,
        new_values={
            "name": suite.name, "description": suite.description,
            "tags": list(suite.tags) if suite.tags is not None else None,
            "owner_user_id": str(payload.owner_user_id) if payload.owner_user_id else None,
        },
    )
    await db.commit()
    await db.refresh(suite)
    return TestSuiteResponse.model_validate({
        **suite.__dict__, "test_case_count": 0,
    })


@router.get("/api/v1/suites/{suite_id}", response_model=TestSuiteResponse)
async def get_suite(
    suite_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    suite = await svc.get_suite_or_404(db, suite_id)
    await _enforce_project_access(db, current_user, suite.project_id)
    items = await svc.list_test_suites(db, [suite.project_id])
    payload = next((s for s in items if s["id"] == suite.id), None)
    if payload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Test suite not found")
    return payload


@router.patch(
    "/api/v1/suites/{suite_id}",
    response_model=TestSuiteResponse,
    dependencies=[Depends(require_role(UserRole.QA_ENGINEER))],
)
async def update_suite(
    suite_id: uuid.UUID,
    payload: TestSuiteUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    suite = await svc.get_suite_or_404(db, suite_id)
    await _enforce_project_access(db, current_user, suite.project_id)
    # A rename re-keys the coverage map's idle tests (VIZ-206), so it is an
    # analytics mutation: bump the epoch after the commit (VIZ-212).
    renamed = payload.name is not None and payload.name.strip() != suite.name
    old_name: str = suite.name
    before: dict[str, object] = {
        "name": old_name,
        "description": suite.description,
        "tags": list(suite.tags) if suite.tags is not None else None,
    }
    await svc.update_test_suite(
        db,
        suite,
        name=payload.name,
        description=payload.description,
        tags=payload.tags,
    )
    # W13 TCL-07: the fields whose value really changed (an identical PATCH
    # records nothing). Recorded HERE, not in test_suite_service, so that
    # module stays non-recording and no other suite handler reads as covered.
    changed = sorted(field for field in _SUITE_EDIT_FIELDS if getattr(suite, field) != before[field])
    if "name" in changed:
        # The owner is keyed by name: carry an explicit one to the new name
        # (the old name keeps its row for the runs that still report it).
        await copy_suite_owner(db, project_id=suite.project_id, from_name=old_name, to_name=suite.name)
    if changed:
        await record_activity(
            db,
            project_id=suite.project_id,
            event_type="suite.updated",
            actor=ActorRef.from_user(current_user),
            entity_id=suite.id,
            entity_label=suite.name,
            before={field: before[field] for field in changed},
            after={field: getattr(suite, field) for field in changed},
            context={"changed": ", ".join(changed)},
        )
        await audit_event(
            db, "test_suite", suite.id, suite.project_id, "updated", current_user,
            old_values={field: before[field] for field in changed},
            new_values={field: getattr(suite, field) for field in changed},
        )
    await db.commit()
    if renamed:
        from app.services.cache_service import bump_analytics_epoch

        await bump_analytics_epoch(suite.project_id)
    await db.refresh(suite)
    return TestSuiteResponse.model_validate({**suite.__dict__, "test_case_count": None})


@router.delete(
    "/api/v1/suites/{suite_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_role(UserRole.QA_LEAD, allow_project_key=True))],
)
async def delete_suite(
    suite_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    suite = await svc.get_suite_or_404(db, suite_id)
    await _enforce_project_access(db, current_user, suite.project_id)
    deleted = {"name": suite.name, "description": suite.description,
               "tags": list(suite.tags) if suite.tags is not None else None}
    project_id = suite.project_id
    await svc.delete_test_suite(db, suite)
    await audit_event(db, "test_suite", suite_id, project_id, "deleted", current_user, old_values=deleted)
    await db.commit()


@router.post(
    "/api/v1/suites/{suite_id}/set-default",
    response_model=TestSuiteResponse,
    dependencies=[Depends(require_role(UserRole.QA_LEAD, allow_project_key=True))],
)
async def set_default(
    suite_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Promote this suite to ``is_default`` within its project (demoting the
    prior default). New ingested test cases without an explicit suite land
    in whichever suite is currently default.
    """
    suite = await svc.get_suite_or_404(db, suite_id)
    await _enforce_project_access(db, current_user, suite.project_id)
    was_default = bool(suite.is_default)
    await svc.set_default_suite(db, suite)
    if not was_default:
        await audit_event(
            db, "test_suite", suite.id, suite.project_id, "set_default", current_user,
            old_values={"is_default": False}, new_values={"is_default": True, "name": suite.name},
        )
    await db.commit()
    await db.refresh(suite)
    return TestSuiteResponse.model_validate({**suite.__dict__, "test_case_count": None})


@router.get(
    "/api/v1/suites/{suite_id}/test-cases",
    response_model=CanonicalTestCaseListResponse,
)
async def list_suite_test_cases(
    suite_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    suite = await svc.get_suite_or_404(db, suite_id)
    await _enforce_project_access(db, current_user, suite.project_id)
    # Unpaged on purpose: SuiteCasesPage selects and bulk-links across the
    # whole suite. Re-audit M7 paged only the flat list below.
    rows, _total = await svc.list_canonical_test_cases(
        db,
        project_ids=[suite.project_id],
        suite_id=suite.id,
    )
    if rows:
        last_seen_map = await _resolve_last_seen_test_case_ids(db, rows)
        run_times = await _resolve_last_seen_run_times(db, rows, project_id=suite.project_id)
        items = [
            _canonical_to_response(
                c,
                suite_name=suite.name,
                last_seen_test_case_id=last_seen_map.get(c.id),
                last_seen_at=run_times.get(c.last_seen_run_id) if c.last_seen_run_id else None,
            )
            for c in rows
        ]
        return {"items": items, "total": len(items)}

    # Legacy fallback — when ``canonical_test_cases`` has nothing linked to
    # this suite (pre-0075 ingests, or sync_canonical_test_cases hasn't
    # caught up), derive the list from per-run ``test_cases`` joined on the
    # suite's name. Keeps /suites/{id} usable for older or partially-synced
    # data; new ingests populate canonical and short-circuit this branch.
    legacy = await svc.list_legacy_suite_test_cases(db, suite)
    # A legacy row IS its latest run's result: its ``created_at`` is that
    # run's creation time, so it doubles as the latest-run date (TCL-07).
    legacy = [{**row, "last_seen_at": row.get("created_at")} for row in legacy]
    return {"items": legacy, "total": len(legacy)}


# ── /api/v1/canonical-test-cases ───────────────────────────────────────────


@router.get(
    "/api/v1/canonical-test-cases",
    response_model=CanonicalTestCaseListResponse,
)
async def list_canonical_cases(
    project_id: Optional[uuid.UUID] = Query(None),
    suite_id: Optional[uuid.UUID] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    accessible = await get_accessible_project_ids(db, current_user)
    if project_id is not None:
        if accessible is not None and project_id not in accessible:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=NO_PROJECT_ACCESS_DETAIL)
        project_ids: Optional[list[uuid.UUID]] = [project_id]
    else:
        project_ids = None if accessible is None else list(accessible)

    # Re-audit M7: this returned every row the caller could see -- measured
    # at 1,237 for an unscoped admin -- and grows by one per new test per
    # project, forever. Same page/size contract as /orphaned below.
    rows, total = await svc.list_canonical_test_cases(
        db,
        project_ids=project_ids,
        suite_id=suite_id,
        status_filter=status_filter,
        page=page,
        size=size,
    )
    return {
        "items": [_canonical_to_response(c) for c in rows],
        "total": total,
        "page": page,
        "size": size,
    }


@router.get(
    "/api/v1/canonical-test-cases/orphaned",
    response_model=CanonicalTestCaseListResponse,
)
async def list_orphaned_canonical_cases(
    project_id: Optional[uuid.UUID] = Query(None),
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    accessible = await get_accessible_project_ids(db, current_user)
    if project_id is not None:
        if accessible is not None and project_id not in accessible:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=NO_PROJECT_ACCESS_DETAIL)
        project_ids: Optional[list[uuid.UUID]] = [project_id]
    else:
        project_ids = None if accessible is None else list(accessible)
    rows, total = await svc.list_orphaned_canonical_cases(
        db, project_ids, page=page, size=size
    )
    return {
        "items": [_canonical_to_response(c) for c in rows],
        "total": total,
        "page": page,
        "size": size,
    }


@router.get(
    "/api/v1/canonical-test-cases/{canonical_id}",
    response_model=CanonicalTestCaseResponse,
)
async def get_canonical_case(
    canonical_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    canonical = await svc.get_canonical_or_404(db, canonical_id)
    await _enforce_project_access(db, current_user, canonical.project_id)
    return _canonical_to_response(canonical)


@router.post(
    "/api/v1/canonical-test-cases/{canonical_id}/promote",
    response_model=CanonicalPromotionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(UserRole.QA_ENGINEER))],
)
async def promote_canonical_case(
    canonical_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    canonical = await svc.get_canonical_or_404(db, canonical_id)
    await _enforce_project_access(db, current_user, canonical.project_id)
    canonical, managed = await svc.promote_canonical_test_case(
        db, canonical_id, current_user
    )
    await db.commit()
    await emit_staged_test_management_metrics(db)
    await db.refresh(canonical)
    await db.refresh(managed)
    managed_response = ManagedTestCaseResponse.model_validate(managed)
    managed_response.allowed_actions = await lifecycle_actions_for(
        db, managed, current_user
    )
    return {
        "canonical": _canonical_to_response(canonical),
        "managed_case": managed_response,
    }


@router.delete(
    "/api/v1/canonical-test-cases/{canonical_id}/managed-link",
    response_model=CanonicalTestCaseResponse,
    dependencies=[Depends(require_role(UserRole.QA_ENGINEER))],
)
async def unlink_canonical_managed_case(
    canonical_id: uuid.UUID,
    payload: CanonicalManagedUnlinkRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    canonical = await svc.get_canonical_or_404(db, canonical_id)
    await _enforce_project_access(db, current_user, canonical.project_id)
    canonical = await svc.unlink_canonical_managed_case(
        db, canonical_id, current_user, reason=payload.reason
    )
    await db.commit()
    await db.refresh(canonical)
    return _canonical_to_response(canonical)


@router.post(
    "/api/v1/canonical-test-cases/{canonical_id}/confirm-retirement",
    response_model=CanonicalTestCaseResponse,
    dependencies=[Depends(require_role(UserRole.QA_LEAD, allow_project_key=True))],
)
async def confirm_canonical_retirement(
    canonical_id: uuid.UUID,
    payload: CanonicalRetirementConfirmRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    canonical = await svc.get_canonical_or_404(db, canonical_id)
    await _enforce_project_access(db, current_user, canonical.project_id)
    canonical = await svc.confirm_canonical_retirement(
        db, canonical_id, current_user, reason=payload.reason
    )
    await db.commit()
    await emit_staged_test_management_metrics(db)
    # Once the suite memberships are cut over (W25d), the coverage map's
    # needs-review count reads retirement_confirmed_at: bump the analytics
    # epoch after the commit that made the confirmation durable.
    from app.services.cache_service import bump_analytics_epoch

    await bump_analytics_epoch(canonical.project_id)
    await db.refresh(canonical)
    return _canonical_to_response(canonical)


async def _suite_move_sources(db: AsyncSession, canonical_ids, target) -> list[tuple[str, str]]:
    """(test name, current suite name) for each case a move will really move.

    Read BEFORE the move (the service overwrites ``test_suite_id``), limited
    to the target's project and to cases not already in the target.
    """
    if not canonical_ids:
        return []
    from sqlalchemy import select

    from app.models.postgres import CanonicalTestCase, TestSuite

    rows = await db.execute(
        select(CanonicalTestCase.test_name, TestSuite.name)
        .join(TestSuite, TestSuite.id == CanonicalTestCase.test_suite_id)
        .where(
            CanonicalTestCase.id.in_(list(dict.fromkeys(canonical_ids))),
            CanonicalTestCase.project_id == target.project_id,
            CanonicalTestCase.test_suite_id != target.id,
        )
    )
    return [(str(test_name), str(suite_name)) for test_name, suite_name in rows.all()]


async def _record_suite_move(db: AsyncSession, current_user, target, sources) -> None:
    """D-56 / S-D-6: one ``suite.cases_moved`` row per move request (outcome)."""
    if not sources:
        return
    from_suites = sorted({suite_name for _, suite_name in sources})
    await record_activity(
        db,
        project_id=target.project_id,
        event_type="suite.cases_moved",
        actor=ActorRef.from_user(current_user),
        entity_id=target.id,
        entity_label=target.name,
        before={"suites": from_suites},
        after={"suite": target.name},
        context={
            "count": len(sources),
            "from_suites": ", ".join(from_suites),
            "tests": ", ".join(name for name, _ in sources[:5]),
        },
    )
    # TM-4 A3: one row per move request in the sealed trail too (a move that
    # moved nothing returned above and records nothing).
    await audit_event(
        db, "suite_membership", target.id, target.project_id, "moved", current_user,
        old_values={"suites": from_suites},
        new_values={"suite": target.name, "count": len(sources), "tests": [name for name, _ in sources[:20]]},
    )


@router.post(
    "/api/v1/canonical-test-cases/{canonical_id}/link",
    response_model=CanonicalTestCaseResponse,
    dependencies=[Depends(require_role(UserRole.QA_ENGINEER))],
)
async def link_canonical_to_suite(
    canonical_id: uuid.UUID,
    payload: CanonicalTestCaseLinkRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Move a canonical test case to a different suite within the same
    project. Refuses cross-project moves (different project's suites are
    isolated by design)."""
    canonical = await svc.get_canonical_or_404(db, canonical_id)
    await _enforce_project_access(db, current_user, canonical.project_id)
    target = await svc.get_suite_or_404(db, payload.test_suite_id)
    sources = await _suite_move_sources(db, [canonical.id], target)
    await svc.link_canonical_to_suite(db, canonical, target)
    await _record_suite_move(db, current_user, target, sources)
    await db.commit()
    # The coverage map places idle tests by canonical suite (VIZ-206): bump
    # the analytics epoch after the commit that made the move durable.
    from app.services.cache_service import bump_analytics_epoch

    await bump_analytics_epoch(canonical.project_id)
    await db.refresh(canonical)
    return _canonical_to_response(canonical)


@router.post(
    "/api/v1/canonical-test-cases/bulk-link",
    response_model=CanonicalTestCaseBulkLinkResponse,
    dependencies=[Depends(require_role(UserRole.QA_ENGINEER))],
)
async def bulk_link_canonicals_to_suite(
    payload: CanonicalTestCaseBulkLinkRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Move a batch of canonical test cases to a single target suite.

    Companion to the single-id ``/canonical-test-cases/{id}/link`` route —
    unblocks the SuiteCasesPage multi-select bulk-move UX. Same auth and
    cross-project semantics: caller must have access to the target
    suite's project, and any id from a different project rejects the
    entire batch with 400 (no partial moves).

    Ids that don't resolve to an existing canonical are surfaced in
    ``missing_ids`` so the UI can clear stale rows from its selection
    without re-fetching the whole page.
    """
    target = await svc.get_suite_or_404(db, payload.target_test_suite_id)
    # Project-access check uses the target suite's project — the service
    # layer's cross-project guard then ensures every id also belongs
    # there, so we can't be tricked into moving an inaccessible project's
    # cases via a target suite the caller does have access to.
    await _enforce_project_access(db, current_user, target.project_id)
    sources = (
        await _suite_move_sources(db, payload.canonical_ids, target)
        if len(payload.canonical_ids) <= svc.BULK_LINK_MAX_IDS
        else []
    )
    result = await svc.bulk_link_canonicals_to_suite(
        db, target, payload.canonical_ids
    )
    if result["moved"]:
        await _record_suite_move(db, current_user, target, sources)
    await db.commit()
    if result["moved"]:
        # The coverage map places idle tests by canonical suite (VIZ-206).
        from app.services.cache_service import bump_analytics_epoch

        await bump_analytics_epoch(target.project_id)
    return result


@router.get("/api/v1/canonical-test-cases/{canonical_id}/runs")
async def list_canonical_run_history(
    canonical_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Every per-run ``TestCase`` row currently linked to this canonical.
    Newest run first. Returned as bare dicts (no full RunTestCase schema —
    that lives in ``runs`` router and would create a cycle here).

    Carries the run's environment/branch/build and the per-run retry evidence
    so one screen can answer "has this test been unstable, on which
    environments, and how long has it taken?" — the question the per-test
    history timeline exists to answer (roadmap Phase 1).

    ``environment`` is resolved, not raw: a run that never recorded one yields
    ``None`` with ``environment_source: "unknown"`` rather than being folded
    into a synthetic default group.

    AIH-05: each row's ``ai`` is that execution's AI analysis (category,
    confidence, engine/model, review flag, root-cause excerpt, version count) or
    ``None``; only the newest 2,000 rows get it (``ai_truncated``). The case ids
    are this canonical's own, so the project scope is the canonical's.
    """
    from app.services.ai_history_read_service import canonical_runs_ai

    canonical = await svc.get_canonical_or_404(db, canonical_id)
    await _enforce_project_access(db, current_user, canonical.project_id)
    rows = await svc.list_runs_for_canonical(db, canonical)
    ai_by_case, ai_truncated = await canonical_runs_ai(db, [case.id for case, _run in rows])
    return {
        "items": [
            {
                "test_case_id": case.id,
                "test_run_id": case.test_run_id,
                "status": case.status,
                "duration_ms": case.duration_ms,
                "suite_name": case.suite_name,
                "created_at": case.created_at,
                # Run context — what makes this a timeline rather than a list.
                "build_number": run.build_number,
                "branch": run.branch,
                **resolve_environment(run).to_dict(),
                # Retry evidence. A retry is evidence, not a way to make the
                # build green, so it is reported rather than absorbed.
                "retry_count": case.retry_count,
                "is_flaky_run": case.is_flaky_run,
                "ai": ai_by_case.get(case.id),
            }
            for case, run in rows
        ],
        "total": len(rows),
        "ai_truncated": ai_truncated,
    }
