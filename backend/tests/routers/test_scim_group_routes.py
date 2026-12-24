"""SCIM groups: what a directory pushes to ``/scim/v2/Groups`` and the project roles an administrator maps them to."""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.security import hash_token
from app.models.postgres import (
    ApiKey,
    FederatedIdentity,
    IdentityEvent,
    ProjectActivityEvent,
    ProjectMember,
    SCIMGroup,
    SCIMGroupMapping,
    SCIMGroupMember,
    SCIMToken,
    SSOConfiguration,
    UserRole,
)
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

GROUPS, ADMIN_GROUPS = "/api/v1/scim/v2/Groups", "/api/v1/sso/scim-groups"
TOKEN = {"Authorization": "Bearer example-directory"}


@pytest.fixture
async def sessions():
    async with database(SCIMToken, SCIMGroup, SCIMGroupMember, SCIMGroupMapping) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    monkeypatch.setattr(settings, "SCIM_ENABLED", True)
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def directory(sessions):
    config = await save(sessions, SSOConfiguration(
        id=uuid.uuid4(), display_name="Okta", provider_type="oidc", is_active=True,
        link_existing_accounts_by_email=False, default_role="VIEWER", role_mapping={}))
    await save(sessions, SCIMToken(id=uuid.uuid4(), name="directory", token_hash=hash_token("example-directory"),
                                   token_hint="example", sso_config_id=config.id, is_active=True))
    return config


@pytest.fixture
async def people(sessions, directory):
    """Two accounts of the directory, in username order."""
    users = sorted([await make_user(sessions, UserRole.VIEWER) for _ in range(2)], key=lambda u: u.username)
    for user in users:
        await save(sessions, FederatedIdentity(
            id=uuid.uuid4(), user_id=user.id, sso_config_id=directory.id, external_id=str(user.id), external_groups=[]))
    return users


def _refs(*users):
    return [{"value": str(user.id)} for user in users]


async def _create(client, name, *members, **values):
    created = await client.post(GROUPS, headers=TOKEN, json={"displayName": name, "members": _refs(*members), **values})
    assert created.status_code == 201, created.text
    return created.json()


async def _patch(client, group, *operations):
    return await client.patch(f"{GROUPS}/{group['id']}", headers=TOKEN, json={"Operations": list(operations)})


async def _map(client, admin, group, *pairs):
    return await client.put(
        f"{ADMIN_GROUPS}/{group['id']}/mappings", headers=auth(admin),
        json={"mappings": [{"project_id": str(getattr(p, "id", p)), "role": role} for p, role in pairs]})


async def _rows(sessions, model, *where):
    async with sessions() as db:
        return (await db.execute(select(model).where(*where).order_by(text("rowid")))).scalars().all()


async def _stored(sessions):
    """Every group as ``name -> (external id, member ids)``."""
    members = {}
    for row in await _rows(sessions, SCIMGroupMember):
        members.setdefault(row.group_id, set()).add(row.user_id)
    return {g.display_name: (g.external_id, members.get(g.id, set())) for g in await _rows(sessions, SCIMGroup)}


async def _membership(sessions, user, project):
    rows = await _rows(sessions, ProjectMember, ProjectMember.user_id == user.id, ProjectMember.project_id == project.id)
    return [(row.role, row.source, row.additional_roles) for row in rows]


# -- the protocol the directory speaks --------------------------------------------


async def test_a_group_is_created_found_by_name_and_paged(client, sessions, people):
    first = await _create(client, " Payments ", *people, externalId="ext-1")
    await _create(client, "Checkout")
    assert (first["displayName"], first["externalId"], first["meta"]["version"]) == ("Payments", "ext-1", 'W/"1"')
    assert first["members"] == [{"value": str(p.id), "display": p.username} for p in people]

    async def _list(**params):
        body = (await client.get(GROUPS, headers=TOKEN, params=params)).json()
        return body["totalResults"], body["itemsPerPage"], [g["displayName"] for g in body["Resources"]]

    assert await _list() == (2, 2, ["Checkout", "Payments"])
    assert await _list(startIndex=2, count=5) == (2, 1, ["Payments"])
    assert await _list(count=0) == (2, 0, [])
    assert await _list(filter='displayName eq "PAYMENTS"') == (1, 1, ["Payments"])
    assert await _list(filter='displayName eq "Pay"') == (0, 0, [])
    refused = await client.get(GROUPS, headers=TOKEN, params={"filter": 'members eq "x"'})
    assert (refused.status_code, refused.json()["scimType"]) == (400, "invalidFilter")


@pytest.mark.parametrize("change", [
    {"displayName": "  "}, {"displayName": None}, {"displayName": "n" * 256}, {"members": "everyone"},
    {"members": [{"value": "not-an-id"}]}, {"members": ["not-an-object"]}, {"members": [{"value": str(uuid.uuid4())}]},
])
async def test_a_group_the_directory_got_wrong_is_not_stored(client, sessions, directory, change):
    refused = await client.post(GROUPS, headers=TOKEN, json={"displayName": "Payments", **change})
    assert (refused.status_code, refused.json()["scimType"]) == (400, "invalidValue"), refused.text
    assert await _stored(sessions) == {}


async def test_a_name_is_used_once_per_directory(client, sessions, people):
    await _create(client, "Payments", people[0])
    again = await client.post(GROUPS, headers=TOKEN, json={"displayName": "Payments", "members": _refs(people[1])})
    assert (again.status_code, again.json()["scimType"]) == (409, "uniqueness")
    assert await _stored(sessions) == {"Payments": (None, {people[0].id})}


@pytest.mark.parametrize("method,body", [
    ("PUT", {"displayName": "Payments"}), ("PATCH", {"Operations": [{"op": "replace", "path": "displayName", "value": "Payments"}]}),
])
@pytest.mark.xfail(strict=True, raises=IntegrityError, reason=(
    "BUG: scim_replace_group and scim_patch_group write the new name in set_members' flush, outside the try of "
    "_commit_group_change, so a rename to a name in use is a 500 and not the 409 a create gets"))
async def test_renaming_a_group_to_a_name_in_use_is_a_conflict(client, directory, method, body):
    await _create(client, "Payments")
    other = await _create(client, "Checkout")
    assert (await client.request(method, f"{GROUPS}/{other['id']}", headers=TOKEN, json=body)).status_code == 409


async def test_a_put_replaces_name_external_id_and_members(client, sessions, people):
    group = await _create(client, "Payments", people[0], externalId="ext-1")
    path = f"{GROUPS}/{group['id']}"
    replaced = await client.put(path, headers=TOKEN, json={
        "displayName": "Payments QA", "externalId": "ext-2", "members": _refs(people[1])})
    assert (replaced.status_code, replaced.json()["meta"]["version"]) == (200, 'W/"2"')
    assert await _stored(sessions) == {"Payments QA": ("ext-2", {people[1].id})}
    # An omitted external id is kept, an empty one is cleared.
    await client.put(path, headers=TOKEN, json={"displayName": "Payments QA"})
    assert await _stored(sessions) == {"Payments QA": ("ext-2", set())}
    await client.put(path, headers=TOKEN, json={"displayName": "Payments QA", "externalId": ""})
    assert await _stored(sessions) == {"Payments QA": (None, set())}
    refused = await client.put(path, headers=TOKEN, json={"displayName": " ", "members": _refs(people[0])})
    assert (refused.status_code, await _stored(sessions)) == (400, {"Payments QA": (None, set())})


async def test_patch_operations_run_in_order(client, sessions, people):
    first, second = people
    group = await _create(client, "Payments", first)

    async def _members(*operations):
        response = await _patch(client, group, *operations)
        assert response.status_code == 200, response.text
        stored = (await _stored(sessions))[response.json()["displayName"]][1]
        assert {m["value"] for m in response.json()["members"]} == {str(i) for i in stored}
        return stored

    assert await _members({"op": "Add", "path": "members", "value": _refs(second)}) == {first.id, second.id}
    assert await _members({"op": "remove", "path": f'members[value eq "{first.id}"]'}) == {second.id}
    assert await _members({"op": "remove", "path": "members", "value": _refs(second)}) == set()
    assert await _members({"op": "add", "value": {"members": _refs(first)}}) == {first.id}
    assert await _members({"op": "replace", "path": "members", "value": _refs(second)}) == {second.id}
    assert await _members({"op": "remove", "path": "members"},
                          {"op": "add", "path": "members", "value": _refs(first)}) == {first.id}
    for operation, name in (({"op": "replace", "path": "displayName", "value": " Payments QA "}, "Payments QA"),
                            ({"op": "replace", "value": {"displayName": "Payments team"}}, "Payments team")):
        assert await _members(operation) == {first.id}
        assert set(await _stored(sessions)) == {name}


@pytest.mark.parametrize("operation,scim_type", [
    ({"op": "move", "path": "members", "value": []}, "invalidSyntax"),
    ({"op": "remove", "path": 'members[value eq "x"]'}, "invalidValue"),
    ({"op": "add", "path": "members", "value": "everyone"}, "invalidValue"),
    ({"op": "replace", "path": "displayName", "value": "  "}, "invalidPath"),
    ({"op": "remove", "path": "displayName"}, "invalidPath"),
    ({"op": "replace", "path": "shoeSize", "value": 9}, "invalidPath"),
])
async def test_one_bad_patch_operation_refuses_all_of_them(client, sessions, people, operation, scim_type):
    group = await _create(client, "Payments", people[0])
    refused = await _patch(client, group, {"op": "replace", "path": "displayName", "value": "Changed"},
                           {"op": "remove", "path": "members"}, operation)
    assert (refused.status_code, refused.json()["scimType"]) == (400, scim_type), refused.text
    assert await _stored(sessions) == {"Payments": (None, {people[0].id})}


async def test_a_patch_needs_operations(client, directory):
    group = await _create(client, "Payments")
    for body in ({}, {"Operations": []}, {"Operations": {"op": "add"}}, []):
        refused = await client.patch(f"{GROUPS}/{group['id']}", headers=TOKEN, json=body)
        assert (refused.status_code, refused.json()["scimType"]) == (400, "invalidSyntax")


@pytest.mark.xfail(strict=True, reason=(
    "BUG: scim_patch_group reads only 'members' from a replace without a path, so a displayName in the same value is "
    "dropped and the answer is still 200"))
async def test_one_replace_may_name_both_the_display_name_and_the_members(client, sessions, people):
    group = await _create(client, "Payments")
    changed = await _patch(client, group, {
        "op": "replace", "value": {"displayName": "Payments QA", "members": _refs(people[0])}})
    assert changed.status_code == 200
    assert await _stored(sessions) == {"Payments QA": (None, {people[0].id})}


@pytest.mark.xfail(strict=True, reason=(
    "BUG: scim_patch_group trims a displayName sent without a path and does not refuse a blank one, so the group is "
    "left with an empty name; with a path the same value is a 400"))
async def test_a_blank_name_is_refused_with_and_without_a_path(client, sessions, directory):
    group = await _create(client, "Payments")
    answers = [await _patch(client, group, operation) for operation in (
        {"op": "replace", "path": "displayName", "value": " "}, {"op": "replace", "value": {"displayName": " "}})]
    assert [answer.status_code for answer in answers] == [400, 400]
    assert set(await _stored(sessions)) == {"Payments"}


@pytest.mark.parametrize("method,body", [("POST", "{not json"), ("PUT", "[]"), ("PATCH", '{"Operations": ["x"]}')])
@pytest.mark.xfail(strict=True, raises=(json.JSONDecodeError, AttributeError), reason=(
    "BUG: the group writes read the body with request.json() and .get(), so one that is no JSON, or no object where "
    "SCIM has one, is a 500 and not a 400 invalidSyntax"))
async def test_a_body_that_is_no_scim_group_is_a_bad_request(client, directory, method, body):
    group = await _create(client, "Payments")
    url = GROUPS if method == "POST" else f"{GROUPS}/{group['id']}"
    answer = await client.request(method, url, headers={**TOKEN, "Content-Type": "application/scim+json"}, content=body)
    assert answer.status_code == 400


async def test_a_group_of_another_directory_or_none_is_not_found(client, sessions, directory):
    foreign = await save(sessions, SCIMGroup(
        id=uuid.uuid4(), authority_key=f"sso:{uuid.uuid4()}", display_name="Foreign", version=1))
    for group_id in (foreign.id, uuid.uuid4()):
        for method, body in (("GET", None), ("PUT", {"displayName": "x"}), ("DELETE", None),
                             ("PATCH", {"Operations": [{"op": "remove", "path": "members"}]})):
            answer = await client.request(method, f"{GROUPS}/{group_id}", headers=TOKEN, json=body)
            assert answer.status_code == 404
            unsigned = {"Authorization": "Bearer example-wrong"}
            assert (await client.request(method, f"{GROUPS}/{group_id}", headers=unsigned, json=body)).status_code == 401
    assert set(await _stored(sessions)) == {"Foreign"}


# -- what the groups grant --------------------------------------------------------


async def test_mapping_a_group_gives_its_members_the_role_and_says_who_got_it(client, sessions, people):
    first, second = people
    admin, project = await make_user(sessions, UserRole.ADMIN), await make_project(sessions)
    by_hand = await make_project(sessions)
    await save(sessions, ProjectMember(user_id=first.id, project_id=by_hand.id, role="QA_LEAD"))
    group = await _create(client, "Payments", first, second)

    mapped = await _map(client, admin, group, (project, "TESTER"), (by_hand, "VIEWER"))
    assert mapped.status_code == 200, mapped.text
    assert (mapped.json()["group_id"], mapped.json()["reconciled_users"]) == (group["id"], 2)
    for person in people:
        assert await _membership(sessions, person, project) == [("TESTER", "scim:Payments", None)]
    # A membership a person granted is left as it is.
    assert await _membership(sessions, first, by_hand) == [("QA_LEAD", None, None)]
    [event] = await _rows(sessions, IdentityEvent)
    assert (event.event_type, event.actor_id, event.detail["scim_group"], event.detail["reconciled_users"]) == (
        "SSO_CONFIG_UPDATED", admin.id, "Payments", 2)
    activity = await _rows(sessions, ProjectActivityEvent, ProjectActivityEvent.project_id == project.id)
    assert {(a.event_type, a.entity_id, a.context["role"], a.context["via"]) for a in activity} == {
        ("member.added", str(p.id), "TESTER", "SCIM group Payments") for p in people}

    # A job role comes on top of a rank; then the mapping is taken away again.
    assert (await _map(client, admin, group, (project, "DEVELOPER"))).status_code == 200
    assert await _membership(sessions, second, project) == [("VIEWER", "scim:Payments", ["DEVELOPER"])]
    assert await _membership(sessions, second, by_hand) == []
    assert (await _map(client, admin, group)).json()["reconciled_users"] == 2
    assert await _membership(sessions, second, project) == []
    assert await _membership(sessions, first, by_hand) == [("QA_LEAD", None, None)]
    kinds = [a.event_type for a in await _rows(
        sessions, ProjectActivityEvent, ProjectActivityEvent.entity_id == str(second.id))]
    assert sorted(kinds) == ["member.added", "member.added", "member.removed", "member.removed", "member.role_changed"]


async def test_a_membership_follows_the_group_until_the_group_is_deleted(client, sessions, people):
    first, second = people
    admin, project = await make_user(sessions, UserRole.ADMIN), await make_project(sessions)
    testers, leads = await _create(client, "Testers", first), await _create(client, "Leads")
    await _map(client, admin, testers, (project, "TESTER"))
    await _map(client, admin, leads, (project, "QA_LEAD"))
    assert await _membership(sessions, second, project) == []
    await _patch(client, leads, {"op": "add", "path": "members", "value": _refs(first, second)})
    assert await _membership(sessions, first, project) == [("QA_LEAD", "scim:Leads", None)]
    assert await _membership(sessions, second, project) == [("QA_LEAD", "scim:Leads", None)]

    assert (await client.delete(f"{GROUPS}/{leads['id']}", headers=TOKEN)).status_code == 204
    assert await _membership(sessions, first, project) == [("TESTER", "scim:Testers", None)]
    assert await _membership(sessions, second, project) == []
    assert (await client.get(f"{GROUPS}/{leads['id']}", headers=TOKEN)).status_code == 404


async def test_the_administrators_list_names_each_groups_directory_and_grants(client, sessions, directory, people):
    admin, project = await make_user(sessions, UserRole.ADMIN), await make_project(sessions)
    group = await _create(client, "Payments", *people, externalId="ext-1")
    await _map(client, admin, group, (project, "QA_ENGINEER"))
    retired = uuid.uuid4()
    await save(sessions, SCIMGroup(id=uuid.uuid4(), authority_key="instance", display_name="Everyone", version=1),
               SCIMGroup(id=uuid.uuid4(), authority_key=f"sso:{retired}", display_name="Old", version=1))
    body = (await client.get(ADMIN_GROUPS, headers=auth(admin))).json()
    assert [(g["display_name"], g["authority_display_name"], g["member_count"]) for g in body["groups"]] == [
        ("Everyone", "Instance-wide provisioning", 0), ("Old", f"Retired directory {retired}", 0), ("Payments", "Okta", 2)]
    assert body["groups"][2]["external_id"] == "ext-1"
    assert body["groups"][2]["mappings"] == [
        {"project_id": str(project.id), "project_name": project.name, "role": "QA_ENGINEER"}]
    assert "QA_LEAD" in body["roles"] and "DEVELOPER" in body["roles"] and not {"ADMIN", "AGENT"} & set(body["roles"])


async def test_a_mapping_that_cannot_be_granted_changes_nothing(client, sessions, people):
    admin, project = await make_user(sessions, UserRole.ADMIN), await make_project(sessions)
    group = await _create(client, "Payments", people[0])
    await _map(client, admin, group, (project, "TESTER"))
    for pairs, status in (
        ([(project, "ADMIN")], 400), ([(project, "AGENT")], 400), ([(project, "nobody")], 400),
        ([(project, "QA_LEAD"), (uuid.uuid4(), "TESTER")], 400), ([("not-an-id", "TESTER")], 422),
    ):
        assert (await _map(client, admin, group, *pairs)).status_code == status
    assert (await _map(client, admin, {"id": str(uuid.uuid4())}, (project, "TESTER"))).status_code == 404
    lead = await make_user(sessions, UserRole.QA_LEAD, project)
    assert (await _map(client, lead, group, (project, "QA_LEAD"))).status_code == 403
    assert (await client.get(ADMIN_GROUPS, headers=auth(lead))).status_code == 403
    assert await _membership(sessions, people[0], project) == [("TESTER", "scim:Payments", None)]
    assert len(await _rows(sessions, IdentityEvent)) == 1


@pytest.mark.xfail(strict=True, reason=(
    "BUG: PUT /sso/scim-groups/{group_id}/mappings does not follow the rule that the other writes to project "
    "memberships follow"))
async def test_mapping_a_group_follows_the_rule_for_membership_changes(client, sessions, people, monkeypatch):
    admin, project = await make_user(sessions, UserRole.ADMIN), await make_project(sessions)
    await save(sessions, ApiKey(id=uuid.uuid4(), user_id=admin.id, name="ci", key_hash=hash_token("ci"),
                                key_hint="qai_xxxx...", scopes=[], is_active=True))
    group = await _create(client, "Payments", people[0])
    monkeypatch.setattr(settings, "IDENTITY_PLANE_REQUIRES_INTERACTIVE_SESSION", True)
    answer = await client.put(f"{ADMIN_GROUPS}/{group['id']}/mappings", headers={"X-API-Key": "ci"},
                              json={"mappings": [{"project_id": str(project.id), "role": "TESTER"}]})
    assert (answer.status_code, await _membership(sessions, people[0], project)) == (403, [])
