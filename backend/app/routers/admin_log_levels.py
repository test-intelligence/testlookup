"""Instance-admin API for temporary per-logger log levels."""
from __future__ import annotations

import time
from typing import Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_active_user, require_instance_admin
from app.db.postgres import get_db
from app.db import redis_client
from app.models.postgres import User
from app.services import log_level_override as overrides
from app.services.settings_audit_service import log_settings_change

logger = structlog.get_logger(__name__)

#: ``settings_audit_log.setting_key`` of a log level override.
LOG_LEVEL_AUDIT_KEY = "admin.log_level"

router = APIRouter(prefix="/api/v1/admin/log-levels", tags=["Admin log levels"])


class LogLevelOverrideRequest(BaseModel):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"]
    ttl_seconds: int = Field(
        overrides.DEFAULT_TTL_SECONDS, ge=overrides.MIN_TTL_SECONDS, le=overrides.MAX_TTL_SECONDS,
        description="How long the override lasts. It then ends by itself.",
    )


class LogLevelOverride(BaseModel):
    logger: str
    level: str
    expires_at: float
    expires_in_seconds: int
    set_by: str


class LogLevelOverrides(BaseModel):
    base_level: str
    poll_seconds: float
    max_ttl_seconds: int
    max_overrides: int
    overrides: list[LogLevelOverride]


def _unavailable(exc: Exception) -> HTTPException:
    return HTTPException(status_code=503, detail="The log level store is unavailable.")


@router.get("", response_model=LogLevelOverrides, dependencies=[Depends(require_instance_admin())])
async def list_log_level_overrides(current_user: User = Depends(get_current_active_user)):
    """The start-up level and every override that is active now."""
    now = time.time()
    try:
        active = await overrides.list_overrides(redis_client.get_redis(), now=now)
    except RedisError as exc:
        raise _unavailable(exc) from exc
    return {
        "base_level": settings.LOG_LEVEL.upper(),
        "poll_seconds": overrides.POLL_SECONDS,
        "max_ttl_seconds": overrides.MAX_TTL_SECONDS,
        "max_overrides": overrides.MAX_OVERRIDES,
        "overrides": [o.as_dict(now) for o in active],
    }


# activity: none -- an instance-wide operational setting has no project activity
# stream; the settings audit row and the structured admin event name the actor.
@router.put(
    "/{logger_name}",
    response_model=LogLevelOverride,
    dependencies=[Depends(require_instance_admin())],
)
async def set_log_level_override(
    logger_name: str,
    body: LogLevelOverrideRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Set one application logger's level in every process for a limited time."""
    now = time.time()
    try:
        override = await overrides.set_override(
            redis_client.get_redis(), logger_name, body.level, body.ttl_seconds, set_by=str(current_user.id), now=now,
        )
    except overrides.InvalidOverride as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except overrides.TooManyOverrides as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RedisError as exc:
        raise _unavailable(exc) from exc
    await log_settings_change(
        db, LOG_LEVEL_AUDIT_KEY, "updated", current_user,
        changed_fields=[f"logger:{logger_name}", f"level:{body.level}", f"ttl_seconds:{body.ttl_seconds}"],
    )
    await db.commit()
    logger.warning(
        "admin_set_log_level", actor_user_id=str(current_user.id),
        target_logger=logger_name, level=body.level, ttl_seconds=body.ttl_seconds,
    )
    return override.as_dict(now)


# activity: none -- as above.
@router.delete(
    "/{logger_name}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_instance_admin())],
)
async def clear_log_level_override(
    logger_name: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """End an override now. Each process returns to its start-up level at its next poll."""
    try:
        removed = await overrides.clear_override(redis_client.get_redis(), logger_name)
    except overrides.InvalidOverride as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RedisError as exc:
        raise _unavailable(exc) from exc
    if not removed:
        raise HTTPException(status_code=404, detail="No override is set for that logger.")
    await log_settings_change(
        db, LOG_LEVEL_AUDIT_KEY, "deleted", current_user, changed_fields=[f"logger:{logger_name}"],
    )
    await db.commit()
    logger.warning("admin_cleared_log_level", actor_user_id=str(current_user.id), target_logger=logger_name)
