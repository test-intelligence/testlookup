"""Periodic sweeps at their limits: which live sessions are stale, and where a backfill pass stops.

Live sessions are real rows; the two backfills walk a list of runs in place of their SQL, so that each test
can check what a pass left for the next one. Process memory and the clock budget are set by the test.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.postgres import LiveSession
from app.services import ai_history_service, suite_execution_service
from app.worker import tasks
from tests.worker_session_fakes import WorkerDb
from tests.worker_task_fakes import LockRedis


@pytest.fixture
def redis(monkeypatch):
    fake = LockRedis()
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: fake)
    return fake


# ── live sessions nobody closed ──────────────────────────────────────────────


def _ago(minutes: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(minutes=minutes)


@pytest.fixture
def close_stale(monkeypatch):
    """Sweeps one open session whose heartbeat reads ``heartbeat``; returns the status its row ends with."""
    db = WorkerDb(["projects", "live_sessions"], monkeypatch)

    async def close(session: Any, session_id: str) -> uuid.UUID:
        row = await session.get(LiveSession, uuid.UUID(session_id))
        row.status = "completed"
        return row.project_id

    async def quiet(*_a: Any, **_kw: Any) -> None:
        return None

    for name in ("app.services.stream_service.finalize_closed_session_redis",
                 "app.worker.downstream_dispatch.publish_staged_now",
                 "app.services.cache_service.bump_analytics_epochs"):
        monkeypatch.setattr(name, quiet)
    monkeypatch.setattr("app.services.stream_service.close_session", close)

    def sweep(*, heartbeat: str | None, opened: datetime, idle_minutes: int = 5) -> str:
        async def state(_session_id: str) -> dict[str, str] | None:
            return {"last_event_at": heartbeat} if heartbeat else None

        monkeypatch.setattr("app.streams.live_run_state.RedisLiveRunState.get", state)
        db.add(LiveSession(id=uuid.uuid4(), project_id=db.project("a"), run_id="build-1", client_name="ci",
                           status="active", started_at=opened, session_token_hash=uuid.uuid4().hex))
        tasks.close_stale_live_sessions.run(idle_minutes=idle_minutes)
        return db.all(LiveSession)[0].status

    yield sweep
    db.close()


@pytest.mark.parametrize(("idle_for", "status"), [(1, "active"), (4, "active"), (6, "completed")])
def test_a_heartbeat_without_a_time_zone_is_read_as_utc(idle_for, status, close_stale):
    heartbeat = _ago(idle_for).replace(tzinfo=None).isoformat()
    assert close_stale(heartbeat=heartbeat, opened=_ago(600)) == status


def test_a_heartbeat_in_another_time_zone_is_compared_as_a_moment(close_stale):
    kolkata = timezone(timedelta(hours=5, minutes=30))
    assert close_stale(heartbeat=_ago(1).astimezone(kolkata).isoformat(), opened=_ago(600)) == "active"


def test_a_session_whose_heartbeat_cannot_be_read_is_closed_rather_than_kept_open_for_ever(close_stale):
    assert close_stale(heartbeat="yesterday", opened=_ago(1)) == "completed"


@pytest.mark.parametrize(("opened", "status"), [(1, "active"), (30, "completed")])
def test_a_session_that_never_sent_an_event_is_judged_by_when_it_opened(opened, status, close_stale):
    assert close_stale(heartbeat=None, opened=_ago(opened)) == status


# ── one-time backfills that run in bounded passes ────────────────────────────


RUNS = [(datetime(2026, 1, day, tzinfo=timezone.utc), uuid.UUID(int=day)) for day in range(1, 7)]
MEMORY_CAP = suite_execution_service.BACKFILL_RSS_GROWTH_CAP_BYTES


@pytest.fixture(params=["suite timing", "AI history"])
def backfill(request, redis, monkeypatch):
    """One of the two backfills over ``RUNS``, two runs to a chunk."""
    db = WorkerDb(["projects"], monkeypatch)
    box = SimpleNamespace(done=[], memory=[], redis=redis)

    def chunk_of(kind: Any) -> Any:
        async def chunk(_db: Any, *args: Any) -> Any:
            after, limit = args[-2], args[-1]
            batch = [run for run in RUNS if after is None or run > after][:limit]
            box.done += [run_id.int for _, run_id in batch]
            last_at, last_id = batch[-1] if batch else (None, None)
            return kind(scanned=len(batch), written=len(batch), skipped=0, done=len(batch) < limit,
                        last_created_at=last_at, last_id=last_id)
        return chunk

    async def quiet(*_a: Any) -> None:
        return None

    if request.param == "suite timing":
        task, box.cursor = tasks.backfill_suite_executions, suite_execution_service.BACKFILL_CURSOR_KEY
        lock = suite_execution_service.BACKFILL_LOCK_KEY
    else:
        task, box.cursor = tasks.backfill_ai_run_versions, tasks.AI_HISTORY_BACKFILL_CURSOR_KEY
        lock = tasks.AI_HISTORY_BACKFILL_LOCK_KEY
    monkeypatch.setattr(suite_execution_service, "backfill_chunk", chunk_of(suite_execution_service.BackfillChunk))
    monkeypatch.setattr(ai_history_service, "backfill_chunk", chunk_of(ai_history_service.BackfillChunk))
    monkeypatch.setattr(suite_execution_service, "current_rss_bytes", lambda: box.memory.pop(0) if box.memory else None)
    monkeypatch.setattr("app.db.mongo.get_mongo_db", lambda: object())
    monkeypatch.setattr("app.services.cache_service.bump_analytics_epochs", quiet)

    def tick(**limits: Any) -> tuple[str, int]:
        result = task.apply(kwargs={"chunk_size": 2, "max_chunks": 10, **limits}).get()
        assert lock not in redis.data, "the next tick must be able to run"
        return result["status"], result["chunks"]

    box.tick = tick
    yield box
    db.close()


def test_a_pass_out_of_time_leaves_the_rest_to_the_next_one(backfill):
    assert backfill.tick(time_budget_s=-1.0) == ("time_budget", 1)
    assert backfill.done == [1, 2]
    assert backfill.tick() == ("done", 3)
    assert backfill.done == [1, 2, 3, 4, 5, 6], "every run once, in order"


def test_a_pass_stops_when_its_own_memory_grew_past_the_cap(backfill):
    start = 900 * 1024 * 1024
    backfill.memory = [start, start + MEMORY_CAP, start + MEMORY_CAP + 1]
    assert backfill.tick() == ("rss_cap", 2), "exactly at the cap it goes on"
    assert backfill.done == [1, 2, 3, 4]
    assert backfill.tick()[0] == "done" and backfill.done == [1, 2, 3, 4, 5, 6]


@pytest.mark.parametrize("stored", ["{not json", json.dumps(["a", "list"])])
def test_a_cursor_that_cannot_be_read_starts_from_the_oldest_run(stored, backfill):
    backfill.redis.data[backfill.cursor] = stored
    assert backfill.tick(max_chunks=1) == ("max_chunks", 1)
    assert backfill.done == [1, 2]
    assert json.loads(backfill.redis.data[backfill.cursor])["scanned"] == 2, "and the cursor is usable again"
