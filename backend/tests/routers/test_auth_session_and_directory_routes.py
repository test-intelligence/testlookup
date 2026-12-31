"""``/api/v1/auth``: forgotten passwords, who may sign in, how sessions end, the people picker and dismissed prompts."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.security import get_password_hash, hash_token, verify_password
from app.core.token_revocation import RevocationUnavailable
from app.models.postgres import (
    ApiKey,
    IdentityEvent,
    PasswordResetToken,
    ProjectMember,
    RefreshTokenRecord,
    SSOConfiguration,
    User,
    UserRole,
    UserUIDismissal,
)
from app.services import password_reset_service
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

AUTH = "/api/v1/auth"
OLD, NEW = "the phrase used before 41", "the phrase used after 42"


@pytest.fixture
async def sessions():
    async with database(PasswordResetToken, UserUIDismissal) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
def revocation_down(monkeypatch):
    """Neither the per-user cutoff nor one token's denylist entry can be written."""
    async def _down(*_a, **_k):
        raise RevocationUnavailable("store down")

    monkeypatch.setattr("app.routers.auth.revoke_all_user_tokens", _down)
    monkeypatch.setattr("app.routers.auth.revoke_jti", _down)


async def _person(sessions, role=UserRole.QA_ENGINEER, *projects, **values) -> User:
    return await make_user(sessions, role, *projects, hashed_password=get_password_hash(OLD), **values)


async def _login(client, user, password=OLD):
    return await client.post(f"{AUTH}/login", data={"username": user.username, "password": password})


async def _signed_in(client, user) -> tuple[dict, str]:
    body = (await _login(client, user)).json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["refresh_token"]


async def _all(sessions, column):
    async with sessions() as db:
        return (await db.execute(select(column))).scalars().all()


async def _refresh(client, token):
    return await client.post(f"{AUTH}/refresh", json={"refresh_token": token})


# -- forgotten passwords ---------------------------------------------------------


@pytest.fixture
def mailbox(monkeypatch):
    """A working relay and an open per-mailbox limit; ``sent`` holds every mail."""
    sent: list[tuple[str, str, str]] = []

    async def _yes(*_a):
        return True

    async def _send(to_email, _subject, html_body, text_body):
        sent.append((to_email, html_body, text_body))
        return True

    monkeypatch.setattr(password_reset_service, "smtp_enabled", _yes)
    monkeypatch.setattr(password_reset_service, "_within_mailbox_limit", _yes)
    monkeypatch.setattr(password_reset_service, "send_link_email", _send)
    return sent


async def _forgot(client, email):
    return await client.post(f"{AUTH}/password/forgot", json={"email": email})


async def test_a_forgotten_password_mails_the_owner_a_link_that_sets_a_new_one(client, sessions, mailbox):
    user = await _person(sessions, email="owner@example.com")

    assert (await _forgot(client, "OWNER@example.com")).status_code == 202

    [(to_email, html_body, text_body)] = mailbox
    link = re.search(r"https?://\S+", text_body).group(0)
    assert to_email == "owner@example.com" and link.startswith(f"{settings.public_base_url}/reset-password/confirm#token=")
    assert link in html_body and "you did not ask" in text_body
    raw = link.partition("#token=")[2]
    assert (await client.post(f"{AUTH}/password/reset", json={"token": raw, "new_password": NEW})).status_code == 204
    assert (await _login(client, user, NEW)).status_code == 200


async def test_the_answer_never_says_whether_the_mailbox_has_an_account(client, sessions, mailbox, monkeypatch):
    await _person(sessions, email="owner@example.com")
    await _person(sessions, email="left@example.com", is_active=False)

    async def _broken(*_a, **_k):
        raise RuntimeError("relay password rejected for owner@example.com")

    answers = [await _forgot(client, address) for address in ("owner@example.com", "left@example.com", "no@example.com")]
    assert [to for to, _html, _text in mailbox] == ["owner@example.com"]
    monkeypatch.setattr(password_reset_service, "send_link_email", _broken)  # after the token is stored
    answers.append(await _forgot(client, "owner@example.com"))
    monkeypatch.setattr(password_reset_service, "stage_forgot_token", _broken)  # before anything is
    answers.append(await _forgot(client, "owner@example.com"))

    assert {(a.status_code, a.text) for a in answers} == {(202, answers[0].text)}
    assert answers[0].json() == {"detail": password_reset_service.FORGOT_ACCEPTED_DETAIL}


# -- who may sign in with a password ----------------------------------------------


async def test_a_disabled_account_is_named_only_to_someone_who_knows_its_password(client, sessions):
    user = await _person(sessions, is_active=False)

    known, guessed = await _login(client, user), await _login(client, user, "some other phrase 43")

    assert (known.status_code, known.json()["detail"]) == (
        403, "This account has been deactivated. Ask an administrator to turn it back on.",
    )
    assert (guessed.status_code, guessed.json()["detail"]) == (401, "Incorrect username or password")
    assert await _all(sessions, RefreshTokenRecord.id) == []


@pytest.mark.parametrize("role,mode,fallback,expected", [
    ("QA_ENGINEER", "SSO_REQUIRED", True, 403), ("ADMIN", "SSO_REQUIRED", False, 403),
    ("ADMIN", "SSO_REQUIRED", True, 200), ("QA_ENGINEER", "OPTIONAL", False, 200),
])
async def test_required_sso_leaves_password_sign_in_to_the_admin_fallback(
    client, sessions, monkeypatch, role, mode, fallback, expected,
):
    user = await _person(sessions, role)
    monkeypatch.setattr(settings, "SSO_ENABLED", True)
    monkeypatch.setattr(settings, "SSO_ADMIN_FALLBACK_ENABLED", fallback)
    await save(sessions, SSOConfiguration(display_name="IdP", enforcement_mode=mode, is_active=True))

    response = await _login(client, user)

    assert response.status_code == expected, response.text
    assert len(await _all(sessions, RefreshTokenRecord.id)) == (1 if expected == 200 else 0)
    if expected == 403:
        assert "SSO is required" in response.json()["detail"]
    events = [str(e) for e in await _all(sessions, IdentityEvent.event_type)]
    assert any("ADMIN_FALLBACK_LOGIN" in e for e in events) is (role == "ADMIN" and expected == 200)


# -- a forced first password --------------------------------------------------------


async def _first_reset(client, headers, password=NEW, confirm=NEW):
    return await client.post(
        f"{AUTH}/first-time-reset", headers=headers, json={"new_password": password, "confirm_password": confirm})


async def test_the_first_password_must_be_typed_the_same_twice(client, sessions):
    user = await _person(sessions, must_change_password=True)

    response = await _first_reset(client, auth(user), confirm="a different phrase 44")

    assert response.status_code == 400 and response.json()["detail"] == "Passwords do not match"
    async with sessions() as db:
        row = await db.get(User, user.id)
    assert row.must_change_password is True and verify_password(OLD, row.hashed_password)
    assert (await _first_reset(client, auth(user))).status_code == 204
    assert (await _login(client, user, NEW)).json()["must_change_password"] is False


@pytest.mark.parametrize("path,body", [
    ("first-time-reset", {"new_password": NEW, "confirm_password": NEW}),
    ("change-password", {"current_password": OLD, "new_password": NEW}),
])
async def test_when_old_sessions_cannot_be_ended_the_password_stays(client, sessions, revocation_down, path, body):
    """A new password that left a thief's session alive would be worse than a retry."""
    user = await _person(sessions, must_change_password=path == "first-time-reset")
    headers, _refresh_token = await _signed_in(client, user)

    response = await client.post(f"{AUTH}/{path}", headers=headers, json=body)

    assert response.status_code == 503 and "not applied" in response.json()["detail"]
    async with sessions() as db:
        row = await db.get(User, user.id)
    assert verify_password(OLD, row.hashed_password) and row.must_change_password is (path == "first-time-reset")
    assert await _all(sessions, RefreshTokenRecord.revoked_at) == [None]
    assert not any("PASSWORD" in str(e) for e in await _all(sessions, IdentityEvent.event_type))


# -- refreshing a session -------------------------------------------------------------


def _signed_again(token, **claims):
    """The same refresh token, correctly signed, with some claims changed; ``None`` removes a claim."""
    payload = {**jwt.decode(token, options={"verify_signature": False}), **claims}
    return jwt.encode({k: v for k, v in payload.items() if v is not None}, settings.JWT_SECRET_KEY,
                      algorithm=settings.JWT_ALGORITHM)


@pytest.mark.parametrize("claims", [
    {"sub": None}, {"jti": None}, {"sub": "not-a-uuid"}, {"auth_assurance": "hardware-key"}, {"type": "access"},
])
async def test_a_refresh_token_with_unusable_claims_is_refused_and_does_not_end_the_session(client, sessions, claims):
    user = await _person(sessions)
    _headers, token = await _signed_in(client, user)

    response = await _refresh(client, _signed_again(token, **claims))

    assert response.status_code == 401 and response.json()["detail"] == "Invalid or expired refresh token"
    assert await _all(sessions, RefreshTokenRecord.revoked_at) == [None]
    assert (await _refresh(client, _signed_again(token))).status_code == 200


@pytest.mark.parametrize("gone", ["deactivated", "agent", "deleted"])
async def test_an_account_that_can_no_longer_sign_in_cannot_refresh(client, sessions, gone):
    user = await _person(sessions)
    _headers, refresh_token = await _signed_in(client, user)
    async with sessions() as db:
        row = await db.get(User, user.id)
        if gone == "deleted":
            await db.delete(row)
        elif gone == "agent":
            row.principal_type = "agent"
        else:
            row.is_active = False
        await db.commit()

    assert (await _refresh(client, refresh_token)).status_code == 401
    assert len(await _all(sessions, RefreshTokenRecord.id)) == 1


async def test_a_stolen_refresh_token_ends_the_family_even_when_access_tokens_cannot_be(
    client, sessions, monkeypatch, request,
):
    user = await _person(sessions)
    _headers, first = await _signed_in(client, user)
    second = (await _refresh(client, first)).json()["refresh_token"]
    request.getfixturevalue("revocation_down")

    assert (await _refresh(client, first)).status_code == 401  # the replay

    assert None not in await _all(sessions, RefreshTokenRecord.revoked_at)
    assert (await _refresh(client, second)).status_code == 401


# -- signing out ---------------------------------------------------------------------------


@pytest.mark.parametrize("query,words", [("", "logout was not applied"), ("?all=true", "you were not signed out")])
async def test_a_sign_out_that_cannot_be_recorded_says_so_and_ends_nothing(
    client, sessions, revocation_down, query, words,
):
    user = await _person(sessions)
    headers, refresh_token = await _signed_in(client, user)

    response = await client.post(f"{AUTH}/logout{query}", headers=headers)

    assert response.status_code == 503 and words in response.json()["detail"]
    assert await _all(sessions, RefreshTokenRecord.revoked_at) == [None]
    assert (await client.get(f"{AUTH}/me", headers=headers)).status_code == 200
    assert (await _refresh(client, refresh_token)).status_code == 200
    assert not any("LOGOUT" in str(e) for e in await _all(sessions, IdentityEvent.event_type))


# -- the people picker ------------------------------------------------------------------------


async def _picked(client, headers, query="") -> list[str]:
    response = await client.get(f"{AUTH}/users{query}", headers=headers)
    assert response.status_code == 200, response.text
    return [row["username"] for row in response.json()]


@pytest.fixture
async def people(sessions):
    """``me`` shares ``here`` with ann; ben is elsewhere; cleo shares only an archived project."""
    here, elsewhere = await make_project(sessions), await make_project(sessions)
    archived = await make_project(sessions, is_active=False)
    async def add(name, role, *projects, **values):
        return await make_user(sessions, role, *projects, username=name, full_name=name, **values)

    return {
        "me": await add("me", UserRole.VIEWER, here, archived), "ann": await add("ann", UserRole.QA_LEAD, here),
        "ben": await add("ben", UserRole.QA_LEAD, elsewhere), "cleo": await add("cleo", UserRole.VIEWER, archived),
        "gone": await add("gone", UserRole.VIEWER, here, is_active=False),
        "admin": await add("admin", UserRole.ADMIN), "here": here,
    }


async def test_the_picker_lists_colleagues_and_never_another_teams_people(client, people):
    assert await _picked(client, auth(people["me"])) == ["ann", "me"]
    assert await _picked(client, auth(people["ben"])) == ["ben"]
    assert await _picked(client, auth(people["cleo"])) == ["cleo"]
    assert await _picked(client, auth(people["admin"])) == ["admin", "ann", "ben", "cleo", "me"]
    assert await _picked(client, auth(people["admin"]), "?limit=2") == ["admin", "ann"]


async def test_a_project_key_sees_its_projects_members_and_not_its_owner(client, sessions, people):
    await save(sessions, ApiKey(
        id=uuid.uuid4(), user_id=people["admin"].id, name="ci", key_hash=hash_token("key-for-tests"), key_hint="qai_…",
        scopes=[], is_active=True, project_id=people["here"].id, created_at=datetime.now(timezone.utc),
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    ))
    assert await _picked(client, {"X-API-Key": "key-for-tests"}) == ["ann", "me"]
    async with sessions() as db:
        assert (await db.execute(select(ProjectMember.id).where(ProjectMember.user_id == people["admin"].id))).all() == []


# -- dismissed prompts ---------------------------------------------------------------------------


async def test_a_dismissed_prompt_stays_dismissed_for_that_person_only(client, sessions):
    me, other = await make_user(sessions, UserRole.VIEWER), await make_user(sessions, UserRole.VIEWER)
    url, body = f"{AUTH}/me/dismissals", {"dismissal_key": "retention_activation_nudge"}
    assert (await client.get(url, headers=auth(me))).json() == {"dismissed": []}

    for _twice in range(2):
        response = await client.post(url, headers=auth(me), json=body)
        assert (response.status_code, response.json()) == (201, {"dismissed": ["retention_activation_nudge"]})

    assert (await client.get(url, headers=auth(me))).json() == {"dismissed": ["retention_activation_nudge"]}
    assert (await client.get(url, headers=auth(other))).json() == {"dismissed": []}
    assert await _all(sessions, UserUIDismissal.user_id) == [me.id]


async def test_an_unknown_prompt_is_refused_and_not_stored(client, sessions):
    me = await make_user(sessions, UserRole.VIEWER)
    response = await client.post(f"{AUTH}/me/dismissals", headers=auth(me), json={"dismissal_key": "retention_nudge"})
    assert response.status_code == 422 and "retention_activation_nudge" in response.json()["detail"]
    assert await _all(sessions, UserUIDismissal.id) == []
