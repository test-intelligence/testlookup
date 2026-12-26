"""Page through GitHub PR updates. Only the worker reading a PR can change its state."""

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.postgres import ChangeDelivery, ChangeRequestSettings
from app.services import change_request_settings as drafts
from app.services import github_change_source as github
from app.services import draft_hosts, gitlab_change_source
from app.services.change_source import ChangeUnavailable

log = structlog.get_logger(__name__)
INTERVAL = timedelta(minutes=5)
OVERLAP = timedelta(minutes=2)
LEASE = timedelta(seconds=90)


@dataclass(frozen=True)
class Poll:
    project_id: UUID
    target: str
    repository: str
    api_base: str
    page: int
    since: datetime | None
    lease: datetime
    provider: str = "github"


async def claim(db: AsyncSession, now: datetime, limit: int = 8) -> list[Poll]:
    due = ChangeRequestSettings.poll_due_at
    rows = await db.scalars(
        select(ChangeRequestSettings)
        .where(ChangeRequestSettings.enabled, due.is_(None) | (due <= now))
        .order_by(due.asc().nullsfirst(), ChangeRequestSettings.project_id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    batch = []
    for row in rows.all():
        integration = await draft_hosts.get(db, row.project_id, row.git_provider)
        if not integration or not row.target_hash or not await drafts.active_for(db, integration, row):
            row.poll_due_at = now + timedelta(seconds=60)
            continue
        row.poll_started_at = row.poll_started_at or now
        row.poll_due_at = now + LEASE
        batch.append(
            Poll(
                row.project_id,
                row.target_hash,
                draft_hosts.repository(integration),
                draft_hosts.base(integration),
                row.poll_page,
                row.poll_through - OVERLAP if row.poll_through else None,
                row.poll_due_at,
                row.git_provider,
            )
        )
    return batch


async def complete(
    db: AsyncSession,
    poll: Poll,
    now: datetime,
    result: tuple[list[github.UpdatedPull], bool] | ChangeUnavailable,
) -> int:
    integration = await draft_hosts.get(db, poll.project_id, poll.provider, lock=True)
    row = await drafts.settings_row(db, poll.project_id, lock=True)
    if (
        not row
        or row.target_hash != poll.target
        or row.poll_due_at != poll.lease
        or row.poll_page != poll.page
    ):
        return 0
    if not integration or not await drafts.active_for(db, integration, row):
        return 0
    jitter = timedelta(seconds=poll.project_id.int % 60)
    if isinstance(result, ChangeUnavailable):
        row.poll_error = str(result)[:160]
        row.poll_failures = min(row.poll_failures + 1, 6)
        wait = max(30 * 2 ** (row.poll_failures - 1), result.retry_after or 0)
        row.poll_due_at = now + timedelta(seconds=wait) + jitter
        return 0

    updates, more = result
    # A receipt is a refresh request, never a source of truth. The provider
    # rechecks current state before updating the unique change and snapshot.
    # Retries of one scan (including adjacent pages) share an identity.
    # A later scan may have to recover a cancelled refresh after an opt-out.
    # Never revive an old lease by resetting its attempt counter.
    if row.poll_started_at is None:
        return 0
    scan = row.poll_started_at.isoformat()
    entries = []
    for item in updates:
        fingerprint = hashlib.sha256(
            f"poll:{scan}:{item.number}:{item.updated.isoformat()}:{item.head}:{item.state}".encode()
        ).hexdigest()
        entries.append(
            dict(
                project_id=poll.project_id,
                target_hash=poll.target,
                number=item.number,
                delivery_hash=fingerprint,
                body_hash=fingerprint,
            )
        )
    enqueued = 0
    if entries:
        ids = await db.scalars(
            insert(ChangeDelivery).values(entries).on_conflict_do_nothing().returning(ChangeDelivery.id)
        )
        enqueued = len(ids.all())
    row.poll_error = None
    row.poll_failures = 0
    if more:
        row.poll_page += 1
        row.poll_due_at = now
    else:
        row.poll_through = row.poll_started_at
        row.last_poll_at = now
        row.poll_started_at = None
        row.poll_page = 1
        row.poll_due_at = now + INTERVAL + jitter
    return enqueued


async def _read(sessions: async_sessionmaker[AsyncSession], poll: Poll) -> int:
    result: tuple[list[github.UpdatedPull], bool] | ChangeUnavailable
    try:
        async with asyncio.timeout(60):
            from app.services import bitbucket_integration as bitbucket

            if poll.provider in bitbucket.EDITIONS:
                source = await bitbucket.for_project(
                    sessions,
                    poll.project_id,
                    poll.repository,
                    provider=poll.provider,
                    expected=poll.target,
                )
            else:
                reader = gitlab_change_source if poll.provider == "gitlab" else github
                source = await reader.for_project(
                    sessions, poll.project_id, poll.repository
                )
            if source.target.api_base.rstrip("/") != poll.api_base:
                raise ChangeUnavailable("The Git host changed.")
            result = await source.updates(poll.repository, poll.page, poll.since)
    except ChangeUnavailable as exc:
        result = exc
    except TimeoutError:
        result = ChangeUnavailable("Git host polling timed out.")
    except Exception:
        result = ChangeUnavailable("Git host polling failed.")
    async with sessions.begin() as db:
        return await complete(db, poll, datetime.now(timezone.utc), result)


async def sweep(sessions: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    async with sessions.begin() as db:
        batch = await claim(db, datetime.now(timezone.utc))
    results = await asyncio.gather(
        *(_read(sessions, item) for item in batch), return_exceptions=True
    )
    errors = sum(isinstance(item, BaseException) for item in results)
    if errors:
        log.warning("github_poll_commit_failed", projects=errors)
    return {"claimed": len(batch), "queued": sum(n for n in results if isinstance(n, int)), "errors": errors}
