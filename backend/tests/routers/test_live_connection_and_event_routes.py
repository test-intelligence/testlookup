"""Live updates: how many connections may be open, what becomes of a broken or slow one, and the event door's checks."""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from functools import partial
from types import SimpleNamespace

import pytest
from fastapi import WebSocketDisconnect
from sqlalchemy.exc import OperationalError

from app.core.config import settings
from app.routers import live
from app.routers.live import ConnectionManager, WsSession
from app.streams import live_frames
from app.streams.live_run_state import RedisLiveRunState
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import database

PROJECT, OTHER = str(uuid.UUID(int=1)), str(uuid.UUID(int=2))
INTERVAL = 0.05  # seconds between two frames


class Socket:
    """Keeps what it received and how it was closed. ``error`` breaks every send; a ``gate`` holds a send open."""

    headers: dict = {}

    def __init__(self, *incoming, error: Exception | None = None) -> None:
        self.incoming, self.error, self.gate = list(incoming), error, None
        self.sent: list[dict] = []
        self.closed: tuple[int, str] | None = None
        self.accepted, self.sending, self.most_at_once = False, 0, 0

    async def accept(self) -> None:
        self.accepted = True

    async def send_text(self, text) -> None:
        self.sending += 1
        self.most_at_once = max(self.most_at_once, self.sending)
        try:
            if self.gate is not None:
                await self.gate.wait()
            if self.error is not None:
                raise self.error
            self.sent.append(json.loads(text))
        finally:
            self.sending -= 1

    async def send_json(self, frame) -> None:
        self.sent.append(frame)

    async def receive_text(self) -> str:
        if not self.incoming:
            raise WebSocketDisconnect(1000)
        message = self.incoming.pop(0)
        return message() if callable(message) else json.dumps(message)

    async def close(self, code=1000, reason="") -> None:
        self.closed = (code, reason)
        if self.error is not None:
            raise RuntimeError("the connection is already gone")


def _event(n: int) -> dict:
    return {"type": "live_run_started", "run_id": f"r{n}", "sequence_id": f"{n}-0"}


@pytest.fixture
def clock():
    """What the pacing goes by. It stands still until a test moves it, so a slow machine changes nothing."""
    return SimpleNamespace(now=0.0)


@pytest.fixture
async def manager(monkeypatch, clock):
    pacer = partial(live_frames.LiveFramePacer, interval_s=INTERVAL, clock=lambda: clock.now)
    monkeypatch.setattr(live, "LiveFramePacer", pacer)
    connections = ConnectionManager()
    yield connections
    for socket, paced in list(connections._paced.items()):  # no timer outlives its test
        connections.disconnect(paced.project_id, socket)


async def _until(done, clock) -> bool:
    """Time goes on until ``done`` (or for long enough to say it never will be)."""
    for _ in range(400):
        if done():
            return True
        clock.now += INTERVAL
        await asyncio.sleep(0.005)
    return False


# -- how many ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("limit,reason", [
    ("WS_MAX_TOTAL_CONNECTIONS", "Server connection limit reached"),
    ("WS_MAX_CONNECTIONS_PER_PROJECT", "Project connection limit reached")])
async def test_past_its_limit_a_connection_is_refused_before_it_is_accepted(manager, monkeypatch, limit, reason):
    monkeypatch.setattr(live.settings, limit, 2)
    watchers = [Socket(), Socket()]
    for watcher in watchers:
        assert await manager.accept(PROJECT, watcher)
        manager.settle(watcher)
        manager.register(PROJECT, watcher)

    refused, elsewhere = Socket(), Socket()
    assert await manager.accept(PROJECT, refused) is False
    assert (refused.closed, refused.accepted, manager.pending_connections) == ((1008, reason), False, 0)
    assert await manager.accept(OTHER, elsewhere) is (limit == "WS_MAX_CONNECTIONS_PER_PROJECT")

    manager.disconnect(PROJECT, watchers[0])
    assert await manager.accept(PROJECT, Socket()) is True


# -- broken and slow ones ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("error", [RuntimeError("closed"), ConnectionError("gone"), ValueError("unforeseen")])
async def test_a_broken_connection_is_dropped_and_costs_the_others_nothing(manager, error):
    broken, watching = Socket(error=error), Socket()
    manager.register(PROJECT, broken)
    manager.register(PROJECT, watching)

    await manager.broadcast(PROJECT, _event(1))

    assert watching.sent == [_event(1)] and broken.closed[0] == 1013  # "try again": the page reconnects
    assert manager.active_connections == 1


async def test_a_connection_that_breaks_during_its_replay_is_dropped(manager):
    broken = Socket(error=ConnectionError("gone"))
    manager.register(PROJECT, broken)
    await manager.send_replay(PROJECT, broken, [_event(1), _event(2)])
    assert broken.closed[0] == 1013 and manager.active_connections == 0


async def test_a_slow_connection_gets_one_frame_at_a_time_and_every_event_in_order(manager, clock):
    slow = Socket()
    slow.gate = asyncio.Event()
    manager.register(PROJECT, slow)

    sending = asyncio.create_task(manager.broadcast(PROJECT, _event(1)))
    assert await _until(lambda: slow.sending == 1, clock)
    await manager.broadcast(PROJECT, _event(2))
    await manager.send_replay(PROJECT, slow, [_event(3)])
    manager.resume_delivery(slow)
    clock.now += 10  # the next frame has long been due
    late = asyncio.create_task(manager.broadcast(PROJECT, _event(4)))
    await asyncio.sleep(3 * INTERVAL)
    assert (slow.sent, slow.sending) == ([], 1)

    slow.gate.set()
    await asyncio.gather(sending, late)
    assert await _until(lambda: len(slow.sent) == 4, clock)
    assert slow.sent == [_event(n) for n in (1, 2, 3, 4)] and slow.most_at_once == 1


async def test_a_frame_falling_due_during_a_send_waits_for_it(manager, clock):
    slow = Socket()
    manager.register(PROJECT, slow)
    await manager.broadcast(PROJECT, _event(1))
    await manager.broadcast(PROJECT, _event(2))  # inside the interval: a timer will send it
    clock.now += 10  # it is due, but the timer has not fired yet
    slow.gate = asyncio.Event()

    sending = asyncio.create_task(manager.broadcast(PROJECT, _event(3)))
    assert await _until(lambda: slow.sending == 1, clock)
    clock.now += 10  # the third is due as well, and the second is still being sent
    await asyncio.sleep(3 * INTERVAL)
    assert slow.sending == 1
    slow.gate.set()
    await sending
    assert await _until(lambda: len(slow.sent) == 3, clock)
    assert slow.sent == [_event(1), _event(2), _event(3)] and slow.most_at_once == 1


def _session(**values) -> WsSession:
    return WsSession(**{"user_id": uuid.uuid4(), "user_name": "dana", "token_exp": 0, "token": "a session",
                        "checked_at": time.monotonic(), **values})


async def test_what_is_waiting_is_held_back_until_the_persons_access_is_confirmed_again(manager, clock):
    socket, session = Socket(), _session()
    manager.register(PROJECT, socket, session=session)
    await manager.broadcast(PROJECT, _event(1))
    await manager.broadcast(PROJECT, _event(2))  # inside the interval: a timer will send it
    session.checked_at = float("-inf")  # the check has fallen due before the timer does
    clock.now += 10

    await asyncio.sleep(3 * INTERVAL)
    await manager.broadcast(PROJECT, _event(3))
    manager.resume_delivery(socket)
    await asyncio.sleep(3 * INTERVAL)
    assert socket.sent == [_event(1)]

    session.checked_at = time.monotonic()
    manager.resume_delivery(socket)
    assert await _until(lambda: len(socket.sent) == 3, clock)
    assert socket.sent == [_event(1), _event(2), _event(3)]


# -- the endpoint ------------------------------------------------------------------------------------------------------


async def test_a_database_outage_asks_the_page_to_retry_not_the_person_to_sign_in(monkeypatch):
    class _Down:
        async def __aenter__(self):
            raise OperationalError("SELECT 1", {}, OSError("down"))

        async def __aexit__(self, *_exc):
            return False

    monkeypatch.setattr(live, "AsyncSessionLocal", _Down)
    socket = Socket({"type": "auth", "token": "a session"})
    await _serve(socket)
    assert socket.closed[0] == 1013 and socket.sent == []


async def _serve(socket) -> None:
    async with asyncio.timeout(20):  # a loop that never waits must fail, not hang
        await live.live_updates(socket, PROJECT)


@pytest.fixture
def signed_in(monkeypatch):
    """A signed-in session on a project with nothing to show yet, and why each connection was recorded to have ended."""
    state = SimpleNamespace(session=_session(), ended=[])

    async def _authenticated(_socket, _project):
        return state.session

    async def _nothing(*_args, **_kwargs):
        return []

    async def _record(_user, _project, _started, _ended, reason):
        state.ended.append(reason)

    monkeypatch.setattr(live, "_authenticate_ws", _authenticated)
    monkeypatch.setattr(live, "_record_ws_session", _record)
    monkeypatch.setattr("app.streams.live_fanout.latest_live_sequence", _nothing)
    monkeypatch.setattr(RedisLiveRunState, "get_all_active", _nothing)
    return state


@pytest.mark.parametrize("recheck_due", [False, True])
async def test_an_idle_page_is_kept_alive_only_while_its_access_is_confirmed(monkeypatch, signed_in, recheck_due):
    session, rechecked = signed_in.session, []

    async def _recheck(_session, _project):
        rechecked.append(session.seconds_until_recheck() <= 0)
        session.checked_at = time.monotonic()

    def _nothing_came():
        if recheck_due:
            session.checked_at = float("-inf")
        raise asyncio.TimeoutError

    monkeypatch.setattr(live, "_recheck_open_socket", _recheck)
    socket = Socket(_nothing_came, {"type": "ping"})  # nothing for a while, then a sign of life
    await _serve(socket)

    assert [f["type"] for f in socket.sent] == [
        "connected", "initial_state", *([] if recheck_due else ["ping"]), "pong"]
    assert rechecked == [False, recheck_due, False]  # asked before every wait
    assert signed_in.ended == ["client_disconnect"]


async def test_a_page_that_left_while_the_store_was_slow_is_recorded_as_a_start_that_timed_out(monkeypatch, signed_in):
    async def _never(*_args, **_kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(RedisLiveRunState, "get_all_active", _never)
    monkeypatch.setattr(live.settings, "WS_BROADCAST_TIMEOUT", 0.05)
    socket = Socket(error=ConnectionError("gone"))  # closing it fails too
    await _serve(socket)
    assert (signed_in.ended, socket.closed[0], live.manager.active_connections) == (["bootstrap_timeout"], 1013, 0)


# -- one event over HTTP ----------------------------------------------------------------------------------------------------


@pytest.fixture
async def client(monkeypatch, fake_redis):
    async with database() as sessions, deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
def events(monkeypatch):
    """The shared-secret door is open; what a run start stores and what is published land here."""
    seen = SimpleNamespace(started=[], published=[])

    async def _no_pressure():
        return None

    async def _own(_run_id, project_id, **_scope):
        return project_id

    async def _start(run_id, project_id, build_number, total_tests, **_options):
        seen.started.append((run_id, total_tests))

    async def _publish(run_id, _event_):
        seen.published.append(run_id)

    def _no_mongo():
        raise ConnectionError("no audit store")

    monkeypatch.setattr(settings, "WEBHOOK_SECRET", "spoken words")
    monkeypatch.setattr(settings, "LIVE_EVENTS_REQUIRE_PROJECT_KEY", False)
    monkeypatch.setattr("app.services.ingestion_backpressure.enforce_redis_memory_backpressure", _no_pressure)
    monkeypatch.setattr("app.services.live_event_authz.remember_run_project", _own)
    monkeypatch.setattr("app.streams.producer.publish_live_event", _publish)
    monkeypatch.setattr("app.db.mongo.get_mongo_db", _no_mongo)
    monkeypatch.setattr(RedisLiveRunState, "start", _start)
    return seen


async def _start_run(client, run_id="r1", **values):
    return await client.post(f"/ws/events/{run_id}", headers={"X-Webhook-Secret": "spoken words"},
                             json={"type": "run_start", "project_id": PROJECT, **values})


@pytest.mark.parametrize("declared,stored", [(12, 12), ("many", 0), ([1], 0), (-5, 0), (None, 0)])
async def test_a_run_whose_declared_size_makes_no_sense_still_starts(client, events, declared, stored):
    response = await _start_run(client, total_tests=declared)
    assert response.status_code == 202, response.text
    assert (events.started, events.published) == ([("r1", stored)], ["r1"])


async def test_a_run_id_that_cannot_be_a_key_is_refused_before_anything_is_stored(client, events):
    for run_id in ("a%00b", "x" * 5000):
        response = await _start_run(client, run_id)
        assert (response.status_code, response.json()["detail"]) == (400, "invalid run_id")
    assert (events.started, events.published) == ([], [])
