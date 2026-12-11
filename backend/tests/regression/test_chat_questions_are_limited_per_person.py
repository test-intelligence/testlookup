"""A person can ask the chat only so many questions in an hour.

Every question is at least one model call, and any reader of a project may
ask. Nothing counted questions per person, so one account could spend the
provider budget alone.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.core.config import settings
from app.routers import chat as route


class _Redis:
    def __init__(self):
        self.counts: dict[str, int] = {}
        self.expiries: dict[str, int] = {}

    async def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key, seconds):
        self.expiries[key] = seconds


@pytest.fixture
def redis(monkeypatch):
    fake = _Redis()
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: fake)
    monkeypatch.setattr(settings, "CHAT_QUESTIONS_PER_USER_PER_HOUR", 3)
    return fake


def test_a_limit_is_on_by_default():
    assert type(settings).model_fields["CHAT_QUESTIONS_PER_USER_PER_HOUR"].default == 120


async def test_the_limit_is_per_person_and_the_hour_starts_at_the_first_question(redis):
    ada, bob = uuid.uuid4(), uuid.uuid4()
    assert [await route._within_question_limit(ada) for _ in range(3)] == [True] * 3
    assert await route._within_question_limit(ada) is False
    assert await route._within_question_limit(bob) is True
    assert redis.expiries == {f"chat:questions:{ada}": 3600, f"chat:questions:{bob}": 3600}


async def test_zero_removes_the_limit_and_counts_nothing(redis, monkeypatch):
    monkeypatch.setattr(settings, "CHAT_QUESTIONS_PER_USER_PER_HOUR", 0)
    assert all([await route._within_question_limit("ada") for _ in range(50)])
    assert redis.counts == {}


async def test_a_counter_that_cannot_be_read_does_not_stop_the_chat(monkeypatch):
    def broken():
        raise ConnectionError("down")

    monkeypatch.setattr("app.db.redis_client.get_redis", broken)
    monkeypatch.setattr(settings, "CHAT_QUESTIONS_PER_USER_PER_HOUR", 1)
    assert await route._within_question_limit("ada") is True


def _past_the_limit(redis):
    user = SimpleNamespace(id=uuid.uuid4(), role="VIEWER")
    redis.counts[f"chat:questions:{user.id}"] = 3
    return user


async def test_past_the_limit_a_question_is_refused_before_any_model_call(redis, monkeypatch):
    user = _past_the_limit(redis)
    ask = AsyncMock()
    monkeypatch.setattr(route.chat_service, "send_message", ask)
    monkeypatch.setattr(route, "_require_chat_project", lambda *_: None)
    session = SimpleNamespace(project_id=uuid.uuid4())

    with pytest.raises(HTTPException) as refused:
        await route.send_message(
            SimpleNamespace(project_id=None, message="why?"), session=session, db=AsyncMock(), current_user=user,
        )

    assert refused.value.status_code == 429
    assert refused.value.detail == {"code": "rate_limited", "message": route.QUESTION_LIMIT_MESSAGE, "retryable": True}
    assert refused.value.headers == {"Retry-After": "3600"}
    ask.assert_not_awaited()


async def test_the_streaming_route_refuses_the_same_way_and_saves_nothing(redis, monkeypatch):
    user = _past_the_limit(redis)
    start, title = MagicMock(), MagicMock()
    monkeypatch.setattr(route.chat_service, "start_turn", start)
    monkeypatch.setattr(route.chat_service, "stage_title", title)
    monkeypatch.setattr(route, "_require_chat_project", lambda *_: None)
    db = AsyncMock()

    with pytest.raises(HTTPException) as refused:
        await route.stream_message(
            SimpleNamespace(message="why?"), request=MagicMock(), session=SimpleNamespace(project_id=uuid.uuid4()),
            db=db, current_user=user,
        )

    assert refused.value.status_code == 429 and refused.value.detail["code"] == "rate_limited"
    start.assert_not_called()
    title.assert_not_called()
    db.commit.assert_not_awaited()
