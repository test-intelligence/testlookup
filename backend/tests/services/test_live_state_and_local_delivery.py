"""The live page's data: the state of a running run in Redis, and one process's delivery to its own open pages.

Real: ``RedisLiveRunState``, the publisher, the subscriber loop, the WebSocket manager and the SSE queues. Replaced:
Redis, by a small double that runs the two Lua scripts in one step. ``test_live_run_reset_redis.py`` and
``test_live_fanout_cross_process.py`` cover the reset race and the ordering between processes.
"""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.metrics import live_fanout_delivered_total
from app.routers import live, stream
from app.streams import LIVE_ACTIVE_SET, LIVE_FANOUT_STREAM, LIVE_STATE_KEY, live_fanout, live_run_state
from app.streams.live_run_state import RedisLiveRunState as Runs

PROJECT, OTHER = "project-a", "project-b"


class Redis:
    """Hashes, sets, expiries and streams. ``idle`` is called when a blocking read finds nothing new."""

    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.sets: dict[str, set[Any]] = defaultdict(set)
        self.ttl: dict[str, int] = {}
        self.streams: dict[str, list[tuple[str, dict[str, str]]]] = defaultdict(list)
        self.down, self.idle = False, lambda: None

    async def eval(self, script: str, _numkeys: int, *given: Any) -> bytes:
        if self.down:
            raise ConnectionError("redis is away")
        if script == live_run_state._START_LUA:
            key, active, _reset, ttl, run_id, *pairs = given
            self.hashes[key] = dict(zip(pairs[::2], pairs[1::2]))
            self.ttl[key] = int(ttl)
            self.sets[active].add(run_id)
            return b"created"
        everyone, own, _dedupe, _own_max, _max, payload, project_id, _ttl = given
        number = f"{len(self.streams[own]) + 1}-0"
        self.streams[own].append((number, {"payload": payload}))
        self.add(everyone, project_id=project_id, payload=payload, sequence_id=number)
        return number.encode()

    def add(self, stream_name: str, **fields: str) -> None:
        last = self.streams[stream_name][-1][0] if self.streams[stream_name] else "0-0"
        self.streams[stream_name].append((f"{int(last.split('-')[0]) + 1}-0", fields))

    async def exists(self, key: str) -> int:
        return int(key in self.hashes)

    async def hget(self, key: str, field: str) -> str | None:
        return self.hashes[key].get(field)

    async def hgetall(self, key: str) -> dict[str, str]:
        return dict(self.hashes.get(key, {}))

    async def hset(self, key: str, mapping: dict[str, Any]) -> None:
        self.hashes.setdefault(key, {}).update({field: str(value) for field, value in mapping.items()})

    async def hincrby(self, key: str, field: str, amount: int) -> None:
        self.hashes[key][field] = str(int(self.hashes[key].get(field, 0)) + amount)

    async def expire(self, key: str, seconds: int) -> None:
        self.ttl[key] = seconds

    async def smembers(self, key: str) -> set[Any]:
        return set(self.sets[key])

    async def srem(self, key: str, *members: Any) -> None:
        self.sets[key] -= set(members)

    def pipeline(self, transaction: bool = False) -> Any:
        waiting: list[Any] = []

        class Pipeline:
            def __getattr__(_self, command: str) -> Any:
                return lambda *a, **kw: waiting.append(lambda: getattr(self, command)(*a, **kw))

            async def execute(_self) -> None:
                for run in waiting:
                    await run()

        assert transaction, "the steps apply together"
        return Pipeline()

    async def xrange(self, name: str, min: str, max: str, count: int) -> list[Any]:
        after = -1 if min == "-" else int(min.strip("(").split("-")[0])
        upto = float("inf") if max == "+" else int(max.split("-")[0])
        return [row for row in self.streams[name] if after < int(row[0].split("-")[0]) <= upto][:count]

    async def xrevrange(self, name: str, max: str, min: str, count: int) -> list[Any]:
        return self.streams[name][::-1][:count]

    async def xread(self, streams: dict[str, str], count: int, block: int) -> list[Any]:
        [(name, cursor)] = streams.items()
        rows = await self.xrange(name, min=f"({cursor}", max="+", count=count)
        if not rows:
            self.idle()
        return [(name, rows)] if rows else []


@pytest.fixture
def redis(monkeypatch):
    double = Redis()
    monkeypatch.setattr(live_run_state, "get_redis", lambda: double)
    monkeypatch.setattr(live_fanout, "get_redis", lambda: double)
    return double


# ── the state of a running run ───────────────────────────────────────────────


async def test_the_live_list_shows_every_running_run_with_its_names_and_counts(redis):
    await Runs.start("run-1", PROJECT, "b-7", total_tests=4, launch_name="Nightly", suite_name="checkout")
    await Runs.start("run-2", OTHER, "b-8")
    for status, test in (("passed", "adds"), ("FAILED", "pays"), ("BROKEN", "ships")):
        await Runs.record_test_event("run-1", status, test)
    first, second = sorted(await Runs.get_all_active(), key=lambda state: state["run_id"])
    told = ("project_id", "build_number", "launch_name", "suite_name", "status", "current_test")
    assert [first[name] for name in told] == [PROJECT, "b-7", "Nightly", "checkout", "running", "ships"]
    assert [first[name] for name in ("total", "passed", "failed", "broken", "pass_rate")] == [3, 1, 1, 1, 33.33]
    assert first["planned_tests"] == 4 and second["planned_tests"] is None
    assert (second["project_id"], second["total"], second["passed"]) == (OTHER, 0, 0) and "launch_name" not in second


@pytest.mark.parametrize("stored_as", [str, str.encode], ids=["text", "bytes"])
async def test_a_run_whose_state_expired_leaves_the_live_list_for_good(stored_as, redis):
    await Runs.start("run-1", PROJECT, "b-7")
    redis.sets[LIVE_ACTIVE_SET] = {stored_as("run-1"), stored_as("abandoned")}
    assert [state["run_id"] for state in await Runs.get_all_active()] == ["run-1"]
    assert redis.sets[LIVE_ACTIVE_SET] == {stored_as("run-1")}


async def test_the_announced_size_of_a_run_grows_and_never_shrinks(redis):
    await Runs.start("run-1", PROJECT, "b-7", total_tests=50)
    states = [await Runs.record_test_event("run-1", "PASSED", "t", total_tests=said) for said in (100, 80, 0, 120)]
    assert [state["total"] for state in states] == [1, 2, 3, 4]
    assert [state["planned_tests"] for state in states] == [100, 100, 100, 120], "events arrive out of order"


async def test_events_of_a_run_nobody_started_create_nothing(redis):
    assert await Runs.record_test_event("ghost", "FAILED", "t") is None
    assert await Runs.complete("ghost") is None
    assert redis.hashes == {} and await Runs.get_all_active() == []


async def test_a_finished_run_leaves_the_list_and_keeps_its_counts_for_one_hour(redis):
    await Runs.start("run-1", PROJECT, "b-7")
    for status in ("PASSED", "PASSED", "PASSED", "FAILED", "SKIPPED"):
        await Runs.record_test_event("run-1", status, "t")
    final = await Runs.complete("run-1")
    assert [final[name] for name in ("status", "total", "passed", "failed", "pass_rate")] == ["completed", 5, 3, 1, 75.0]
    assert await Runs.get_all_active() == [] and await Runs.get("run-1") == final
    assert redis.ttl[LIVE_STATE_KEY.format(run_id="run-1")] == 3600


# ── delivery to the pages this process holds open ────────────────────────────


class Page:
    """A WebSocket that keeps what it received."""

    def __init__(self) -> None:
        self.received: list[dict[str, Any]] = []

    async def send_text(self, text: str) -> None:
        self.received.append(json.loads(text))


@pytest.fixture
async def pages(redis, monkeypatch):
    """One WebSocket and one SSE page open for each of two projects."""
    manager, queues = live.ConnectionManager(), {project: asyncio.Queue(maxsize=10) for project in (PROJECT, OTHER)}
    monkeypatch.setattr(live, "manager", manager)
    monkeypatch.setattr(stream, "_sse_subscribers", {project: {queue} for project, queue in queues.items()})
    monkeypatch.setattr(live_fanout, "_project_locks", {})
    sockets = {project: Page() for project in queues}
    for project, socket in sockets.items():
        manager.register(project, socket)
    subscriber = live_fanout.LiveFanoutSubscriber()
    redis.idle = subscriber.stop

    def streamed(project: str) -> list[dict[str, Any]]:
        return [queues[project].get_nowait() for _ in range(queues[project].qsize())]

    yield SimpleNamespace(manager=manager, sockets=sockets, streamed=streamed, subscriber=subscriber)
    for project, socket in sockets.items():  # no flush timer outlives its test
        manager.disconnect(project, socket)


async def test_a_notification_reaches_every_open_page_of_its_project_and_no_other(pages):
    await pages.subscriber.initialize()
    for project, run in ((PROJECT, "r1"), (OTHER, "r2")):
        await live_fanout.publish_live_notification(project, {"type": "live_run_started", "run_id": run})
    await pages.subscriber.run()
    for project, run in ((PROJECT, "r1"), (OTHER, "r2")):
        seen = [{"type": "live_run_started", "run_id": run, "sequence_id": "1-0"}]
        assert pages.sockets[project].received == seen and pages.streamed(project) == seen


async def test_an_entry_that_cannot_be_read_does_not_stop_the_ones_after_it(pages, redis, monkeypatch):
    readiness: list[int] = []
    monkeypatch.setattr(live_fanout, "_set_subscriber_ready", readiness.append)
    for payload in ("{cut off", '"only text"', "[1]"):
        redis.add(LIVE_FANOUT_STREAM, project_id=PROJECT, payload=payload)
    redis.add(LIVE_FANOUT_STREAM, payload=json.dumps({"type": "of no project"}))
    await live_fanout.publish_live_notification(PROJECT, {"type": "live_run_started", "run_id": "r1"})
    pages.subscriber._cursor = "0-0"
    await pages.subscriber.run()
    assert [event["type"] for event in pages.streamed(PROJECT)] == ["live_run_started"] and pages.streamed(OTHER) == []
    assert 0 not in readiness, "a bad entry is not an outage of Redis"


@pytest.mark.parametrize("broken", ["websocket", "sse"])
async def test_trouble_on_one_way_out_does_not_cost_the_other_its_event(broken, pages, monkeypatch):
    async def fails(*_a: Any) -> None:
        raise RuntimeError("cannot deliver")

    monkeypatch.setattr(*((pages.manager, "broadcast") if broken == "websocket" else (stream, "push_to_sse")), fails)
    failures = live_fanout_delivered_total.labels(transport=broken, result="error")._value
    before = failures.get()
    await live_fanout._deliver_locally(PROJECT, {"type": "live_run_started"})
    received = {"websocket": pages.sockets[PROJECT].received, "sse": pages.streamed(PROJECT)}
    assert received.pop(broken) == [] and list(received.values()) == [[{"type": "live_run_started"}]]
    assert failures.get() == before + 1, "an operator sees the failed deliveries"


async def test_after_a_gap_every_open_page_is_told_to_load_again(pages, redis):
    await live_fanout.publish_live_notification(PROJECT, {"type": "seen"})
    await pages.subscriber.initialize()
    redis.streams[LIVE_FANOUT_STREAM][:] = [("9-0", {"project_id": PROJECT, "payload": '{"type": "after the gap"}'})]
    await pages.subscriber.run()
    for ways_in in (pages.streamed(OTHER), pages.sockets[OTHER].received):
        assert [event["type"] for event in ways_in] == ["reconcile_required"]
    assert [event["type"] for event in pages.streamed(PROJECT)] == ["reconcile_required", "after the gap"]


# ── what a page that comes back is given ─────────────────────────────────────


async def test_a_page_that_reconnects_gets_what_it_missed_or_is_told_to_load_again(redis):
    assert await live_fanout.latest_live_sequence(PROJECT) == "0-0"
    assert await live_fanout.replay_live_notifications(PROJECT, "0-0") == ([], False), "a first visit missed nothing"
    assert await live_fanout.replay_live_notifications(PROJECT, "7-0") == ([], True), "its history is gone"
    for number in (1, 2, 3):
        await live_fanout.publish_live_notification(PROJECT, {"number": number})
    assert await live_fanout.latest_live_sequence(PROJECT) == "3-0" and await live_fanout.latest_live_sequence(OTHER) == "0-0"
    missed, load_again = await live_fanout.replay_live_notifications(PROJECT, "1-0", limit=2)
    assert ([event["number"] for event in missed], load_again) == ([2, 3], False)
    assert await live_fanout.replay_live_notifications(PROJECT, "1-0", limit=1) == ([], True), "more than one replay holds"


async def test_a_notification_redis_did_not_take_is_an_error_for_the_sender(redis):
    redis.down = True
    with pytest.raises(ConnectionError):
        await live_fanout.publish_live_notification(PROJECT, {"type": "live_run_started"})
