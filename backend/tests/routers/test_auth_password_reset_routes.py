"""Password reset links over HTTP, and which mailboxes the forgot-password service serves."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.security import verify_password
from app.models.postgres import (
    IdentityEvent,
    PasswordResetToken,
    RefreshTokenRecord,
    SSOConfiguration,
    User,
    UserRole,
)
from app.services import password_reset_service as service
from app.services.one_time_tokens import INVALID_LINK_DETAIL, hash_token
from app.core.token_revocation import RevocationUnavailable
from tests.routers.router_app import database, make_user, running_app, save

RESET = "/api/v1/auth/password/reset"
LINK = "reset-link-for-tests"
OLD, NEW = "the phrase used before 41", "the phrase used after 42"


@pytest.fixture
async def sessions():
    async with database(PasswordResetToken) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


async def _person(sessions, role=UserRole.QA_ENGINEER, **values) -> User:
    from app.core.security import get_password_hash

    return await make_user(sessions, role, hashed_password=get_password_hash(OLD), **values)


async def _link(sessions, user, raw=LINK, **values) -> PasswordResetToken:
    return await save(sessions, PasswordResetToken(**{
        "id": uuid.uuid4(), "user_id": user.id, "token_hash": hash_token(raw),
        "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5), **values,
    }))


async def _login(client, user, password):
    return await client.post("/api/v1/auth/login", data={"username": user.username, "password": password})


async def test_a_reset_changes_the_password_unlocks_and_ends_every_session(client, sessions):
    user = await _person(sessions)
    signed_in = (await _login(client, user, OLD)).json()
    bearer = {"Authorization": f"Bearer {signed_in['access_token']}"}
    assert (await client.get("/api/v1/auth/me", headers=bearer)).status_code == 200
    async with sessions() as db:
        row = await db.get(User, user.id)
        row.failed_login_attempts, row.locked_until = 4, datetime.now(timezone.utc) + timedelta(hours=1)
        row.must_change_password = True
        await db.commit()
    await _link(sessions, user)

    response = await client.post(RESET, json={"token": LINK, "new_password": NEW})

    assert response.status_code == 204, response.text
    assert (await client.get("/api/v1/auth/me", headers=bearer)).status_code == 401
    refreshed = await client.post("/api/v1/auth/refresh", json={"refresh_token": signed_in["refresh_token"]})
    assert refreshed.status_code == 401
    assert (await _login(client, user, OLD)).status_code == 401
    assert (await _login(client, user, NEW)).status_code == 200
    async with sessions() as db:
        row = await db.get(User, user.id)
        events = (await db.execute(select(IdentityEvent.event_type))).scalars().all()
    assert (row.failed_login_attempts, row.locked_until, row.must_change_password) == (0, None, False)
    assert any("reset" in str(e).lower() for e in events)


async def test_one_use_spends_the_link_and_every_other_link_of_that_person_only(client, sessions):
    user, other = await _person(sessions), await _person(sessions)
    await _link(sessions, user)
    await _link(sessions, user, raw="older-link")
    await _link(sessions, other, raw="other-persons-link")
    assert (await client.post(RESET, json={"token": LINK, "new_password": NEW})).status_code == 204

    for raw in (LINK, "older-link"):
        again = await client.post(RESET, json={"token": raw, "new_password": "yet another phrase 43"})
        assert again.status_code == 400 and again.json()["detail"] == INVALID_LINK_DETAIL

    async with sessions() as db:
        assert verify_password(NEW, (await db.get(User, user.id)).hashed_password)
    assert (await client.post(RESET, json={"token": "other-persons-link", "new_password": NEW})).status_code == 204


@pytest.mark.parametrize("state", ["expired", "used", "unknown", "deactivated"])
async def test_a_dead_link_changes_nothing(client, sessions, state):
    now = datetime.now(timezone.utc)
    user = await _person(sessions, is_active=state != "deactivated")
    await _link(sessions, user, **{
        "expired": {"expires_at": now - timedelta(seconds=1)}, "used": {"used_at": now},
        "unknown": {"token_hash": hash_token("another")}, "deactivated": {},
    }[state])

    response = await client.post(RESET, json={"token": LINK, "new_password": NEW})

    assert response.status_code == 400 and response.json()["detail"] == INVALID_LINK_DETAIL
    async with sessions() as db:
        assert verify_password(OLD, (await db.get(User, user.id)).hashed_password)


async def test_when_sessions_cannot_be_ended_the_password_and_the_link_are_untouched(client, sessions, monkeypatch):
    from app.routers import auth as routes

    user = await _person(sessions)
    link = await _link(sessions, user)
    assert (await _login(client, user, OLD)).status_code == 200

    async def _down(*_a, **_k):
        raise RevocationUnavailable("store down")

    monkeypatch.setattr(routes, "revoke_all_user_tokens", _down)
    response = await client.post(RESET, json={"token": LINK, "new_password": NEW})

    assert response.status_code == 503
    async with sessions() as db:
        assert verify_password(OLD, (await db.get(User, user.id)).hashed_password)
        assert (await db.get(PasswordResetToken, link.id)).used_at is None
        assert (await db.execute(select(RefreshTokenRecord.revoked_at))).scalars().all() == [None]


# -- the forgot-password service ------------------------------------------------


@pytest.fixture
def mail_on(monkeypatch):
    """SMTP configured, and the per-mailbox limit open unless a test closes it."""
    state = {"smtp": True, "within": True}

    async def _smtp():
        return state["smtp"]

    async def _within(_email, _ip):
        return state["within"]

    monkeypatch.setattr(service, "smtp_enabled", _smtp)
    monkeypatch.setattr(service, "_within_mailbox_limit", _within)
    return state


async def _forgot(sessions, email):
    async with sessions() as db:
        staged = await service.stage_forgot_token(db, email, "203.0.113.9")
        await db.commit()
        rows = (await db.execute(select(PasswordResetToken))).scalars().all()
    return staged, rows


async def test_a_known_mailbox_gets_a_link_that_resets_it(client, sessions, mail_on):
    user = await _person(sessions, email="Known@example.test")

    staged, rows = await _forgot(sessions, "known@EXAMPLE.test")

    raw, mailbox = staged
    assert mailbox == "Known@example.test"
    assert [(r.user_id, r.token_hash, r.issued_by_user_id) for r in rows] == [(user.id, hash_token(raw), None)]
    assert "203.0.113.9" not in str(rows[0].request_ip_hash)
    assert (await client.post(RESET, json={"token": raw, "new_password": NEW})).status_code == 204


@pytest.mark.parametrize("reason", ["smtp", "within", "unknown", "deactivated"])
async def test_a_skipped_request_stores_no_link(sessions, mail_on, reason):
    await _person(sessions, email="known@example.test", is_active=reason != "deactivated")
    if reason in mail_on:
        mail_on[reason] = False
    staged, rows = await _forgot(sessions, "nobody@example.test" if reason == "unknown" else "known@example.test")
    assert staged is None and rows == []


@pytest.mark.parametrize("role,mode,fallback,served", [
    ("QA_ENGINEER", "SSO_REQUIRED", True, False), ("ADMIN", "SSO_REQUIRED", False, False),
    ("ADMIN", "SSO_REQUIRED", True, True), ("QA_ENGINEER", "OPTIONAL", False, True),
])
async def test_required_sso_serves_only_the_admin_fallback(
    sessions, mail_on, monkeypatch, role, mode, fallback, served,
):
    monkeypatch.setattr(settings, "SSO_ENABLED", True)
    monkeypatch.setattr(settings, "SSO_ADMIN_FALLBACK_ENABLED", fallback)
    await save(sessions, SSOConfiguration(display_name="IdP", enforcement_mode=mode, is_active=True))
    await _person(sessions, email="known@example.test", role=role)

    staged, rows = await _forgot(sessions, "known@example.test")

    assert (staged is not None) is served and len(rows) == (1 if served else 0)


class _Counters:
    def __init__(self):
        self.counts, self.ttl = {}, {}

    async def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key, seconds):
        self.ttl[key] = seconds


async def test_one_address_is_limited_before_the_mailbox_is(monkeypatch):
    """A stranger's requests run out on their own; the owner, elsewhere, can still ask."""
    store = _Counters()
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: store)
    email, ceiling = "known@example.test", service.FORGOT_PER_EMAIL_PER_HOUR

    stranger = [await service._within_mailbox_limit(email, "198.51.100.1") for _ in range(ceiling + 1)]
    owner = await service._within_mailbox_limit(email.upper(), "198.51.100.2")

    assert stranger == [True] * ceiling + [False] and owner is True
    assert set(store.ttl.values()) == {3600} and set(store.ttl) == set(store.counts)


async def test_many_addresses_together_reach_the_mailbox_ceiling(monkeypatch):
    store = _Counters()
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: store)
    total = service.FORGOT_PER_EMAIL_TOTAL_PER_HOUR
    answers = [await service._within_mailbox_limit("known@example.test", f"198.51.100.{n}") for n in range(total + 1)]
    assert answers == [True] * total + [False]


async def test_no_mail_is_sent_while_the_limiter_is_down(monkeypatch):
    def _down():
        raise ConnectionError("redis down")

    monkeypatch.setattr("app.db.redis_client.get_redis", _down)
    assert await service._within_mailbox_limit("known@example.test", "198.51.100.1") is False
