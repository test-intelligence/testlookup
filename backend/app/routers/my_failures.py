"""My Failures inbox — the calling user's auto-assigned failures (migration 0080).

When a test run is finalised, every FAILED/BROKEN TestCase gets its
``assigned_to_user_id`` set to the resolved suite owner (see
``failed_test_assignment_service``). This router surfaces those rows as a
single inbox so QA leads can drain their action queue without browsing
runs.

Why a dedicated module: the inbox is read-only, user-scoped (``WHERE
assigned_to_user_id = :me``), and serves both the table page and the
sidebar badge count. Putting it under ``/api/v1/me`` rather than extending
``/api/v1/users/{id}`` keeps the implicit "self" scope explicit in the URL.

Scope semantics:
  * ``scope=mine``: rows where the caller is the assignee — no other
    project-membership check is required because the assignee column is
    set at ingest time and is itself the authorisation predicate.
  * ``scope=team``: every row of the projects the caller leads, and their own
    rows elsewhere (:func:`_team_view`).
  * ``project_id`` filter narrows further if set. ``ALL_PROJECTS_ID = "all"``
    is a frontend sentinel; the backend treats it (or omission) as
    "no project filter."
  * ``days`` filter trims by ``TestCase.created_at`` — defaults to 30 so the
    inbox doesn't grow forever before we have a "resolved" concept.
"""
from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Literal, Optional, cast

import structlog
from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query
from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    get_current_active_user,
    get_db,
)
from app.core.release_filter import UNATTRIBUTED, release_predicate
from app.models.postgres import (
    Project,
    TestCase,
    TestRun,
    TestStatus,
    TriageStatus,
    User,
    UserRole,
)
from app.models.schemas import MyFailureItem, MyFailureListResponse, TriageStatusUpdate
from app.models.viz_contracts import MAX_RELEASES, MAX_SUITE_NAME_LENGTH, MAX_SUITES
from app.services.analytics_scope import (
    effective_suite_clause,
    parse_suite_filter,
    resolve_release_query_scope_list,
)
from app.services.failed_test_reassignment_service import (
    ReassignmentError,
    get_reassignment_options,
    reassign_failure,
)
from app.services.failed_test_triage_service import (
    TriageError,
    update_triage_status,
)
from app.routers.mcp_write_approvals import enforce_execution_approval
from app.services import mcp_write_approval_service as mcp_approvals

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/v1/me", tags=["My Failures"])


# Match the assignment service's actionable set so the inbox can't list a
# status that was never auto-assigned in the first place.
_ACTIONABLE_STATUSES = (TestStatus.FAILED, TestStatus.BROKEN)


def _live_projects_only():
    """Restrict the inbox to projects that still exist.

    ``DELETE /projects/{id}`` is a SOFT delete -- it flips ``is_active`` to
    False. Only the project LIST honours that flag, so a deleted project's
    failures kept appearing in the assignment inbox: actionable work items for a
    project the user cannot open, filter by, or navigate to, and which is gone
    from every project picker.

    Expressed as a subquery rather than an extra JOIN so it drops into both the
    list and the count statements unchanged -- they join different tables, and
    the two MUST stay in agreement or the sidebar badge disagrees with the page
    it links to.
    """
    return TestRun.project_id.in_(
        select(Project.id).where(Project.is_active.is_(True))
    )


#: VIZ-303: ``release_id`` and ``suite_name`` repeat, OR within. ``Annotated``
#: so a direct call (tests, jobs) that omits one gets ``None``, not FastAPI's
#: ``Query`` object. Both endpoints describe them in the same words.
_RELEASE_REPEATABLE = (
    f"Repeatable (OR, at most {MAX_RELEASES}): a release UUID or '{UNATTRIBUTED}'."
)
_SuiteParam = Annotated[
    Optional[list[str]],
    Query(description=(
        f"Only failures in these suites (effective suite, case-insensitive). "
        f"Repeatable (OR, at most {MAX_SUITES}), 1-{MAX_SUITE_NAME_LENGTH} characters."
    )),
]


def _suite_predicate(suites) -> list:
    """The effective-suite clause as a splat-able list: ``[]`` for no suite."""
    clause = effective_suite_clause(suites)
    return [] if clause is None else [clause]


#: Issue 994: the inbox table's search box, its "Triaged" filter and its sort.
#: ``Annotated`` so a direct call that omits one gets ``None``.
MAX_SEARCH_LENGTH = 100
_Triage = Literal["pending", "triaged"]
_Sort = Literal["newest", "oldest", "suite_asc", "suite_desc", "recently_triaged"]
_SearchParam = Annotated[
    Optional[str],
    Query(
        max_length=MAX_SEARCH_LENGTH,
        description="Only failures whose test, class, suite or error message contains this text (any case).",
    ),
]
_TriageParam = Annotated[
    Optional[_Triage],
    Query(description=(
        "'pending' (default) = failures nobody has triaged yet; 'triaged' = the ones that have a "
        "triage status, so a row that was just triaged can be found again."
    )),
]
_SortParam = Annotated[
    Optional[_Sort],
    Query(description=(
        "Row order. Default: newest failure first for 'pending', most recently triaged first for "
        "'triaged'. age_* sorts by when the failure was recorded, suite_* by suite name (any case)."
    )),
]


def _search_predicate(q: Optional[str]) -> list:
    """The search box's clause as a splat-able list: ``[]`` for no text."""
    text_ = (q or "").strip()
    if not text_:
        return []
    from app.services.runs_service import _like_escape  # noqa: PLC0415

    like = f"%{_like_escape(text_)}%"
    return [or_(
        TestCase.test_name.ilike(like, escape="\\"),
        TestCase.class_name.ilike(like, escape="\\"),
        TestCase.suite_name.ilike(like, escape="\\"),
        TestCase.error_message.ilike(like, escape="\\"),
    )]


def _row_order(sort: Optional[str], triaged: bool) -> list:
    """The list's ORDER BY. No ``sort`` on the pending list is the order it always had."""
    chosen = sort or ("recently_triaged" if triaged else "newest")
    if chosen == "oldest":
        return [asc(TestCase.created_at), TestCase.id]
    if chosen in ("suite_asc", "suite_desc"):
        suite = func.lower(func.coalesce(TestCase.suite_name, ""))
        # A failure with no suite sorts last either way.
        no_suite = TestCase.suite_name.is_(None)
        return [no_suite, suite if chosen == "suite_asc" else desc(suite), desc(TestCase.created_at), TestCase.id]
    if chosen == "recently_triaged":
        return [desc(TestCase.triage_updated_at).nulls_last(), desc(TestCase.created_at), TestCase.id]
    return [desc(TestCase.created_at)]


def _parse_project_id(raw: Optional[str]) -> Optional[uuid.UUID]:
    """Honour the All-Projects sentinel — ``"all"`` and empty both mean unscoped."""
    if not raw or raw == "all":
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        # Don't 400 — fall back to "no filter" so a stale URL doesn't
        # surface as a broken page. The inbox is implicitly user-scoped
        # so there's no leak risk.
        return None


_Scope = Literal["mine", "team", "mixed"]


async def _team_view(
    db: AsyncSession,
    user: User,
    project_id: Optional[uuid.UUID],
    allowed_project_ids: Optional[set[uuid.UUID]],
) -> tuple[_Scope, Any]:
    """What ``scope=team`` shows this caller: ``(applied scope, extra predicate or None)``.

    What a person may read in a project follows their role THERE. The caller's
    QA_LEAD on the instance opens the team scope; a project they do not lead
    still shows them their own failures only. Called with the project scope
    already resolved, by the list and by the badge count, so the two agree.
    """
    from app.core.deps import _is_instance_admin, _project_ids_with_role  # noqa: PLC0415

    if _is_instance_admin(user):
        return "team", None
    in_view = {project_id} if project_id is not None else set(allowed_project_ids or ())
    led = in_view & await _project_ids_with_role(db, user, UserRole.QA_LEAD)
    if not led:
        return "mine", None
    if led == in_view:
        return "team", None
    return "mixed", or_(TestRun.project_id.in_(list(led)), TestCase.assigned_to_user_id == user.id)


@router.get("/assigned-failures", response_model=MyFailureListResponse)
async def list_my_assigned_failures(
    project_id: Optional[str] = Query(None, description='Project UUID or "all"'),
    days: int = Query(30, ge=1, le=365, description="Time window (created_at)"),
    release_id: Annotated[
        Optional[list[str]],
        Query(description="Only failures from runs in this release. " + _RELEASE_REPEATABLE),
    ] = None,
    suite_name: _SuiteParam = None,
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=100),
    scope: Annotated[str, Query(
        pattern="^(mine|team)$",
        description=(
            "'mine' = caller's assigned failures only; "
            "'team' = every failure of the projects the caller leads (QA_LEAD there and on the "
            "instance, or ADMIN) and their own in the others; `scope` in the answer says which applied"
        ),
    )] = "mine",
    q: _SearchParam = None,
    triage: _TriageParam = None,
    sort: _SortParam = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Return the caller's FAILED/BROKEN TestCase rows, newest first.

    Issue 994: ``q`` searches them, ``sort`` orders them and ``triage=triaged``
    lists the ones that already have a triage status (same scope, same
    authorisation: only whose rows and which projects decide what is read).

    Pagination notes:
      * ``total`` counts the rows the list holds: every filter, ``q`` and
        ``triage`` included.
      * ``unresolved_total`` is what the sidebar badge counts: the PENDING rows
        of the same scope, whatever ``q`` and ``triage`` say. The two are equal
        (one statement) when neither is sent.
    """
    scoped_project_id = _parse_project_id(project_id)
    period_start = datetime.now(timezone.utc) - timedelta(days=days)
    # C1 first (no database): a bad or 51st suite is a 422 ``suite_name_length``
    # / ``suite_cap`` with the analytics error body.
    suites = parse_suite_filter(suite_name)
    # Access-checked and sentinel-aware, like every other release-scoped read.
    # One id is the legacy ``resolve_release_query_scope`` call; several are
    # each authorised (one forbidden id is a 403 and no rows for the others).
    # The service argument (``None``, one id, or a tuple) replaces the raw list.
    release_id = cast(Any, await resolve_release_query_scope_list(db, current_user, release_id))

    # Team scope is only honoured for QA_LEAD / ADMIN. Anyone else
    # silently falls back to ``mine`` so the URL can't be tampered with
    # to leak cross-user data. The synthetic default-QA-Lead user picks
    # up most auto-assignments, so callers viewing as admin would
    # otherwise see almost nothing — team scope is the natural way to
    # see project-wide unresolved failures without re-assigning rows.
    effective_scope: _Scope = "team" if scope == "team" else "mine"
    if scope == "team" and current_user.role not in (
        UserRole.QA_LEAD.value, UserRole.ADMIN.value,
    ):
        effective_scope = "mine"

    # F-043: ``scope=team`` drops the per-assignee filter, so without a project
    # bound the query is scoped by nothing at all — measured live at 72 rows
    # across every project on the instance for a QA_LEAD belonging to none of
    # them. The role gate above stops cross-*user* escalation; it never
    # addressed cross-*tenant*.
    #
    # Resolved only when it can change the answer: a named project (verify it,
    # 403 for a non-member) or team scope (bound it by membership). ``mine``
    # with no project is self-scoped by ``assigned_to_user_id`` already, and
    # must not pay a membership lookup on the sidebar's polling path.
    #
    # Re-audit N26: except for a project-bound API key. ``mine`` is scoped to
    # the key OWNER's assignments, which span every project the owner works
    # in, and the key is one project's credential. It resolves to {its project}.
    from app.core.deps import _api_key_bound_project, resolve_project_scope  # noqa: PLC0415

    allowed_project_ids = None
    if (
        scoped_project_id is not None
        or effective_scope == "team"
        or _api_key_bound_project(current_user) is not None
    ):

        verified_project_id, allowed_project_ids = await resolve_project_scope(
            db, current_user, str(scoped_project_id) if scoped_project_id else None
        )
        if verified_project_id is not None:
            scoped_project_id = verified_project_id
    team_rows = None
    if effective_scope == "team":
        effective_scope, team_rows = await _team_view(db, current_user, scoped_project_id, allowed_project_ids)

    # Phase: triage workflow (migration 0088). Inbox shows only rows
    # the assignee hasn't actioned yet. ``REVIEWED_APPROVED /
    # DEFECT_CREATED / WONT_FIX`` rows are off the inbox by design;
    # they remain accessible from the per-run detail page where the
    # status badge surfaces the resolution.
    #
    # D-38: two lists. ``occurrence_filters`` holds only the axes every viewer
    # shares (window, live project, release, suite, project); the per-test
    # "failed N times" count below uses it, so the lead's team view and the
    # assignee's own inbox read the same N for the same test. ``base_filters``
    # adds the viewer's scope (triage status, assignee) for the rows and totals.
    occurrence_filters = [
        TestCase.status.in_(_ACTIONABLE_STATUSES),
        TestCase.created_at >= period_start,
        _live_projects_only(),
    ]
    triaged = triage == "triaged"
    search = _search_predicate(q)
    #: Whose rows (the viewer's scope), without the triage status and the search.
    viewer_filters: list = []
    if effective_scope == "mine":
        viewer_filters.append(TestCase.assigned_to_user_id == current_user.id)
    elif team_rows is not None:
        viewer_filters.append(team_rows)
    pending_only = TestCase.triage_status == TriageStatus.PENDING_REVIEW.value
    base_filters = [
        TestCase.triage_status != TriageStatus.PENDING_REVIEW.value if triaged else pending_only,
        *viewer_filters,
    ]
    # The release axis. Appended to `base_filters`, which BOTH the count and
    # the list query use — so the badge and the table cannot end up scoped
    # differently, which is the "one response, two scopes" defect this epic
    # produced twice elsewhere.
    occurrence_filters.extend(release_predicate(release_id))
    # The suite axis, same list for the same reason: a failure row is in a
    # suite by its EFFECTIVE suite (a live-stream run's label, else the row's
    # own), the rule every report figure uses. Nothing when none is asked.
    occurrence_filters.extend(_suite_predicate(suites))

    if scoped_project_id is not None:
        occurrence_filters.append(TestRun.project_id == scoped_project_id)
    elif allowed_project_ids is not None:
        # No project named: bound to the caller's memberships. An EMPTY set is
        # meaningful — a user who belongs to nothing must match nothing.
        occurrence_filters.append(TestRun.project_id.in_(list(allowed_project_ids)))
    base_filters.extend(occurrence_filters)
    # The search narrows the rows and ``total`` only: the per-test "failed N
    # times" count and the badge's number stay what they are without it.
    base_filters.extend(search)

    # Total count for pagination.
    count_stmt = (
        select(func.count(TestCase.id))
        .join(TestRun, TestRun.id == TestCase.test_run_id)
        .where(*base_filters)
    )
    total = int((await db.execute(count_stmt)).scalar() or 0)

    # The badge's number. With no search and the pending list it IS ``total``
    # (no second statement, as before); otherwise the pending rows of the same
    # scope are counted on their own, so the tab label does not shrink to the
    # search's matches or grow to the triaged rows.
    unresolved_total = total
    if triaged or search:
        unresolved_stmt = (
            select(func.count(TestCase.id))
            .join(TestRun, TestRun.id == TestCase.test_run_id)
            .where(pending_only, *viewer_filters, *occurrence_filters)
        )
        unresolved_total = int((await db.execute(unresolved_stmt)).scalar() or 0)

    if total == 0:
        return MyFailureListResponse(
            items=[], total=0, page=page, size=size, pages=0,
            unresolved_total=unresolved_total, scope=effective_scope,
        )

    # Fetch the page. Pull TestRun + Project columns inline so we don't
    # N+1 to render the table.
    list_stmt = (
        select(
            TestCase.id,
            TestCase.test_name,
            TestCase.suite_name,
            TestCase.class_name,
            TestCase.status,
            TestCase.severity,
            TestCase.failure_category,
            TestCase.error_message,
            TestCase.duration_ms,
            TestCase.created_at,
            TestCase.test_run_id,
            TestCase.canonical_test_case_id,
            TestCase.triage_status,
            TestCase.triage_notes,
            TestCase.triage_updated_at,
            # US-8.4: assignee + stack trace drive the read-time "via
            # CODEOWNERS: …" reason derivation below.
            TestCase.assigned_to_user_id,
            TestCase.stack_trace,
            TestRun.build_number,
            TestRun.project_id,
            Project.name.label("project_name"),
        )
        .join(TestRun, TestRun.id == TestCase.test_run_id)
        .join(Project, Project.id == TestRun.project_id)
        .where(*base_filters)
        .order_by(*_row_order(sort, triaged))
        .offset((page - 1) * size)
        .limit(size)
    )
    rows = (await db.execute(list_stmt)).all()

    # US-8.4: derive a compact "via CODEOWNERS: <pattern>" reason for rows
    # whose located path matches a path rule resolving to the row's assignee.
    # Best-effort + bounded to the page — never raises.
    from app.services.codeowners_service import codeowners_reasons_for_rows

    assignment_reasons = await codeowners_reasons_for_rows(db, list(rows))

    # Per-test failure count inside the same window. Grouped by the natural
    # identity (project + suite + class + test name) so the same test across
    # runs collapses to a single bucket. Single query for the whole page →
    # no N+1. D-38: counted with ``occurrence_filters`` (no assignee, no
    # triage status), so it reads "failed N times in the last {days}" for
    # every viewer, not "pending rows of this test in my view".
    count_by_key: dict[tuple, int] = {}
    if rows:
        count_stmt = (
            select(
                TestRun.project_id,
                TestCase.suite_name,
                TestCase.class_name,
                TestCase.test_name,
                func.count(TestCase.id).label("n"),
            )
            .join(TestRun, TestRun.id == TestCase.test_run_id)
            .where(*occurrence_filters)
            # Only the tests on this page: the scope above no longer carries
            # the assignee, so bound the grouping to what is rendered.
            .where(TestCase.test_name.in_({r.test_name for r in rows}))
            .group_by(
                TestRun.project_id,
                TestCase.suite_name,
                TestCase.class_name,
                TestCase.test_name,
            )
        )
        for c in (await db.execute(count_stmt)).all():
            count_by_key[(c.project_id, c.suite_name, c.class_name, c.test_name)] = int(c.n)

    # Per-(project, suite) run sequence so the inbox can show "Run #N"
    # instead of the opaque SDK-supplied build_number. The map is bulk-
    # fetched once for every distinct test_run_id on the page.
    from app.services.runs_service import (
        fetch_run_seq_map,
        first_failed_step_by_canonical,
    )
    distinct_run_ids = list({r.test_run_id for r in rows})
    run_seq_map = await fetch_run_seq_map(db, distinct_run_ids)

    # Granular enrichment (Phase 5): the first FAILED/BROKEN step name per
    # failure, read from the LATEST-RUN-ONLY snapshot anchored to the test's
    # canonical id. Batched once for the whole page → no N+1. Tests without a
    # captured snapshot (or without a failing step) are simply absent → None.
    canonical_ids = [
        r.canonical_test_case_id for r in rows if r.canonical_test_case_id is not None
    ]
    step_by_canonical = await first_failed_step_by_canonical(db, canonical_ids)

    items: list[MyFailureItem] = []
    for r in rows:
        # Truncate error_message to keep payloads bounded — full message is
        # available on the test-case detail page if the user drills in.
        err = (r.error_message or "")
        if len(err) > 280:
            err = err[:277] + "..."
        key = (r.project_id, r.suite_name, r.class_name, r.test_name)
        items.append(MyFailureItem(
            id=r.id,
            test_name=r.test_name,
            suite_name=r.suite_name,
            class_name=r.class_name,
            status=r.status,
            severity=r.severity,
            failure_category=r.failure_category,
            error_message=err or None,
            duration_ms=r.duration_ms,
            created_at=r.created_at,
            test_run_id=r.test_run_id,
            build_number=str(r.build_number) if r.build_number is not None else None,
            project_id=r.project_id,
            project_name=r.project_name,
            navigation_url=f"/runs/{r.test_run_id}/tests/{r.id}",
            triage_status=r.triage_status,
            triage_notes=r.triage_notes,
            triage_updated_at=r.triage_updated_at,
            run_seq=run_seq_map.get(str(r.test_run_id)),
            failure_count=count_by_key.get(key, 1),
            last_failure_step=step_by_canonical.get(r.canonical_test_case_id),
            assignment_reason=assignment_reasons.get(r.id),
        ))

    pages = math.ceil(total / size) if size > 0 else 0
    return MyFailureListResponse(
        items=items,
        total=total,
        page=page,
        size=size,
        pages=pages,
        unresolved_total=unresolved_total,
        scope=effective_scope,
    )


@router.get("/assigned-failures/count")
async def my_assigned_failures_count(
    project_id: Optional[str] = Query(None),
    days: int = Query(30, ge=1, le=365),
    release_id: Annotated[
        Optional[list[str]],
        Query(description="Only failures from runs in this release. " + _RELEASE_REPEATABLE),
    ] = None,
    suite_name: _SuiteParam = None,
    scope: Annotated[str, Query(pattern="^(mine|team)$")] = "mine",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Cheap COUNT for the sidebar badge — no row hydration.

    The list endpoint already returns ``unresolved_total`` for pages it
    serves, but the sidebar polls independently of the page state, so a
    dedicated endpoint keeps the badge fresh without fetching 25 rows on
    every poll.
    """
    scoped_project_id = _parse_project_id(project_id)
    period_start = datetime.now(timezone.utc) - timedelta(days=days)
    # Parsed and access-checked exactly as the list endpoint does it.
    suites = parse_suite_filter(suite_name)
    # The service argument (``None``, one id, or a tuple) replaces the raw list.
    release_id = cast(Any, await resolve_release_query_scope_list(db, current_user, release_id))

    effective_scope: _Scope = "team" if scope == "team" else "mine"
    if scope == "team" and current_user.role not in (
        UserRole.QA_LEAD.value, UserRole.ADMIN.value,
    ):
        effective_scope = "mine"

    # F-043: ``scope=team`` drops the per-assignee filter, so without a project
    # bound the query is scoped by nothing at all — measured live at 72 rows
    # across every project on the instance for a QA_LEAD belonging to none of
    # them. The role gate above stops cross-*user* escalation; it never
    # addressed cross-*tenant*.
    #
    # Resolved only when it can change the answer: a named project (verify it,
    # 403 for a non-member) or team scope (bound it by membership). ``mine``
    # with no project is self-scoped by ``assigned_to_user_id`` already, and
    # must not pay a membership lookup on the sidebar's polling path.
    #
    # Re-audit N26: except for a project-bound API key. ``mine`` is scoped to
    # the key OWNER's assignments, which span every project the owner works
    # in, and the key is one project's credential. It resolves to {its project}.
    from app.core.deps import _api_key_bound_project, resolve_project_scope  # noqa: PLC0415

    allowed_project_ids = None
    if (
        scoped_project_id is not None
        or effective_scope == "team"
        or _api_key_bound_project(current_user) is not None
    ):

        verified_project_id, allowed_project_ids = await resolve_project_scope(
            db, current_user, str(scoped_project_id) if scoped_project_id else None
        )
        if verified_project_id is not None:
            scoped_project_id = verified_project_id
    team_rows = None
    if effective_scope == "team":
        effective_scope, team_rows = await _team_view(db, current_user, scoped_project_id, allowed_project_ids)

    filters = [
        TestCase.status.in_(_ACTIONABLE_STATUSES),
        # Match the inbox list endpoint — badge counts only PENDING_REVIEW.
        TestCase.triage_status == TriageStatus.PENDING_REVIEW.value,
        TestCase.created_at >= period_start,
        # ...and, like the list, skips soft-deleted projects. If these two ever
        # disagree the badge advertises work the page cannot show.
        _live_projects_only(),
    ]
    if effective_scope == "mine":
        filters.append(TestCase.assigned_to_user_id == current_user.id)
    elif team_rows is not None:
        filters.append(team_rows)
    # The release axis, for the same reason as every other filter here: this
    # endpoint exists to answer the list's question cheaply, so it has to
    # answer the SAME question. The list gained the release predicate and this
    # did not — the comment above says a disagreement means "the badge
    # advertises work the page cannot show", and a release-scoped page beside
    # a project-wide badge is precisely that.
    #
    # `release_predicate` contributes nothing when no release is selected, so
    # the badge's SQL is byte-identical for every existing caller.
    filters.extend(release_predicate(release_id))
    filters.extend(_suite_predicate(suites))
    if scoped_project_id is not None:
        filters.append(TestRun.project_id == scoped_project_id)
    elif allowed_project_ids is not None:
        # See the list handler: an empty membership set must match nothing.
        filters.append(TestRun.project_id.in_(list(allowed_project_ids)))

    stmt = (
        select(func.count(TestCase.id))
        .join(TestRun, TestRun.id == TestCase.test_run_id)
        .where(*filters)
    )
    count = int((await db.execute(stmt)).scalar() or 0)
    return {"count": count}


# ── Reassignment ──────────────────────────────────────────────────────────


@router.get("/assigned-failures/{test_case_id}/reassign-options")
async def get_reassign_options(
    test_case_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Picker payload for the reassign modal.

    Returns the resolved suite owner (when one exists) plus every
    QA_ENGINEER project member. The frontend renders these as the
    only valid reassignment targets — anyone outside this set fails
    the ``PUT .../reassign`` endpoint's 422 validation.

    Same authorisation contract as the PUT: caller must be QA_LEAD or
    ADMIN on the project. Returning 403 here (instead of an empty
    payload) keeps the UI honest about WHY the picker is unavailable.
    """
    try:
        return await get_reassignment_options(db, test_case_id, current_user)
    except ReassignmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.put("/assigned-failures/{test_case_id}/reassign", response_model=MyFailureItem)
async def reassign_assigned_failure(
    test_case_id: uuid.UUID,
    new_assignee_user_id: uuid.UUID = Body(..., embed=True),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    mcp_approval_id: Annotated[
        Optional[uuid.UUID], Header(alias=mcp_approvals.EXECUTION_HEADER)
    ] = None,
):
    """Move a FAILED/BROKEN TestCase to a new owner.

    Authorisation:
      * Caller must be QA_LEAD or ADMIN on the failure's project.
      * ``new_assignee_user_id`` must be EITHER the resolved suite owner
        OR a QA_ENGINEER project member. Anyone else 422s — including
        another QA_LEAD or ADMIN. The auto-assigner already covers
        intra-Lead reassignment via its pool distribution.

    Returns the updated ``MyFailureItem`` so the frontend can drop the
    new row into the (now-correct) owner's view without re-fetching the
    whole list. The caller's own list shrinks by one on the next poll.
    """
    try:
        await enforce_execution_approval(
            db,
            approval_id=mcp_approval_id,
            action="failure.assign",
            arguments={
                "test_case_id": str(test_case_id),
                "new_assignee_user_id": str(new_assignee_user_id),
            },
            user=current_user,
        )
        tc = await reassign_failure(
            db, test_case_id, new_assignee_user_id, current_user,
        )
        await db.commit()
    except ReassignmentError as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)

    # Hydrate a MyFailureItem for the response. Lean re-select so we
    # surface the same column set the list endpoint uses, avoiding a
    # frontend-side type divergence.
    row = (
        await db.execute(
            select(
                TestCase.id,
                TestCase.test_name,
                TestCase.suite_name,
                TestCase.class_name,
                TestCase.status,
                TestCase.severity,
                TestCase.failure_category,
                TestCase.error_message,
                TestCase.duration_ms,
                TestCase.created_at,
                TestCase.test_run_id,
                TestRun.build_number,
                TestRun.project_id,
                Project.name.label("project_name"),
            )
            .join(TestRun, TestRun.id == TestCase.test_run_id)
            .join(Project, Project.id == TestRun.project_id)
            .where(TestCase.id == tc.id)
        )
    ).one()
    err = (row.error_message or "")
    if len(err) > 280:
        err = err[:277] + "..."
    from app.services.runs_service import fetch_run_seq_map
    seq_map = await fetch_run_seq_map(db, [row.test_run_id])
    return MyFailureItem(
        id=row.id,
        test_name=row.test_name,
        suite_name=row.suite_name,
        class_name=row.class_name,
        status=row.status,
        severity=row.severity,
        failure_category=row.failure_category,
        error_message=err or None,
        duration_ms=row.duration_ms,
        created_at=row.created_at,
        test_run_id=row.test_run_id,
        build_number=str(row.build_number) if row.build_number is not None else None,
        project_id=row.project_id,
        project_name=row.project_name,
        navigation_url=f"/runs/{row.test_run_id}/tests/{row.id}",
        run_seq=seq_map.get(str(row.test_run_id)),
        failure_count=1,
    )


# ── Triage status ─────────────────────────────────────────────────────────


@router.put(
    "/assigned-failures/{test_case_id}/triage",
    response_model=MyFailureItem,
)
async def update_failure_triage_status(
    test_case_id: uuid.UUID,
    payload: TriageStatusUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Move a failure to a new ``triage_status``.

    Statuses (see ``TriageStatus`` enum):

    * ``PENDING_REVIEW``     — default; the row appears on /my-failures.
    * ``REVIEWED_APPROVED``  — looked at, no action. Known flake or
                               environmental issue.
    * ``DEFECT_CREATED``     — defect/bug logged. ``notes`` typically
                               holds the bug link.
    * ``WONT_FIX``           — deprecated test or accepted failure.
                               ``notes`` typically holds the rationale.

    Authorisation: the assignee themselves, OR a QA_LEAD / ADMIN on the
    project. Anyone else 403s.

    The row drops off ``GET /assigned-failures`` (and the count badge)
    on the next poll once status moves off PENDING_REVIEW — that's the
    primary mechanism for "resolving" an inbox item.
    """
    try:
        tc = await update_triage_status(
            db,
            test_case_id=test_case_id,
            new_status=payload.status,
            notes=payload.notes,
            actor_user=current_user,
        )
        await db.commit()
    except TriageError as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)

    # Hydrate a MyFailureItem so the frontend can splice the row into
    # the (new) status bucket without re-fetching.
    row = (
        await db.execute(
            select(
                TestCase.id,
                TestCase.test_name,
                TestCase.suite_name,
                TestCase.class_name,
                TestCase.status,
                TestCase.severity,
                TestCase.failure_category,
                TestCase.error_message,
                TestCase.duration_ms,
                TestCase.created_at,
                TestCase.test_run_id,
                TestCase.triage_status,
                TestCase.triage_notes,
                TestRun.build_number,
                TestRun.project_id,
                Project.name.label("project_name"),
            )
            .join(TestRun, TestRun.id == TestCase.test_run_id)
            .join(Project, Project.id == TestRun.project_id)
            .where(TestCase.id == tc.id)
        )
    ).one()
    err = (row.error_message or "")
    if len(err) > 280:
        err = err[:277] + "..."
    from app.services.runs_service import fetch_run_seq_map
    seq_map = await fetch_run_seq_map(db, [row.test_run_id])
    return MyFailureItem(
        id=row.id,
        test_name=row.test_name,
        suite_name=row.suite_name,
        class_name=row.class_name,
        status=row.status,
        severity=row.severity,
        failure_category=row.failure_category,
        error_message=err or None,
        duration_ms=row.duration_ms,
        created_at=row.created_at,
        test_run_id=row.test_run_id,
        build_number=str(row.build_number) if row.build_number is not None else None,
        project_id=row.project_id,
        project_name=row.project_name,
        navigation_url=f"/runs/{row.test_run_id}/tests/{row.id}",
        triage_status=row.triage_status,
        triage_notes=row.triage_notes,
        run_seq=seq_map.get(str(row.test_run_id)),
        failure_count=1,
    )
