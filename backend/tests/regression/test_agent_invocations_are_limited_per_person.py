"""A caller can start only so many new agent invocations in an hour.

An invocation starts model work. Nothing counted invocations per caller, so
one account or one API key could spend the provider budget alone.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response

from app.core import ai_request_limit
from app.core.config import settings
from tests.test_agent_invocations import _body, _invocation, _pipeline, _router_harness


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
    monkeypatch.setattr(settings, "AGENT_INVOCATIONS_PER_USER_PER_HOUR", 2)
    return fake


def _request(run):
    return _body(
        project_id=str(run.project_id),
        input={"agent_id": "agent.summary.v1", "payload": {"test_run_id": str(run.id)}},
    )


def test_a_limit_is_on_by_default():
    assert type(settings).model_fields["AGENT_INVOCATIONS_PER_USER_PER_HOUR"].default == 120


async def test_a_new_invocation_is_counted_against_the_caller(redis, monkeypatch):
    run = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4(), build_number="42")
    router, _tasks, db, dispatch, _order = _router_harness(monkeypatch, run, None)
    user = SimpleNamespace(id=uuid.uuid4())

    await router.invoke_agent(
        agent_id="agent.summary.v1", body=_request(run), response=Response(), db=db, current_user=user,
    )

    assert redis.counts == {f"ai:invocations:{user.id}": 1}
    assert redis.expiries == {f"ai:invocations:{user.id}": 3600}
    dispatch.assert_called_once()


async def test_past_the_limit_nothing_is_written_or_dispatched(redis, monkeypatch):
    run = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4(), build_number="42")
    router, _tasks, db, dispatch, _order = _router_harness(monkeypatch, run, None)
    user = SimpleNamespace(id=uuid.uuid4())
    redis.counts[f"ai:invocations:{user.id}"] = 2

    with pytest.raises(HTTPException) as refused:
        await router.invoke_agent(
            agent_id="agent.summary.v1", body=_request(run), response=Response(), db=db, current_user=user,
        )

    assert refused.value.status_code == 429
    assert refused.value.detail == {
        "code": "rate_limited", "message": ai_request_limit.INVOCATION_LIMIT_MESSAGE, "retryable": True,
    }
    assert refused.value.headers == {"Retry-After": "3600"}
    db.add.assert_not_called()
    dispatch.assert_not_called()


async def test_an_invocation_already_in_progress_is_returned_and_not_counted(redis, monkeypatch):
    run = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4(), build_number="42")
    existing = _invocation(test_run_id=run.id, project_id=run.project_id)
    router, _tasks, db, dispatch, _order = _router_harness(
        monkeypatch, run, existing, _pipeline(existing, status="running"), None, None,
    )
    user = SimpleNamespace(id=uuid.uuid4())
    redis.counts[f"ai:invocations:{user.id}"] = 2   # already at the limit
    response = Response()

    out = await router.invoke_agent(
        agent_id="agent.summary.v1", body=_request(run), response=response, db=db, current_user=user,
    )

    assert response.status_code == 200 and out["id"] == existing.id
    assert redis.counts == {f"ai:invocations:{user.id}": 2}


async def test_zero_removes_the_limit(redis, monkeypatch):
    monkeypatch.setattr(settings, "AGENT_INVOCATIONS_PER_USER_PER_HOUR", 0)
    for _ in range(10):
        await ai_request_limit.refuse_past_the_invocation_limit(SimpleNamespace(id="ada"))
    assert redis.counts == {}
