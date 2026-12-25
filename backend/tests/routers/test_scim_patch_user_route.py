"""PATCH /scim/v2/Users/{id}: one request changes everything it names, or nothing."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.security import hash_token
from app.models.postgres import FederatedIdentity, IdentityEvent, SCIMToken, SSOConfiguration, User, UserRole
from app.services import scim_service
from tests.routers.router_app import database, make_user, running_app, save

BOUND, UNBOUND = "example-bound", "example-unbound"


@pytest.fixture
async def sessions():
    async with database(SCIMToken) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    monkeypatch.setattr(settings, "SCIM_ENABLED", True)
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def directory(sessions):
    config = await save(sessions, SSOConfiguration(
        id=uuid.uuid4(), display_name="Directory", provider_type="oidc", is_active=True,
        link_existing_accounts_by_email=False, default_role="VIEWER",
        role_mapping={"Leads": "QA_LEAD", "Engineers": "QA_ENGINEER"}))
    for raw, config_id in ((BOUND, config.id), (UNBOUND, None)):
        await save(sessions, SCIMToken(id=uuid.uuid4(), name=raw, token_hash=hash_token(raw), token_hint="example",
                                       sso_config_id=config_id, is_active=True))
    return config


@pytest.fixture
async def person(sessions, directory):
    user = await make_user(sessions, UserRole.QA_ENGINEER, full_name="Pat Person", is_active=True)
    await save(sessions, FederatedIdentity(
        id=uuid.uuid4(), user_id=user.id, sso_config_id=directory.id, external_id="ext-1",
        external_email=user.email, external_display_name="Pat Person",
        external_groups=[{"value": "Engineers"}]))
    return user


async def _patch(client, user_id, *operations, token=BOUND):
    return await client.patch(
        f"/api/v1/scim/v2/Users/{user_id}", headers={"Authorization": f"Bearer {token}"},
        json={"schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"], "Operations": list(operations)})


async def _stored(sessions, user):
    async with sessions() as db:
        row = await db.get(User, user.id)
        link = (await db.execute(select(FederatedIdentity).where(
            FederatedIdentity.user_id == user.id))).scalar_one()
        events = (await db.execute(select(IdentityEvent))).scalars().all()
    return row, link, events


async def test_one_bulk_replace_changes_name_role_and_link(client, sessions, person):
    response = await _patch(client, person.id, {"op": "Replace", "value": {
        "displayName": "Pat Lead", "externalId": "ext-2", "active": True, "groups": [{"value": "Leads"}]}})
    assert response.status_code == 200, response.text
    row, link, events = await _stored(sessions, person)
    assert (row.full_name, row.role, row.is_active) == ("Pat Lead", "QA_LEAD", True)
    assert (link.external_id, [g["value"] for g in link.external_groups]) == ("ext-2", ["Leads"])
    assert len(events) == 1


@pytest.mark.parametrize("operation", [
    {"op": "replace", "value": {"displayName": "Changed", "active": "yes"}},
    {"op": "replace", "value": {"displayName": "Changed", "emails": []}},
    {"op": "replace", "value": {"displayName": "Changed", "groups": "Leads"}},
    {"op": "replace", "path": "emails", "value": []},
    {"op": "replace", "path": "groups", "value": "Leads"},
    {"op": "replace", "path": "active", "value": "false"},
    {"op": "add", "path": "groups", "value": "Leads"},
    {"op": "remove", "path": "groups", "value": "Engineers"},
    {"op": "remove", "path": "userName"},
    {"op": "replace", "path": "shoeSize", "value": 9},
    {"op": "add", "path": "displayName", "value": "x"},
])
async def test_one_bad_operation_refuses_the_whole_request(client, sessions, person, operation):
    good = {"op": "replace", "path": "displayName", "value": "Changed"}
    response = await _patch(client, person.id, good, operation)
    assert response.status_code == 400, response.text
    row, link, events = await _stored(sessions, person)
    assert (row.full_name, row.role, row.is_active) == ("Pat Person", UserRole.QA_ENGINEER, True)
    assert ([g["value"] for g in link.external_groups], events) == (["Engineers"], [])


async def test_groups_are_added_removed_and_emptied_and_the_role_follows(client, sessions, person):
    async def _groups(*operations):
        response = await _patch(client, person.id, *operations)
        assert response.status_code == 200, response.text
        row, link, _ = await _stored(sessions, person)
        return row.role, [g["value"] for g in link.external_groups]

    assert await _groups({"op": "add", "path": "groups", "value": [{"value": "Leads"}, {"value": "Engineers"}]}) == (
        "QA_LEAD", ["Engineers", "Leads"])
    assert await _groups({"op": "remove", "path": 'groups[value eq "Leads"]'}) == ("QA_ENGINEER", ["Engineers"])
    assert await _groups({"op": "remove", "path": "groups", "value": [{"value": "Engineers"}]}) == ("VIEWER", [])
    await _groups({"op": "add", "path": "groups", "value": [{"value": "Leads"}]})
    assert await _groups({"op": "remove", "path": "groups"}) == ("VIEWER", [])


async def test_a_name_can_be_cleared(client, sessions, person):
    assert (await _patch(client, person.id, {"op": "remove", "path": "displayName"})).status_code == 200
    row, link, _ = await _stored(sessions, person)
    assert (row.full_name, link.external_display_name) == (None, None)


async def test_a_token_reaches_only_its_directorys_people(client, sessions, person):
    rename = {"op": "replace", "path": "displayName", "value": "x"}
    stranger = await make_user(sessions, UserRole.VIEWER, full_name="Not Provisioned")
    assert (await _patch(client, stranger.id, rename)).status_code == 404
    assert (await _patch(client, uuid.uuid4(), rename)).status_code == 404
    assert (await _patch(client, person.id, rename, token="example-wrong")).status_code == 401
    external = {"op": "replace", "path": "externalId", "value": "ext-9"}
    assert (await _patch(client, person.id, external, token=UNBOUND)).status_code == 400
    assert (await _stored(sessions, person))[1].external_id == "ext-1"


async def test_the_last_administrator_is_not_switched_off(client, sessions, directory, monkeypatch):
    admin = await make_user(sessions, UserRole.ADMIN)
    await save(sessions, FederatedIdentity(
        id=uuid.uuid4(), user_id=admin.id, sso_config_id=directory.id, external_id="ext-a",
        external_email=admin.email, external_groups=[]))
    response = await _patch(client, admin.id, {"op": "replace", "path": "active", "value": False})
    assert response.status_code == 409 and scim_service.LAST_ADMIN_DEACTIVATION_DETAIL in response.text
    assert (await _stored(sessions, admin))[0].is_active is True


async def test_nothing_answers_while_provisioning_is_off(client, person, monkeypatch):
    monkeypatch.setattr(settings, "SCIM_ENABLED", False)
    assert (await _patch(client, person.id, {"op": "remove", "path": "displayName"})).status_code == 404
