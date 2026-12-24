"""The live WebSocket from sign-in to close: bootstrap scope, refresh, re-check, and every way it ends."""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from types import SimpleNamespace

import pytest
from fastapi import WebSocketDisconnect

from app.routers import live
from app.routers.live import WsSession

pytestmark = pytest.mark.asyncio


class Socket:
    """Feeds scripted client messages, then hangs up. Keeps what the server sent and how it closed."""

    def __init__(self, *incoming) -> None:
        self.incoming = [m if isinstance(m, str) else json.dumps(m) for m in incoming]
        self.sent: list[dict] = []
        self.closed: tuple[int, str] | None = None
        self.on_receive = None

    async def accept(self) -> None:
        pass

    async def send_json(self, frame) -> None:
        self.sent.append(frame)

    async def send_text(self, text) -> None:
        self.sent.append(json.loads(text))

    async def close(self, code=1000, reason="") -> None:
        self.closed = (code, reason)

    async def receive_text(self) -> str:
        if self.on_receive:
            self.on_receive()
        if not self.incoming:
            raise WebSocketDisconnect(1000)
        return self.incoming.pop(0)

    def types(self) -> list[str]:
        return [frame["type"] for frame in self.sent]


@pytest.fixture
def world(monkeypatch):
    """Redis reads and the token check, scripted. ``check`` answers ``_validate_token_and_membership``."""
    state = SimpleNamespace(
        project=str(uuid.uuid4()), active=[], replay=([], False), audits=[],
        user=SimpleNamespace(id=uuid.uuid4(), username="dana"), refusal=None, checked=[],
    )

    async def accept(_project_id, _websocket):
        return True

    async def check(token, project_uuid):
        state.checked.append((token, str(project_uuid)))
        if state.refusal:
            return None, None, state.refusal
        return state.user, time.time() + 600, None

    async def record(user_id, project_uuid, _started, _ended, reason):
        state.audits.append((user_id, str(project_uuid), reason))

    async def latest(_project_id):
        return "9-0"

    async def replay(_project_id, after_id, *, through_id):
        assert (after_id, through_id) == ("5-0", "9-0")
        return state.replay

    async def active():
        return state.active

    monkeypatch.setattr(live.manager, "accept", accept)
    monkeypatch.setattr(live, "_validate_token_and_membership", check)
    monkeypatch.setattr(live, "_record_ws_session", record)
    monkeypatch.setattr("app.streams.live_fanout.latest_live_sequence", latest)
    monkeypatch.setattr("app.streams.live_fanout.replay_live_notifications", replay)
    monkeypatch.setattr("app.streams.live_run_state.RedisLiveRunState.get_all_active", active)
    yield state
    assert state.project not in live.manager._channels  # whatever happened, nothing stays subscribed


HELLO = {"type": "auth", "token": "session-token"}


async def _serve(world, *messages, on_receive=None) -> Socket:
    socket = Socket(*messages)
    socket.on_receive = on_receive
    await asyncio.wait_for(live.live_updates(socket, world.project), timeout=10)
    return socket


async def test_a_new_page_gets_the_runs_of_its_own_project(world):
    world.active = [
        {"run_id": "mine", "project_id": world.project, "build_number": "b1", "status": "running"},
        {"run_id": "theirs", "project_id": str(uuid.uuid4()), "build_number": "b2", "status": "running"},
    ]
    socket = await _serve(world, HELLO)
    assert socket.types() == ["connected", "initial_state"]
    state = socket.sent[1]
    assert [run["run_id"] for run in state["sessions"]] == ["mine"] and state["sequence_id"] == "9-0"
    assert world.checked == [("session-token", world.project)]
    assert world.audits == [(world.user.id, world.project, "client_disconnect")]


async def test_a_reconnect_replays_what_was_missed_instead_of_the_whole_state(world):
    world.replay = ([{"type": "live_run_started", "run_id": "r", "sequence_id": "7-0"}], False)
    socket = await _serve(world, {**HELLO, "last_event_id": "5-0"})
    assert socket.types() == ["connected", "live_run_started"]


async def test_a_reconnect_older_than_the_history_is_told_to_reconcile(world):
    world.active = [{"run_id": "mine", "project_id": world.project, "build_number": "b1", "status": "running"}]
    world.replay = ([{"type": "live_run_started", "run_id": "r", "sequence_id": "7-0"}], True)
    socket = await _serve(world, {**HELLO, "last_event_id": "5-0"})
    assert socket.types() == ["connected", "reconcile_required"]  # a partial replay would look complete
    assert [run["run_id"] for run in socket.sent[1]["sessions"]] == ["mine"]


@pytest.mark.parametrize(
    "hello", ["{oops", {"type": "ping"}, {"type": "auth"}, {"type": "auth", "token": 5}],
    ids=["not-json", "wrong-type", "no-token", "token-not-text"],
)
async def test_a_bad_first_message_is_closed_before_anything_is_sent(world, hello):
    socket = await _serve(world, hello)
    assert socket.closed[0] == 4400 and socket.sent == [] and world.audits == []


@pytest.mark.xfail(
    strict=True, raises=AttributeError,
    reason="a first message that is valid JSON but not an object raises in _authenticate_ws: an anonymous client "
    "gets an unhandled server error instead of close code 4400",
)
async def test_a_first_message_that_is_not_an_object_is_closed_too(world):
    socket = await _serve(world, "[]")
    assert socket.closed[0] == 4400


async def test_a_refused_sign_in_closes_with_its_reason(world):
    world.refusal = (4403, "Not a member of this project")
    socket = await _serve(world, HELLO)
    assert socket.closed == world.refusal and socket.sent == [] and world.audits == []


async def test_ping_is_answered_and_noise_is_ignored(world):
    socket = await _serve(world, HELLO, "{oops", {"type": "unknown"}, {"type": "ping"})
    assert socket.types() == ["connected", "initial_state", "pong"]


async def test_a_refreshed_token_is_checked_and_replaces_the_old_one(world):
    socket = await _serve(world, HELLO, {"type": "refresh", "token": "second-token"}, {"type": "ping"})
    assert socket.types() == ["connected", "initial_state", "refreshed", "pong"]
    assert socket.sent[2]["exp"] > time.time()
    assert world.checked == [("session-token", world.project), ("second-token", world.project)]


async def test_a_refused_refresh_ends_the_subscription(world):
    def member_removed():
        if len(world.checked) == 1:
            world.refusal = (4403, "Not a member of this project")

    socket = await _serve(world, HELLO, {"type": "refresh", "token": "second-token"}, {"type": "ping"},
                          on_receive=member_removed)
    assert socket.closed == (4403, "Not a member of this project")
    assert "pong" not in socket.types()
    assert world.audits[0][2] == "refresh_failed:Not a member of this project"


async def test_the_periodic_check_uses_the_refreshed_token_and_ends_a_revoked_session(world, monkeypatch):
    receives = []

    def revoked_after_refresh():
        receives.append(1)
        if len(receives) == 3:  # the refresh is done: the next check is due, and access is gone
            monkeypatch.setattr(live, "WS_REVALIDATE_SECONDS", -1.0)
            world.refusal = (4403, "Not a member of this project")

    socket = await _serve(world, HELLO, {"type": "refresh", "token": "second-token"}, {"type": "ping"}, {"type": "ping"},
                          on_receive=revoked_after_refresh)
    assert [token for token, _ in world.checked] == ["session-token", "second-token", "second-token"]
    assert socket.closed == (4403, "Not a member of this project") and socket.types().count("pong") == 1
    assert world.audits[0][2] == "revalidation_failed:Not a member of this project"


@pytest.mark.parametrize(("overdue", "closed"), [(1, True), (-5, False)])
async def test_a_token_past_its_grace_period_closes_the_socket(world, monkeypatch, overdue, closed):
    session = WsSession(user_id=world.user.id, user_name="dana",
                        token_exp=time.time() - live.WS_TOKEN_GRACE_SECONDS - overdue)

    async def signed_in(_websocket, _project_id):
        return session

    monkeypatch.setattr(live, "_authenticate_ws", signed_in)
    socket = await _serve(world, {"type": "ping"})
    if closed:
        assert socket.closed[0] == 4401 and world.audits[0][2] == "token_expired"
    else:
        assert socket.closed is None and "pong" in socket.types()


async def test_a_bootstrap_that_hangs_is_closed_so_the_page_reconnects(world, monkeypatch):
    async def never(_project_id):
        await asyncio.Event().wait()

    monkeypatch.setattr("app.streams.live_fanout.latest_live_sequence", never)
    monkeypatch.setattr(live.settings, "WS_BROADCAST_TIMEOUT", 0.01)
    socket = await _serve(world, HELLO)
    assert socket.closed[0] == 1013 and world.audits[0][2] == "bootstrap_timeout"


async def test_a_server_error_is_recorded_as_one(world, monkeypatch):
    async def broken(_project_id):
        raise ConnectionError("redis away")

    monkeypatch.setattr("app.streams.live_fanout.latest_live_sequence", broken)
    socket = await _serve(world, HELLO)
    assert socket.types() == ["connected"] and world.audits[0][2] == "server_error:ConnectionError"
