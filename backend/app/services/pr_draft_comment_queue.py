"""Transactional scheduling for the one draft comment on each project PR."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

import structlog
from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.postgres import (
    ChangeRequest as Request,
    ChangeRequestSettings as Policy,
    ChangeSnapshot as Snapshot,
    DraftCommentDelivery as Delivery,
    GenerationBatch,
)

LEASE = timedelta(minutes=3)
MAX_FAILURES = 4
log = structlog.get_logger(__name__)


@asynccontextmanager
async def _optional_write(db: AsyncSession) -> AsyncIterator[None]:
    """Flush required work first. A delivery-only constraint error must not undo a review."""
    await db.flush()
    try:
        async with db.begin_nested():
            yield
    except SQLAlchemyError as exc:
        log.warning("pr_comment_queue_failed", error_type=type(exc).__name__)


async def schedule(db: AsyncSession, snapshot: Snapshot, project_id: UUID) -> None:
    """Only an opted-in generation queues a comment. Do not steal a live lease."""
    if settings.AI_OFFLINE_MODE:
        return
    target = await db.scalar(
        select(Policy.target_hash).where(
            Policy.project_id == project_id,
            Policy.enabled,
            Policy.git_provider
            == select(Request.provider)
            .where(Request.id == snapshot.change_request_id)
            .scalar_subquery(),
            Policy.comment_enabled,
        )
    )
    if not target:
        return
    now = datetime.now(timezone.utc)
    async with _optional_write(db):
        await db.execute(
            insert(Delivery)
            .values(
                request_id=snapshot.change_request_id, target_hash=target, due_at=now
            )
            .on_conflict_do_update(
                index_elements=[Delivery.request_id],
                set_={
                    "target_hash": target,
                    "due_at": now,
                    "revision": Delivery.revision + 1,
                    "last_error": None,
                    "failures": 0,
                },
            )
        )


async def reviewed(db: AsyncSession, batch: GenerationBatch) -> None:
    """Coalesce bulk decisions. Never lock the PR after locking its batch."""
    if settings.AI_OFFLINE_MODE or not batch.change_snapshot_id:
        return
    request = (
        select(Snapshot.change_request_id)
        .where(Snapshot.id == batch.change_snapshot_id)
        .scalar_subquery()
    )
    async with _optional_write(db):
        await db.execute(
            update(Delivery)
            .where(
                Delivery.request_id == request,
                Delivery.target_hash.in_(
                    select(Policy.target_hash).where(
                        Policy.project_id == batch.project_id,
                        Policy.enabled,
                        Policy.comment_enabled,
                    )
                ),
            )
            .values(
                revision=Delivery.revision + 1,
                due_at=datetime.now(timezone.utc),
                last_error=None,
                failures=0,
            )
        )


@dataclass(frozen=True)
class Claim:
    request: UUID
    project: UUID
    target: str
    repository: str
    number: int
    revision: int
    deadline: datetime
    provider: str = "github"


async def claim(db: AsyncSession, now: datetime) -> Claim | None:
    pair = (
        await db.execute(
            select(Delivery, Request)
            .join(Request, Request.id == Delivery.request_id)
            .where(
                Delivery.due_at <= now,
                or_(Delivery.lease_until.is_(None), Delivery.lease_until <= now),
            )
            .order_by(Delivery.due_at, Delivery.request_id)
            .limit(1)
            .with_for_update(of=Delivery, skip_locked=True)
        )
    ).one_or_none()
    if not pair:
        return None
    row, request = pair
    row.lease_until = now + LEASE
    return Claim(
        request.id,
        request.project_id,
        row.target_hash,
        request.repository,
        request.number,
        row.revision,
        row.lease_until,
        request.provider,
    )


async def finish(db: AsyncSession, work: Claim, error: str | None) -> None:
    row = await db.get(
        Delivery, work.request, with_for_update=True, populate_existing=True
    )
    if not row or row.lease_until != work.deadline:
        return
    row.lease_until = None
    if row.revision != work.revision:
        # A newer decision or generation queued another update during HTTP.
        return
    row.last_error, row.due_at = error[:80] if error else None, None
    if error:
        row.failures += 1
        if row.failures < MAX_FAILURES:
            row.due_at = datetime.now(timezone.utc) + timedelta(
                seconds=60 * 2 ** (row.failures - 1)
            )
    else:
        row.failures = 0
