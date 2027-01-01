"""Canonical instance-admin API for dead-letter inspection, replay and dismissal."""
from __future__ import annotations

import structlog
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Query, status

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_active_user, require_instance_admin
from app.db.postgres import get_db
from app.models.postgres import User
from app.services.settings_audit_service import log_settings_change
from app.services.ingestion_dlq import (
    DLQEntryNotFound,
    DLQReplayInProgress,
    DLQReplayRefused,
    DLQUnavailable,
    dismiss_failure,
    get_dlq_count,
    get_stream_dlq_count,
    list_recent_failures,
    list_recent_stream_failures,
    replay_stream_failure,
)

logger = structlog.get_logger(__name__)

#: ``settings_audit_log.setting_key`` of a dead-letter replay.
DLQ_REPLAY_AUDIT_KEY = "admin.dlq.replay"
#: The same for a dead letter that an admin dismissed.
DLQ_DISMISS_AUDIT_KEY = "admin.dlq.dismiss"

router = APIRouter(prefix="/api/v1/admin/dlq", tags=["Admin DLQ"])


@router.get("", dependencies=[Depends(require_instance_admin())])
async def list_dead_letters(
    limit: int = Query(50, ge=1, le=500),
    current_user: User = Depends(get_current_active_user),
):
    """List newest dead letters from both existing Redis stores."""
    try:
        persist = await list_recent_failures("persist_live_session", limit=limit)
        stream = await list_recent_stream_failures(limit=limit)
    except DLQUnavailable as exc:
        raise HTTPException(status_code=503, detail="Dead-letter storage is unavailable.") from exc
    logger.info("admin_list_dead_letters", actor_user_id=str(current_user.id))
    return {
        "limit": limit,
        "sources": {
            "persist_live_session": {
                "count": await get_dlq_count("persist_live_session"),
                "entries": persist,
            },
            "stream": {"count": await get_stream_dlq_count(), "entries": stream},
        },
    }


# activity: none -- instance-global queue repair has no single project activity
# stream; the structured admin event carries actor, entry, task name, and task id.
@router.post(
    "/{entry_id}/replay",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_instance_admin())],
)
async def replay_dead_letter(
    entry_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Replay one allowlisted Celery entry after the broker accepts it."""
    try:
        result = await replay_stream_failure(entry_id)
    except DLQEntryNotFound as exc:
        raise HTTPException(status_code=404, detail="Dead-letter entry not found.") from exc
    except DLQReplayInProgress as exc:
        raise HTTPException(status_code=409, detail="Dead-letter replay already in progress.") from exc
    except DLQReplayRefused as exc:
        raise HTTPException(status_code=409, detail="This dead-letter entry cannot be replayed.") from exc
    except DLQUnavailable as exc:
        raise HTTPException(status_code=503, detail="Dead-letter replay is unavailable.") from exc
    # A durable record beside the log line: who put which failed task back on the queue.
    await log_settings_change(
        db, DLQ_REPLAY_AUDIT_KEY, "replayed", current_user,
        changed_fields=[f"entry:{entry_id}", f"task:{result['task_name']}", f"task_id:{result['task_id']}"],
    )
    await db.commit()
    logger.warning(
        "admin_replayed_dead_letter",
        actor_user_id=str(current_user.id),
        entry_id=entry_id,
        task_name=result["task_name"],
        task_id=result["task_id"],
    )
    return result


class DismissDeadLetterRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500, description="Why this work is not to be run again.")


# activity: none -- as the replay above; settings_audit_log carries actor, entry and reason.
@router.post("/{entry_id}/dismiss", dependencies=[Depends(require_instance_admin())])
async def dismiss_dead_letter(
    entry_id: str,
    body: DismissDeadLetterRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Mark one dead letter as dealt with, so that the alert on the store can clear.

    For an entry that cannot be replayed (a live event, a live-session save) or
    that should not be. It stays in the list with a ``dismissed`` mark, is not
    counted any more and can no longer be replayed. ``entry_id`` is the ``id`` of
    a stream entry, or the ``task_id`` of a ``persist_live_session`` entry.
    """
    reason = body.reason.strip()
    if len(reason) < 3:
        raise HTTPException(status_code=422, detail="Give a reason of at least three characters.")
    try:
        result = await dismiss_failure(entry_id, reason=reason, user_id=str(current_user.id))
    except DLQEntryNotFound as exc:
        raise HTTPException(status_code=404, detail="Dead-letter entry not found.") from exc
    except DLQReplayInProgress as exc:
        raise HTTPException(status_code=409, detail="This entry is being replayed or dismissed.") from exc
    except DLQReplayRefused as exc:
        raise HTTPException(status_code=409, detail="This dead-letter entry is already dismissed.") from exc
    except DLQUnavailable as exc:
        raise HTTPException(status_code=503, detail="Dead-letter storage is unavailable.") from exc
    await log_settings_change(
        db, DLQ_DISMISS_AUDIT_KEY, "dismissed", current_user,
        changed_fields=[f"entry:{entry_id}", f"source:{result['source']}", f"reason:{reason}"],
    )
    await db.commit()
    logger.warning(
        "admin_dismissed_dead_letter", actor_user_id=str(current_user.id),
        entry_id=entry_id, source=result["source"],
    )
    return result
