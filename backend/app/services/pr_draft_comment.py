"""Update one counts-only comment per project. No DB transaction spans HTTP."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import String, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.postgres import (
    ChangeRequest as Request,
    ChangeRequestSettings as Policy,
    ChangeSnapshot as Snapshot,
    GenerationBatch as Batch,
    ManagedTestCase as Case,
    DraftCommentDelivery as Delivery,
    ProjectActivityEvent as Activity,
)
from app.core.http_client import create_integration_http_client
from app.services import (
    bitbucket_integration,
    bitbucket_comments,
    draft_hosts,
    github_change_source,
    gitlab_change_source,
    pr_draft_author,
    hidden_pr_cases,
)
from app.services.url_safety import IntegrationScope
from app.services import github_pr_comment_service as comments
from app.services import pr_draft_comment_queue as queue, pytest_bug_reports as bugs

Sessions = async_sessionmaker[AsyncSession]
ERROR = "Could not update the GitHub draft comment. Check access and the public URL."


def marker(project: UUID) -> str:
    return f"<!-- testlookup-pr-drafts:{project} -->"


@dataclass(frozen=True)
class Summary:
    pending: int
    accepted: int
    rejected: int
    batch: UUID | None
    failed: bool
    confirmed: int = 0
    hidden_passed: int = 0
    hidden_failed: int = 0


def render(work: queue.Claim, counts: Summary, public_url: str) -> str:
    """Every value comes from settings, a server UUID, or an aggregate count."""
    base = public_url.strip().rstrip("/")
    parts = urlsplit(base)
    if (
        parts.scheme not in {"https", "http"}
        or not parts.hostname
        or parts.username is not None
        or parts.query
        or parts.fragment
        or not re.fullmatch(r"https?://[a-zA-Z0-9.:\[\]-]+(?:/[\w./-]*)?", base)
    ):
        raise ValueError("A public dashboard URL is required for GitHub comments.")
    url = f"{base}/test-management?tab=pull-requests&project={work.project}"
    if counts.batch:
        url += f"&prBatch={counts.batch}"
    else:
        url += f"&prNumber={work.number}"
    if counts.failed:
        status = "Draft generation failed."
    elif counts.pending == 1:
        status = "1 draft test is ready for review."
    elif counts.pending:
        status = f"{counts.pending} draft tests are ready for review."
    elif counts.accepted or counts.rejected:
        status = "Draft review complete."
    else:
        status = "No new draft tests needed."
    hidden = ""
    if counts.hidden_passed or counts.hidden_failed:
        hidden = f"Hidden tests · {counts.hidden_passed} passed · {counts.hidden_failed} failed\n\n"
    confirmed = f"Confirmed bugs {counts.confirmed}\n\n" if counts.confirmed else ""
    return (
        f"{marker(work.project)}\n**{status}**\n\n"
        f"Awaiting review {counts.pending} · Accepted {counts.accepted} · Rejected {counts.rejected}\n\n"
        f"{confirmed}{hidden}[Open in TestLookup]({url})"
    )


async def _summary(db: AsyncSession, work: queue.Claim, state: str) -> Summary:
    """Include retained earlier drafts, and open the newest attempt that needs a decision."""
    pending = (Case.pr_draft_decision == "pending") & (Case.status == "draft")
    rows = (
        await db.execute(
            select(
                Batch.id,
                func.count(Case.id).filter(pending),
                func.count(Case.id).filter(Case.pr_draft_decision == "accepted"),
                func.count(Case.id).filter(Case.pr_draft_decision == "rejected"),
            )
            .join(Snapshot, Batch.change_snapshot_id == Snapshot.id)
            .outerjoin(
                Case,
                (Case.generation_batch_id == Batch.id)
                & (Case.project_id == work.project)
                & Case.hidden_from_agents.is_(False),
            )
            .where(
                Snapshot.change_request_id == work.request,
                Batch.project_id == work.project,
                Batch.generation_mode == pr_draft_author.MODE,
                Batch.status == "complete",
            )
            .group_by(Batch.id)
            .order_by(Batch.created_at.desc(), Batch.id.desc())
        )
    ).all()
    batch = next(
        (r[0] for r in rows if r[1]), rows[0][0] if rows and state != "failed" else None
    )
    confirmed = await db.scalar(
        bugs.counts(work.project).where(
            Activity.context["change_request_id"].as_string() == str(work.request),
            ~select(Case.id)
            .where(
                Case.project_id == work.project,
                Case.hidden_from_agents,
                Case.id.cast(String) == Activity.entity_id,
            )
            .exists(),
        )
    )
    current = await db.scalar(
        select(Snapshot.id)
        .join(Request, Request.id == Snapshot.change_request_id)
        .where(
            Request.project_id == work.project,
            Request.id == work.request,
            Request.head_sha == Snapshot.head_sha,
        )
    )
    outcomes = (
        await hidden_pr_cases.outcomes(db, work.project, current) if current else (0, 0)
    )
    return Summary(
        sum(r[1] for r in rows),
        sum(r[2] for r in rows),
        sum(r[3] for r in rows),
        batch,
        state == "failed",
        confirmed or 0,
        *outcomes,
    )


async def _current(
    sessions: Sessions, work: queue.Claim
) -> comments.StickyComment | None:
    if settings.AI_OFFLINE_MODE or datetime.now(timezone.utc) >= work.deadline:
        return None
    async with sessions.begin() as db:
        try:
            await pr_draft_author.check_authority(db, work.project)
        except pr_draft_author.DraftAuthorBlocked:
            return None
        policy = await db.get(Policy, work.project)
        if (
            not policy
            or not policy.comment_enabled
            or policy.target_hash != work.target
        ):
            return None
        integration = await draft_hosts.get(db, work.project, work.provider)
        request = await db.get(Request, work.request)
        if (
            not integration
            or not request
            or not draft_hosts.matches(
                integration, work.provider, work.repository, work.number, request.url
            )
        ):
            return None
        api_base = draft_hosts.base(integration)
        state = await db.scalar(
            select(Snapshot.state)
            .join(Request, Request.id == Snapshot.change_request_id)
            .join(Delivery, Delivery.request_id == Request.id)
            .where(
                Request.id == work.request,
                Request.project_id == work.project,
                Request.provider == work.provider,
                Request.repository == work.repository,
                Request.number == work.number,
                Request.state.in_(("open", "merged")),
                Request.url == request.url,
                Snapshot.head_sha == Request.head_sha,
                Delivery.revision == work.revision,
                Delivery.lease_until == work.deadline,
                Delivery.target_hash == work.target,
            )
        )
        if state not in ("drafted", "no_tests", "failed"):
            return None
        counts = await _summary(db, work, state)
        return comments.StickyComment(
            api_base,
            work.repository,
            work.number,
            marker(work.project),
            render(work, counts, settings.PUBLIC_BASE_URL),
        )


async def _send_gitlab(
    sessions: Sessions, work: queue.Claim, ctx: comments.StickyComment
) -> str:
    source = await gitlab_change_source.for_project(
        sessions, work.project, work.repository
    )
    if source.target.api_base.rstrip("/") != ctx.api_base:
        return "skipped"
    root = await source._root(work.repository)
    notes = f"{root}/merge_requests/{work.number}/notes"
    async with create_integration_http_client(
        scope=IntegrationScope.GITLAB, timeout=15.0
    ) as client:
        client.headers["PRIVATE-TOKEN"] = source.target.pat
        download = gitlab_change_source._Download(client)
        author = (await download.json(f"{ctx.api_base}/api/v4/user"))["id"]
        if type(author) is not int or author < 1:
            raise ValueError("Unknown GitLab note author")
        existing = None
        for page in range(1, 4):
            rows = await download.json(
                f"{notes}?per_page=100&page={page}&order_by=created_at&sort=asc"
            )
            if not isinstance(rows, list) or len(rows) > 100:
                raise ValueError("Incomplete GitLab note listing")
            for row in rows:
                if row["body"].startswith(ctx.marker):
                    if (
                        type(row["id"]) is not int
                        or row["id"] < 1
                        or type(row["author"]["id"]) is not int
                        or row["author"]["id"] != author
                    ):
                        raise ValueError("Cannot confirm GitLab note ownership")
                    if row["body"] == ctx.body:
                        return "unchanged"
                    existing = row["id"]
                    break
            if existing or len(rows) < 100:
                break
        else:
            raise ValueError("Incomplete GitLab note listing")
        # Recheck opt-in and revision before writing. On an ambiguous response,
        # the next leased attempt lists notes again before it can create.
        if settings.AI_OFFLINE_MODE or await _current(sessions, work) != ctx:
            return "skipped"
        async with client.stream(
            "PUT" if existing else "POST",
            f"{notes}/{existing}" if existing else notes,
            json={"body": ctx.body},
        ) as response:
            if response.status_code not in (200, 201):
                raise RuntimeError("GitLab did not accept the note")
    return "updated" if existing else "created"


async def _send(sessions: Sessions, work: queue.Claim) -> str:
    ctx = await _current(sessions, work)
    if not ctx:
        return "skipped"
    if work.provider == "gitlab":
        return await _send_gitlab(sessions, work, ctx)
    if work.provider in bitbucket_integration.EDITIONS:
        reader = await bitbucket_integration.for_project(
            sessions,
            work.project,
            work.repository,
            provider=work.provider,
            expected=work.target,
        )
        if reader.target.api_base != ctx.api_base or settings.AI_OFFLINE_MODE:
            return "skipped"
        async with reader.session(work.repository) as io:
            match = await bitbucket_comments.lookup(io, work.number, ctx.marker)
            if match and match.body == ctx.body:
                return "unchanged"
            if await _current(sessions, work) != ctx or settings.AI_OFFLINE_MODE:
                return "skipped"
            return await bitbucket_comments.write(io, work.number, match, ctx.body)
    if work.provider != "github":
        return "skipped"
    source = await github_change_source.for_project(
        sessions, work.project, work.repository
    )
    if source.target.api_base.rstrip("/") != ctx.api_base:
        return "skipped"
    _, root, _ = await source._root(work.repository)
    headers = {
        "Authorization": f"Bearer {source.target.pat}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "TestLookup/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    existing = await comments.lookup_comment(
        ctx.api_base, ctx.repo, ctx.pr_number, headers, ctx.marker
    )
    if existing and existing.body == ctx.body:
        return "unchanged"
    # Recheck consent and the current decision revision after the listing.
    if await _current(sessions, work) != ctx:
        return "skipped"
    _, response = await comments._write_comment(
        ctx,
        f"{root}/issues/{work.number}/comments",
        headers,
        existing.id if existing else None,
        retry_create=False,
    )
    if response.status_code not in (200, 201):
        raise RuntimeError("GitHub did not accept the comment")
    return "updated" if existing else "created"


async def run_one(sessions: Sessions) -> str:
    if settings.AI_OFFLINE_MODE:
        return "offline"
    async with sessions.begin() as db:
        work = await queue.claim(db, datetime.now(timezone.utc))
    if not work:
        return "idle"
    try:
        async with asyncio.timeout(90):
            outcome = await _send(sessions, work)
    except Exception:
        # Provider responses, URLs and exception messages may contain secrets.
        outcome = "failed"
    async with sessions.begin() as db:
        message = (
            "Could not update the GitLab draft note. Check access and the public URL."
            if work.provider == "gitlab"
            else ERROR
        )
        if work.provider in bitbucket_integration.EDITIONS:
            message = "Bitbucket comment failed. Check service user, permissions and public URL."
        await queue.finish(db, work, message if outcome == "failed" else None)
    return outcome
