"""``/api/v1/stream``: opening a live session, sending its results, and the event stream a live page reads."""
from __future__ import annotations

import asyncio
import itertools
import json
import time
import uuid
from contextlib import asynccontextmanager

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_token
from app.models.postgres import (
    ApiKey,
    LiveSession,
    ProjectActivityEvent,
    ProjectMember,
    RunTombstone,
    TestRun,
    UserRole,
)
from app.routers import stream
from app.services import stream_service
from app.services.activity.live import StreamSlots
from app.streams import live_fanout
from app.streams.live_run_state import RedisLiveRunState
from tests.conftest import FakeRedis
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

STREAM = "/api/v1/stream"


class LiveRedis(FakeRedis):
    """Answers text, as the application's client does, and keeps sets."""

    async def get(self, key):
        value = await super().get(key)
        return value.decode() if isinstance(value, bytes) else value

    async def sadd(self, key, *members):
        self._data.setdefault(key, set()).update(members)


@pytest.fixture
async def sessions():
    async with database(LiveSession, RunTombstone, TestRun) as maker:
        yield maker


@pytest.fixture
def shown_live(monkeypatch):
    """The runs put on the live page."""
    runs: list[dict] = []

    async def _start(**run):
        runs.append(run)

    async def _active():
        return runs

    monkeypatch.setattr(RedisLiveRunState, "start", staticmethod(_start))
    monkeypatch.setattr(RedisLiveRunState, "get_all_active", staticmethod(_active))
    return runs


@pytest.fixture
async def client(sessions, shown_live, monkeypatch):
    async with running_app(sessions, monkeypatch, LiveRedis()) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions, name="Checkout")


@pytest.fixture
async def engineer(sessions, project):
    return await make_user(sessions, UserRole.QA_ENGINEER, project)


async def _rows(sessions, model):
    async with sessions() as db:
        return list((await db.execute(select(model))).scalars())


async def _open(client, headers, project, **values):
    return await client.post(f"{STREAM}/sessions", headers=headers, json={
        "project_id": str(project), "client_name": "ci", **values})


# -- a live session ---------------------------------------------------------------


async def test_an_opened_session_is_a_run_in_progress(client, sessions, shown_live, project, engineer):
    opened = await _open(client, auth(engineer), "checkout", build_number="17", suite_name="API")
    assert opened.status_code == 201, opened.text
    body = opened.json()
    assert (body["run_id"], body["project_id"]) == (body["session_id"], str(project.id))
    [session] = await _rows(sessions, LiveSession)
    [run] = await _rows(sessions, TestRun)
    assert (str(session.id), session.status, session.session_token_hash) == (
        body["session_id"], "active", hash_token(body["session_token"]))
    assert (run.id, run.project_id, run.status, run.build_number) == (session.id, project.id, "IN_PROGRESS", "17")
    assert [(entry.event_type, entry.entity_label) for entry in await _rows(sessions, ProjectActivityEvent)] == [
        ("run.live_started", "Build 17")]
    assert [(entry["run_id"], entry["suite_name"]) for entry in shown_live] == [(body["run_id"], "API")]


async def test_a_session_is_opened_only_where_the_caller_may_write_results(client, sessions, shown_live, project):
    other = await make_project(sessions, name="Billing")
    viewer = await make_user(sessions, UserRole.VIEWER, project)
    outsider = await make_user(sessions, UserRole.QA_LEAD, other)
    admin = await make_user(sessions, UserRole.ADMIN)
    await save(sessions, ApiKey(
        id=uuid.uuid4(), user_id=admin.id, project_id=other.id, name="ci", key_hash=hash_token("ci"),
        key_hint="qai_xxxx...", scopes=[], is_active=True))
    for headers, named, status in (
            ({}, project.id, 401), (auth(viewer), project.id, 403), (auth(viewer), "Nowhere", 403),
            (auth(outsider), project.id, 403),
            (auth(outsider), "Checkout", 404), ({"X-API-Key": "ci"}, project.id, 403), (auth(admin), "Nowhere", 404)):
        answer = await _open(client, headers, named)
        assert answer.status_code == status, (named, answer.text)
        assert "X-API-Key" not in headers or "restricted to a different project" in answer.json()["detail"]
    assert await _rows(sessions, LiveSession) == await _rows(sessions, TestRun) == shown_live == []


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "BUG: a live session whose commit fails is already on the live page (services/stream_service.py, create_session "
    "says it registers the run after the commit)"))
async def test_a_session_that_was_not_stored_is_not_on_the_live_page(client, sessions, shown_live, project, engineer):
    class Failing(AsyncSession):
        async def commit(self):
            raise OperationalError("COMMIT", {}, Exception("the connection was lost"))

    headers = auth(engineer)
    sessions.class_ = Failing
    with pytest.raises(OperationalError):
        await _open(client, headers, project.id)
    sessions.class_ = AsyncSession
    if await _rows(sessions, LiveSession):
        pytest.fail("the session was stored")
    assert shown_live == []


@pytest.fixture
def intake(monkeypatch):
    """What a batch of results costs and stores; ``refuse`` names the gate that turns it away."""

    class Intake:
        refuse, charged, stored = "", [], []

    intake = Intake()
    intake.charged, intake.stored = [], []

    async def _room():
        if intake.refuse == "memory":
            raise HTTPException(503, "Try again later")

    async def _charge(project_id):
        intake.charged.append(project_id)
        if intake.refuse == "budget":
            raise HTTPException(429, "Too many batches")

    async def _store(*, session_id, run_id, events, batch_id):
        intake.stored.append((session_id, [event.test_name for event in events]))
        return len(events)

    monkeypatch.setattr(stream, "enforce_redis_memory_backpressure", _room)
    monkeypatch.setattr(stream, "enforce_ingest_rate_limit", _charge)
    monkeypatch.setattr(stream_service, "_persist_event_batch", _store)
    return intake


async def test_results_are_stored_for_the_session_whose_token_is_sent(client, project, engineer, intake):
    opened = (await _open(client, auth(engineer), project.id)).json()

    async def send(token):
        return await client.post(f"{STREAM}/events/batch", headers={"X-Session-Token": token}, json={
            "session_id": opened["session_id"], "run_id": opened["run_id"],
            "events": [{"event_type": "test_result", "test_name": "pay", "status": "PASSED"}]})

    sent = await send(opened["session_token"])
    assert (sent.status_code, sent.json()) == (202, {
        "accepted": 1, "run_id": opened["run_id"], "session_id": opened["session_id"]}), sent.text
    assert (intake.charged, intake.stored) == ([str(project.id)], [(opened["session_id"], ["pay"])])

    # An unknown token uses up nobody's budget.
    assert (await send("guess")).status_code == 401
    assert intake.charged == [str(project.id)]
    for gate, status, charges in (("budget", 429, 2), ("memory", 503, 2)):
        intake.refuse = gate
        assert (await send(opened["session_token"])).status_code == status
        assert (len(intake.charged), len(intake.stored)) == (charges, 1)


async def test_a_project_id_that_is_no_id_is_refused_for_everyone(client, sessions, engineer):
    for person in (engineer, await make_user(sessions, UserRole.ADMIN)):
        refused = await client.get(f"{STREAM}/active", headers=auth(person), params={"project_id": "all"})
        assert (refused.status_code, "Invalid project_id" in refused.json()["detail"]) == (400, True)


# -- the event stream of a live page ----------------------------------------------


@pytest.fixture
def fanout(monkeypatch):
    """The project's stored notifications: the newest one's id, and what a page missed since the id it names."""

    class Fanout:
        newest, missed, gap, down = "5-0", [], False, False

    fanout = Fanout()

    @asynccontextmanager
    async def _lock(_project_id):
        yield

    async def _newest(_project_id):
        if fanout.down:
            raise ConnectionError("the store is down")
        return fanout.newest

    async def _missed(_project_id, after, *, through_id):
        assert (after, through_id) == ("4-0", fanout.newest)
        return fanout.missed, fanout.gap

    monkeypatch.setattr(live_fanout, "project_delivery_lock", _lock)
    monkeypatch.setattr(live_fanout, "latest_live_sequence", _newest)
    monkeypatch.setattr(live_fanout, "replay_live_notifications", _missed)
    return fanout


@pytest.fixture
def slots(monkeypatch):
    slots = StreamSlots(per_user=1, per_process=2)
    monkeypatch.setattr(stream, "SSE_SLOTS", slots)
    return slots


@pytest.fixture
def lasts(monkeypatch):
    """The page's sign-in runs out after this many turns of the stream, which then ends."""

    def _lasts(turns):
        turn = itertools.count()
        monkeypatch.setattr(stream, "_now", lambda: time.time() + (0 if next(turn) < turns else 1e9))

    return _lasts


async def _connect(client, user, project, **headers):
    async with asyncio.timeout(10):  # a stream that nothing ends would be read for ever
        return await client.get(f"{STREAM}/sse/{project}", headers={**auth(user), **headers})


async def _stream(client, user, project, **headers):
    answer = await _connect(client, user, project, **headers)
    assert answer.status_code == 200, answer.text
    return [frame if frame.startswith(":") else json.loads(frame.split("data: ", 1)[1])
            for frame in answer.text.strip().split("\n\n")]


async def _listening(project, reading):
    while not reading.done() and str(project.id) not in stream._sse_subscribers:
        await asyncio.sleep(0)


async def test_a_page_that_comes_back_gets_what_it_missed_and_then_what_is_new(
        client, project, engineer, fanout, slots, lasts):
    fanout.missed = [{"type": "test_result", "sequence_id": "5-0"}]
    lasts(3)
    reading = asyncio.create_task(_stream(client, engineer, project.id, **{"Last-Event-ID": "4-0"}))
    await _listening(project, reading)
    assert slots.held(engineer.id) == 1
    for sequence_id in ("5-0", "6-0"):  # the first is already among the missed ones
        await stream.push_to_sse(str(project.id), {"type": "test_result", "sequence_id": sequence_id})
    frames = await reading
    assert [frame.get("sequence_id") for frame in frames] == ["5-0", "6-0", None]
    assert frames[-1] == {"type": "token_expired"}
    assert (slots.total(), stream._sse_subscribers, stream._sse_bootstrap_floors) == (0, {}, {})


async def test_a_page_that_missed_too_much_is_told_to_reload(client, sessions, shown_live, project, engineer, fanout,
                                                             slots, lasts):
    shown_live += [{"project_id": str(project.id), "run_id": "ours"}, {"project_id": "another", "run_id": "theirs"}]
    fanout.gap = True
    lasts(1)
    [told, _end] = await _stream(client, engineer, project.id, **{"Last-Event-ID": "4-0"})
    assert (told["type"], told["sequence_id"]) == ("reconcile_required", "5-0")
    assert [session["run_id"] for session in told["sessions"]] == ["ours"]
    lasts(1)
    [first, _end] = await _stream(client, engineer, project.id)
    assert (first["type"], [session["run_id"] for session in first["sessions"]]) == ("initial_state", ["ours"])


async def test_a_quiet_stream_is_kept_open(client, project, engineer, fanout, slots, lasts, monkeypatch):
    monkeypatch.setattr(stream, "_SSE_HEARTBEAT_SECONDS", 0.01)
    lasts(3)
    assert (await _stream(client, engineer, project.id))[1:] == [": heartbeat", {"type": "token_expired"}]


@pytest.mark.parametrize("still_a_member", [True, False])
async def test_an_open_page_is_checked_again_before_it_gets_more(
        client, sessions, project, engineer, fanout, slots, lasts, monkeypatch, still_a_member):
    clock = [0.0]
    monkeypatch.setattr(stream, "monotonic", lambda: clock[0])
    lasts(4)
    reading = asyncio.create_task(_stream(client, engineer, project.id))
    await _listening(project, reading)
    if not still_a_member:
        async with sessions() as db:
            await db.execute(delete(ProjectMember))
            await db.commit()
    clock[0] = stream.SSE_REVALIDATE_SECONDS
    await stream.push_to_sse(str(project.id), {"type": "test_result", "sequence_id": "6-0"})
    told = [frame["type"] for frame in await reading]
    assert told[-2:] == (["test_result", "token_expired"] if still_a_member else ["initial_state", "access_revoked"])


async def test_a_stream_is_refused_without_access_or_room(client, sessions, project, engineer, fanout, slots):
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    assert (await _connect(client, outsider, project.id)).status_code == 403
    assert (await _connect(client, engineer, "checkout")).status_code == 400
    unreadable = await _connect(client, engineer, project.id, **{"Last-Event-ID": "yesterday"})
    assert (unreadable.status_code, unreadable.json()["detail"]) == (400, "Invalid Last-Event-ID")
    assert slots.total() == 0

    slots.acquire(engineer.id)
    second = await _connect(client, engineer, project.id)
    assert (second.status_code, second.headers["Retry-After"]) == (429, "5")
    slots.release(engineer.id)
    for person in (uuid.uuid4(), uuid.uuid4()):
        slots.acquire(person)
    assert (await _connect(client, engineer, project.id)).status_code == 503


async def test_a_stream_nobody_can_check_is_told_to_come_back(client, project, engineer, fanout, slots, monkeypatch):
    async def _down(_token, _db):
        raise OperationalError("SELECT 1", {}, ConnectionError("db.example.test:5432 refused"))

    monkeypatch.setattr(stream, "authenticate_access_token", _down)
    refused = await _connect(client, engineer, project.id)
    assert (refused.status_code, refused.headers["Retry-After"], refused.json()["detail"]) == (
        503, "5", "Cannot verify project access right now")
    assert slots.total() == 0


async def test_a_stream_that_could_not_start_gives_its_place_back(client, project, engineer, fanout, slots):
    fanout.down = True
    with pytest.raises(ConnectionError):
        await _connect(client, engineer, project.id)
    assert (slots.total(), stream._sse_subscribers) == (0, {})
