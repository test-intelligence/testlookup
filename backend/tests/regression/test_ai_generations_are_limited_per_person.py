"""A person can start only so many AI generations in an hour.

Generating cases, strategies or plans, an AI review, a coverage analysis and
grounded generation each call a model. Nothing counted them per person, so
one account could spend the provider budget alone.
"""
from __future__ import annotations

import inspect
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.core import ai_request_limit
from app.core.config import settings
from app.routers import rag_generation, test_management_ai, test_management_plans, test_management_strategies

LIMITED = [
    test_management_ai.ai_generate_cases,
    test_management_ai.ai_generate_cases_async,
    test_management_ai.ai_review_case,
    test_management_ai.ai_coverage_analysis,
    test_management_strategies.ai_generate_strategy,
    test_management_strategies.ai_generate_strategy_async,
    test_management_plans.ai_create_plan,
    test_management_plans.ai_create_plan_async,
    rag_generation.rag_generate,
]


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
    monkeypatch.setattr(settings, "AI_GENERATIONS_PER_USER_PER_HOUR", 2)
    return fake


def test_a_limit_is_on_by_default():
    assert type(settings).model_fields["AI_GENERATIONS_PER_USER_PER_HOUR"].default == 60


@pytest.mark.parametrize("handler", LIMITED, ids=lambda handler: handler.__name__)
def test_every_route_that_starts_a_generation_checks_the_limit_before_the_model(handler):
    lines = [line.strip() for line in inspect.getsource(handler).splitlines()]
    check = "await refuse_past_the_generation_limit(current_user)"
    assert lines.count(check) == 1
    after = lines[lines.index(check) + 1:]
    scope = "await resolve_project_scope(db, current_user, str(payload.project_id))"
    assert scope not in after, "the access check comes first, so a refused caller is not counted"
    assert any("await " in line or "return " in line for line in after), "something still runs after the check"


async def test_the_generations_of_one_person_are_counted_together_for_an_hour(redis):
    ada, bob = uuid.uuid4(), uuid.uuid4()
    await ai_request_limit.refuse_past_the_generation_limit(SimpleNamespace(id=ada))
    await ai_request_limit.refuse_past_the_generation_limit(SimpleNamespace(id=ada))
    with pytest.raises(HTTPException) as refused:
        await ai_request_limit.refuse_past_the_generation_limit(SimpleNamespace(id=ada))
    assert refused.value.status_code == 429
    assert refused.value.detail == {
        "code": "rate_limited", "message": ai_request_limit.GENERATION_LIMIT_MESSAGE, "retryable": True,
    }
    assert refused.value.headers == {"Retry-After": "3600"}
    await ai_request_limit.refuse_past_the_generation_limit(SimpleNamespace(id=bob))
    assert redis.expiries == {f"ai:generations:{ada}": 3600, f"ai:generations:{bob}": 3600}


async def test_zero_removes_the_limit_and_an_unreadable_counter_allows_the_request(redis, monkeypatch):
    monkeypatch.setattr(settings, "AI_GENERATIONS_PER_USER_PER_HOUR", 0)
    for _ in range(20):
        await ai_request_limit.refuse_past_the_generation_limit(SimpleNamespace(id="ada"))
    assert redis.counts == {}

    def broken():
        raise ConnectionError("down")

    monkeypatch.setattr("app.db.redis_client.get_redis", broken)
    monkeypatch.setattr(settings, "AI_GENERATIONS_PER_USER_PER_HOUR", 1)
    await ai_request_limit.refuse_past_the_generation_limit(SimpleNamespace(id="ada"))
    await ai_request_limit.refuse_past_the_generation_limit(SimpleNamespace(id="ada"))


async def test_past_the_limit_a_generation_is_refused_and_nothing_is_queued(redis, monkeypatch):
    user = SimpleNamespace(id=uuid.uuid4())
    redis.counts[f"ai:generations:{user.id}"] = 2
    queue = AsyncMock()
    monkeypatch.setattr(test_management_ai, "enqueue_ai_case_generation", queue)
    monkeypatch.setattr(test_management_ai, "resolve_project_scope", AsyncMock())

    with pytest.raises(HTTPException) as refused:
        await test_management_ai.ai_generate_cases_async(
            SimpleNamespace(project_id=uuid.uuid4()), db=AsyncMock(), current_user=user,
        )

    assert refused.value.status_code == 429
    queue.assert_not_awaited()
