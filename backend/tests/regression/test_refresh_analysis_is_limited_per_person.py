"""Refresh analysis is open to every member of a project, so it is limited per person (issue 958)."""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.analytics_errors import AnalyticsQueryError, analytics_query_error_handler
from app.db.postgres import get_db
from app.routers import run_intelligence as router

pytestmark = [pytest.mark.asyncio, pytest.mark.regression]


async def test_a_member_can_refresh_ten_times_a_minute(monkeypatch):
    rebuild = AsyncMock(side_effect=ValueError("no such run"))  # answered 404: the limit is what is tested
    monkeypatch.setattr(router, "get_mongo_db", lambda: None)
    monkeypatch.setattr(router, "invalidate", AsyncMock())
    monkeypatch.setattr(router, "get_run_intelligence", rebuild)
    app = FastAPI()
    app.add_exception_handler(AnalyticsQueryError, analytics_query_error_handler)
    app.include_router(router.router)
    (route,) = [r for r in router.router.routes if r.path.endswith("/intelligence/refresh")]
    (access,) = [d.call for d in route.dependant.dependencies if d.call is not get_db]
    person = SimpleNamespace(id=uuid.uuid4(), role="VIEWER")
    app.dependency_overrides[access] = lambda: person
    app.dependency_overrides[get_db] = lambda: None

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        def refresh():  # another run each time: the budget is the person's, not the run's
            return client.post(route.path.replace("{run_id}", str(uuid.uuid4())))

        answers = [await refresh() for _ in range(11)]
        person = SimpleNamespace(id=uuid.uuid4(), role="VIEWER")
        other = await refresh()

    assert [answer.status_code for answer in answers] == [404] * 10 + [429], answers[0].text
    assert int(answers[-1].headers["Retry-After"]) > 0
    assert other.status_code == 404, "one person's refreshes used up another's"
    assert rebuild.await_count == 11
