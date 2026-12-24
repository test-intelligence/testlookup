"""The live-event consumer against an in-memory Redis Stream: leadership, poison events, finalising once."""
from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.postgres import LaunchStatus, TestRun as RunRow
from app.streams import DLQ_STREAM, LIVE_PROCESSOR_LEADER_KEY, MAX_DELIVERY_ATTEMPTS, live_consumer
from tests.integration_world_fakes import add_project, add_run, open_world
from tests.session_factory_fakes import use_sessions

ME = live_consumer._CONSUMER_NAME


class FakeStreams:
    """One consumer group: undelivered entries, the pending list with delivery counts, and the leader lease."""

    def __init__(self) -> None:
        self.new: list[tuple[str, dict]] = []
        self.pending: dict[str, list[Any]] = {}
        self.acked: list[str] = []
        self.dlq: list[dict] = []
        self.leader: str | None = None
        self.released_by: list[str] = []
        self.on_idle: Any = None
        self._ids = 0

    def add(self, event_type: str, run_id: str = "run-1", raw: str | None = None, **payload: Any) -> str:
        self._ids += 1
        message_id = f"{self._ids}-0"
        body = raw if raw is not None else json.dumps(payload)
        self.new.append((message_id, {"run_id": run_id, "event_type": event_type, "payload": body}))
        return message_id

    async def eval(self, script, _keys, key, owner, *args):
        assert key == LIVE_PROCESSOR_LEADER_KEY
        if "'DEL'" in script:
            if self.leader == owner:
                self.leader = None
                self.released_by.append(owner)
            return 1
        if self.leader == owner:
            return 1
        if self.leader is None:
            self.leader = owner
            return 2
        return 0

    async def exists(self, _key):
        return 0

    async def xgroup_create(self, *_args, **_kwargs):
        return True

    async def xreadgroup(self, *, streams, count, **_kwargs):
        if not self.new:
            if self.on_idle:
                self.on_idle()
            await asyncio.sleep(0)
            return []
        batch, self.new = self.new[:count], self.new[count:]
        for message_id, data in batch:
            self.pending[message_id] = [data, 1]
        return [[next(iter(streams)), batch]]

    async def xautoclaim(self, *_args, count, **_kwargs):
        claimed = []
        for message_id, entry in list(self.pending.items())[:count]:
            entry[1] += 1
            claimed.append((message_id, entry[0]))
        return ["0-0", claimed, []]

    async def xpending_range(self, *_args, min, **_kwargs):  # noqa: A002 - redis-py's own name
        return [{"times_delivered": self.pending[min][1]}] if min in self.pending else []

    async def xack(self, _stream, _group, message_id):
        self.pending.pop(message_id, None)
        self.acked.append(message_id)

    async def xadd(self, stream, fields, **_kwargs):
        assert stream == DLQ_STREAM
        self.dlq.append(fields)


@pytest.fixture
def redis(monkeypatch):
    fake = FakeStreams()
    monkeypatch.setattr(live_consumer, "get_redis", lambda: fake)

    async def brief(_seconds):
        await asyncio.sleep(0)

    # Only this module's waits are shortened; the event loop's own stay real.
    names = ("CancelledError", "create_task", "gather", "Task")
    monkeypatch.setattr(
        live_consumer, "asyncio", SimpleNamespace(**{n: getattr(asyncio, n) for n in names}, sleep=brief)
    )
    return fake


@pytest.fixture
def frames(monkeypatch):
    sent: list[tuple[str, dict, str | None]] = []

    async def publish(project_id, payload, *, logical_event_id=None):
        sent.append((project_id, payload, logical_event_id))
        return "1-0"

    monkeypatch.setattr("app.streams.live_fanout.publish_live_notification", publish)
    return sent


@pytest.fixture
def states(monkeypatch):
    """Live state per run, as Redis would hold it."""
    held: dict[str, dict] = {}

    async def read(run_id):
        return held.get(run_id)

    monkeypatch.setattr(live_consumer.RedisLiveRunState, "get", read)
    monkeypatch.setattr(live_consumer.RedisLiveRunState, "complete", read)
    return held


@pytest.fixture
def queued(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        "app.worker.tasks.run_live_test_analysis",
        SimpleNamespace(apply_async=lambda **kwargs: calls.append(kwargs)),
    )
    return calls


def _state(**over) -> dict:
    return {"project_id": "p-1", "passed": 8, "failed": 1, "skipped": 0, "broken": 0, "unknown": 0,
            "total": 9, "pass_rate": 88.9, **over}


async def _run_until_idle(redis: FakeStreams) -> None:
    consumer = live_consumer.LiveEventStreamConsumer()
    redis.on_idle = consumer.stop
    await asyncio.wait_for(consumer.run(), timeout=10)


# ── the loop ─────────────────────────────────────────────────────────────────


async def test_a_new_leader_finishes_inherited_events_before_newer_ones(redis, frames, states):
    states["run-1"] = _state()
    inherited = {"run_id": "run-1", "event_type": "test_result",
                 "payload": json.dumps({"status": "passed", "test_name": "old"})}
    redis.pending["0-1"] = [inherited, 1]
    redis.add("test_result", status="passed", test_name="new")
    await _run_until_idle(redis)
    assert [payload["last_test"] for _, payload, _ in frames] == ["old", "new"]
    assert redis.pending == {} and len(redis.acked) == 2
    assert redis.leader is None and redis.released_by == [ME]


async def test_a_process_that_is_not_the_leader_reads_nothing(redis, frames, states):
    states["run-1"] = _state()
    redis.leader = "another-process"
    redis.add("test_result", status="passed", test_name="t")
    consumer = live_consumer.LiveEventStreamConsumer()
    task = asyncio.create_task(consumer.run())
    for _ in range(30):
        await asyncio.sleep(0)
    assert frames == [] and len(redis.new) == 1
    consumer.stop()
    await asyncio.wait_for(task, timeout=10)
    assert redis.leader == "another-process"  # shutting down never frees somebody else's lease


async def test_losing_the_lease_mid_batch_leaves_the_rest_for_the_next_leader(redis, frames, states):
    states["run-1"] = _state()
    first = redis.add("test_result", status="passed", test_name="one")
    second = redis.add("test_result", status="passed", test_name="two")
    consumer = live_consumer.LiveEventStreamConsumer()
    real_ack = redis.xack

    async def ack_then_lose_the_lease(stream, group, message_id):
        await real_ack(stream, group, message_id)
        redis.leader = "another-process"
        consumer.stop()

    redis.xack = ack_then_lose_the_lease
    await asyncio.wait_for(consumer.run(), timeout=10)
    assert redis.acked == [first]
    assert list(redis.pending) == [second]
    assert [payload["last_test"] for _, payload, _ in frames] == ["one"]


async def test_a_malformed_event_is_dead_lettered_and_does_not_block_the_next(redis, frames, states):
    states["run-1"] = _state()
    poison = redis.add("test_result", raw="{not json")
    good = redis.add("test_result", status="passed", test_name="after")
    await _run_until_idle(redis)
    (entry,) = redis.dlq
    assert entry["original_msg_id"] == poison
    assert entry["attempt_count"] == str(MAX_DELIVERY_ATTEMPTS)
    assert redis.acked == [poison, good] and redis.pending == {}
    assert [payload["last_test"] for _, payload, _ in frames] == ["after"]


async def test_a_failed_read_is_an_empty_batch(redis):
    async def broken(**_kwargs):
        raise ConnectionError("redis restarting")

    redis.xreadgroup = broken
    assert await live_consumer.LiveEventStreamConsumer()._read_new() == []


async def test_an_error_in_the_loop_is_survived(redis, frames, states):
    states["run-1"] = _state()
    redis.add("test_result", status="passed", test_name="t")
    real_eval, failures = redis.eval, [ConnectionError("redis restarting")]

    async def flaky(*args):
        if failures:
            raise failures.pop()
        return await real_eval(*args)

    redis.eval = flaky
    await _run_until_idle(redis)
    assert len(redis.acked) == 1 and len(frames) == 1


async def test_shutdown_survives_a_redis_that_is_gone(redis):
    tried = []

    async def broken(*args):
        tried.append(args)
        raise ConnectionError("gone")

    redis.eval = broken
    await live_consumer.LiveEventStreamConsumer()._release_leadership()
    assert len(tried) == 1, "the lease release was attempted"


# ── what each event tells the dashboard ──────────────────────────────────────


async def test_a_failing_result_warns_and_queues_one_analysis(redis, frames, states, queued):
    states["run-1"] = _state(passed=1, failed=9, total=10, pass_rate=10.0)
    message = redis.add("test_result", status="failed", test_name="pay", test_case_id="tc-1")
    await _run_until_idle(redis)
    assert [(p, f["type"]) for p, f, _ in frames] == [("p-1", "live_test_result"), ("p-1", "live_warning")]
    assert frames[0][1]["last_status"] == "FAILED"
    assert "90%" in frames[1][1]["message"]
    # Distinct per frame, stable per event: a re-delivery repeats both ids, so nothing is shown twice.
    assert [event for _, _, event in frames] == [f"live-source:{message}:0", f"live-source:{message}:1"]
    (call,) = queued
    assert call["kwargs"]["project_id"] == "p-1" and call["kwargs"]["test_case_id"] == "tc-1"
    assert call["task_id"] == f"live-analysis:{message}:tc-1"


@pytest.mark.parametrize("payload", [{"status": "passed", "test_case_id": "tc-1"}, {"status": "failed"}])
async def test_a_result_that_needs_no_analysis_queues_none(redis, frames, states, queued, payload):
    states["run-1"] = _state()
    redis.add("test_result", test_name="t", **payload)
    await _run_until_idle(redis)
    assert queued == [] and len(frames) == 1


@pytest.mark.parametrize("event_type", ["test_result", "run_complete", "live_heartbeat", "something_new"])
async def test_an_event_for_nobody_is_acknowledged_silently(redis, frames, states, event_type):
    redis.add(event_type, run_id="never-started", status="failed")
    await _run_until_idle(redis)
    assert len(redis.acked) == 1 and redis.dlq == [] and frames == []


# ── the finished run ─────────────────────────────────────────────────────────


@pytest.fixture
def epochs(monkeypatch):
    bumped: list[Any] = []

    async def bump(project_id):
        bumped.append(project_id)

    monkeypatch.setattr("app.services.cache_service.bump_analytics_epoch", bump)
    return bumped


@pytest.fixture
async def maker(monkeypatch, epochs):
    async with open_world() as sessions:
        use_sessions(monkeypatch, sessions)
        yield sessions


async def _stored(maker, run_id: uuid.UUID) -> RunRow:
    async with maker() as db:
        return await db.get(RunRow, run_id)


async def _open_run(maker) -> tuple[uuid.UUID, uuid.UUID]:
    project_id = await add_project(maker)
    return project_id, await add_run(maker, project_id, status="IN_PROGRESS", end_time=None, total_tests=0)


async def test_completion_stores_the_totals_before_it_is_announced(redis, frames, states, maker, epochs, monkeypatch):
    project_id, run_id = await _open_run(maker)
    states["run-1"] = _state(project_id=str(project_id), passed=6, failed=1, broken=1, skipped=2, total=10)
    real = live_consumer._finalise_run_in_db

    async def finalise(_run_id, state):  # SQLite binds a UUID, not the stream's string form of it
        assert frames == []
        await real(run_id, state)

    monkeypatch.setattr(live_consumer, "_finalise_run_in_db", finalise)
    redis.add("run_complete")
    await _run_until_idle(redis)

    run = await _stored(maker, run_id)
    assert run.status == LaunchStatus.FAILED
    assert (run.total_tests, run.passed_tests, run.failed_tests, run.broken_tests, run.skipped_tests) == (10, 6, 1, 1, 2)
    assert run.pass_rate == 75.0  # 6 of the 8 executed; skipped is not executed
    assert run.end_time is not None
    assert [(p, f["type"]) for p, f, _ in frames] == [(str(project_id), "live_run_complete")]
    assert epochs == [project_id]


async def test_a_second_completion_does_not_rewrite_a_finished_run(maker, epochs):
    _, run_id = await _open_run(maker)
    await live_consumer._finalise_run_in_db(run_id, _state(passed=3, failed=0, total=3))
    first = await _stored(maker, run_id)
    await live_consumer._finalise_run_in_db(run_id, _state(passed=0, failed=5, total=5))
    again = await _stored(maker, run_id)
    assert first.status == again.status == LaunchStatus.PASSED
    assert (again.passed_tests, again.failed_tests, again.end_time) == (3, 0, first.end_time)
    assert len(epochs) == 1


async def test_a_run_with_nothing_executed_has_no_pass_rate(maker):
    _, run_id = await _open_run(maker)
    await live_consumer._finalise_run_in_db(run_id, _state(passed=0, failed=0, skipped=4, total=0))
    run = await _stored(maker, run_id)
    assert run.pass_rate is None and run.total_tests == 4


async def test_a_run_nobody_stored_is_not_an_error(maker, epochs):
    await live_consumer._finalise_run_in_db(uuid.uuid4(), _state())
    assert epochs == []
