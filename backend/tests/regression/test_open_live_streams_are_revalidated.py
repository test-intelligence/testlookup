"""An open live connection is checked again; it does not run on its handshake alone.

A WebSocket or SSE stream validated its token and project access once. A
revoked token, a deactivated account or a removed member kept receiving the
project's events until the token expired.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import time
import uuid
from unittest.mock import AsyncMock

import pytest

from app.routers import live, stream
from app.routers.live import WsSession, _recheck_open_socket

PROJECT = str(uuid.uuid4())


def _session(checked_seconds_ago: float) -> WsSession:
    return WsSession(
        user_id=uuid.uuid4(), user_name="dana", token_exp=time.time() + 600,
        token="header.payload.signature", checked_at=time.monotonic() - checked_seconds_ago,
    )


@pytest.fixture
def validator(monkeypatch) -> AsyncMock:
    mock = AsyncMock(return_value=(object(), time.time() + 600, None))
    monkeypatch.setattr(live, "_validate_token_and_membership", mock)
    return mock


@pytest.mark.asyncio
async def test_a_recently_checked_socket_is_not_checked_again(validator) -> None:
    assert await _recheck_open_socket(_session(5), PROJECT) is None
    validator.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_socket_is_checked_once_the_interval_has_passed(validator) -> None:
    session = _session(live.WS_REVALIDATE_SECONDS + 1)
    assert await _recheck_open_socket(session, PROJECT) is None
    validator.assert_awaited_once()
    assert validator.await_args.args == ("header.payload.signature", uuid.UUID(PROJECT))
    assert time.monotonic() - session.checked_at < 5


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", [
    (4401, "Token revoked - sign in again"),
    (4401, "User not found or inactive"),
    (4403, "Not a member of this project"),
])
async def test_a_revoked_token_a_deactivated_account_and_a_removed_member_close_it(validator, refusal) -> None:
    validator.return_value = (None, None, refusal)
    assert await _recheck_open_socket(_session(live.WS_REVALIDATE_SECONDS + 1), PROJECT) == refusal


@pytest.mark.asyncio
async def test_an_outage_of_the_revocation_store_disconnects_viewers(validator) -> None:
    refusal = (1013, "Cannot verify the token right now - retry shortly")
    validator.return_value = (None, None, refusal)
    assert await _recheck_open_socket(
        _session(live.WS_REVALIDATE_SECONDS + 1), PROJECT
    ) == refusal


def test_the_socket_loop_rechecks_and_a_refresh_replaces_the_token() -> None:
    source = inspect.getsource(live)
    assert "no_longer_allowed = await _recheck_open_socket(session, project_id)" in source
    assert 'session.token = msg["token"]' in source
    assert "token=msg[\"token\"]" in source
    assert "token" not in repr(_session(0)).replace("token_exp", ""), "the token must not appear in a repr"


def test_the_sse_stream_rechecks_on_the_same_interval() -> None:
    assert stream.SSE_REVALIDATE_SECONDS == live.WS_REVALIDATE_SECONDS


@pytest.mark.asyncio
async def test_socket_buffers_pending_frames_until_authorization_is_confirmed(validator):
    started = asyncio.Event()
    allow = asyncio.Event()
    delivered = asyncio.Event()
    frames = []

    async def validate(_token, _project):
        started.set()
        await allow.wait()
        return object(), time.time() + 600, None

    class Socket:
        async def send_text(self, payload):
            frames.append(json.loads(payload))
            delivered.set()

    validator.side_effect = validate
    manager = live.ConnectionManager()
    session = _session(live.WS_REVALIDATE_SECONDS)
    socket = Socket()
    manager.register(PROJECT, socket, session=session)
    check = asyncio.create_task(_recheck_open_socket(session, PROJECT))
    message = {"type": "run_started", "sequence_id": "1-0"}
    try:
        async with asyncio.timeout(2):
            await started.wait()
            await manager.broadcast(PROJECT, message)
            assert frames == []
            allow.set()
            assert await check is None
            manager.resume_delivery(socket)
            await delivered.wait()
            assert frames == [message]
    finally:
        check.cancel()
        await asyncio.gather(check, return_exceptions=True)
        manager.disconnect(PROJECT, socket)
