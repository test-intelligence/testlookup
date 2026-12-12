"""Signing out everywhere, or changing a password, can also revoke the person's API keys.

A session and an API key are separate credentials. Someone who thinks their
account was used by another person signs out everywhere and changes the
password, and their keys kept working: nothing offered to end those too.
"""
from __future__ import annotations

import inspect
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.models.schemas import ChangePasswordRequest
from app.routers import api_keys, auth


def test_neither_route_touches_keys_unless_asked():
    assert ChangePasswordRequest(current_password="x", new_password="Str0ng-enough-pw!").revoke_api_keys is False
    logout = inspect.signature(auth.logout).parameters["revoke_api_keys"].default
    assert logout.default is False


def _result(rows):
    return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))


def _key(**extra):
    return SimpleNamespace(id=uuid.uuid4(), key_hash=uuid.uuid4().hex, is_active=True, **extra)


async def test_every_active_key_of_the_person_is_revoked_once_with_the_keys_it_minted(monkeypatch):
    owner = SimpleNamespace(id=uuid.uuid4(), username="ada")
    first, second = _key(), _key()
    minted_by_first = _key()
    staged: list = []

    async def stage(_db, api_key, actor):
        assert actor is owner
        api_key.is_active = False
        staged.append(api_key)
        # ``second`` was minted by ``first``: the cascade revokes it before the loop reaches it.
        return [minted_by_first, second] if api_key is first else []

    monkeypatch.setattr(api_keys, "_stage_revocation", stage)
    db = SimpleNamespace(execute=AsyncMock(return_value=_result([first, second])))

    revoked = await api_keys.stage_revocation_of_every_key(db, owner)

    assert staged == [first], "a key already revoked by the cascade is not revoked again"
    assert [key.id for key in revoked] == [first.id, minted_by_first.id, second.id]
    statement = str(db.execute.call_args.args[0])
    assert "api_keys.user_id" in statement and "api_keys.is_active IS true" in statement


async def test_the_cache_is_dropped_for_every_revoked_key(monkeypatch):
    forgotten, ended = [], []

    async def forget(key_hash):
        forgotten.append(key_hash)

    async def end(key_id):
        ended.append(key_id)

    monkeypatch.setattr(api_keys, "forget_streaming_key_hash", forget)
    monkeypatch.setattr("app.services.stream_service.revoke_session_tokens_for_api_key", end)
    keys = [_key(), _key()]

    await api_keys.forget_revoked_keys(keys)

    assert forgotten == [key.key_hash for key in keys] and ended == [key.id for key in keys]


def test_both_routes_revoke_inside_the_transaction_and_drop_the_cache_after_it():
    for route, flag in ((auth.logout, "if revoke_api_keys else []"), (auth.change_password, "if payload.revoke_api_keys else []")):
        source = inspect.getsource(route)
        stage = source.index(f"await _stage_key_revocation(db, current_user) {flag}")
        commit = source.index("await db.commit()", stage)
        assert stage < commit < source.index("await _forget_revoked_keys(revoked_keys)")
    # Plain sign-out (this device only) never revokes keys.
    logout = inspect.getsource(auth.logout)
    assert logout.count("_stage_key_revocation") == 1
    assert logout.index("_stage_key_revocation") < logout.index("return None")


async def test_a_cache_that_cannot_be_reached_does_not_undo_the_sign_out(monkeypatch):
    async def down(_revoked):
        raise ConnectionError("no redis")

    monkeypatch.setattr(api_keys, "forget_revoked_keys", down)
    await auth._forget_revoked_keys([_key()])   # does not raise: the keys are already revoked
    monkeypatch.setattr(api_keys, "forget_revoked_keys", AsyncMock(side_effect=AssertionError("not called")))
    await auth._forget_revoked_keys([])


@pytest.mark.parametrize("route", [auth.logout, auth.change_password])
def test_the_count_is_written_to_the_identity_trail(route):
    assert '"api_keys_revoked"' in inspect.getsource(route)
