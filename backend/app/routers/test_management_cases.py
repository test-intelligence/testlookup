from __future__ import annotations

import uuid
from typing import Annotated, Any, List, Optional
from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    TESTCASE_WRITE_SCOPE,
    get_current_active_user,
    human_case_decision,
    require_role,
    takes_narrow_scope,
)
from app.core.test_library_vocab import EVIDENCE_GAP_KIND_PATTERN
from app.db.postgres import get_db
from app.models.postgres import (
    ManagedTestCase,
    TestCaseComment,
    TestCaseLifecycleState,
    TestCaseReview,
    User,
    UserRole,
)
from app.models.schemas import (
    AllowedTransitionResponse,
    CommentMention,
    ManagedTestCaseCreate,
    ManagedTestCaseListResponse,
    ManagedTestCaseResponse,
    ManagedTestCaseUpdate,
    ReviewActionRequest,
    SharedStepUse,
    TestCaseCommentCreate,
    TestCaseCloneRequest,
    TestCaseCommentResponse,
    TestCaseFileResponse,
    TestCaseReviewResponse,
    TestCaseDeprecateRequest,
    EvidenceGapListResponse,
    TestCaseParameterSchema,
    TestCaseTransitionRequest,
    TestCaseVersionDiffResponse,
    TestCaseVersionLabelRequest,
    TestCaseVersionLabelResponse,
    TestCaseVersionResponse,
)
from app.routers.mcp_write_approvals import enforce_execution_approval
from app.routers.test_management_signatures import signed_by
from app.routers.test_management_shared import (
    require_case_access,
    require_case_access_for_review_target,
    row,
)
from app.services import mcp_test_management_writes as assistant_writes
from app.services.case_last_run_service import last_runs
from app.services.mcp_write_approval_service import EXECUTION_HEADER
from app.services.test_management_service import (
    add_test_case_comment,
    apply_review_action,
    clone_managed_test_case,
    create_managed_test_case,
    deprecate_managed_test_case,
    get_test_case_or_404,
    list_combined_test_case_identities,
    list_automation_test_cases,
    list_managed_test_cases,
    parse_case_list_filters,
    request_test_case_review,
    update_managed_test_case,
)
from app.services.shared_step_service import named_in, named_of
from app.services.test_case_field_service import people_in_cases, people_of
from app.services.test_case_file_service import files_in, files_of
from app.services.test_case_folder_service import paths_of as folder_paths
from app.services.test_case_lifecycle_service import (
    RUNNABLE_STATES,
    lifecycle_actions_for,
    load_acting_role,
    pr_review_reason,
    reason_required_actions_for,
    require_lifecycle_v2_enabled,
    transition,
    transition_availability_for,
)
from app.services.pr_draft_author import author_labels
from app.services.test_case_parameters import mask_parameters
from app.services.test_case_review_policy import (
    project_requires_case_review,
    review_required_by_project,
)
from app.services.test_case_version_service import label_version, version_diff
from app.services.test_management_metrics_service import emit_staged_test_management_metrics
from app.services.test_suite_service import list_test_case_evidence_gaps

router = APIRouter()

#: The approval an assistant's write carries (TM-8 W2). Nobody else sends it, and nothing changes without it.
ApprovalHeader = Annotated[Optional[uuid.UUID], Header(alias=EXECUTION_HEADER)]

# W28 (TCM-01, the API role gap): every route that writes a test case, its
# review, its comments or its AI notes takes its floor AS A PARAMETER
# (``current_user: User = Depends(require_role(...))``), so the decorator lines
# and their activity-coverage baseline keys stay byte-identical. Reads stay
# open to every project member. Below QA_LEAD ``require_role`` never refuses a
# project-bound key, so no ``allow_project_key`` opt-in is involved. TESTER
# creates, edits, comments and requests a review; QA_ENGINEER deprecates
# through DELETE (the lifecycle itself still requires QA_LEAD to deprecate).


def _owner_id(test_case: ManagedTestCase) -> uuid.UUID | None:
    """The person Test Management's Owner column names: the assignee, else the author."""
    return test_case.assignee_id or test_case.author_id


async def _owner_names(
    db: AsyncSession, test_cases: list[ManagedTestCase]
) -> dict[uuid.UUID, str]:
    """Display names for the cases' owners, in one query.

    An authored case carried only the user ids, so the Owner column fell back
    to the first 8 characters of a UUID ("6b1568a9") on every authored case
    (the UX redesign's browser E2E pass, 2026-10-08).
    """
    ids = {owner for owner in map(_owner_id, test_cases) if owner is not None}
    if not ids:
        return {}
    rows = await db.execute(
        select(User.id, User.full_name, User.username).where(User.id.in_(ids))
    )
    return {
        user_id: (full_name or "").strip() or username
        for user_id, full_name, username in rows.all()
    }


async def _attach_latest_executions(
    db: AsyncSession,
    pairs: list[tuple[ManagedTestCase, ManagedTestCaseResponse]],
) -> None:
    """Each authored case's last run, and the newest result of the test that automates it.

    The last run is the newest result there is, from a plan or from automation
    (``case_last_run_service``); a case with none answers null for both fields.

    The ids are the automation's alone. An authored case is the automation test
    with the same project and fingerprint (the rule /cases already uses to hide
    that test's AUTO row). Without them the case panel could not offer "Open
    latest result" or "Run history" for an authored, automated case (owner
    review of the test case view, 2026-10-10). One query for the page: the
    latest row per (project, fingerprint), a skipped one included.
    """
    from app.models.postgres import TestCase, TestRun  # noqa: PLC0415

    ran = await last_runs(db, [case.id for case, _ in pairs])
    for case, resp in pairs:
        last = ran.get(case.id)
        resp.last_executed_at = last.executed_at if last else None
        resp.last_execution_status = last.status if last else None

    linked = [(case, resp) for case, resp in pairs if case.test_fingerprint]
    if not linked:
        return
    projects = {case.project_id for case, _ in linked}
    fingerprints = {case.test_fingerprint for case, _ in linked}
    rows = await db.execute(
        select(
            TestRun.project_id, TestCase.test_fingerprint, TestCase.id, TestRun.id,
            TestCase.canonical_test_case_id,
        )
        .join(TestRun, TestCase.test_run_id == TestRun.id)
        .where(TestRun.project_id.in_(projects), TestCase.test_fingerprint.in_(fingerprints))
        .distinct(TestRun.project_id, TestCase.test_fingerprint)
        .order_by(
            TestRun.project_id, TestCase.test_fingerprint,
            TestRun.created_at.desc(), TestCase.id.asc(),
        )
    )
    # Keyed as the lookup below reads it: ManagedTestCase.test_fingerprint is
    # Optional. Each column unpacked by name keeps its own type (SQLAlchemy
    # 2.1 types Row per column; a `*rest` unpack widens to their union).
    latest: dict[tuple[uuid.UUID, Optional[str]], tuple[uuid.UUID, uuid.UUID, Optional[uuid.UUID]]] = {
        (pid, fp): (tc_id, run_id, canonical_id)
        for pid, fp, tc_id, run_id, canonical_id in rows.all()
    }
    for case, resp in linked:
        hit = latest.get((case.project_id, case.test_fingerprint))
        if hit is None:
            continue
        resp.latest_test_case_id, resp.latest_run_id, resp.canonical_test_case_id = hit


async def _attach_folders(
    db: AsyncSession, pairs: list[tuple[ManagedTestCase, ManagedTestCaseResponse]],
) -> None:
    """The path of the folder each case is in (TM-6 L1): one query for the page, none when no case has one."""
    paths = await folder_paths(db, (case.folder_id for case, _ in pairs))
    for case, resp in pairs:
        resp.folder_path = paths.get(case.folder_id) if case.folder_id is not None else None


async def _attach_people(
    db: AsyncSession, pairs: list[tuple[ManagedTestCase, ManagedTestCaseResponse]],
) -> None:
    """The names of the people the cases' custom fields name (TM-6 L3); reads nothing when no case has a value."""
    names = await people_in_cases(db, ((case.project_id, case.custom_fields) for case, _ in pairs))
    for case, resp in pairs:
        resp.custom_field_people = people_of(case.custom_fields, names)


async def _attach_shared_steps_and_files(
    db: AsyncSession, pairs: list[tuple[ManagedTestCase, ManagedTestCaseResponse]],
) -> None:
    """What the cases' shared steps are called, and their files (TM-6 L2, L4); one query each, none without any."""
    blocks = await named_in(db, [case.steps for case, _ in pairs])
    files = await files_in(db, [case.file_ids for case, _ in pairs])
    for case, resp in pairs:
        resp.shared_steps = [SharedStepUse(**use) for use in named_of(case.steps, blocks)] or None
        resp.files = [TestCaseFileResponse(**file) for file in files_of(case.file_ids, files)] or None


def _validate_case(test_case: ManagedTestCase) -> ManagedTestCaseResponse:
    """The ORM row as the response model, its masked parameter values removed.

    The case answer used to return authored parameter values raw, masked ones
    included, while the canonical detail masked them (W28 TCM-01, contract
    §0.16). The row is never mutated: the mask is applied to a copy.
    """
    response = row(test_case, ManagedTestCaseResponse)
    masked = mask_parameters(getattr(test_case, "parameters", None))
    response.parameters = (
        None
        if masked is None
        else [TestCaseParameterSchema.model_validate(item) for item in masked]
    )
    return response


async def case_response(
    db: AsyncSession,
    test_case: ManagedTestCase,
    current_user: User,
    owner_names: dict[uuid.UUID, str] | None = None,
    *,
    draft_authors: dict[uuid.UUID, str] | None = None,
    review_required: bool | None = None,
) -> ManagedTestCaseResponse:
    """One authored case as the API answers it (public: G-B's router uses it).

    ``review_required`` None reads the project's setting (one primary-key
    read); the list route passes it from one read for the whole page.
    """
    response = _validate_case(test_case)
    if review_required is None:
        review_required = await project_requires_case_review(db, test_case.project_id)
    response.pr_review_reason = pr_review_reason(test_case)
    review_required = review_required is True or response.pr_review_reason is not None
    response.allowed_actions = await lifecycle_actions_for(
        db, test_case, current_user, review_required=review_required
    )
    # Empty when lifecycle v2 is off for the project (no moves advertised).
    allowed = set(response.allowed_actions)
    response.reason_required_actions = [
        action
        for action in reason_required_actions_for(
            test_case, current_user, review_required=review_required
        )
        if action in allowed
    ]
    response.review_required = review_required
    marker = getattr(test_case, "edited_since_approval_version", None)
    response.edited_since_approval_version = marker if isinstance(marker, int) else None
    response.edited_after_approval = bool(
        review_required
        and test_case.status in RUNNABLE_STATES
        and response.edited_since_approval_version is not None
    )
    if owner_names is None:
        owner_names = await _owner_names(db, [test_case])
    owner_id = _owner_id(test_case)
    response.owner = owner_names.get(owner_id) if owner_id is not None else None
    if draft_authors is None:
        draft_authors = await author_labels(db, [test_case])
    response.draft_author = draft_authors.get(test_case.id)
    return response


async def one_case_response(
    db: AsyncSession, test_case: ManagedTestCase, current_user: User, **known: Any
) -> ManagedTestCaseResponse:
    """``case_response`` with the case's last run, links, folder and origin: what a route that answers ONE case sends.

    The page puts the answer of a write in place of the open case, so one
    without the last run would read as a case that never ran.
    """
    response = await case_response(db, test_case, current_user, **known)
    await _attach_latest_executions(db, [(test_case, response)])
    await _attach_folders(db, [(test_case, response)])
    await _attach_people(db, [(test_case, response)])
    await _attach_shared_steps_and_files(db, [(test_case, response)])
    if test_case.cloned_from_id is not None:
        response.cloned_from_title = (
            await db.execute(select(ManagedTestCase.title).where(ManagedTestCase.id == test_case.cloned_from_id))
        ).scalar_one_or_none()
    return response


@router.get("/cases", response_model=ManagedTestCaseListResponse)
async def list_test_cases(
    project_id: Optional[uuid.UUID] = None,
    # W13 TCL-01: repeatable (``?status=draft&status=review_requested``); an
    # unknown status is FastAPI's 422, as for the single value it was.
    status: Optional[List[TestCaseLifecycleState]] = Query(None),
    test_type: Optional[List[str]] = Query(None),
    priority: Optional[List[str]] = Query(None),
    feature_area: str | None = None,
    ai_generated: bool | None = None,
    search: str | None = None,
    suite_name: str | None = None,
    owner: Optional[str] = None,
    automation: Optional[str] = None,
    requirement: Optional[str] = Query(None, max_length=200),
    folder: Optional[str] = Query(
        None, max_length=40,
        description="A folder's id, or none for the cases that are in no folder. Needs project_id.",
    ),
    subfolders: bool = Query(True, description="With folder: also the cases in the folders below it."),
    custom_field: Optional[List[str]] = Query(
        None,
        description=(
            "A custom field's key and a value, as browser:Chrome. Repeatable: one of the values of a field, and "
            "every field named. A number or a date also takes a range (1..5, 2026-01-01..), text is searched for, "
            "and nothing after the colon is no value. Needs project_id."
        ),
    ),
    include_automation: bool = Query(
        False,
        description=(
            "When true, merge synthesised rows derived from per-run "
            "test_cases into the response so the Test Management page can "
            "surface automation-ingested tests alongside authored ones. "
            "Deduped by test_fingerprint — any fingerprint already linked "
            "to a managed_test_cases row is skipped."
        ),
    ),
    include_archived: bool = Query(
        False,
        description="Include archived authored cases when no exact status filter is set.",
    ),
    page: int = Query(1, ge=1),
    # Cap raised from 100 → 200 because the Test Management page fetches
    # a full health-roll snapshot via ``useTestCases({ size: 200 })`` to
    # compute per-suite aggregates without pagination round-trips. Values
    # above 200 still 422.
    size: int = Query(25, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    # F-042: this check ran ONLY in the ``not project_id`` branch, so naming a
    # project skipped it entirely — the guard fired only where there was
    # nothing to guard. Third recurrence of the class (F-033 digests, F-040
    # chat). ``resolve_project_scope`` 403s a non-admin naming a project they
    # do not belong to; the empty return below preserves today's behaviour for
    # a non-admin who names no project at all.
    from app.core.deps import resolve_project_scope  # noqa: PLC0415

    scoped_project_id, allowed = await resolve_project_scope(
        db, current_user, str(project_id) if project_id else None
    )
    if scoped_project_id is None and allowed is not None:
        return {"items": [], "total": 0, "page": page, "size": size, "pages": 0}

    # W13 TCL-01: the filters, parsed only AFTER the project scope (every id
    # in the QUERY is judged against a project the reader may see).
    filters, single = await parse_case_list_filters(
        db, current_user, project_id=project_id, status=status, test_type=test_type,
        priority=priority, owner=owner, automation=automation, requirement=requirement,
        folder=folder, subfolders=subfolders, custom_field=custom_field,
    )
    # Fetch the FULL managed-cases set when merging with automation so we
    # can dedupe by fingerprint correctly and paginate the merged result
    # at the end. When ``include_automation`` is off we keep the existing
    # SQL-paginated path (cheap, no merge needed). Any W13 filter (an owner,
    # an automation state, a requirement, several values of one list) is
    # answered by authored cases only, and the answer says so.
    if (
        not include_automation
        or filters.authored_only
        or single["status"] is not None
        or single["priority"] is not None
        or feature_area is not None
        or ai_generated is not None
    ):
        items, total, pages = await list_managed_test_cases(
            db,
            project_id=project_id,
            page=page,
            size=size,
            status=single["status"],
            include_archived=include_archived or "archived" in filters.statuses,
            test_type=single["test_type"],
            priority=single["priority"],
            feature_area=feature_area,
            ai_generated=ai_generated,
            search=search,
            suite_name=suite_name,
            filters=filters,
            search_requirements=True,
        )
        names = await _owner_names(db, list(items))
        # After the names: the integration suite scripts exactly one result.
        reviews = await review_required_by_project(db, {item.project_id for item in items})
        draft_authors = await author_labels(db, list(items))
        responses = [
            await case_response(
                db, item, current_user, names,
                draft_authors=draft_authors,
                review_required=reviews.get(item.project_id, False),
            )
            for item in items
        ]
        await _attach_latest_executions(db, list(zip(items, responses)))
        await _attach_folders(db, list(zip(items, responses)))
        await _attach_people(db, list(zip(items, responses)))
        await _attach_shared_steps_and_files(db, list(zip(items, responses)))
        return {
            "items": responses,
            "total": total,
            "page": page,
            "size": size,
            "pages": pages,
            # The automation union was asked for and the authored-only path answered.
            "automation_rows_excluded": include_automation,
        }

    identities, total, pages = await list_combined_test_case_identities(
        db,
        project_id=project_id,
        include_archived=include_archived,
        test_type=single["test_type"],
        search=search,
        suite_name=suite_name,
        page=page,
        size=size,
        # Only with a search: the authored half also matches requirement keys.
        **({"search_requirements": True} if search else {}),
    )
    managed_ids = {entity_id for source, entity_id in identities if source == "managed"}
    automation_ids = {
        entity_id for source, entity_id in identities if source == "automation"
    }
    managed_rows = []
    if managed_ids:
        managed_rows = list(
            (
                await db.execute(
                    select(ManagedTestCase).where(ManagedTestCase.id.in_(managed_ids))
                )
            ).scalars().all()
        )
    automation_rows = await list_automation_test_cases(
        db,
        project_id=project_id,
        case_ids=automation_ids,
    )
    names = await _owner_names(db, managed_rows)
    reviews = await review_required_by_project(db, {item.project_id for item in managed_rows})
    draft_authors = await author_labels(db, managed_rows)
    managed_responses = [
        (
            item,
            await case_response(
                db, item, current_user, names,
                draft_authors=draft_authors,
                review_required=reviews.get(item.project_id, False),
            ),
        )
        for item in managed_rows
    ]
    await _attach_latest_executions(db, managed_responses)
    await _attach_folders(db, managed_responses)
    await _attach_people(db, managed_responses)
    await _attach_shared_steps_and_files(db, managed_responses)
    by_identity = {
        **{("managed", item.id): response for item, response in managed_responses},
        **{("automation", item["id"]): item for item in automation_rows},
    }
    page_items = [by_identity[identity] for identity in identities if identity in by_identity]

    return {
        "items": page_items,
        "total": total,
        "page": page,
        "size": size,
        "pages": pages,
    }


@router.post("/cases", response_model=ManagedTestCaseResponse, status_code=status.HTTP_201_CREATED)
@takes_narrow_scope(TESTCASE_WRITE_SCOPE)
async def create_test_case(
    payload: ManagedTestCaseCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
    mcp_approval_id: ApprovalHeader = None,
):
    # TM-8 W2: an assistant's proposal that a person approved, saved exactly as it was approved.
    approved = await enforce_execution_approval(
        db, approval_id=mcp_approval_id, action=assistant_writes.CREATE,
        arguments=payload.model_dump(mode="json", exclude_unset=True), user=current_user,
    )
    test_case = await create_managed_test_case(db, payload, current_user, from_assistant=approved)
    await db.commit()
    await emit_staged_test_management_metrics(db)
    await db.refresh(test_case)
    return await one_case_response(db, test_case, current_user)


# activity: none - nothing to add here: audit_event puts the new case in the feed.
@router.post("/cases/{case_id}/clone", response_model=ManagedTestCaseResponse, status_code=status.HTTP_201_CREATED)
@takes_narrow_scope(TESTCASE_WRITE_SCOPE)
async def clone_test_case(
    case_id: uuid.UUID,
    payload: Optional[TestCaseCloneRequest] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
    _case: ManagedTestCase = Depends(require_case_access),
):
    """A new Draft with this case's content, in the same suite and folder.

    Its status, owner, requirement links, automation and results are not
    copied. ``cloned_from_id`` and ``cloned_from_version`` say what it was made
    from.
    """
    test_case = await clone_managed_test_case(
        db, _case, current_user, title=payload.title if payload is not None else None,
    )
    await db.commit()
    await emit_staged_test_management_metrics(db)
    await db.refresh(test_case)
    return await one_case_response(db, test_case, current_user)


@router.get("/cases/evidence-gaps", response_model=EvidenceGapListResponse)
async def get_test_case_evidence_gaps(
    # W13 TCL-03: + flaky_active, no_owner (the service, G-C, answers them).
    kind: str = Query(..., pattern=EVIDENCE_GAP_KIND_PATTERN),
    project_id: Optional[uuid.UUID] = Query(None),
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    # This is a query-param scope, so the path-based guard is intentionally
    # not used. ``resolve_project_scope`` is the authority for both named
    # projects and the caller's all-project view.
    from app.core.deps import resolve_project_scope

    scoped_project_id, accessible = await resolve_project_scope(
        db, current_user, str(project_id) if project_id else None
    )
    if project_id is not None:
        project_ids: Optional[list[uuid.UUID]] = [project_id]
    elif accessible is None:
        project_ids = None
    else:
        project_ids = list(accessible)
    if scoped_project_id is None and accessible is not None and not project_ids:
        return {"items": [], "total": 0}
    items, total = await list_test_case_evidence_gaps(
        db, project_ids, kind=kind, page=page, size=size
    )
    return {"items": items, "total": total}


@router.get("/cases/{case_id}", response_model=ManagedTestCaseResponse)
async def get_test_case(
    case_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    _case=Depends(require_case_access),
):
    test_case = await get_test_case_or_404(db, case_id)
    return await one_case_response(db, test_case, current_user)


@router.patch("/cases/{case_id}", response_model=ManagedTestCaseResponse)
@takes_narrow_scope(TESTCASE_WRITE_SCOPE)
@human_case_decision("update")
async def update_test_case(
    case_id: uuid.UUID,
    payload: ManagedTestCaseUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
    _case=Depends(require_case_access),
    mcp_approval_id: ApprovalHeader = None,
):
    approved = await enforce_execution_approval(
        db, approval_id=mcp_approval_id, action=assistant_writes.UPDATE,
        arguments={"case_id": str(case_id), **payload.model_dump(mode="json", exclude_unset=True)}, user=current_user,
    )
    test_case = await update_managed_test_case(db, case_id, payload, current_user, from_assistant=approved)
    await db.commit()
    await emit_staged_test_management_metrics(db)
    await db.refresh(test_case)
    return await one_case_response(db, test_case, current_user)


@router.delete("/cases/{case_id}", status_code=status.HTTP_204_NO_CONTENT)
async def deprecate_test_case(
    case_id: uuid.UUID,
    payload: Optional[TestCaseDeprecateRequest] = Body(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
    _case=Depends(require_case_access),
):
    await deprecate_managed_test_case(
        db, case_id, current_user, reason=payload.reason if payload else None
    )
    await db.commit()
    await emit_staged_test_management_metrics(db)


@router.get("/cases/{case_id}/history", response_model=list[TestCaseVersionResponse])
async def get_test_case_history(
    case_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    _case=Depends(require_case_access),
):
    # W28 TCM-04 / TCM-05: newest first, at most 100 versions, each with who
    # saved it (name), its source, its owner, masked parameters and the plan
    # executions recorded against it (services/test_case_editing_service.py).
    # TM-5: with test plan runs on, those come from the runs.
    from app.services.test_case_editing_service import case_history  # noqa: PLC0415
    from app.services.test_plan_run_service import runs_enabled  # noqa: PLC0415

    return await case_history(db, _case, runs=await runs_enabled(db, project_id=_case.project_id, user=current_user))


@router.get("/cases/{case_id}/diff", response_model=TestCaseVersionDiffResponse)
async def get_test_case_version_diff(
    case_id: uuid.UUID,
    from_version: int = Query(..., alias="from", ge=1),
    to_version: int = Query(..., alias="to", ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    _case=Depends(require_case_access),
):
    """What changed from one saved version to another: fields, steps, parameters and requirement links (TM-3 V6).

    ``from`` may be the newer one. A masked parameter's value is never sent.
    """
    return await version_diff(db, _case, from_version, to_version)


@router.put("/cases/{case_id}/history/{version}/label", response_model=TestCaseVersionLabelResponse)
async def label_test_case_version(
    case_id: uuid.UUID,
    version: int,
    payload: TestCaseVersionLabelRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
    _case=Depends(require_case_access),
):
    """Name a saved version, for example ``release 2.4`` (TM-3 V6). Set once: a different label is a 409."""
    labelled = await label_version(db, _case, version, payload.label, current_user)
    await db.commit()
    return TestCaseVersionLabelResponse(test_case_id=_case.id, version=labelled.version, label=payload.label)


@router.post("/cases/{case_id}/request-review", response_model=TestCaseReviewResponse)
@takes_narrow_scope(TESTCASE_WRITE_SCOPE)
async def request_review(
    case_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
    _case=Depends(require_case_access_for_review_target),
):
    review = await request_test_case_review(db, case_id, current_user)
    await db.commit()
    await emit_staged_test_management_metrics(db)
    await db.refresh(review)
    return row(review, TestCaseReviewResponse)


@router.post("/cases/{case_id}/transition", response_model=ManagedTestCaseResponse)
@human_case_decision("transition")
async def transition_test_case(
    case_id: uuid.UUID,
    payload: TestCaseTransitionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
    _case: ManagedTestCase = Depends(require_case_access),
    request: Request = None,  # type: ignore[assignment]  # FastAPI supplies it; a direct call has none
):
    """Move the case along its lifecycle. In a project that requires electronic signatures an approval or a
    rejection without a ``signature`` answers 403 with the code ``signature_required``."""
    await require_lifecycle_v2_enabled(db, _case, current_user)
    signing = await signed_by(db, request, current_user, payload.signature, payload.action)
    review_required = await project_requires_case_review(db, _case.project_id)
    result = await transition(
        db,
        case_id,
        payload.action,
        current_user,
        reason=payload.reason,
        notes=payload.notes,
        expected_version=payload.expected_version,
        review_required=review_required,
        signing=signing,
    )
    await db.commit()
    await emit_staged_test_management_metrics(db)
    await db.refresh(result.case)
    return await one_case_response(
        db, result.case, current_user, review_required=review_required
    )


@router.get(
    "/cases/{case_id}/allowed-transitions",
    response_model=list[AllowedTransitionResponse],
)
async def get_allowed_transitions(
    case_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    _case: ManagedTestCase = Depends(require_case_access),
):
    await require_lifecycle_v2_enabled(db, _case, current_user)
    await load_acting_role(db, current_user, _case.project_id)
    return transition_availability_for(
        _case,
        current_user,
        review_required=await project_requires_case_review(db, _case.project_id),
    )


@router.post("/cases/{case_id}/review-action", response_model=ManagedTestCaseResponse)
@human_case_decision("review")
async def review_action(
    case_id: uuid.UUID,
    payload: ReviewActionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
    _case=Depends(require_case_access),
    request: Request = None,  # type: ignore[assignment]  # FastAPI supplies it; a direct call has none
):
    signing = await signed_by(db, request, current_user, payload.signature, payload.action)
    test_case = await apply_review_action(db, case_id, payload, current_user, signing=signing)
    await db.commit()
    await emit_staged_test_management_metrics(db)
    await db.refresh(test_case)
    return await one_case_response(db, test_case, current_user)


@router.get("/cases/{case_id}/reviews", response_model=list[TestCaseReviewResponse])
async def get_reviews(
    case_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    _case=Depends(require_case_access),
):
    result = await db.execute(select(TestCaseReview).where(TestCaseReview.test_case_id == case_id).order_by(TestCaseReview.created_at.desc()).limit(50))
    return [row(review, TestCaseReviewResponse) for review in result.scalars().all()]


@router.get("/cases/{case_id}/comments", response_model=list[TestCaseCommentResponse])
async def list_comments(
    case_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    _case=Depends(require_case_access),
):
    result = await db.execute(select(TestCaseComment).where(TestCaseComment.test_case_id == case_id).order_by(TestCaseComment.created_at.asc()).limit(200))
    return [row(comment, TestCaseCommentResponse) for comment in result.scalars().all()]


@router.post("/cases/{case_id}/comments", response_model=TestCaseCommentResponse, status_code=status.HTTP_201_CREATED)
@takes_narrow_scope(TESTCASE_WRITE_SCOPE)
async def add_comment(
    case_id: uuid.UUID,
    payload: TestCaseCommentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
    _case=Depends(require_case_access),
):
    # W21d ACT-02: one commit covers the comment, its ``test_case.commented``
    # ledger row and one in-app bell row per resolved ``@mention`` (members of
    # the CASE's project only; ``status="sent"``, so the delivery relay never
    # claims one and nothing is mailed). A body without ``@`` / ``parent_id``
    # adds no query to the path.
    from app.services.activity.mentions import (  # noqa: PLC0415
        resolve_mentions,
        stage_mention_notifications,
    )
    from app.services.activity.service import ActorRef, record as record_activity  # noqa: PLC0415

    if payload.parent_id is not None:
        # A BODY id: the parent must be a comment of THIS case (one sentence for
        # missing and foreign, so the answer is no oracle for other tenants).
        parent = await db.execute(
            select(TestCaseComment.id)
            .where(TestCaseComment.id == payload.parent_id, TestCaseComment.test_case_id == case_id)
            .limit(1)
        )
        if parent.scalar_one_or_none() is None:
            raise HTTPException(status_code=404, detail="Parent comment not found on this test case.")
    comment = await add_test_case_comment(db, case_id, payload, current_user)
    members = await resolve_mentions(db, project_id=_case.project_id, text=comment.content, author_id=current_user.id)
    await record_activity(
        db,
        project_id=_case.project_id,
        event_type="test_case.commented",
        actor=ActorRef.from_user(current_user),
        entity_id=_case.id,
        entity_label=_case.title,
        context={
            "comment_id": str(comment.id),
            "mentions": [str(m.user_id) for m in members],
            "mention_count": len(members),
            "step_number": comment.step_number,
        },
        source_table="test_case_comments",
        source_id=comment.id,
    )
    await stage_mention_notifications(db, members=members, case=_case, comment=comment, author=current_user)
    await db.commit()
    await db.refresh(comment)
    return row(comment, TestCaseCommentResponse).model_copy(
        update={
            "mentions": [
                CommentMention(user_id=m.user_id, username=m.username, display_name=m.display_name)
                for m in members
            ]
        }
    )
