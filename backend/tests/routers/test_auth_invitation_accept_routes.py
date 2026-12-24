"""``POST /auth/invitations/accept`` and ``/preview`` through the running app: what a link gives, and every refusal."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.models.postgres import AccessAuditLog, ProjectMember, SSOConfiguration, User, UserInvitation, UserRole
from app.services import mfa_service
from app.services.one_time_tokens import INVALID_LINK_DETAIL, hash_token
from tests.routers.router_app import database, make_project, make_user, running_app, save

ACCEPT = "/api/v1/auth/invitations/accept"
PREVIEW = "/api/v1/auth/invitations/preview"
LINK = "invite-link-for-tests"
PASSPHRASE = "a long phrase for this test 42"


@pytest.fixture
async def sessions():
    async with database(UserInvitation) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


async def _invite(sessions, **values) -> UserInvitation:
    return await save(sessions, UserInvitation(**{
        "id": uuid.uuid4(), "email": "Invited@example.com", "role": UserRole.QA_ENGINEER.value,
        "token_hash": hash_token(LINK), "is_used": False,
        "expires_at": datetime.now(timezone.utc) + timedelta(days=1), **values,
    }))


def _form(**values) -> dict:
    return {"token": LINK, "username": "invited.person", "password": PASSPHRASE, **values}


async def _users(sessions) -> int:
    async with sessions() as db:
        return (await db.execute(select(func.count()).select_from(User))).scalar_one()


async def _require_sso(sessions, monkeypatch, *, admin_fallback: bool) -> None:
    monkeypatch.setattr(settings, "SSO_ENABLED", True)
    monkeypatch.setattr(settings, "SSO_ADMIN_FALLBACK_ENABLED", admin_fallback)
    await save(sessions, SSOConfiguration(display_name="IdP", enforcement_mode="SSO_REQUIRED", is_active=True))


async def test_accepting_gives_the_invited_role_and_projects_and_a_working_session(client, sessions):
    live, archived = await make_project(sessions), await make_project(sessions, is_active=False)
    invitation = await _invite(sessions, additional_roles=["RELEASE_MANAGER"], project_memberships=[
        {"project_id": str(live.id), "role": "TESTER", "additional_roles": ["RELEASE_MANAGER"]},
        {"project_id": str(archived.id), "role": "QA_LEAD"},
        {"project_id": str(uuid.uuid4()), "role": "QA_LEAD"},
        {"project_id": "not-a-uuid", "role": "QA_LEAD"},
    ])

    response = await client.post(ACCEPT, json=_form(full_name="Invited Person"))

    assert response.status_code == 201, response.text
    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {response.json()['access_token']}"})
    assert me.status_code == 200, me.text
    assert (me.json()["email"], me.json()["username"], me.json()["role"]) == (
        "Invited@example.com", "invited.person", "QA_ENGINEER")
    async with sessions() as db:
        user = (await db.execute(select(User).where(User.username == "invited.person"))).scalar_one()
        members = (await db.execute(select(ProjectMember))).scalars().all()
        used = await db.get(UserInvitation, invitation.id)
        audit = (await db.execute(select(AccessAuditLog))).scalars().all()
    assert user.additional_roles == ["RELEASE_MANAGER"]
    assert [(m.user_id, m.project_id, m.role, m.additional_roles) for m in members] == [
        (user.id, live.id, "TESTER", ["RELEASE_MANAGER"])]
    assert used.is_used is True and used.used_at is not None and used.accepted_user_id == user.id
    assert [(a.project_id, a.target_user_id) for a in audit] == [(live.id, user.id)]


async def test_an_accepted_link_cannot_make_a_second_account(client, sessions):
    await _invite(sessions)
    assert (await client.post(ACCEPT, json=_form())).status_code == 201

    again = await client.post(ACCEPT, json=_form(username="someone.else"))

    assert again.status_code == 400 and again.json()["detail"] == INVALID_LINK_DETAIL
    assert await _users(sessions) == 1


@pytest.mark.parametrize("state", ["expired", "revoked", "used", "unknown"])
@pytest.mark.parametrize("path", [ACCEPT, PREVIEW])
async def test_a_dead_link_gets_one_answer_and_makes_no_account(client, sessions, state, path):
    now = datetime.now(timezone.utc)
    await _invite(sessions, **{
        "expired": {"expires_at": now - timedelta(seconds=1)}, "revoked": {"revoked_at": now},
        "used": {"is_used": True}, "unknown": {"token_hash": hash_token("another-link")},
    }[state])

    response = await client.post(path, json=_form() if path == ACCEPT else {"token": LINK})

    assert response.status_code == 400 and response.json()["detail"] == INVALID_LINK_DETAIL
    assert await _users(sessions) == 0


@pytest.mark.parametrize("taken,expected", [
    ({"email": "invited@EXAMPLE.com"}, "An account with this email already exists. Sign in instead."),
    ({"username": "invited.person"}, "That username is taken. Choose another."),
])
async def test_a_taken_email_or_username_is_refused_and_the_link_stays_usable(client, sessions, taken, expected):
    await _invite(sessions)
    await make_user(sessions, UserRole.VIEWER, **taken)

    response = await client.post(ACCEPT, json=_form())

    assert response.status_code == 409 and response.json()["detail"] == expected
    assert await _users(sessions) == 1
    assert (await client.post(PREVIEW, json={"token": LINK})).status_code == 200


async def test_the_account_gets_the_invited_address_whatever_the_form_says(client, sessions):
    await _invite(sessions)
    response = await client.post(ACCEPT, json=_form(email="other@example.com", role="ADMIN"))
    assert response.status_code == 201, response.text
    async with sessions() as db:
        user = (await db.execute(select(User))).scalar_one()
    assert (user.email, user.role) == ("Invited@example.com", "QA_ENGINEER")


@pytest.mark.parametrize("role,admin_fallback,expected", [
    ("QA_ENGINEER", True, 403), ("ADMIN", False, 403), ("ADMIN", True, 201),
])
async def test_required_sso_leaves_passwords_to_the_admin_fallback(
    client, sessions, monkeypatch, role, admin_fallback, expected,
):
    await _invite(sessions, role=role)
    await _require_sso(sessions, monkeypatch, admin_fallback=admin_fallback)

    preview = await client.post(PREVIEW, json={"token": LINK})
    response = await client.post(ACCEPT, json=_form())

    assert preview.json()["sso_required"] is (expected == 403)
    assert response.status_code == expected, response.text
    assert await _users(sessions) == (1 if expected == 201 else 0)


async def test_optional_sso_still_allows_a_password(client, sessions, monkeypatch):
    await _invite(sessions)
    monkeypatch.setattr(settings, "SSO_ENABLED", True)
    await save(sessions, SSOConfiguration(display_name="IdP", enforcement_mode="OPTIONAL", is_active=True))
    assert (await client.post(ACCEPT, json=_form())).status_code == 201


async def test_a_role_that_needs_mfa_gets_an_enrollment_token_and_no_session(client, sessions, monkeypatch):
    await _invite(sessions, role="ADMIN")

    async def _policy(_db):
        return mfa_service.MfaPolicy(require_mfa=True, required_for_role="ADMIN")

    monkeypatch.setattr(mfa_service, "load_policy", _policy)
    response = await client.post(ACCEPT, json=_form())

    assert response.status_code == 201, response.text
    body = response.json()
    assert "access_token" not in body and "refresh_token" not in body
    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['enrollment_token']}"})
    assert me.status_code == 401
    assert (await client.post(ACCEPT, json=_form(username="second"))).status_code == 400  # the link is spent


async def test_the_preview_names_the_inviter_and_the_projects(client, sessions):
    inviter = await make_user(sessions, UserRole.ADMIN, full_name="Ina Viter")
    first, second = await make_project(sessions, name="Zeta"), await make_project(sessions, name="Alpha")
    await _invite(sessions, invited_by_id=inviter.id, project_memberships=[
        {"project_id": str(p.id), "role": "TESTER"} for p in (first, second)])

    body = (await client.post(PREVIEW, json={"token": LINK})).json()

    assert body["invited_by_name"] == "Ina Viter" and body["project_names"] == ["Alpha", "Zeta"]
    assert (body["email"], body["role"], body["sso_required"]) == ("Invited@example.com", "QA_ENGINEER", False)
