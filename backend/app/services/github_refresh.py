"""Read authoritative PRs from committed receipts. No request or worker transaction spans HTTP."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

import structlog
from sqlalchemy import delete, exists, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.models.postgres import ChangeDelivery, ChangeRequest
from app.services import change_request_settings as drafts
from app.services import change_snapshots, draft_hosts, github_change_source, gitlab_change_source, pr_authorship
from app.services.change_source import ChangeUnavailable, FetchedChange, delivery_branch
from app.services.retention_hold_service import project_not_held

log = structlog.get_logger(__name__)
LEASE = timedelta(minutes=3)
RETENTION = timedelta(days=7)
MAX_ATTEMPTS = 4


@dataclass(frozen=True)
class Claim:
    id: UUID
    project_id: UUID
    attempt: int
    repository: str
    api_base: str
    number: int
    paths: tuple[str, ...]
    bots: tuple[str, ...]
    provider: str = 'github'
    target: str = ''


async def _claim(db: AsyncSession, now: datetime) -> Claim | None:
    # Only the oldest unfinished delivery per PR can be processed. A second
    # worker may claim another PR or take an expired lease, never overtake it.
    prior = aliased(ChangeDelivery)
    earlier = exists().where(
        prior.project_id == ChangeDelivery.project_id,
        prior.target_hash == ChangeDelivery.target_hash,
        prior.number == ChangeDelivery.number,
        prior.finished_at.is_(None),
        tuple_(prior.received_at, prior.id) < tuple_(ChangeDelivery.received_at, ChangeDelivery.id),
    )
    job = await db.scalar(
        select(ChangeDelivery)
        .where(ChangeDelivery.finished_at.is_(None), ChangeDelivery.next_attempt_at <= now, ~earlier)
        .order_by(ChangeDelivery.next_attempt_at, ChangeDelivery.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return None
    integration = await draft_hosts.selected(db, job.project_id)
    options = await drafts.settings_row(db, job.project_id)
    if (
        not integration
        or not options
        or options.target_hash != job.target_hash
        or not await drafts.active_for(db, integration, options)
    ):
        job.finished_at, job.reason = now, "PR drafting is disabled or the Git host target changed."
        return None
    if job.attempts >= MAX_ATTEMPTS:
        job.finished_at, job.reason = now, "The Git host refresh lease expired too many times."
        return None
    job.attempts += 1
    job.next_attempt_at = now + LEASE
    return Claim(
        job.id,
        job.project_id,
        job.attempts,
        draft_hosts.repository(integration),
        draft_hosts.base(integration),
        job.number,
        tuple(options.excluded_paths),
        tuple(options.excluded_bots),
        options.git_provider,
        job.target_hash,
    )


async def _finish(
    db: AsyncSession, claim: Claim, now: datetime, result: FetchedChange | ChangeUnavailable
) -> str:
    # Respect the same integration -> settings lock order as the settings API.
    integration = await draft_hosts.get(db, claim.project_id, claim.provider, lock=True)
    options = await drafts.settings_row(db, claim.project_id, lock=True)
    job = await db.scalar(
        select(ChangeDelivery)
        .filter_by(id=claim.id, project_id=claim.project_id, attempts=claim.attempt, finished_at=None)
        .with_for_update()
    )
    if not job:
        return "stale"
    if (
        not integration
        or not options
        or options.target_hash != job.target_hash
        or not await drafts.active_for(db, integration, options)
    ):
        job.finished_at, job.reason = now, "PR drafting is disabled or the Git host target changed."
        return "inactive"
    if tuple(options.excluded_paths) != claim.paths or tuple(options.excluded_bots) != claim.bots:
        result = ChangeUnavailable("PR draft exclusions changed during refresh.")
    if isinstance(result, ChangeUnavailable):
        job.reason = str(result)[:160]
        if claim.attempt < MAX_ATTEMPTS:
            job.next_attempt_at = now + timedelta(
                seconds=max(15 * 2 ** (claim.attempt - 1), result.retry_after or 0)
            )
            return "retry"
        job.finished_at = now
        return "failed"
    info = result.change
    if (
        (info.provider, info.repository, info.number) != (claim.provider, claim.repository, claim.number)
        or not draft_hosts.matches(integration, info.provider, info.repository, info.number, info.url)
    ):
        job.finished_at, job.reason = now, "Git host returned a different change."
        return "failed"
    if info.provider == "github" and delivery_branch(result.head_branch):
        job.finished_at, job.reason = now, "TestLookup test delivery"
        return "ignored"
    try:
        snapshot = await change_snapshots.observe(db, claim.project_id, info)
    except change_snapshots.StaleSnapshot:
        job.finished_at, job.reason = now, "The change belongs to another Git host."
        return "failed"
    request = await db.get(ChangeRequest, snapshot.change_request_id)
    if request and not request.login_erased and request.authorship_reason != "manual":
        request.authorship, request.authorship_reason = pr_authorship.classify(result, options.agent_accounts)
    excluded = (info.author_login or "").lower() in claim.bots
    if snapshot.state == "skipped" and snapshot.reason == "Excluded bot" and not excluded:
        await change_snapshots.advance(
            db, claim.project_id, snapshot.id, snapshot.revision, "received", manual=True
        )
    if snapshot.state == "received":
        if excluded:
            await change_snapshots.advance(
                db, claim.project_id, snapshot.id, snapshot.revision, "skipped", reason="Excluded bot"
            )
        else:
            await change_snapshots.advance(db, claim.project_id, snapshot.id, snapshot.revision, "fetching")
            await change_snapshots.advance(
                db, claim.project_id, snapshot.id, snapshot.revision, "ready", fetched=result
            )
            # Evidence checks must still run if the next generation is blocked
            # by an unavailable model or unknown pricing.
            from app.services.pr_draft_replacement import check_refreshed_lines

            await check_refreshed_lines(db, claim.project_id, snapshot, result)
    job.finished_at, job.reason = now, None
    return "processed"


async def _one(sessions: async_sessionmaker[AsyncSession]) -> str:
    async with sessions.begin() as db:
        claim = await _claim(db, datetime.now(timezone.utc))
    if not claim:
        return "idle"
    result: FetchedChange | ChangeUnavailable
    try:
        async with asyncio.timeout(120):
            from app.services import bitbucket_integration as bitbucket

            if claim.provider in bitbucket.EDITIONS:
                source = await bitbucket.for_project(
                    sessions,
                    claim.project_id,
                    claim.repository,
                    provider=claim.provider,
                    expected=claim.target,
                    excluded_paths=claim.paths,
                    excluded_bots=claim.bots,
                )
            else:
                reader = (
                    gitlab_change_source
                    if claim.provider == "gitlab"
                    else github_change_source
                )
                source = await reader.for_project(
                    sessions,
                    claim.project_id,
                    claim.repository,
                    excluded_paths=claim.paths,
                    excluded_bots=claim.bots,
                )
            if source.target.api_base.rstrip("/") != claim.api_base:
                raise ChangeUnavailable("The configured Git host changed.")
            result = await source.read(claim.repository, claim.number)
        if (
            result.change.author_login or ""
        ).lower() not in claim.bots and not delivery_branch(result.head_branch):
            result = await pr_authorship.with_credit(source, result)
    except ChangeUnavailable as exc:
        result = exc
    except TimeoutError:
        result = ChangeUnavailable("Git host timed out.")
    except Exception:
        # Neither provider errors nor exception strings cross this boundary.
        log.warning("github_refresh_failed", reason="provider")
        result = ChangeUnavailable("Git host refresh failed.")
    async with sessions.begin() as db:
        return await _finish(db, claim, datetime.now(timezone.utc), result)


async def expire(db: AsyncSession, now: datetime) -> None:
    expired = (
        select(ChangeDelivery.id)
        .where(
            ChangeDelivery.finished_at <= now - RETENTION,
            project_not_held(ChangeDelivery.project_id, now=now),
        )
        .limit(500)
        .with_for_update(skip_locked=True)
    )
    await db.execute(delete(ChangeDelivery).where(ChangeDelivery.id.in_(expired)))


async def sweep(sessions: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    now = datetime.now(timezone.utc)
    async with sessions.begin() as db:
        await expire(db, now)
        if not await db.scalar(
            select(
                exists().where(ChangeDelivery.finished_at.is_(None), ChangeDelivery.next_attempt_at <= now)
            )
        ):
            return {"idle": 1}
    outcomes = await asyncio.gather(*(_one(sessions) for _ in range(4)), return_exceptions=True)
    counts: dict[str, int] = {}
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            log.warning("github_refresh_failed", reason="transaction")
            outcome = "error"
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts
