"""Tell every API process that a person's access changed, so it checks their open connections now.

A live connection is authorised when it opens and again every
``RECHECK_SECONDS``. In between, a person who was removed from the project, or
whose account was switched off, went on receiving its events. A change of
access is therefore announced after its commit, on the same ordered Redis
stream that carries the live events. Every API process reads that stream, so
the change arrives before any event that was published after it, and nothing
more is delivered to that person's connections until their access has been
checked again.

An announcement can be lost (Redis is down, the stream was trimmed). The check
every ``RECHECK_SECONDS`` still ends the connection then.
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any, Iterable

import structlog
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.db.redis_client import get_redis
from app.streams import LIVE_FANOUT_MAXLEN, LIVE_FANOUT_STREAM, LIVE_FANOUT_TTL_SECONDS

logger = structlog.get_logger("streams.live_access")

#: How long an open connection goes unchecked when no change is announced.
RECHECK_SECONDS = 120.0
ANNOUNCE_TIMEOUT_SECONDS = 2.0
ACCESS_CHANGED = "access_changed"

#: ``tests/conftest.py`` switches announcing off for the session: no test then
#: gains a session listener, a task or a Redis call it did not ask for.
ANNOUNCE_ENABLED: bool = True

_STAGED_KEY = "live_access.staged"
_LISTENING_KEY = "live_access.listening"
_announcing: set[asyncio.Task[None]] = set()

#: person -> when this process heard of their latest change (monotonic clock).
_changed_at: dict[uuid.UUID, float] = {}


# ── The side that changes someone's access ───────────────────────────────────


async def announce(user_ids: Iterable[uuid.UUID]) -> None:
    """The access of these people has changed, and the change is committed. Bounded; never raises."""
    people = sorted({str(user_id) for user_id in user_ids})
    if not people or not ANNOUNCE_ENABLED:
        return
    try:
        async with asyncio.timeout(ANNOUNCE_TIMEOUT_SECONDS):
            pipe = get_redis().pipeline(transaction=False)
            for person in people:
                # No project: a reader that does not know this entry skips it.
                pipe.xadd(
                    LIVE_FANOUT_STREAM,
                    {"project_id": "", "payload": json.dumps({"type": ACCESS_CHANGED, "user_id": person})},
                    maxlen=LIVE_FANOUT_MAXLEN, approximate=True,
                )
            pipe.expire(LIVE_FANOUT_STREAM, LIVE_FANOUT_TTL_SECONDS)
            await pipe.execute()
    except Exception as exc:  # noqa: BLE001 -- the change itself stands; the periodic check still applies
        logger.warning("live_access_change_not_announced", people=len(people), error_type=type(exc).__name__)


def announce_after_commit(db: Any, user_id: uuid.UUID) -> None:
    """Announce ``user_id`` once ``db`` commits; a rollback forgets it. A session double is ignored."""
    session = getattr(db, "sync_session", db)
    if not ANNOUNCE_ENABLED or not isinstance(session, Session):
        return
    session.info.setdefault(_STAGED_KEY, set()).add(user_id)
    if not session.info.get(_LISTENING_KEY):
        event.listen(session, "after_commit", _on_commit)
        event.listen(session, "after_soft_rollback", _on_rollback)
        session.info[_LISTENING_KEY] = True


def _on_commit(session: Session) -> None:
    # Dispatched for a released SAVEPOINT too; the transaction around it can still roll back.
    if session.in_nested_transaction():
        return
    people = session.info.pop(_STAGED_KEY, None)
    if not people:
        return
    try:
        task = asyncio.get_running_loop().create_task(announce(people))
    except RuntimeError:  # no loop to publish from: the periodic check applies
        return
    _announcing.add(task)
    task.add_done_callback(_announcing.discard)


def _on_rollback(session: Session, previous_transaction: Any) -> None:
    if getattr(previous_transaction, "parent", None) is None:
        session.info.pop(_STAGED_KEY, None)


# ── The side that holds open connections ─────────────────────────────────────


def changed_since(user_id: uuid.UUID, checked_at: float) -> bool:
    """Whether this person's access changed after a check that STARTED at ``checked_at`` (monotonic clock).

    The start, not the end: a change that arrives while the check is reading
    the database may be one it did not see.
    """
    return _changed_at.get(user_id, float("-inf")) >= checked_at


def apply(payload: dict[str, Any]) -> None:
    """An entry of the live stream that names no project: a change of access, or something newer than this code."""
    if payload.get("type") != ACCESS_CHANGED:
        return
    from app.routers.live import manager
    from app.routers.stream import wake_sse_viewer

    user_id = uuid.UUID(str(payload.get("user_id")))
    now = time.monotonic()
    # An older change is already covered by the periodic check.
    for person in [person for person, at in _changed_at.items() if now - at > RECHECK_SECONDS]:
        del _changed_at[person]
    _changed_at[user_id] = now
    manager.wake_viewer(user_id)
    wake_sse_viewer(user_id)
