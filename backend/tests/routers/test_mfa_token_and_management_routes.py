"""``/api/v1/auth/mfa``: which tokens and accounts it accepts, and what an unfinished or refused step leaves behind."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pyotp
import pytest
from sqlalchemy import func, select

from app.core import token_revocation
from app.core.config import settings
from app.core.security import (
    MFA_CHALLENGE_TOKEN_TYPE,
    MFA_ENROLLMENT_TOKEN_TYPE,
    create_mfa_token,
    get_password_hash,
)
from app.models.postgres import MfaRecoveryCode, RefreshTokenRecord, SecretRef, User, UserRole
from app.routers import mfa as routes
from app.services import mfa_service, secret_service
from tests.routers.router_app import auth, database, make_user, running_app

MFA = "/api/v1/auth/mfa"
PASSWORD = "correct-horse-battery"


@pytest.fixture(autouse=True)
def _seeds_are_encrypted(monkeypatch):
    monkeypatch.setattr(settings, "APP_SECRET_KEY", "unit-test-secret-key-0123456789")
    monkeypatch.setattr(settings, "APP_SECRET_KEY_PREVIOUS", None)
    secret_service.reset_fernet_cache()
    yield
    secret_service.reset_fernet_cache()


@pytest.fixture
async def sessions():
    async with database() as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def person(sessions):
    return await make_user(sessions, UserRole.TESTER, hashed_password=get_password_hash(PASSWORD))


def _code(seed, steps=0) -> str:
    return pyotp.TOTP(seed).at(datetime.now(timezone.utc) + timedelta(seconds=30 * steps))


async def _enroll(sessions, person) -> str:
    """The seed of a confirmed authenticator; the current code is still unused."""
    async with sessions() as db:
        user = await db.get(User, person.id)
        seed, _uri = await mfa_service.start_enrollment(db, user)
        assert await mfa_service.confirm_enrollment(db, user, _code(seed, -1))
        await db.commit()
    return seed


async def _state(sessions, person):
    """Is it on, how many recovery codes are stored, and how many sessions are open?"""
    async with sessions() as db:
        counts = [(await db.execute(select(func.count()).select_from(model))).scalar_one()
                  for model in (MfaRecoveryCode, RefreshTokenRecord)]
        return (await db.get(User, person.id)).mfa_enabled, *counts


def _token(person, kind=MFA_CHALLENGE_TOKEN_TYPE) -> str:
    return create_mfa_token(person.id, kind)[0]


async def _verify(client, token, **factor):
    return await client.post(f"{MFA}/verify", json={"challenge_token": token, **factor})


def _down(*_args, **_kwargs):
    raise token_revocation.RevocationUnavailable("the store is down")


# -- signing in with a second factor ----------------------------------------------


async def test_the_right_code_signs_in_only_a_usable_account(client, sessions, person):
    seed = await _enroll(sessions, person)

    async def _set(**values):
        async with sessions() as db:
            user = await db.get(User, person.id)
            for name, value in values.items():
                setattr(user, name, value)
            await db.commit()

    claims = jwt.decode(_token(person), settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM],
                        options={"verify_iss": False})
    unnumbered = jwt.encode({k: v for k, v in claims.items() if k != "jti"}, settings.JWT_SECRET_KEY,
                            algorithm=settings.JWT_ALGORITHM)
    nobody = create_mfa_token("ana", MFA_CHALLENGE_TOKEN_TYPE)[0]
    unknown = create_mfa_token(uuid.uuid4(), MFA_CHALLENGE_TOKEN_TYPE)[0]
    for token in (unnumbered, nobody, unknown):
        assert (await _verify(client, token, code=_code(seed))).status_code == 401
    for unusable, usable in (({"is_active": False}, {"is_active": True}),
                             ({"principal_type": "agent"}, {"principal_type": "human"}),
                             ({"mfa_enabled": False}, {"mfa_enabled": True})):
        await _set(**unusable)
        assert (await _verify(client, _token(person), code=_code(seed))).status_code == 401, unusable
        await _set(**usable)
    assert (await _verify(client, _token(person))).status_code == 400  # neither a code nor a recovery code
    assert (await _state(sessions, person))[2] == 0
    signed_in = await _verify(client, _token(person), code=_code(seed))
    assert signed_in.status_code == 200, signed_in.text
    assert (await _state(sessions, person))[2] == 1


@pytest.mark.parametrize("unavailable", ["is_jti_revoked", "is_token_before_cutoff"])
async def test_a_challenge_that_cannot_be_checked_is_not_used_up(client, sessions, person, monkeypatch, unavailable):
    seed, challenge = await _enroll(sessions, person), _token(person)
    code = _code(seed)
    with monkeypatch.context() as patch:
        patch.setattr(routes, unavailable, _down)
        refused = await _verify(client, challenge, code=code)
    assert (refused.status_code, refused.headers["Retry-After"]) == (503, "5")
    assert "server-side problem" in refused.json()["detail"]
    assert (await _verify(client, challenge, code=code)).status_code == 200


async def test_a_challenge_that_could_be_used_twice_hands_out_no_session(client, sessions, person, monkeypatch):
    seed = await _enroll(sessions, person)
    monkeypatch.setattr(routes, "revoke_jti", _down)
    refused = await _verify(client, _token(person), code=_code(seed))
    assert (refused.status_code, "access_token" in refused.json()) == (503, False)


# -- turning it on ----------------------------------------------------------------


async def test_an_enrollment_that_cannot_be_finished_changes_nothing(client, sessions, person, monkeypatch):
    token = _token(person, MFA_ENROLLMENT_TOKEN_TYPE)
    started = await client.post(f"{MFA}/enroll/start", json={"enrollment_token": token})
    assert started.status_code == 200, started.text
    confirm = {"enrollment_token": token, "code": _code(started.json()["secret"])}
    for unavailable in ("revoke_all_user_tokens", "revoke_jti"):
        with monkeypatch.context() as patch:
            patch.setattr(routes, unavailable, _down)
            assert (await client.post(f"{MFA}/enroll/confirm", json=confirm)).status_code == 503
        assert await _state(sessions, person) == (False, 0, 0), unavailable

    # The same code and token are still good.
    enabled = await client.post(f"{MFA}/enroll/confirm", json=confirm)
    assert enabled.status_code == 200, enabled.text
    assert await _state(sessions, person) == (True, len(enabled.json()["recovery_codes"]), 1)
    assert (await client.post(f"{MFA}/enroll/confirm", json=confirm)).status_code == 401


async def test_only_a_signed_in_person_starts_without_a_token(client, sessions, person, monkeypatch):
    gone = await make_user(sessions, UserRole.TESTER, is_active=False)
    for headers in ({}, {"Authorization": "Bearer nonsense"}, {"Authorization": "Basic abc"}, auth(gone)):
        refused = await client.post(f"{MFA}/enroll/start", headers=headers, json={"password": PASSWORD})
        assert (refused.status_code, refused.json()["detail"].split(",")[0]) == (401, "Sign in first"), headers
    monkeypatch.setattr(token_revocation, "is_jti_revoked", _down)
    unknown = await client.post(f"{MFA}/enroll/start", headers=auth(person), json={"password": PASSWORD})
    assert unknown.status_code == 503
    async with sessions() as db:
        assert (await db.execute(select(SecretRef))).first() is None


async def test_an_account_that_has_it_keeps_its_codes(client, sessions, person):
    await _enroll(sessions, person)
    before = await _state(sessions, person)
    for step, body in (("start", {"password": PASSWORD}), ("confirm", {"code": "000000"})):
        refused = await client.post(f"{MFA}/enroll/{step}", headers=auth(person), json=body)
        assert (refused.status_code, "already enabled" in refused.json()["detail"]) == (409, True)
    assert await _state(sessions, person) == before


# -- turning it off, and new recovery codes ---------------------------------------


@pytest.mark.parametrize("action", ["disable", "recovery-codes"])
async def test_a_change_needs_a_second_factor_that_can_be_read(client, sessions, person, action):
    async def ask(code):
        return await client.post(f"{MFA}/{action}", headers=auth(person), json={"password": PASSWORD, "code": code})

    off = await ask("000000")
    assert (off.status_code, off.json()["detail"]) == (409, "MFA is not enabled for this account.")
    seed = await _enroll(sessions, person)
    before = await _state(sessions, person)
    async with sessions() as db:
        (await db.execute(select(SecretRef))).scalar_one().encrypted_value = "unreadable"
        await db.commit()
    assert (await ask(_code(seed))).status_code == 503
    assert await _state(sessions, person) == before
