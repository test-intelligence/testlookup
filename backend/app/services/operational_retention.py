"""Delete operational records that are kept for no reason once they are old.

Four tables grow for the life of an install and nothing removed a row:

* ``notification_logs``: every notification sent, with its title and body;
* ``webhook_deliveries``: every webhook sent, with the full payload;
* ``user_invitations``: every invitation, with the invitee's e-mail address;
* ``product_usage_events``: which person used which feature, and when.

Each has its own period, off (0) by default because a deletion cannot be
undone. A delivery that is still waiting or being sent is never deleted,
whatever its age. Closed pull requests have a separate fixed 60-day window
and are retained while the project is on hold.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.postgres import NotificationLog, ProductUsageEvent, UserInvitation, WebhookDelivery
from app.services.change_snapshots import expire_closed

#: Rows deleted per table per run; the hourly sweep continues where it stopped.
_BATCH = 5000

#: Deliveries in these states are still owed to someone.
NOTIFICATION_IN_FLIGHT = ("pending",)
WEBHOOK_IN_FLIGHT = ("PENDING", "PROCESSING", "SENDING")


def _rules(now: datetime) -> list[tuple[str, Any, int, Any]]:
    """``(table, model, days, condition for "old enough and finished")`` per table."""

    def before(days: int) -> datetime:
        return now - timedelta(days=days)

    notifications = int(settings.NOTIFICATION_LOG_RETENTION_DAYS or 0)
    webhooks = int(settings.WEBHOOK_DELIVERY_RETENTION_DAYS or 0)
    invitations = int(settings.INVITATION_RETENTION_DAYS or 0)
    usage = int(settings.USAGE_EVENT_RETENTION_DAYS or 0)
    return [
        ("notification_logs", NotificationLog, notifications,
         (NotificationLog.created_at < before(notifications))
         & NotificationLog.status.notin_(NOTIFICATION_IN_FLIGHT)),
        ("webhook_deliveries", WebhookDelivery, webhooks,
         (WebhookDelivery.created_at < before(webhooks)) & WebhookDelivery.status.notin_(WEBHOOK_IN_FLIGHT)),
        # Counted from the day the invitation stopped being usable.
        ("user_invitations", UserInvitation, invitations, UserInvitation.expires_at < before(invitations)),
        ("product_usage_events", ProductUsageEvent, usage, ProductUsageEvent.created_at < before(usage)),
    ]


async def purge(db: AsyncSession, *, now: datetime | None = None) -> dict[str, int]:
    """Delete rows past their table's period; returns the count per table that has one.

    Bounded per table per run. Stages only: the caller owns the session and the commit.
    """
    counts: dict[str, int] = {}
    moment = now or datetime.now(timezone.utc)
    expired = await expire_closed(db, now=moment)
    if expired:
        counts["change_requests"] = expired
    for table, model, days, old_and_finished in _rules(moment):
        if days <= 0:
            continue
        doomed = select(model.id).where(old_and_finished).limit(_BATCH)
        result = await db.execute(
            delete(model).where(model.id.in_(doomed)).execution_options(synchronize_session=False)
        )
        counts[table] = int(getattr(result, "rowcount", 0) or 0)
    return counts
