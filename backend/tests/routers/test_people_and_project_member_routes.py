"""``/api/v1/users`` and project members: finding people, switching an account off, and who joins a project."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core import token_revocation
from app.core.security import hash_token
from app.models.postgres import (
    AccessAuditLog,
    ApiKey,
    ProjectActivityEvent,
    ProjectMember,
    User,
    UserInvitation,
    UserRole,
)
from app.routers import users as routes
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

USERS = "/api/v1/users"


@pytest.fixture
async def sessions():
    async with database(UserInvitation) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def admin(sessions):
    return await make_user(sessions, UserRole.ADMIN, username="root", full_name="Zoe Root")


@pytest.fixture
async def project(sessions):
    return await make_project(sessions, name="Checkout")


async def _rows(sessions, model):
    async with sessions() as db:
        return list((await db.execute(select(model))).scalars())


async def _stored(sessions, user) -> User:
    async with sessions() as db:
        return await db.get(User, user.id)


async def test_the_directory_is_searched_by_name_address_role_and_state(client, sessions, admin):
    await make_user(sessions, UserRole.QA_LEAD, username="ana", full_name="Ana Smith")
    await make_user(sessions, UserRole.VIEWER, username="bob_1", full_name="Bob One", is_active=False)
    await make_user(sessions, UserRole.VIEWER, username="bobx1", full_name="Bob Two", email="two@shop.test")

    async def find(**asked):
        answer = await client.get(USERS, headers=auth(admin), params=asked)
        assert answer.status_code == 200, answer.text
        return [person["username"] for person in answer.json()], int(answer.headers["X-Total-Count"])

    assert await find() == (["ana", "bob_1", "bobx1", "root"], 4)
    assert await find(q=" SMITH ") == (["ana"], 1)
    assert await find(q="@shop") == (["bobx1"], 1)
    # What is typed is text, not a pattern.
    assert await find(q="bob_") == (["bob_1"], 1)
    assert await find(q="%") == ([], 0)
    assert await find(role="VIEWER") == (["bob_1", "bobx1"], 2)
    assert await find(role="VIEWER", is_active=True) == (["bobx1"], 1)
    assert await find(is_active=False) == (["bob_1"], 1)
    assert await find(page=2, page_size=3) == (["root"], 4)


async def test_an_account_that_is_switched_off_keeps_no_key_when_it_comes_back(client, sessions, admin):
    person = await make_user(sessions, UserRole.QA_LEAD)
    await make_user(sessions, UserRole.ADMIN)
    await save(sessions, ApiKey(
        id=uuid.uuid4(), user_id=person.id, name="ci", key_hash=hash_token("ci"), key_hint="qai_xxxx...", scopes=[],
        is_active=True))

    async def switch(caller, target, active):
        return await client.patch(f"{USERS}/{target}/status", headers=auth(caller), json={"is_active": active})

    for caller, target, status in ((person, admin.id, 403), (admin, admin.id, 400), (admin, uuid.uuid4(), 404)):
        assert (await switch(caller, target, False)).status_code == status
    assert (await _stored(sessions, admin)).is_active and await _rows(sessions, AccessAuditLog) == []

    assert (await switch(admin, person.id, False)).json()["is_active"] is False
    assert (await client.get("/api/v1/auth/me", headers=auth(person))).status_code == 403
    assert (await switch(admin, person.id, True)).json()["is_active"] is True
    assert (await client.get("/api/v1/auth/me", headers={"X-API-Key": "ci"})).status_code == 401
    assert [(row.action, row.after_value) for row in await _rows(sessions, AccessAuditLog)] == [
        ("status_changed", {"is_active": False}), ("status_changed", {"is_active": True})]


async def test_no_session_ends_when_issued_tokens_cannot_be_cut_off(client, sessions, admin, monkeypatch):
    person = await make_user(sessions, UserRole.TESTER)

    async def _down(*_args, **_kwargs):
        raise token_revocation.RevocationUnavailable("the store is down")

    monkeypatch.setattr(token_revocation, "revoke_all_user_tokens", _down)
    for asked in ({}, {"include_api_keys": True}):
        refused = await client.post(f"{USERS}/{person.id}/revoke-sessions", headers=auth(admin), json=asked)
        assert (refused.status_code, "no session was ended" in refused.json()["detail"]) == (503, True)
    assert await _rows(sessions, AccessAuditLog) == []


async def test_a_refused_profile_change_keeps_every_field(client, sessions, admin):
    person = await make_user(sessions, UserRole.TESTER, username="ana", email="ana@example.com")
    await make_user(sessions, UserRole.TESTER, username="bob")
    wanted = {"email": "new@example.com", "full_name": "Ana", "username": "bob"}
    taken = await client.patch(f"{USERS}/{person.id}", headers=auth(admin), json=wanted)
    assert (taken.status_code, taken.json()["detail"]) == (409, "Username already in use")
    own = await client.patch(f"{USERS}/{admin.id}", headers=auth(admin), json={"full_name": "Me", "is_active": False})
    assert (own.status_code, own.json()["detail"]) == (400, "Cannot deactivate your own account")
    unknown = await client.patch(f"{USERS}/{uuid.uuid4()}", headers=auth(admin), json={"full_name": "Me"})
    assert unknown.status_code == 404
    kept = await _stored(sessions, person)
    assert (kept.username, kept.email, kept.full_name) == ("ana", "ana@example.com", person.full_name)
    kept = await _stored(sessions, admin)
    assert (kept.full_name, kept.is_active) == ("Zoe Root", True)
    assert await _rows(sessions, AccessAuditLog) == []


async def test_an_invitation_to_a_project_is_in_that_projects_log(client, sessions, admin, project, monkeypatch):
    async def _no_mail(*_args, **_kwargs):
        return False

    monkeypatch.setattr(routes, "_email_invitation", _no_mail)
    closed = await make_project(sessions, name="Closed", is_active=False)

    async def invite(email, *memberships):
        return await client.post(f"{USERS}/invite", headers=auth(admin), json={
            "email": email, "role": "VIEWER",
            "project_memberships": [{"project_id": str(p), "role": "TESTER"} for p in memberships]})

    for unusable in (closed.id, uuid.uuid4()):
        assert (await invite("late@example.com", project.id, unusable)).status_code == 404
    assert await _rows(sessions, UserInvitation) == await _rows(sessions, ProjectActivityEvent) == []

    invited = await invite("ana@example.com", project.id, project.id)
    assert invited.status_code == 201, invited.text
    [entry] = await _rows(sessions, ProjectActivityEvent)
    assert (entry.event_type, entry.project_id, entry.entity_label, entry.context["role"]) == (
        "invitation.sent", project.id, "ana@example.com", "TESTER")


# -- project members --------------------------------------------------------------


async def _member(sessions, project, user):
    async with sessions() as db:
        return (await db.execute(select(ProjectMember.role).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == user.id))).scalar_one_or_none()


async def test_a_lead_adds_people_to_their_own_project_once(client, sessions, project):
    lead = await make_user(sessions, UserRole.QA_LEAD, project, full_name="Lea")
    person = await make_user(sessions, UserRole.TESTER, full_name="Ana")
    engineer = await make_user(sessions, UserRole.QA_ENGINEER, project, full_name="Eve")
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    path = f"/api/v1/projects/{project.id}/members"

    async def add(caller, user_id, role="TESTER"):
        return await client.post(path, headers=auth(caller), json={"user_id": str(user_id), "role": role})

    for caller, user_id, role, status in (
            (engineer, person.id, "TESTER", 403), (outsider, person.id, "TESTER", 403),
            (lead, person.id, "ADMIN", 403), (lead, uuid.uuid4(), "TESTER", 404)):
        assert (await add(caller, user_id, role)).status_code == status, (caller.role, role)
    assert await _member(sessions, project, person) is None

    added = await add(lead, person.id)
    assert (added.status_code, added.json()["role"]) == (201, "TESTER"), added.text
    again = await add(lead, person.id, "QA_ENGINEER")
    assert (again.status_code, again.json()["detail"]) == (409, "User is already a member of this project")
    assert await _member(sessions, project, person) == "TESTER"
    listed = (await client.get(path, headers=auth(engineer))).json()
    assert [(member["full_name"], member["role"]) for member in listed] == [
        ("Ana", "TESTER"), ("Eve", "QA_ENGINEER"), ("Lea", "QA_LEAD")]
    assert (await client.get(path, headers=auth(outsider))).status_code == 403
    assert [row.action for row in await _rows(sessions, AccessAuditLog)] == ["member_added"]


async def test_a_role_is_changed_only_for_a_member_of_an_existing_project(client, sessions, admin, project):
    lead = await make_user(sessions, UserRole.QA_LEAD, project)
    stranger = await make_user(sessions, UserRole.TESTER)
    path = f"/api/v1/projects/{project.id}/members/{stranger.id}"
    missing = await client.patch(path, headers=auth(lead), json={"role": "TESTER"})
    assert (missing.status_code, missing.json()["detail"]) == (404, "Project membership not found")
    nowhere = f"/api/v1/projects/{uuid.uuid4()}/members"
    for answer in (await client.get(nowhere, headers=auth(admin)),
                   await client.post(nowhere, headers=auth(admin), json={"user_id": str(stranger.id)})):
        assert (answer.status_code, answer.json()["detail"]) == (404, "Project not found")
    assert await _member(sessions, project, stranger) is None
    assert await _rows(sessions, AccessAuditLog) == []
