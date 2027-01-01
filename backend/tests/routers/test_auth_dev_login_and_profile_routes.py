"""``POST /auth/dev-login`` (role and username are query parameters) and ``PATCH /auth/me`` through the running app."""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.core.refusal_wording import NOT_FOUND_DETAIL
from app.models.postgres import RefreshTokenRecord, User, UserRole
from tests.routers.router_app import auth, database, make_user, running_app

DEV_LOGIN = "/api/v1/auth/dev-login"
ME = "/api/v1/auth/me"


@pytest.fixture
async def sessions():
    async with database() as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "DEV_AUTO_LOGIN_ENABLED", True)
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


async def _count(sessions, model) -> int:
    async with sessions() as db:
        return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def _who(client, response) -> dict:
    assert response.status_code == 200, response.text
    return (await client.get(ME, headers={"Authorization": f"Bearer {response.json()['access_token']}"})).json()


@pytest.mark.parametrize("env,enabled", [
    ("production", True), ("staging", True), ("development", False), ("production", False),
])
async def test_outside_development_the_route_does_not_exist_and_signs_nobody_in(
    client, sessions, monkeypatch, env, enabled,
):
    await make_user(sessions, UserRole.ADMIN, email="admin@testlookup.dev", username="admin")
    monkeypatch.setattr(settings, "APP_ENV", env)
    monkeypatch.setattr(settings, "DEV_AUTO_LOGIN_ENABLED", enabled)

    for query in ("", "?role=admin", "?username=admin", "?role=no-such-role"):
        response = await client.post(DEV_LOGIN + query)
        assert response.status_code == 404 and response.json()["detail"] == NOT_FOUND_DETAIL
    assert await _count(sessions, User) == 1 and await _count(sessions, RefreshTokenRecord) == 0


async def test_the_first_sign_in_creates_the_role_account_and_the_next_one_reuses_it(client, sessions):
    first = await _who(client, await client.post(f"{DEV_LOGIN}?role=viewer"))
    second = await _who(client, await client.post(f"{DEV_LOGIN}?role=VIEWER"))
    assert first["role"] == "VIEWER" and first["id"] == second["id"]
    assert await _count(sessions, User) == 1


async def test_an_inactive_account_is_not_used_for_its_role(client, sessions):
    inactive = await make_user(sessions, UserRole.TESTER, is_active=False)
    who = await _who(client, await client.post(f"{DEV_LOGIN}?role=tester"))
    assert who["role"] == "TESTER" and who["id"] != str(inactive.id)


async def test_an_unknown_role_is_refused_and_creates_nothing(client, sessions):
    response = await client.post(f"{DEV_LOGIN}?role=superuser")
    assert response.status_code == 400 and "superuser" in response.json()["detail"]
    assert await _count(sessions, User) == 0


async def test_a_username_signs_in_as_that_development_account(client, sessions):
    lead = await make_user(sessions, UserRole.QA_LEAD, email="Lead@TestLookup.dev", username="lead")
    who = await _who(client, await client.post(f"{DEV_LOGIN}?role=viewer&username=%20lead%20"))
    assert (who["id"], who["role"]) == (str(lead.id), "QA_LEAD")


@pytest.mark.parametrize("values,expected", [
    ({"email": "real.person@example.com"}, 403),
    ({"email": "person@testlookup.dev.example.com"}, 403),
    ({"email": "person@testlookup.dev", "is_active": False}, 404),
    ({"email": "person@testlookup.dev", "mfa_enabled": True}, 403),
])
async def test_a_username_outside_the_development_accounts_gets_no_session(client, sessions, values, expected):
    await make_user(sessions, UserRole.ADMIN, username="person", **values)
    response = await client.post(f"{DEV_LOGIN}?username=person")
    assert response.status_code == expected, response.text
    assert await _count(sessions, RefreshTokenRecord) == 0


async def test_an_unknown_username_is_not_created(client, sessions):
    assert (await client.post(f"{DEV_LOGIN}?username=ghost")).status_code == 404
    assert await _count(sessions, User) == 0


async def test_an_ai_agent_account_cannot_sign_in(client, sessions):
    await make_user(
        sessions, UserRole.AGENT, username="bot", email="bot@testlookup.dev", principal_type="agent")
    assert (await client.post(f"{DEV_LOGIN}?username=bot")).status_code == 401
    assert await _count(sessions, RefreshTokenRecord) == 0


# -- PATCH /auth/me -------------------------------------------------------------


async def test_a_profile_update_changes_only_the_callers_name_and_colour(client, sessions):
    user = await make_user(sessions, UserRole.VIEWER, full_name="Before", avatar_color="#111111")
    other = await make_user(sessions, UserRole.VIEWER, full_name="Other")

    response = await client.patch(ME, headers=auth(user), json={
        "full_name": "  After  ", "role": "ADMIN", "email": "new@example.com", "username": "new", "is_active": False,
    })

    assert response.status_code == 200, response.text
    assert response.json()["full_name"] == "After" and response.json()["avatar_color"] == "#111111"
    async with sessions() as db:
        row, untouched = await db.get(User, user.id), await db.get(User, other.id)
    assert (row.full_name, row.role, row.email, row.username, row.is_active) == (
        "After", "VIEWER", user.email, user.username, True)
    assert untouched.full_name == "Other"


async def test_a_blank_name_clears_it_and_a_missing_one_keeps_it(client, sessions):
    user = await make_user(sessions, UserRole.TESTER, full_name="Kept")
    kept = await client.patch(ME, headers=auth(user), json={"avatar_color": "#222222"})
    assert (kept.json()["full_name"], kept.json()["avatar_color"]) == ("Kept", "#222222")
    cleared = await client.patch(ME, headers=auth(user), json={"full_name": "   "})
    assert (cleared.json()["full_name"], cleared.json()["avatar_color"]) == (None, "#222222")


async def test_a_profile_update_needs_a_signed_in_active_person(client, sessions):
    inactive = await make_user(sessions, UserRole.ADMIN, is_active=False, full_name="Before")
    assert (await client.patch(ME, json={"full_name": "x"})).status_code == 401
    assert (await client.patch(ME, headers=auth(inactive), json={"full_name": "x"})).status_code in (401, 403)
    too_long = await make_user(sessions, UserRole.ADMIN)
    assert (await client.patch(ME, headers=auth(too_long), json={"full_name": "x" * 256})).status_code == 422
    async with sessions() as db:
        assert (await db.get(User, inactive.id)).full_name == "Before"
