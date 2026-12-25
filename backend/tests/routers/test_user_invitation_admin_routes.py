"""The administrator's side of invitations and reset links: list, invite, resend, revoke, issue."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.postgres import PasswordResetToken, SettingsAuditLog, UserInvitation, UserRole
from app.routers import users as routes
from app.services.one_time_tokens import hash_token
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

USERS = "/api/v1/users"
PREVIEW = "/api/v1/auth/invitations/preview"


@pytest.fixture
async def sessions():
    async with database(UserInvitation, PasswordResetToken) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async def _no_mail(*_a, **_k):
        return False

    monkeypatch.setattr(routes, "_email_invitation", _no_mail)
    monkeypatch.setattr(routes, "email_password_reset", _no_mail)
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def admin(sessions):
    return await make_user(sessions, UserRole.ADMIN, full_name="Ada Min")


def _row(email, **values) -> UserInvitation:
    now = datetime.now(timezone.utc)
    return UserInvitation(**{
        "id": uuid.uuid4(), "email": email, "role": "VIEWER", "token_hash": hash_token(email), "is_used": False,
        "expires_at": now + timedelta(days=1), "created_at": now, **values,
    })


async def _get(sessions, invitation_id) -> UserInvitation:
    async with sessions() as db:
        return await db.get(UserInvitation, uuid.UUID(str(invitation_id)))


async def test_the_list_shows_open_invitations_and_the_closed_ones_on_request(client, sessions, admin):
    now = datetime.now(timezone.utc)
    project = await make_project(sessions, name="Payments")
    await save(
        sessions,
        _row("open@example.com", invited_by_id=admin.id, created_at=now, additional_roles=["RELEASE_MANAGER"],
             project_memberships=[{"project_id": str(project.id), "role": "TESTER"},
                                  {"project_id": str(uuid.uuid4()), "role": "TESTER"}]),
        _row("late@example.com", expires_at=now - timedelta(days=1), created_at=now - timedelta(hours=1)),
        _row("gone@example.com", revoked_at=now, created_at=now - timedelta(hours=2)),
        _row("done@example.com", is_used=True, used_at=now, created_at=now - timedelta(hours=3)),
    )

    listed = (await client.get(f"{USERS}/invitations", headers=auth(admin))).json()
    everything = (await client.get(f"{USERS}/invitations?include_closed=true", headers=auth(admin))).json()

    assert [(i["email"], i["status"]) for i in listed] == [
        ("open@example.com", "pending"), ("late@example.com", "expired")]
    assert [i["status"] for i in everything] == ["pending", "expired", "revoked", "used"]
    first = listed[0]
    assert first["invited_by_name"] == "Ada Min" and first["additional_roles"] == ["RELEASE_MANAGER"]
    assert [(m["project_name"], m["role"]) for m in first["project_memberships"]] == [
        ("Payments", "TESTER"), (None, "TESTER")]
    assert listed[1]["invited_by_name"] is None
    assert hash_token("open@example.com") not in str(everything)


async def test_an_empty_list_is_empty(client, admin):
    assert (await client.get(f"{USERS}/invitations", headers=auth(admin))).json() == []


@pytest.mark.parametrize("role", [UserRole.QA_LEAD, UserRole.QA_ENGINEER, UserRole.TESTER, UserRole.VIEWER,
                                  UserRole.PROJECT_MANAGER], ids=lambda r: r.value)
async def test_only_an_admin_manages_invitations_and_reset_links(client, sessions, role):
    caller = await make_user(sessions, role)
    row = await save(sessions, _row("open@example.com"))
    for method, path, body in (
        ("GET", "/invitations", None), ("POST", "/invite", {"email": "a@example.com", "role": "ADMIN"}),
        ("POST", f"/invitations/{row.id}/revoke", None), ("POST", f"/invitations/{row.id}/resend", None),
        ("POST", f"/{uuid.uuid4()}/password-reset-link", None),
    ):
        assert (await client.request(method, USERS + path, headers=auth(caller), json=body)).status_code == 403, path
    kept = await _get(sessions, row.id)
    assert kept.revoked_at is None and kept.token_hash == row.token_hash


async def _invite(client, admin, email="new@example.com", **body):
    return await client.post(f"{USERS}/invite", headers=auth(admin), json={"email": email, "role": "TESTER", **body})


def _raw(link: str) -> str:
    return link.split("#", 1)[1].split("=", 1)[-1]


async def test_resending_replaces_the_link_and_revoking_ends_it(client, sessions, admin):
    created = await _invite(client, admin)
    assert created.status_code == 201, created.text
    first, base = _raw(created.json()["invitation_link"]), f"{USERS}/invitations/{created.json()['id']}"
    assert (await client.post(PREVIEW, json={"token": first})).status_code == 200

    second = _raw((await client.post(f"{base}/resend", headers=auth(admin))).json()["invitation_link"])
    assert (await client.post(PREVIEW, json={"token": first})).status_code == 400
    assert (await client.post(PREVIEW, json={"token": second})).status_code == 200

    revoked = await client.post(f"{base}/revoke", headers=auth(admin))
    assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"
    assert (await client.post(PREVIEW, json={"token": second})).status_code == 400
    at = (await _get(sessions, created.json()["id"])).revoked_at
    assert (await client.post(f"{base}/revoke", headers=auth(admin))).status_code == 200  # idempotent
    assert (await _get(sessions, created.json()["id"])).revoked_at == at
    assert (await client.post(f"{base}/resend", headers=auth(admin))).status_code == 409


async def test_a_used_invitation_can_be_neither_resent_nor_revoked(client, sessions, admin):
    row = await save(sessions, _row("done@example.com", is_used=True))
    for action in ("resend", "revoke"):
        response = await client.post(f"{USERS}/invitations/{row.id}/{action}", headers=auth(admin))
        assert response.status_code == 409 and "accepted" in response.json()["detail"]
        missing = await client.post(f"{USERS}/invitations/{uuid.uuid4()}/{action}", headers=auth(admin))
        assert missing.status_code == 404


async def test_an_expired_invitation_can_be_resent(client, sessions, admin):
    row = await save(sessions, _row("late@example.com", expires_at=datetime.now(timezone.utc) - timedelta(days=9)))
    sent = await client.post(f"{USERS}/invitations/{row.id}/resend", headers=auth(admin))
    assert sent.status_code == 200, sent.text
    assert (await client.post(PREVIEW, json={"token": _raw(sent.json()["invitation_link"])})).status_code == 200


async def test_who_cannot_be_invited(client, sessions, admin):
    await make_user(sessions, UserRole.VIEWER, email="Taken@example.com")
    assert (await _invite(client, admin, "taken@EXAMPLE.com")).status_code == 409
    assert (await _invite(client, admin)).status_code == 201
    assert (await _invite(client, admin, "NEW@example.com")).status_code == 409
    assert (await _invite(client, admin, "bot@example.com", role="AGENT")).status_code == 400
    unknown = await _invite(client, admin, "other@example.com", project_memberships=[
        {"project_id": str(uuid.uuid4()), "role": "TESTER"}])
    assert unknown.status_code == 404
    async with sessions() as db:
        assert (await db.execute(select(UserInvitation.email))).scalars().all() == ["new@example.com"]


async def test_an_issued_reset_link_works_once_for_that_person_and_is_audited_without_it(client, sessions, admin):
    user = await make_user(sessions, UserRole.VIEWER)
    issued = [await client.post(f"{USERS}/{user.id}/password-reset-link", headers=auth(admin)) for _ in range(2)]
    assert [r.status_code for r in issued] == [201, 201]
    older, newer = (_raw(r.json()["link"]) for r in issued)

    codes = [
        (await client.post("/api/v1/auth/password/reset", json={"token": t, "new_password": "a fresh phrase 51"}))
        .status_code for t in (older, newer, newer)]

    assert codes == [400, 204, 400]
    async with sessions() as db:
        audit = (await db.execute(select(SettingsAuditLog))).scalars().all()
        links = (await db.execute(select(PasswordResetToken))).scalars().all()
    assert {(a.setting_key, a.actor_id) for a in audit} == {(f"user:{user.id}", admin.id)}
    assert {(link.user_id, link.issued_by_user_id) for link in links} == {(user.id, admin.id)}
    assert not any(newer in str(vars(a)) for a in audit)


@pytest.mark.parametrize("values,expected", [
    ({"is_active": False}, 409), ({"principal_type": "agent"}, 409),
    ({"erased_at": datetime(2026, 1, 1, tzinfo=timezone.utc)}, 409),
])
async def test_accounts_that_get_no_reset_link(client, sessions, admin, values, expected):
    user = await make_user(sessions, UserRole.VIEWER, **values)
    for target, code in ((user.id, expected), (admin.id, 400), (uuid.uuid4(), 404)):
        response = await client.post(f"{USERS}/{target}/password-reset-link", headers=auth(admin))
        assert response.status_code == code, response.text
    async with sessions() as db:
        assert (await db.execute(select(PasswordResetToken))).scalars().all() == []
