"""``PATCH /users/{id}/role`` through the running app: who may change whom, and what else changes with it."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.postgres import AccessAuditLog, User, UserInvitation, UserRole
from app.models.schemas import UpdateUserRoleRequest
from app.routers.users import update_user_role
from tests.routers.router_app import auth, database, make_user, running_app


@pytest.fixture
async def sessions():
    async with database(UserInvitation) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


async def _set_role(client, caller, target_id, role):
    return await client.patch(f"/api/v1/users/{target_id}/role", headers=auth(caller), json={"role": role})


async def _stored(sessions, user) -> User:
    async with sessions() as db:
        return await db.get(User, user.id)


async def _audit(sessions):
    async with sessions() as db:
        return (await db.execute(select(AccessAuditLog))).scalars().all()


async def test_an_admin_changes_a_role_and_the_trail_says_from_what_to_what(client, sessions):
    admin, user = await make_user(sessions, UserRole.ADMIN), await make_user(sessions, UserRole.VIEWER)

    response = await _set_role(client, admin, user.id, "QA_LEAD")

    assert response.status_code == 200, response.text
    assert response.json()["role"] == "QA_LEAD" and (await _stored(sessions, user)).role == "QA_LEAD"
    [entry] = await _audit(sessions)
    assert (entry.actor_user_id, entry.target_user_id) == (admin.id, user.id)
    assert "VIEWER" in str(entry.before_value) and "QA_LEAD" in str(entry.after_value)
    # The new role holds on the token the person already has.
    assert (await client.get("/api/v1/auth/me", headers=auth(user))).json()["role"] == "QA_LEAD"


async def test_a_demoted_admin_loses_admin_routes_at_once(client, sessions):
    admin, other = await make_user(sessions, UserRole.ADMIN), await make_user(sessions, UserRole.ADMIN)
    assert (await client.get("/api/v1/users/invitations", headers=auth(other))).status_code == 200
    assert (await _set_role(client, admin, other.id, "VIEWER")).status_code == 200
    assert (await _set_role(client, other, admin.id, "VIEWER")).status_code == 403
    assert (await _stored(sessions, admin)).role == "ADMIN"


@pytest.mark.parametrize("role", [r for r in UserRole if r not in (UserRole.ADMIN, UserRole.AGENT)],
                         ids=lambda r: r.value)
async def test_every_other_role_is_refused(client, sessions, role):
    caller, user = await make_user(sessions, role), await make_user(sessions, UserRole.VIEWER)
    assert (await _set_role(client, caller, user.id, "ADMIN")).status_code == 403
    assert (await _set_role(client, caller, caller.id, "ADMIN")).status_code == 403
    assert (await _stored(sessions, user)).role == "VIEWER" and (await _stored(sessions, caller)).role == role.value


async def test_an_admin_cannot_change_their_own_role(client, sessions):
    admin = await make_user(sessions, UserRole.ADMIN)
    await make_user(sessions, UserRole.ADMIN)
    response = await _set_role(client, admin, admin.id, "VIEWER")
    assert response.status_code == 400 and response.json()["detail"] == "Cannot change your own role"
    assert (await _stored(sessions, admin)).role == "ADMIN" and await _audit(sessions) == []


async def test_the_last_active_admin_keeps_the_role(sessions):
    """The caller was an administrator when the request began and is not any more; an inactive one does not count."""
    caller = await make_user(sessions, UserRole.VIEWER)
    await make_user(sessions, UserRole.ADMIN, is_active=False)
    last = await make_user(sessions, UserRole.ADMIN)
    async with sessions() as db:
        with pytest.raises(HTTPException) as refused:
            await update_user_role(last.id, UpdateUserRoleRequest(role=UserRole.QA_LEAD), db, caller)
    assert refused.value.status_code == 400 and (await _stored(sessions, last)).role == "ADMIN"

    await make_user(sessions, UserRole.ADMIN)
    async with sessions() as db:
        await update_user_role(last.id, UpdateUserRoleRequest(role=UserRole.QA_LEAD), db, caller)
    assert (await _stored(sessions, last)).role == "QA_LEAD"


@pytest.mark.parametrize("values,role,expected", [
    ({"erased_at": datetime(2026, 1, 1, tzinfo=timezone.utc)}, "TESTER", 409),
    ({"principal_type": "agent"}, "TESTER", 409),
    ({}, "AGENT", 400),
    ({}, "OWNER", 422),
])
async def test_accounts_and_roles_this_route_does_not_manage(client, sessions, values, role, expected):
    admin, user = await make_user(sessions, UserRole.ADMIN), await make_user(sessions, UserRole.VIEWER, **values)
    assert (await _set_role(client, admin, user.id, role)).status_code == expected
    assert (await _stored(sessions, user)).role == "VIEWER" and await _audit(sessions) == []


async def test_an_unknown_user_is_404(client, sessions):
    admin = await make_user(sessions, UserRole.ADMIN)
    assert (await _set_role(client, admin, uuid.uuid4(), "VIEWER")).status_code == 404


async def test_an_extra_role_that_becomes_the_main_one_is_not_kept_twice(client, sessions):
    admin = await make_user(sessions, UserRole.ADMIN)
    both = await make_user(sessions, UserRole.TESTER, additional_roles=["RELEASE_MANAGER", "PROJECT_MANAGER"])
    only = await make_user(sessions, UserRole.TESTER, additional_roles=["RELEASE_MANAGER"])
    for user in (both, only):
        assert (await _set_role(client, admin, user.id, "RELEASE_MANAGER")).status_code == 200
    assert (await _stored(sessions, both)).additional_roles == ["PROJECT_MANAGER"]
    assert (await _stored(sessions, only)).additional_roles is None
