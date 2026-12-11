"""A person can send only so many test notifications in a while.

Each test sends a real email or posts to a real webhook at an address the
caller chose. Unthrottled, the route was a way to flood a mailbox or a channel
from the deployment's own relay.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.routers import notifications as route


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
    return fake


async def test_the_limit_is_per_person_and_the_window_starts_at_the_first_test(redis):
    ada, bob = uuid.uuid4(), uuid.uuid4()
    assert [await route._within_test_limit(ada) for _ in range(route.TEST_LIMIT)] == [True] * route.TEST_LIMIT
    assert await route._within_test_limit(ada) is False
    assert await route._within_test_limit(bob) is True
    assert redis.expiries == {f"notif:test:{ada}": route.TEST_WINDOW_SECONDS,
                              f"notif:test:{bob}": route.TEST_WINDOW_SECONDS}


async def test_past_the_limit_the_route_answers_429_and_sends_nothing(redis, monkeypatch):
    user = SimpleNamespace(id=uuid.uuid4())
    redis.counts[f"notif:test:{user.id}"] = route.TEST_LIMIT
    resolve = AsyncMock()
    send = AsyncMock()
    monkeypatch.setattr(route, "resolve_notification_overrides", resolve)
    monkeypatch.setattr(route, "send_test_notification", send)

    with pytest.raises(HTTPException) as refused:
        await route.send_test(SimpleNamespace(channel="email", preference_id=None), current_user=user, db=None)

    assert refused.value.status_code == 429 and refused.value.detail == route.TEST_LIMIT_DETAIL
    resolve.assert_not_awaited()
    send.assert_not_awaited()


async def test_a_counter_that_cannot_be_read_does_not_block_the_test(monkeypatch):
    def _down():
        raise ConnectionError("redis down")

    monkeypatch.setattr("app.db.redis_client.get_redis", _down)
    assert await route._within_test_limit(uuid.uuid4()) is True
