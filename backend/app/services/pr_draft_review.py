"""Saved PR batch review. Only case-owned excerpts, never a source patch."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime
from typing import Literal
from urllib.parse import quote, urlsplit
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    ChangeRequest,
    ChangeSnapshot,
    GenerationBatch,
    GenerationChangeEvidence as Evidence,
    ManagedTestCase,
    Project,
    TestCaseAuditLog as Audit,
    User,
)
from app.services import hidden_pr_cases, rag_review_service as reviews
from app.services import pr_draft_decisions as decisions
from app.services.pr_draft_persistence import OBSERVATION, branch_digest, manifest_digest
from app.services.test_case_lifecycle_service import PR_EVIDENCE_CHANGED

PAGE = 25


class CitationRead(BaseModel):
    id: UUID
    scope: str
    kind: str
    source: str
    first_line: int
    last_line: int
    side: str | None
    commit_sha: str
    excerpt: str
    url: str | None


class StepRead(BaseModel):
    action: str
    expected_result: str | None = None


class ReviewedDraft(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    description: str | None
    objective: str | None
    preconditions: str | None
    steps: list[StepRead] | None
    expected_result: str | None
    test_data: str | None
    feature_area: str | None
    test_type: str
    priority: str
    severity: str
    tags: list[str] | None
    version: int
    status: str
    disposition: Literal[
        "pending", "accepted", "rejected", "retired", "in_lifecycle"
    ] = "pending"
    observation: bool = False
    cited_lines_changed: bool = False
    hidden_from_agents: bool = False
    pr_delivery_started: bool = False
    bulk_eligible: bool = False
    pr_rejection_reason: str | None = None
    pr_decided_at: datetime | None = None
    confidence_note: str | None = None
    change_type: str | None = None
    similar_id: UUID | None = None
    similar_title: str | None = None
    evidence: list[CitationRead] = []


class OmittedFile(BaseModel):
    path: str | None
    reason: str
    count: int = 1


class PullRequestPreview(BaseModel):
    provider: str
    batch_id: UUID
    can_decide: bool
    can_manage_visibility: bool
    rejection_reasons: tuple[str, ...] = decisions.REASONS
    project_id: UUID
    number: int
    repository: str
    title: str
    state: str
    url: str | None
    head_sha: str
    merge_url: str | None = None
    older_commit: bool
    attempt: int
    generated_at: datetime
    previous_batch_id: UUID | None
    next_batch_id: UUID | None
    cases: list[ReviewedDraft]
    reason: str | None
    duplicate_count: int
    omissions: list[OmittedFile]
    omission_total: int
    manifest_available: bool


def _root(pr: ChangeRequest) -> str | None:
    """Use the saved provider and immutable commit, never a model-supplied URL."""
    try:
        if pr.provider in {"bitbucket_dc", "bitbucket_cloud"}:
            from app.services.change_hosts import https_base
            from app.services.bitbucket_source import repository

            project, slug = repository(pr.repository).split("/")
            if pr.provider == "bitbucket_cloud":
                base = f"https://bitbucket.org/{project}/{slug}"
                return base if pr.url == f"{base}/pull-requests/{pr.number}" else None
            suffix = f"/pull-requests/{pr.number}/overview"
            if not pr.url.endswith(suffix):
                return None
            root = https_base(pr.url[: -len(suffix)])
            return (
                root
                if root.endswith(f"/projects/{project.upper()}/repos/{slug}")
                else None
            )
        if pr.provider == "gitlab":
            from app.services.change_hosts import https_base

            suffix = f"/-/merge_requests/{pr.number}"
            if not pr.url.endswith(suffix):
                return None
            root = https_base(pr.url[: -len(suffix)])
            if not pr.repository.isdecimal() and not root.endswith("/" + pr.repository):
                return None
            return root + "/-"
        link = urlsplit(pr.url)
        if (
            pr.provider != "github"
            or link.scheme != "https"
            or not link.hostname
            or link.username is not None
            or link.query
            or link.fragment
            or "\\" in pr.url
            or not pr.url.isprintable()
            or link.path.lower() != f"/{pr.repository}/pull/{pr.number}"
        ):
            return None
        return f"https://{link.netloc}/{pr.repository}"
    except ValueError:
        return None


def _citation_url(
    root: str | None, row: Evidence, provider: str = "github"
) -> str | None:
    if not root or not re.fullmatch("(?:[a-f0-9]{40}|[a-f0-9]{64})", row.commit_sha):
        return None
    if row.side in {"head", "base"} and row.kind in {"added", "removed", "function"}:
        parts = row.source.split("/")
        if (
            not any(part in {"", ".", ".."} for part in parts)
            and "\\" not in row.source
        ):
            path = quote(row.source, safe="/")
            if provider == "bitbucket_dc":
                return f"{root}/browse/{path}?at={row.commit_sha}#{row.first_line}"
            if provider == "bitbucket_cloud":
                return f"{root}/src/{row.commit_sha}/{path}#lines-{row.first_line}"
            separator = "-" if root.endswith("/-") else "-L"
            return f"{root}/blob/{row.commit_sha}/{path}#L{row.first_line}{separator}{row.last_line}"
    if provider in {"bitbucket_dc", "bitbucket_cloud"}:
        return f"{root}/commits/{row.commit_sha}"
    return f"{root}/commit/{row.commit_sha}"


def _omissions(
    snapshot: ChangeSnapshot, config: dict, offset: int
) -> tuple[list[OmittedFile], int, bool]:
    # On a same-head rebase, never attribute the replacement manifest to an old attempt.
    if config.get("manifest") and config["manifest"] != manifest_digest(snapshot):
        return [], 0, False
    files = list(snapshot.omitted_files)
    for index, reason in config.get("file_gaps", []):
        if 0 <= index < len(snapshot.files):
            files.append({"path": snapshot.files[index]["path"], "omitted": reason})
    return (
        [
            OmittedFile(
                path=f.get("path"), reason=f["omitted"], count=f.get("count", 1)
            )
            for f in files[offset : offset + PAGE]
        ],
        len(files),
        True,
    )


async def _neighbour(
    db: AsyncSession, pr: ChangeRequest, batch: GenerationBatch, *, previous: bool
) -> UUID | None:
    key = tuple_(GenerationBatch.created_at, GenerationBatch.id)
    current = (batch.created_at, batch.id)
    cols = (GenerationBatch.created_at, GenerationBatch.id)
    return await db.scalar(
        select(GenerationBatch.id)
        .join(ChangeSnapshot, GenerationBatch.change_snapshot_id == ChangeSnapshot.id)
        .where(
            ChangeSnapshot.change_request_id == pr.id,
            GenerationBatch.project_id == pr.project_id,
            GenerationBatch.status == "complete",
            GenerationBatch.generation_mode == "pull_request",
            key < current if previous else key > current,
        )
        .order_by(*(c.desc() if previous else c.asc() for c in cols))
        .limit(1)
    )


async def _drafts(
    db: AsyncSession,
    batch: GenerationBatch,
    cases: list[ManagedTestCase],
    root: str | None,
    provider: str = "github",
) -> list[ReviewedDraft]:
    if not cases:
        return []
    config = batch.generation_config or {}
    similar = {UUID(k): UUID(v) for k, v in config.get("similar", {}).items()}
    linked: dict[UUID, str] = {}
    if similar:
        matches = await db.execute(
            select(ManagedTestCase.id, ManagedTestCase.title).where(
                ManagedTestCase.project_id == batch.project_id,
                ManagedTestCase.id.in_(set(similar.values())),
            )
        )
        linked = {key: title for key, title in matches}
    ids = [case.id for case in cases]
    rows = await db.scalars(
        select(Evidence)
        .where(
            Evidence.case_id.in_(ids),
            or_(
                Evidence.snapshot_id == batch.change_snapshot_id,
                Evidence.snapshot_id.is_(None),
            ),
        )
        .order_by(
            Evidence.scope.desc(),
            Evidence.evidence_id,
            Evidence.first_line,
            Evidence.id,
        )
    )
    grouped = defaultdict(list)
    detached = set()
    for row in rows:
        if row.snapshot_id is None:
            detached.add(row.case_id)
        # A missing hash is the erasure marker. A changed excerpt is not evidence.
        if not decisions.verified(row):
            continue
        grouped[row.case_id].append(
            CitationRead(
                id=row.id,
                scope=row.scope,
                kind=row.kind,
                source=row.source,
                first_line=row.first_line,
                last_line=row.last_line,
                side=row.side,
                commit_sha=row.commit_sha,
                excerpt=row.excerpt,
                url=_citation_url(root, row, provider),
            )
        )
    actions = await db.execute(
        select(Audit.entity_id, Audit.action).where(
            Audit.project_id == batch.project_id,
            Audit.entity_type == "test_case",
            Audit.entity_id.in_(ids),
            Audit.action.in_(
                (reviews.GENERATION_ACCEPTED_ACTION, reviews.GENERATION_REJECTED_ACTION)
            ),
        )
    )
    history = {cid: action for cid, action in actions}
    drafts = []
    for case in cases:
        draft = ReviewedDraft.model_validate(case)
        draft.cited_lines_changed = case.needs_update_reason == PR_EVIDENCE_CHANGED
        if (
            case.pr_draft_decision == "accepted"
            or history.get(case.id) == reviews.GENERATION_ACCEPTED_ACTION
            or case.id in detached
        ):
            draft.disposition = "accepted"
        elif case.pr_draft_decision == "rejected" or history.get(case.id) == reviews.GENERATION_REJECTED_ACTION:
            draft.disposition = "rejected"
        elif case.status == "deprecated":
            draft.disposition = "retired"
        elif case.status != "draft" or case.lifecycle_state_changed_at:
            draft.disposition = "in_lifecycle"
        meta = config.get("cases", {}).get(str(case.id), {})
        draft.observation = meta.get("label") == OBSERVATION
        draft.bulk_eligible = draft.disposition == "pending" and decisions.bulk_eligible(batch, case.id)
        draft.confidence_note = meta.get("confidence_note")
        draft.change_type = meta.get("change_type")
        draft.evidence = grouped[case.id]
        target = similar.get(case.id)
        if target and target in linked:
            draft.similar_id, draft.similar_title = target, linked[target]
        drafts.append(draft)
    return drafts


async def preview(
    db: AsyncSession,
    project_id: UUID,
    batch_id: UUID,
    user: User,
    offset: int,
) -> PullRequestPreview:
    data = await reviews.get_batch_preview(
        db, batch_id, user, change_project_id=project_id
    )
    batch: GenerationBatch = data["batch"]
    assert batch.change_attempt is not None
    pair = (
        await db.execute(
            select(ChangeRequest, ChangeSnapshot)
            .join(ChangeSnapshot, ChangeSnapshot.change_request_id == ChangeRequest.id)
            .join(Project, Project.id == ChangeRequest.project_id)
            .where(
                ChangeRequest.project_id == project_id,
                Project.is_active,
                ChangeSnapshot.id == batch.change_snapshot_id,
            )
        )
    ).one_or_none()
    if not pair:
        raise HTTPException(404, "Pull request batch not found.")
    pr, snapshot = pair
    config = batch.generation_config or {}
    gaps, total, available = _omissions(snapshot, config, offset)
    root = _root(pr)
    return PullRequestPreview(
        batch_id=batch_id,
        can_decide=await decisions.can_decide(db, user, project_id),
        can_manage_visibility=await hidden_pr_cases.can_manage(db, user, project_id),
        project_id=project_id,
        provider=pr.provider,
        repository=pr.repository,
        title=pr.title,
        number=pr.number,
        url=pr.url if root else None,
        state=pr.state,
        head_sha=snapshot.head_sha,
        merge_url=(
            f"{root}/commit/{pr.merge_sha}"
            if root and pr.state == "merged" and pr.merge_sha
            and re.fullmatch("(?:[a-f0-9]{40}|[a-f0-9]{64})", pr.merge_sha)
            else None
        ),
        older_commit=(
            snapshot.head_sha != pr.head_sha
            or not available
            or config.get("base_branch_hash", branch_digest(pr)) != branch_digest(pr)
        ),
        attempt=batch.change_attempt,
        generated_at=batch.created_at,
        previous_batch_id=await _neighbour(db, pr, batch, previous=True),
        next_batch_id=await _neighbour(db, pr, batch, previous=False),
        cases=await _drafts(db, batch, data["cases"], root, pr.provider),
        reason=config.get("reason"),
        duplicate_count=len(config.get("duplicates", [])),
        omissions=gaps,
        omission_total=total,
        manifest_available=available,
    )
