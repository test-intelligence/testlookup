"""Per-person hourly limits on requests that call a model.

Every chat question and every AI generation is at least one model call, and
the roles that may start one are broad. Counted per person in Redis over an
hour that starts with their first request. If the counter cannot be read the
request is allowed: the project's LLM budget still applies, and a feature
that stops when Redis does is the worse failure.
"""
from __future__ import annotations

import logging

from fastapi import HTTPException

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 3600


async def within_limit(key: str, limit: int) -> bool:
    """Count one more request under ``key``; False once ``limit`` is passed. 0 = no limit."""
    if limit <= 0:
        return True
    try:
        from app.db.redis_client import get_redis  # noqa: PLC0415

        redis = get_redis()
        count = await redis.incr(key)
        if int(count) == 1:
            await redis.expire(key, WINDOW_SECONDS)
        return int(count) <= limit
    except Exception as exc:  # noqa: BLE001 - the limiter never fails the route
        logger.warning("ai_request_limiter_unavailable: %s", type(exc).__name__)
        return True


def refusal(message: str) -> HTTPException:
    """The 429 both limits answer with, in the chat's error shape."""
    return HTTPException(
        status_code=429,
        detail={"code": "rate_limited", "message": message, "retryable": True},
        headers={"Retry-After": str(WINDOW_SECONDS)},
    )


GENERATION_LIMIT_MESSAGE = "You have started a lot of AI generations in the last hour. Try again later."


async def refuse_past_the_generation_limit(user: object) -> None:
    """Refuse an AI generation (cases, strategies, plans, reviews, coverage) past the caller's hourly limit."""
    from app.core.config import settings  # noqa: PLC0415

    user_id = getattr(user, "id", None)
    if user_id is None:  # no person to count against
        return
    if not await within_limit(f"ai:generations:{user_id}", settings.AI_GENERATIONS_PER_USER_PER_HOUR):
        raise refusal(GENERATION_LIMIT_MESSAGE)


INVOCATION_LIMIT_MESSAGE = "You have started a lot of agent invocations in the last hour. Try again later."


async def refuse_past_the_invocation_limit(user: object) -> None:
    """Refuse a new agent invocation past the caller's hourly limit."""
    from app.core.config import settings  # noqa: PLC0415

    user_id = getattr(user, "id", None)
    if user_id is None:  # no person to count against
        return
    if not await within_limit(f"ai:invocations:{user_id}", settings.AGENT_INVOCATIONS_PER_USER_PER_HOUR):
        raise refusal(INVOCATION_LIMIT_MESSAGE)
