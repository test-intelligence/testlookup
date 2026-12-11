"""Delete chat conversations nobody has used for a long time.

A conversation holds what a person asked about a project and what the
assistant answered, often with failure text quoted in it. Nothing removed
one: it stayed until its owner's account was deleted.

With ``CHAT_RETENTION_DAYS`` set, a conversation is deleted once neither it
nor any of its messages is newer than that many days. The messages go with it
(``chat_messages.session_id`` is ``ON DELETE CASCADE``). 0, the default,
keeps conversations as before.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.postgres import ChatMessage, ChatSession

#: Conversations deleted per run; the hourly sweep continues where it stopped.
_BATCH = 2000


async def purge_idle_conversations(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Delete conversations idle for more than ``CHAT_RETENTION_DAYS``; returns how many.

    Bounded per run. Stages only: the caller owns the session and the commit.
    """
    days = int(settings.CHAT_RETENTION_DAYS or 0)
    if days <= 0:
        return 0
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    recent_message = exists().where(ChatMessage.session_id == ChatSession.id, ChatMessage.created_at >= cutoff)
    idle = (
        select(ChatSession.id)
        .where(ChatSession.updated_at < cutoff, ChatSession.created_at < cutoff, ~recent_message)
        .limit(_BATCH)
    )
    result = await db.execute(
        delete(ChatSession).where(ChatSession.id.in_(idle)).execution_options(synchronize_session=False)
    )
    return int(getattr(result, "rowcount", 0) or 0)
