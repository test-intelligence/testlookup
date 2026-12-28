"""A change of someone's access reaches the live connections they already have open.

A connection was authorised when it opened and then every two minutes, so a
person who was removed from the project, or whose account was switched off,
went on receiving its events meanwhile. The two streams beside the live one,
a project's activity and an agent's progress, were not checked again at all.
The whole path, over PostgreSQL and Redis, is in
``tests/integration/test_access_follows_the_current_role_postgres.py``.
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.session_tokens import SessionTokenRefused
from app.routers import activity, agent_invoke, live, stream
from app.streams import LIVE_FANOUT_STREAM, live_access

pytestmark = pytest.mark.asyncio
PROJECT = uuid.uuid4()


@pytest.fixture(autouse=True)
def nobody_changed(monkeypatch):
    monkeypatch.setattr(live_access, "_changed_at", {})


def _changed(user_id) -> None:
    live_access.apply({"type": "access_changed", "user_id": str(user_id)})


# -- announcing --------------------------------------------------------------------------------------------------------


@pytest.fixture
def announced(monkeypatch):
    """The people whose change was put on the live stream, in order."""
    people = []

    class _Pipeline:
        def xadd(self, key, fields, **_bounds):
            assert key == LIVE_FANOUT_STREAM and fields["project_id"] == ""  # what an older reader skips
            people.append(json.loads(fields["payload"]))

        def expire(self, _key, _seconds):
            pass

        async def execute(self):
            pass

    monkeypatch.setattr(live_access, "ANNOUNCE_ENABLED", True)
    monkeypatch.setattr(live_access, "get_redis", lambda: SimpleNamespace(pipeline=lambda **_: _Pipeline()))
    return people


async def _announcing_is_done() -> None:
    async with asyncio.timeout(5):
        while live_access._announcing:
            await asyncio.sleep(0)


async def test_a_change_is_announced_when_it_is_committed_and_never_when_it_is_not(announced):
    engine, one, other = create_async_engine("sqlite+aiosqlite://"), uuid.uuid4(), uuid.uuid4()
    try:
        async with AsyncSession(engine) as db:
            await db.execute(text("SELECT 1"))
            live_access.announce_after_commit(db, other)
            await db.rollback()

            await db.execute(text("SELECT 1"))
            live_access.announce_after_commit(db, one)
            live_access.announce_after_commit(db, one)
            async with db.begin_nested():
                pass  # a released savepoint is not a commit
            await _announcing_is_done()
            assert announced == []

            await db.commit()
            await db.commit()
            await _announcing_is_done()
            assert announced == [{"type": "access_changed", "user_id": str(one)}]
    finally:
        await engine.dispose()


@pytest.mark.parametrize("redis", [
    lambda: (_ for _ in ()).throw(ConnectionError("down")),
    lambda: SimpleNamespace(pipeline=lambda **_: SimpleNamespace(
        xadd=lambda *_a, **_k: None, expire=lambda *_a: None, execute=lambda: asyncio.sleep(60))),
], ids=["down", "hanging"])
async def test_a_store_that_does_not_answer_does_not_fail_or_hold_the_change(monkeypatch, announced, redis):
    monkeypatch.setattr(live_access, "get_redis", redis)
    monkeypatch.setattr(live_access, "ANNOUNCE_TIMEOUT_SECONDS", 0.05)
    async with asyncio.timeout(5):
        await live_access.announce([uuid.uuid4()])


async def test_an_entry_this_version_does_not_know_is_skipped():
    live_access.apply({"type": "something_newer"})
    assert live_access._changed_at == {}


# -- the live socket ---------------------------------------------------------------------------------------------------


class _Socket:
    """A page that is open and says nothing."""

    def __init__(self):
        self.sent, self.closed = [], None
        self.gone = asyncio.Event()

    async def send_json(self, frame):
        self.sent.append(frame)

    async def send_text(self, frame):
        self.sent.append(json.loads(frame))

    async def receive_text(self):
        await self.gone.wait()
        raise live.WebSocketDisconnect()

    async def close(self, code=1000, reason=""):
        self.closed = (code, reason)


@pytest.fixture
async def page(monkeypatch):
    """A signed-in page waiting for events, and the answer its next check of access will get."""
    session = live.WsSession(user_id=uuid.uuid4(), user_name="dana", token_exp=0, token="t",
                             checked_at=time.monotonic())
    state = SimpleNamespace(socket=_Socket(), session=session, manager=live.ConnectionManager(),
                            check=AsyncMock(return_value=(object(), 0, None)))
    monkeypatch.setattr(live, "manager", state.manager)
    monkeypatch.setattr(state.manager, "accept", AsyncMock(return_value=True))
    monkeypatch.setattr(live, "_authenticate_ws", AsyncMock(return_value=session))
    monkeypatch.setattr(live, "_validate_token_and_membership", state.check)
    monkeypatch.setattr(live, "_record_ws_session", AsyncMock())
    monkeypatch.setattr("app.streams.live_fanout.latest_live_sequence", AsyncMock(return_value="0-0"))
    monkeypatch.setattr("app.streams.live_run_state.RedisLiveRunState.get_all_active", AsyncMock(return_value=[]))
    state.serving = asyncio.create_task(live.live_updates(state.socket, str(PROJECT)))
    async with asyncio.timeout(5):
        while session.waiting is None:
            await asyncio.sleep(0)
    yield state
    state.socket.gone.set()
    await state.serving


async def test_a_waiting_socket_is_closed_as_soon_as_its_viewer_may_not_read(page):
    page.check.return_value = (None, None, (4403, "Not a member of this project"))
    _changed(page.session.user_id)
    await page.manager.broadcast(str(PROJECT), {"type": "live_run_started", "run_id": "secret"})
    async with asyncio.timeout(5):
        await page.serving
    assert page.socket.closed == (4403, "Not a member of this project")
    assert [frame["type"] for frame in page.socket.sent] == ["connected", "initial_state"]


async def test_a_viewer_who_may_still_read_misses_nothing_and_nobody_else_is_checked(page):
    _changed(uuid.uuid4())
    await asyncio.sleep(0.01)
    page.check.assert_not_awaited()

    _changed(page.session.user_id)
    await page.manager.broadcast(str(PROJECT), {"type": "live_run_started", "run_id": "r1"})
    async with asyncio.timeout(5):
        while len(page.socket.sent) < 3:
            await asyncio.sleep(0.005)
    page.check.assert_awaited_once()
    assert page.socket.closed is None
    assert page.socket.sent[-1] == {"type": "live_run_started", "run_id": "r1"}  # and no ping in between


async def test_a_change_during_a_check_asks_for_another(monkeypatch):
    session = live.WsSession(user_id=uuid.uuid4(), user_name="dana", token_exp=0, token="t",
                             checked_at=float("-inf"))

    async def _read_before_the_change(_token, _project):
        _changed(session.user_id)
        return object(), 0, None

    monkeypatch.setattr(live, "_validate_token_and_membership", _read_before_the_change)
    assert await live._recheck_open_socket(session, str(PROJECT)) is None
    assert session.seconds_until_recheck() <= 0


# -- the activity stream -----------------------------------------------------------------------------------------------


async def test_an_activity_reader_is_checked_when_their_access_changes_and_in_time(monkeypatch):
    clock, check, reader = SimpleNamespace(now=1000.0), AsyncMock(), uuid.uuid4()
    monkeypatch.setattr(activity.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(stream, "_authorize_sse_viewer", check)
    may_still_read = activity._rechecked_access(reader, PROJECT, "token")

    clock.now += live_access.RECHECK_SECONDS - 1
    assert await may_still_read() and check.await_count == 0
    _changed(reader)
    clock.now += 0.5
    assert await may_still_read() and await may_still_read() and check.await_count == 1
    check.assert_awaited_with("token", PROJECT)
    clock.now += live_access.RECHECK_SECONDS
    assert await may_still_read() and check.await_count == 2

    check.side_effect = SessionTokenRefused("project_access_revoked", 403, "no")
    clock.now += 1
    _changed(reader)
    assert await may_still_read() is False


# -- an agent's progress -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("may_read", [True, False])
async def test_an_agents_progress_ends_with_the_viewers_access(monkeypatch, may_read):
    viewer, reads = uuid.uuid4(), []
    invocation = SimpleNamespace(id=uuid.uuid4(), project_id=PROJECT)
    user = SimpleNamespace(id=viewer, is_active=True)

    class _Session:
        async def execute(self, _statement):
            reads.append(1)
            return SimpleNamespace(scalar_one_or_none=lambda: invocation)

        async def get(self, _model, key):
            return user if key == viewer else None

    @asynccontextmanager
    async def _sessions():
        yield _Session()

    async def _view(_db, _invocation):
        return {
            "id": invocation.id, "project_id": PROJECT, "agent_id": "agent.flaky_sentinel.v1",
            "test_run_id": uuid.uuid4(), "pipeline_run_id": uuid.uuid4(), "mode": "sync",
            "status": "in_progress" if len(reads) < 3 else "passed", "attempt": 1, "max_attempts": 5,
            "next_retry_at": None, "error": None, "output": None, "requires_human_review": False,
            "review": {"state": "not_applicable", "message": "", "review_id": None, "reviewed_at": None},
            "created_at": "2026-12-27T00:00:00Z", "links": {"self": "/x"},
        }

    async def _sleep(_seconds):
        _changed(viewer)

    monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", _sessions)
    monkeypatch.setattr(agent_invoke, "_invocation_view", _view)
    accessible = AsyncMock(return_value={PROJECT} if may_read else {uuid.uuid4()})
    monkeypatch.setattr(agent_invoke, "get_accessible_project_ids", accessible)
    request = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    frames = [frame async for frame in agent_invoke.invocation_event_stream(
        invocation.id, request, viewer_id=viewer, sleep=_sleep)]

    if may_read:
        assert accessible.await_count == 2 and '"passed"' in frames[-1]
    else:
        assert len(frames) == 2 and frames[-1].startswith("event: gone")
    # An account that was switched off reads nothing, whatever its memberships.
    user.is_active = False
    assert await agent_invoke._viewer_may_still_read(_Session(), viewer, PROJECT) is False


# -- nobody forgets to announce ----------------------------------------------------------------------------------------

#: Functions that give someone a role and need not announce it, each with the reason.
_NOT_ANNOUNCED = {
    "reconcile_user": "its callers announce after their commit, which the second half of this check holds them to",
    "ensure_default_qa_lead": "raises a project's own QA lead account to QA lead; it can take nothing away",
}


async def test_every_place_that_changes_a_role_or_syncs_groups_announces_it():
    import ast
    from pathlib import Path

    import app

    setters, silent, syncing, silent_syncing = set(), set(), set(), set()
    for path in Path(app.__path__[0]).rglob("*.py"):
        for function in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            nodes = list(ast.walk(function))
            called = {getattr(node.func, "attr", getattr(node.func, "id", "")) for node in nodes
                      if isinstance(node, ast.Call)}
            if path.name != "scim_group_service.py" and called & {"reconcile_users", "set_mappings", "delete_group"}:
                syncing.add(function.name)
                if "invalidate" not in called:
                    silent_syncing.add(function.name)
            if not any(isinstance(node, ast.Attribute) and node.attr == "role" and isinstance(node.ctx, ast.Store)
                       for node in nodes):
                continue
            setters.add(function.name)
            if not called & {"announce_after_commit", "invalidate_membership_cache"}:
                silent.add(function.name)
    assert {"update_user_role", "update_user_profile", "scim_update_user"} <= setters  # the scan sees them
    assert silent == set(_NOT_ANNOUNCED)
    assert len(syncing) >= 3 and silent_syncing == set()
