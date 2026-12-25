"""One test's pages are read through its own run: another run's id does not open them."""
from __future__ import annotations

import uuid

import pytest

from app.db.postgres import Base
from app.models import postgres as models
from app.models.postgres import TestCase, TestRun, UserRole
from app.services import feature_flags, http_exchange_store, test_case_history_service
from tests.routers.router_app import CORE, auth, database, make_project, make_user, running_app, save

RUNS = "/api/v1/runs"
PAGES = ["", "/steps", "/http-exchanges", "/rich-detail", "/history", "/step-flips"]


@pytest.fixture
async def sessions():
    everything = [m.class_ for m in Base.registry.mappers
                  if m.class_ not in CORE and m.class_.__module__ == models.__name__]
    async with database(*everything) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async def _no_exchanges(**_scope):  # MongoDB
        return [], 0, 0, False

    async def _no_durations(*_scope):  # PostgreSQL's percentile_cont
        return {"window_days": 30, "n": 0, "p50_ms": None, "p95_ms": None, "max_ms": None, "measured": False,
                "reason": "none"}

    async def _enabled(name, **_scope):  # /rich-detail is behind a rollout flag
        return name == "test_case_rich_detail"

    monkeypatch.setattr(feature_flags, "is_enabled", _enabled)
    monkeypatch.setattr(http_exchange_store, "list_for_case", _no_exchanges)
    monkeypatch.setattr(test_case_history_service, "_duration_stats_in_window", _no_durations)
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


async def _case(sessions, project):
    run = await save(sessions, TestRun(id=uuid.uuid4(), project_id=project.id, build_number="1", status="FAILED"))
    return await save(sessions, TestCase(
        id=uuid.uuid4(), test_run_id=run.id, test_fingerprint=uuid.uuid4().hex, test_name="pays", status="FAILED",
        steps_present=False))


@pytest.mark.parametrize("page", PAGES)
async def test_a_page_opens_only_through_the_tests_own_run(client, sessions, page):
    project, other = await make_project(sessions), await make_project(sessions)
    mine, sibling, foreign = [await _case(sessions, p) for p in (project, project, other)]
    viewer = auth(await make_user(sessions, UserRole.VIEWER, project))

    async def _status(run_id, test_id):
        return (await client.get(f"{RUNS}/{run_id}/tests/{test_id}{page}", headers=viewer)).status_code

    assert await _status(mine.test_run_id, mine.id) == 200
    assert await _status(mine.test_run_id, sibling.id) == 404
    assert await _status(mine.test_run_id, foreign.id) == 404
    assert await _status(foreign.test_run_id, foreign.id) in (403, 404)
