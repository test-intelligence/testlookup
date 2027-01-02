"""SCIM accounts (create, replace, the PATCH forms of a name) and the tokens an administrator hands to a directory."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text

from app.core.config import settings
from app.core.security import hash_token
from app.models.postgres import (
    FederatedIdentity,
    IdentityEvent,
    SCIMToken,
    SSOConfiguration,
    User,
    UserRole,
)
from app.routers import scim
from tests.routers.router_app import auth, database, make_user, running_app, save

USERS, TOKENS = "/api/v1/scim/v2/Users", "/api/v1/scim-tokens"
BOUND, UNBOUND = {"Authorization": "Bearer example-bound"}, {"Authorization": "Bearer example-unbound"}
USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"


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
        link_existing_accounts_by_email=False, default_role="VIEWER", role_mapping={"Leads": "QA_LEAD"}))
    for raw, config_id in (("example-bound", config.id), ("example-unbound", None)):
        await save(sessions, SCIMToken(id=uuid.uuid4(), name=raw, token_hash=hash_token(raw), token_hint="example",
                                       sso_config_id=config_id, is_active=True))
    return config


def _body(username, **values):
    return {"schemas": [USER_SCHEMA], "userName": username, "externalId": f"ext-{username}",
            "emails": [{"value": f"{username}@example.test", "primary": True}], **values}


async def _create(client, username, **values):
    created = await client.post(USERS, headers=BOUND, json=_body(username, **values))
    assert created.status_code == 201, created.text
    return created.json()


async def _rows(sessions, model):
    async with sessions() as db:
        return (await db.execute(select(model).order_by(text("rowid")))).scalars().all()


async def _people(sessions):
    """``username -> (email, full name, role, active, external id, directory groups)``."""
    links = {link.user_id: link for link in await _rows(sessions, FederatedIdentity)}
    return {u.username: (u.email, u.full_name, str(getattr(u.role, "value", u.role)), u.is_active,
                         links[u.id].external_id if u.id in links else None,
                         [g["value"] for g in links[u.id].external_groups] if u.id in links else None)
            for u in await _rows(sessions, User)}


# -- creating ---------------------------------------------------------------------


async def test_a_pushed_account_gets_the_role_of_its_group(client, sessions, directory):
    created = await _create(client, "pat", name={"givenName": "Pat", "familyName": "Person"}, emails=[
        {"value": "other@example.test"}, {"value": " Pat@Example.Test ", "primary": True}],
        groups=[{"value": "g-1", "display": "Leads"}])
    assert await _people(sessions) == {
        "pat": ("pat@example.test", "Pat Person", "QA_LEAD", True, "ext-pat", ["g-1"])}
    shown = await client.get(f"{USERS}/{created['id']}", headers=BOUND)
    assert (shown.json()["userName"], shown.json()["externalId"]) == ("pat", "ext-pat")
    listed = await client.get(USERS, headers=BOUND, params={"attributes": "userName"})
    assert (listed.json()["totalResults"], listed.json()["Resources"]) == (
        1, [{"schemas": [USER_SCHEMA], "id": created["id"], "userName": "pat"}])


@pytest.mark.parametrize("change,status", [
    ({"emails": []}, 400), ({"emails": [{"value": "  "}]}, 400), ({"externalId": None}, 400),
    ({"groups": [{"value": "g-1", "display": "Leads"}, {"value": "g-1", "display": "Others"}]}, 400),
    ({"userName": "Taken"}, 409), ({"emails": [{"value": "TAKEN@example.test"}]}, 409), ({"externalId": "ext-taken"}, 409),
])
async def test_an_account_that_cannot_be_created_leaves_nothing_behind(client, sessions, directory, change, status):
    await _create(client, "taken")
    before = await _people(sessions)
    refused = await client.post(USERS, headers=BOUND, json=_body("new", **change))
    assert (refused.status_code, refused.json()["status"]) == (status, str(status)), refused.text
    assert await _people(sessions) == before
    assert len(await _rows(sessions, IdentityEvent)) == 1


# -- replacing and patching -------------------------------------------------------


async def test_a_replace_sets_every_attribute_and_clears_what_it_leaves_out(client, sessions, directory):
    created = await _create(client, "pat", displayName="Pat", groups=[{"value": "Leads"}])
    replaced = await client.put(f"{USERS}/{created['id']}", headers=BOUND, json=_body(
        "pat.new", externalId="ext-2", active=False))
    assert (replaced.status_code, replaced.json()["active"]) == (200, False), replaced.text
    assert await _people(sessions) == {"pat.new": ("pat.new@example.test", None, "VIEWER", False, "ext-2", [])}
    assert (await _rows(sessions, IdentityEvent))[-1].event_type == "SCIM_USER_DEACTIVATED"


@pytest.mark.parametrize("change,status", [
    ({"emails": [{"value": " "}]}, 400), ({"externalId": None}, 400), ({"userName": "taken"}, 400),
    ({"emails": [{"value": "taken@example.test"}]}, 400), ({"externalId": "ext-taken"}, 400),
    ({"groups": [{"value": "g-1", "display": "Leads"}, {"value": "g-1", "display": "Others"}]}, 400),
])
async def test_a_replace_that_cannot_be_done_changes_nothing(client, sessions, directory, change, status):
    await _create(client, "taken")
    created = await _create(client, "pat", displayName="Pat", groups=[{"value": "Leads"}])
    before = await _people(sessions)
    refused = await client.put(f"{USERS}/{created['id']}", headers=BOUND, json=_body("pat", displayName="Lost", **change))
    assert refused.status_code == status, refused.text
    assert await _people(sessions) == before
    missing = await client.put(f"{USERS}/{uuid.uuid4()}", headers=BOUND, json=_body("pat"))
    assert missing.status_code == 404


async def _patch(client, user, operation):
    return await client.patch(f"{USERS}/{user['id']}", headers=BOUND, json={
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"], "Operations": [operation]})


@pytest.mark.parametrize("operation,name", [
    ({"op": "replace", "path": "name", "value": {"givenName": "New", "familyName": "Name"}}, "New Name"),
    ({"op": "replace", "path": "name.formatted", "value": "Formatted"}, "Formatted"),
    ({"op": "replace", "value": {"name": {"formatted": "Bulk", "givenName": "Not this"}}}, "Bulk"),
    ({"op": "replace", "value": {"name.formatted": "Dotted"}}, "Dotted"),
])
async def test_every_form_of_a_name_reaches_the_account(client, sessions, directory, operation, name):
    created = await _create(client, "pat", displayName="Pat")
    changed = await _patch(client, created, operation)
    assert changed.status_code == 200, changed.text
    assert (await _people(sessions))["pat"][1] == name


@pytest.mark.parametrize("operation,detail", [
    ({"path": "displayName", "value": 7}, "displayName must be a string"),
    ({"path": "userName", "value": ""}, "userName must be a non-empty string"),
    ({"path": "userName", "value": "u" * 101}, "userName must be at most 100 characters"),
    ({"path": "name", "value": "Pat"}, "name must be an object"),
    ({"path": "name", "value": {"nickName": "P"}}, "Unsupported name attribute: nickName"),
    ({"path": "groups", "value": [{"value": "g" * 1001}]}, "groups must be an array"),
    ({"path": "groups", "value": [{"value": "g", "display": "d" * 501}]}, "groups must be an array"),
    ({"path": "userName", "value": "taken"}, "Username 'taken' is already taken"),
    ({"op": "remove", "path": 'groups[value eq "\\x"]'}, 'Unsupported PATCH path: groups[value eq "\\x"]'),
    ({"op": "remove"}, "Unsupported PATCH path: None"),
])
async def test_a_value_the_account_cannot_hold_is_named_and_not_stored(client, sessions, directory, operation, detail):
    await _create(client, "taken")
    created = await _create(client, "pat", displayName="Pat")
    before = await _people(sessions)
    refused = await _patch(client, created, {"op": "replace", **operation})
    assert (refused.status_code, refused.json()["detail"]) == (400, detail)
    assert await _people(sessions) == before


@pytest.mark.parametrize("method, service", [
    ("POST", "scim_create_user"), ("PUT", "scim_update_user"), ("PATCH", "scim_update_user"), ("DELETE", "scim_delete_user")])
async def test_an_identity_somebody_took_a_moment_earlier_is_a_conflict(
        client, sessions, directory, monkeypatch, method, service):
    """Two pushes at once: both find the external id free, and the database refuses the second."""
    await _create(client, "taken")
    created = await _create(client, "pat")
    before = await _people(sessions)

    async def _late(db, **_values):
        db.add(FederatedIdentity(id=uuid.uuid4(), user_id=uuid.UUID(created["id"]), sso_config_id=directory.id,
                                 external_id="ext-taken"))
        await db.flush()

    monkeypatch.setattr(scim, service, _late)
    body = {"POST": _body("late"), "PUT": _body("late"), "DELETE": None, "PATCH": {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
        "Operations": [{"op": "replace", "path": "userName", "value": "late"}]}}[method]
    url = USERS if method == "POST" else f"{USERS}/{created['id']}"
    refused = await client.request(method, url, headers=BOUND, json=body)
    assert (refused.status_code, refused.json()["detail"]) == (
        409, "SCIM resource conflicts with existing directory data")
    assert await _people(sessions) == before


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "example-key"}])
async def test_every_scim_operation_challenges_missing_bearer_credentials(client, monkeypatch, enabled, headers):
    monkeypatch.setattr(settings, "SCIM_ENABLED", enabled)
    resource_id = str(uuid.uuid4())
    operations = [
        ("GET", path) for path in (
            "ServiceProviderConfig", "ResourceTypes", "ResourceTypes/User", "Schemas", f"Schemas/{USER_SCHEMA}",
        )
    ]
    for resource in ("Users", "Groups"):
        operations.extend((method, resource) for method in ("GET", "POST"))
        operations.extend((method, f"{resource}/{resource_id}") for method in ("GET", "PUT", "PATCH", "DELETE"))

    for method, path in operations:
        response = await client.request(method, f"/api/v1/scim/v2/{path}", headers=headers)
        assert response.status_code == 401, (method, path, response.text)
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.headers["content-type"] == "application/scim+json"
        assert response.json()["schemas"] == ["urn:ietf:params:scim:api:messages:2.0:Error"]
        assert response.json()["status"] == "401"


@pytest.mark.parametrize("authorization", ["Basic example", "Bearer", "Bearer ", "Bearer example-invalid"])
async def test_invalid_scim_credentials_include_the_challenge(client, authorization):
    response = await client.get(USERS, headers={"Authorization": authorization})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["status"] == "401"


async def test_with_scim_off_every_token_is_told_so(client, directory, monkeypatch):
    schema = await client.get("/api/v1/scim/v2/Schemas/urn:ietf:params:scim:schemas:core:2.0:Group", headers=UNBOUND)
    assert (schema.status_code, schema.json()["name"]) == (200, "Group")
    monkeypatch.setattr(settings, "SCIM_ENABLED", False)
    off = await client.get(USERS, headers=BOUND)
    assert (off.status_code, off.json()["detail"]) == (404, "SCIM provisioning is not enabled")


# -- tokens -----------------------------------------------------------------------


async def test_a_token_is_shown_once_works_and_stops_when_revoked(client, sessions, directory):
    admin = await make_user(sessions, UserRole.ADMIN)
    created = await client.post(TOKENS, headers=auth(admin), json={
        "name": "Okta", "sso_config_id": str(directory.id), "expires_days": 30})
    assert created.status_code == 201, created.text
    token, raw = created.json(), created.json()["raw_token"]
    assert datetime.fromisoformat(token["expires_at"]) > datetime.now(timezone.utc) + timedelta(days=29)
    assert (await client.get(USERS, headers={"Authorization": f"Bearer {raw}"})).status_code == 200

    listed = (await client.get(TOKENS, headers=auth(admin))).json()
    assert {t["name"] for t in listed} == {"Okta", "example-bound", "example-unbound"}
    assert raw not in str(listed) and "raw_token" not in listed[0]
    assert (await client.delete(f"{TOKENS}/{token['id']}", headers=auth(admin))).status_code == 204
    assert (await client.get(USERS, headers={"Authorization": f"Bearer {raw}"})).status_code == 401
    assert {t["name"]: t["is_active"] for t in (await client.get(TOKENS, headers=auth(admin))).json()}["Okta"] is False
    assert [(e.event_type, e.actor_id) for e in await _rows(sessions, IdentityEvent)] == [
        ("SCIM_TOKEN_CREATED", admin.id), ("SCIM_TOKEN_REVOKED", admin.id)]


async def test_a_token_for_an_unknown_directory_is_refused(client, sessions, directory):
    """Nobody looked the directory up: the token broke the foreign key, a 500."""
    admin = await make_user(sessions, UserRole.ADMIN)
    answer = await client.post(TOKENS, headers=auth(admin), json={"name": "Okta", "sso_config_id": str(uuid.uuid4())})
    assert answer.status_code in (400, 404, 422)
    assert {token.name for token in await _rows(sessions, SCIMToken)} == {"example-bound", "example-unbound"}


async def test_only_a_bearer_token_is_read(client, directory):
    for authorization in ("Basic example-bound", "example-bound"):
        refused = await client.get(USERS, headers={"Authorization": authorization})
        assert (refused.status_code, "expected Bearer" in refused.json()["detail"]) == (401, True)


async def test_a_token_dies_with_its_date_or_its_directory(client, sessions, directory):
    raw = "example-expired"
    await save(sessions, SCIMToken(
        id=uuid.uuid4(), name=raw, token_hash=hash_token(raw), token_hint="example", is_active=True,
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
    assert (await client.get(USERS, headers={"Authorization": f"Bearer {raw}"})).status_code == 401
    assert (await client.get(USERS, headers=BOUND)).status_code == 200
    async with sessions() as db:
        (await db.get(SSOConfiguration, directory.id)).is_active = False
        await db.commit()
    assert (await client.get(USERS, headers=BOUND)).status_code == 401
    assert (await client.get(USERS, headers=UNBOUND)).status_code == 200


async def test_only_an_administrator_handles_tokens(client, sessions, directory):
    admin, lead = await make_user(sessions, UserRole.ADMIN), await make_user(sessions, UserRole.QA_LEAD)
    [token, _] = await _rows(sessions, SCIMToken)
    for method, url, body in (("GET", TOKENS, None), ("POST", TOKENS, {"name": "Mine"}),
                              ("DELETE", f"{TOKENS}/{token.id}", None)):
        assert (await client.request(method, url, headers=auth(lead), json=body)).status_code == 403
        assert (await client.request(method, url, json=body)).status_code == 401
    assert (await client.delete(f"{TOKENS}/{uuid.uuid4()}", headers=auth(admin))).status_code == 404
    for body in ({"name": "x"}, {"name": "Okta", "expires_days": 0}, {"name": "Okta", "expires_days": 366}):
        assert (await client.post(TOKENS, headers=auth(admin), json=body)).status_code == 422
    assert [t.is_active for t in await _rows(sessions, SCIMToken)] == [True, True]
    assert await _rows(sessions, IdentityEvent) == []
