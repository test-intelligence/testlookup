"""Project pull requests, snapshot history and guarded manual generation."""

from datetime import datetime
from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import BigInteger, and_, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.core.agent_principals import is_agent
from app.core.ai_request_limit import refuse_past_the_generation_limit
from app.core.permissions import Permission
from app.core.deps import (
    AI_GENERATE, uses_ai, require_permission,
    api_key_grant, get_current_active_user, get_db, holds_role_for_project_write, require_project_access, require_role,
)
from app.models.postgres import (
    ChangeRequest, ChangeRequestSettings, ChangeSnapshot, GenerationBatch, GenerationChangeEvidence,
    ManagedTestCase, Project, TestRun, User, UserRole,
)
from app.services import change_request_settings as drafts, change_snapshots, draft_hosts, hidden_pr_cases, pr_authorship, pr_draft_decisions
from app.routers.mcp_write_approvals import enforce_execution_approval
from app.services.mcp_write_approval_service import EXECUTION_HEADER
from app.services.activity.service import ActorRef, record
from app.services.pr_draft_measures import Measures, measure

router = APIRouter(prefix="/api/v1/projects", tags=["Pull requests"])
_PATH = "/{project_id}/change-requests"
PrState = Literal["open", "draft", "merged", "closed"]
SnapshotState = Literal[
    "received", "fetching", "ready", "generating", "drafted", "no_tests", "skipped", "failed", "superseded"
]


class PullRequestRead(BaseModel):
    id: UUID
    provider: str
    repository: str
    number: int
    title: str
    author_login: str | None
    authorship: pr_authorship.Label
    authorship_reason: str
    authorship_description: str
    url: str
    state: PrState
    head_sha: str
    base_branch: str
    created_at: datetime
    closed_at: datetime | None
    snapshot_state: SnapshotState
    reason: str | None
    draft_count: int


class PullRequestPage(BaseModel):
    git_provider: str = "github"
    items: list[PullRequestRead]
    total: int


class CaseLink(BaseModel):
    id: UUID
    title: str


class SimilarCase(BaseModel):
    draft: CaseLink
    existing: CaseLink


class SnapshotRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    head_sha: str
    base_sha: str
    state: SnapshotState
    reason: str | None
    attempt: int
    latest_batch_id: UUID | None = None
    latest_batch_attempt: int | None = None
    is_fork: bool
    created_at: datetime
    duplicate_count: int = 0
    duplicates: list[CaseLink] = Field(default_factory=list)
    similar_cases: list[SimilarCase] = Field(default_factory=list)


class LinkedRun(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    build_number: str
    commit_hash: str | None
    status: str
    created_at: datetime


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_id: UUID
    revision: int = Field(strict=True, ge=1)


class PullRequestDetail(PullRequestRead):
    can_correct: bool
    retry: GenerateRequest | None
    snapshots: list[SnapshotRead]
    runs: list[LinkedRun]
    more_snapshots: bool
    more_runs: bool


def _requests(project_id: UUID):
    # Only the aggregate is readable for undecided tests. Keep individual rows
    # out of the ORM result and the session's identity map.
    cases = ManagedTestCase.__table__
    pending = (
        select(func.count(cases.c.id.distinct()))
        .select_from(ChangeSnapshot)
        .join(GenerationBatch, GenerationBatch.change_snapshot_id == ChangeSnapshot.id)
        .join(cases, cases.c.generation_batch_id == GenerationBatch.id)
        .join(GenerationChangeEvidence, GenerationChangeEvidence.case_id == cases.c.id)
        .where(
            ChangeSnapshot.change_request_id == ChangeRequest.id,
            GenerationBatch.project_id == project_id,
            cases.c.project_id == project_id,
            cases.c.status == "draft",
            cases.c.hidden_from_agents.is_(False),
            GenerationChangeEvidence.snapshot_id == ChangeSnapshot.id,
        )
        .correlate(ChangeRequest)
        .scalar_subquery()
    )
    return (
        select(ChangeRequest, ChangeSnapshot.state, ChangeSnapshot.reason, pending)
        .join(Project, Project.id == ChangeRequest.project_id)
        .join(
            ChangeSnapshot,
            and_(
                ChangeSnapshot.change_request_id == ChangeRequest.id,
                ChangeSnapshot.head_sha == ChangeRequest.head_sha,
            ),
        )
        .where(ChangeRequest.project_id == project_id, Project.is_active)
    )


def _summary(pr: ChangeRequest, state: SnapshotState, reason: str | None, pending: int) -> PullRequestRead:
    return PullRequestRead(
        id=pr.id,
        provider=pr.provider,
        repository=pr.repository,
        number=pr.number,
        title=pr.title,
        author_login=None if pr.login_erased else pr.author_login,
        authorship=cast(pr_authorship.Label, pr.authorship),
        authorship_reason=pr.authorship_reason,
        authorship_description=pr_authorship.REASONS[pr.authorship_reason],
        url=pr.url,
        state=cast(PrState, pr.state),
        head_sha=pr.head_sha,
        base_branch=pr.base_branch,
        created_at=pr.created_at,
        closed_at=pr.closed_at,
        snapshot_state=state,
        reason=reason,
        draft_count=pending,
    )


@router.get(_PATH + "/measures")
async def pull_request_measures(
    project_id: UUID,
    days: int = Query(30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
    _: User = Depends(require_project_access()),
) -> Measures:
    """Summarize decisions, pending PRs and metered cost for a rolling number of days."""
    if not drafts.human_sponsor(current_user) or not await holds_role_for_project_write(
        db, current_user, project_id, UserRole.QA_LEAD
    ):
        raise HTTPException(403, "Project QA lead access is required.")
    if not await db.scalar(select(Project.is_active).where(Project.id == project_id)):
        raise HTTPException(404, "Project not found.")
    return await measure(db, project_id, days)


@router.get(_PATH)
async def list_pull_requests(
    project_id: UUID,
    state: PrState | None = None,
    authorship: pr_authorship.Label | None = None,
    snapshot_state: SnapshotState | None = None,
    q: str = Query("", max_length=150),
    offset: int = Query(0, ge=0, le=1_000_000),
    limit: int = Query(25, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    _: User = Depends(require_project_access()),
) -> PullRequestPage:
    """Filter this project's tracked requests by number, title, author, repository or state."""
    stmt = _requests(project_id)
    if authorship:
        stmt = stmt.where(ChangeRequest.authorship == authorship)
    if state:
        stmt = stmt.where(ChangeRequest.state == state)
    if snapshot_state:
        stmt = stmt.where(ChangeSnapshot.state == snapshot_state)
    search = q.strip()
    if "\x00" in search:
        raise HTTPException(422, "Invalid search text.")
    if search:
        fields = [
            ChangeRequest.title.icontains(search, autoescape=True),
            ChangeRequest.repository.icontains(search, autoescape=True),
            and_(~ChangeRequest.login_erased, ChangeRequest.author_login.icontains(search, autoescape=True)),
        ]
        number = search.removeprefix("#").removeprefix("!")
        if number.isdecimal() and 0 < int(number) < 2**63:
            fields.append(ChangeRequest.number == int(number))
        stmt = stmt.where(or_(*fields))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery()))
    result = await db.execute(
        stmt.order_by(ChangeRequest.updated_at.desc(), ChangeRequest.id).offset(offset).limit(limit)
    )
    provider = await db.scalar(select(ChangeRequestSettings.git_provider).filter_by(project_id=project_id))
    return PullRequestPage(
        items=[
            _summary(pr, status, None if is_agent(current_user) else reason, pending)
            for pr, status, reason, pending in result
        ],
        total=total or 0,
        git_provider=provider or "github",
    )


class DraftStatus(BaseModel):
    """Handles for a pinned request and progress only. No case or failure text."""

    snapshot_id: UUID
    revision: int
    attempt: int
    state: SnapshotState
    draft_count: int
    hidden_passed: int
    hidden_failed: int


@router.get(_PATH + "/{change_request_id}/status")
async def draft_status(
    project_id: UUID,
    change_request_id: UUID,
    db: AsyncSession = Depends(get_db),
    _member: User = Depends(require_project_access()),
) -> DraftStatus:
    """Read drafting progress for the current head, including undecided draft counts."""
    item = (await db.execute(
        _requests(project_id)
        .add_columns(ChangeSnapshot.id, ChangeSnapshot.revision, ChangeSnapshot.attempt)
        .where(ChangeRequest.id == change_request_id)
    )).one_or_none()
    if item is None:
        raise HTTPException(404, "Pull request not found.")
    _, state, _, pending, snapshot_id, revision, attempt = item
    passed, failed = await hidden_pr_cases.outcomes(db, project_id, snapshot_id)
    return DraftStatus(
        hidden_passed=passed, hidden_failed=failed,
        snapshot_id=snapshot_id, revision=revision, attempt=attempt, state=state, draft_count=pending,
    )


async def _add_matches(db: AsyncSession, project_id: UUID, snapshots: list[SnapshotRead]) -> None:
    """Resolve only current project links, including when a destination was deleted."""
    if not snapshots:
        return
    page = {row.id: row for row in snapshots}
    batches = await db.execute(
        select(GenerationBatch.id, GenerationBatch.change_snapshot_id,
               GenerationBatch.change_attempt, GenerationBatch.generation_config)
        .join(ChangeSnapshot, ChangeSnapshot.id == GenerationBatch.change_snapshot_id)
        .where(
            GenerationBatch.project_id == project_id,
            GenerationBatch.generation_mode == "pull_request",
            GenerationBatch.change_snapshot_id.in_(page),
            GenerationBatch.status == "complete",
        )
        .distinct(GenerationBatch.change_snapshot_id)
        .order_by(GenerationBatch.change_snapshot_id, GenerationBatch.change_attempt.desc())
    )
    pending = []
    targets: set[UUID] = set()
    for batch_id, snapshot_id, attempt, config in batches:
        row = page[snapshot_id]
        row.latest_batch_id = batch_id
        row.latest_batch_attempt = attempt
        if not config or row.attempt != attempt:
            continue
        omitted = [UUID(value) for value in config.get("duplicates", [])]
        similar = {UUID(key): UUID(value) for key, value in config.get("similar", {}).items()}
        row.duplicate_count = len(omitted)
        targets.update(omitted)
        targets.update(similar)
        targets.update(similar.values())
        pending.append((batch_id, row, omitted, similar))
    if not targets:
        return
    cases = await db.execute(
        select(ManagedTestCase.id, ManagedTestCase.title, ManagedTestCase.generation_batch_id)
        .where(ManagedTestCase.project_id == project_id, ManagedTestCase.id.in_(targets))
    )
    links = {}
    owners = {}
    for case_id, title, owner in cases:
        links[case_id] = CaseLink(id=case_id, title=title)
        owners[case_id] = owner
    for batch_id, row, omitted, similar in pending:
        row.duplicates = [links[cid] for cid in dict.fromkeys(omitted) if cid in links]
        row.similar_cases = [
            SimilarCase(draft=links[key], existing=links[value])
            for key, value in similar.items()
            if owners.get(key) == batch_id and value in links
        ]


async def _retry(
    db: AsyncSession, project_id: UUID, user: User, pr: ChangeRequest, *, lock: bool = False,
) -> GenerateRequest | None:
    if (
        pr.state != "open"
        or pr.provider not in ("github", "gitlab", "bitbucket_dc", "bitbucket_cloud")
        or not (
            drafts.human_sponsor(user)
            or (is_agent(user) and api_key_grant(user) is not None)
        )
        or not await holds_role_for_project_write(
            db,
            user,
            project_id,
            UserRole.QA_ENGINEER,
            permission=Permission.PR_DRAFT_REQUEST,
        )
    ):
        return None
    integration = await draft_hosts.get(db, project_id, pr.provider, lock=lock)
    policy = await drafts.settings_row(db, project_id, lock=lock)
    if (
        not integration
        or not policy
        or not await drafts.active_for(db, integration, policy)
        or not draft_hosts.matches(
            integration, pr.provider, pr.repository, pr.number, pr.url
        )
        or (pr.author_login or "").lower() in policy.excluded_bots
    ):
        return None
    row = await db.scalar(
        select(ChangeSnapshot)
        .filter_by(change_request_id=pr.id, head_sha=pr.head_sha)
        .execution_options(populate_existing=True)
    )
    if (
        not row or row.generation_deadline or row.reason == "Excluded bot"
        or row.state not in {"drafted", "no_tests", "failed", "skipped"}
    ):
        return None
    return GenerateRequest(snapshot_id=row.id, revision=row.revision)


@router.put("/{project_id}/pr-draft-cases/{case_id}/visibility", status_code=204)
async def change_case_visibility(
    project_id: UUID,
    case_id: UUID,
    payload: hidden_pr_cases.Visibility,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
    _: User = Depends(require_project_access()),
) -> Response:
    """Set whether an accepted pull request case is hidden from project agents."""
    await hidden_pr_cases.set_visibility(db, project_id, case_id, current_user, payload)
    return Response(status_code=204)


@router.post(_PATH + "/{change_request_id}/authorship", status_code=204)
async def correct_authorship(
    project_id: UUID,
    change_request_id: UUID,
    payload: pr_authorship.Correction,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
    _: User = Depends(require_project_access()),
) -> Response:
    """Correct an advisory label for this PR, including subsequent revisions."""
    await pr_authorship.correct(db, project_id, change_request_id, payload, current_user)
    return Response(status_code=204)


@router.post(_PATH + "/{change_request_id}/generate", status_code=202)
@uses_ai(AI_GENERATE)
async def generate_again(
    project_id: UUID,
    change_request_id: UUID,
    payload: GenerateRequest,
    approval_id: UUID | None = Header(None, alias=EXECUTION_HEADER),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission(Permission.PR_DRAFT_REQUEST)),
    _: User = Depends(require_project_access()),
) -> SnapshotRead:
    """Queue exactly the attempt reviewed by this project member."""
    if not drafts.human_sponsor(current_user) and not (is_agent(current_user) and api_key_grant(current_user)):
        raise HTTPException(403, "Only a reviewer or a registered project agent can request drafts.")
    await refuse_past_the_generation_limit(current_user)
    pr = await db.scalar(_requests(project_id).where(ChangeRequest.id == change_request_id))
    if not pr:
        raise HTTPException(404, "Pull request not found.")
    conflict = "Generation is unavailable or this pull request changed. Refresh and try again."
    if payload != await _retry(db, project_id, current_user, pr, lock=True):
        raise HTTPException(409, conflict)
    await enforce_execution_approval(
        db, approval_id=approval_id, action="pr_drafts.request", user=current_user,
        arguments={
            "project_id": str(project_id), "change_request_id": str(change_request_id),
            **payload.model_dump(mode="json"),
        },
    )
    try:
        locked, row = await change_snapshots.lock_current(
            db, project_id, payload.snapshot_id, payload.revision
        )
        if locked.id != pr.id:
            raise change_snapshots.StaleSnapshot
        target = "ready" if row.state in {"drafted", "no_tests"} else "received"
        await change_snapshots.advance(
            db, project_id, row.id, row.revision, target, manual=True
        )
    except change_snapshots.StaleSnapshot:
        raise HTTPException(409, conflict) from None
    await record(
        db, project_id=project_id, event_type="test_library.pr_generation_requested",
        actor=ActorRef.from_user(current_user), entity_id=project_id,
        entity_label=f"PR #{pr.number} · attempt {row.attempt}", strict=True,
    )
    return SnapshotRead.model_validate(row)


@router.get(_PATH + "/{change_request_id}")
async def pull_request_detail(
    project_id: UUID,
    change_request_id: UUID,
    snapshot_offset: int = Query(0, ge=0, le=1_000_000),
    run_offset: int = Query(0, ge=0, le=1_000_000),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    _: User = Depends(require_project_access()),
) -> PullRequestDetail:
    """Read snapshot history and runs that specify this repository and PR number."""
    if is_agent(current_user):
        raise HTTPException(403, "Use the drafting status endpoint for project agents.")
    item = (
        await db.execute(_requests(project_id).where(ChangeRequest.id == change_request_id))
    ).one_or_none()
    if item is None:
        raise HTTPException(404, "Pull request not found.")
    pr = item[0]
    snapshots = (
        await db.scalars(
            select(ChangeSnapshot)
            .options(
                load_only(
                    ChangeSnapshot.id,
                    ChangeSnapshot.head_sha,
                    ChangeSnapshot.base_sha,
                    ChangeSnapshot.state,
                    ChangeSnapshot.reason,
                    ChangeSnapshot.attempt,
                    ChangeSnapshot.is_fork,
                    ChangeSnapshot.created_at,
                )
            )
            .where(ChangeSnapshot.change_request_id == pr.id)
            .order_by(ChangeSnapshot.updated_at.desc(), ChangeSnapshot.id)
            .offset(snapshot_offset)
            .limit(limit + 1)
        )
    ).all()
    runs = (
        await db.execute(
            select(TestRun.id, TestRun.build_number, TestRun.commit_hash, TestRun.status, TestRun.created_at)
            .where(
                TestRun.project_id == project_id,
                TestRun.pr_number == literal(pr.number, type_=BigInteger),
                func.lower(TestRun.ci_repo) == pr.repository.lower(),
            )
            .order_by(TestRun.created_at.desc(), TestRun.id)
            .offset(run_offset)
            .limit(limit + 1)
        )
    ).all()
    history = [SnapshotRead.model_validate(s) for s in snapshots[:limit]]
    await _add_matches(db, project_id, history)
    return PullRequestDetail(
        **_summary(*item).model_dump(),
        can_correct=(
            not pr.login_erased and api_key_grant(current_user) is None
            and await pr_draft_decisions.can_decide(db, current_user, project_id)
        ),
        retry=await _retry(db, project_id, current_user, pr),
        snapshots=history,
        more_snapshots=len(snapshots) > limit,
        runs=[LinkedRun.model_validate(r) for r in runs[:limit]],
        more_runs=len(runs) > limit,
    )
