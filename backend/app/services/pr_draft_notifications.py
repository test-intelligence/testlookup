"""Opt-in alerts for human project reviewers, with no generated or source content."""

from __future__ import annotations

from uuid import UUID

import structlog
from sqlalchemy import and_, exists, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.permissions import LADDER, rank_index
from app.models.postgres import (
    GenerationBatch,
    NotificationEventType,
    NotificationLog,
    NotificationPreference,
    Project,
    ProjectMember,
    User,
    UserRole,
)

EVENT = NotificationEventType.PR_DRAFTS_READY
log = structlog.get_logger(__name__)


def reviewer_filter(project_id):
    """Both roles must allow decisions. An instance administrator needs no membership."""
    roles = tuple(role.value for role in LADDER[rank_index(UserRole.QA_ENGINEER) :])
    return and_(
        User.is_active,
        User.erased_at.is_(None),
        User.principal_type == "human",
        User.is_service_account.is_(False),
        User.is_synthetic.is_(False),
        exists().where(Project.id == project_id, Project.is_active),
        or_(
            User.role == UserRole.ADMIN.value,
            and_(
                User.role.in_(roles),
                exists().where(
                    ProjectMember.user_id == User.id,
                    ProjectMember.project_id == project_id,
                    ProjectMember.role.in_(roles),
                ),
            ),
        ),
    )


async def disallowed(db: AsyncSession, rows: list[NotificationLog]) -> set[UUID]:
    """Re-check the membership level and subscription after any relay delay."""
    ids = {row.id for row in rows if row.event_type == EVENT.value}
    if not ids:
        return set()
    current = await db.scalars(
        select(NotificationLog.id)
        .join(User, User.id == NotificationLog.user_id)
        .join(
            NotificationPreference,
            NotificationPreference.id == NotificationLog.preference_id,
        )
        .where(
            NotificationLog.id.in_(ids),
            NotificationPreference.user_id == User.id,
            NotificationPreference.enabled,
            NotificationPreference.events.contains([EVENT.value]),
            or_(
                NotificationPreference.project_id.is_(None),
                NotificationPreference.project_id == NotificationLog.project_id,
            ),
            reviewer_filter(NotificationLog.project_id),
        )
    )
    return ids.difference(current)


async def stage(db: AsyncSession, batch: GenerationBatch) -> None:
    """One delivery per subscribed reviewer, batch and channel in the existing relay."""
    from app.services.notification.manager import stage_scoped_preference_deliveries

    if not batch.cases_generated:
        return
    link = f"{settings.public_base_url}/test-management?tab=pull-requests&project={batch.project_id}&prBatch={batch.id}"
    count = batch.cases_generated
    title = "Pull request drafts are ready for review"
    message = (
        "1 draft test is ready." if count == 1 else f"{count} draft tests are ready."
    )
    await db.flush()
    try:
        async with db.begin_nested():
            await stage_scoped_preference_deliveries(
                db,
                project_id=batch.project_id,
                run_id=None,
                events=[EVENT],
                build_title_fn=lambda event: (
                    title,
                    f"{message} Review in TestLookup at {link}",
                ),
                metadata={"dashboard_url": link},
                delivery_scope=f"pr-drafts:{batch.id}",
            )
    except SQLAlchemyError as exc:
        log.warning(
            "pr_draft_notification_staging_failed", error_type=type(exc).__name__
        )
