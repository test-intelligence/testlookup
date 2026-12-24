"""Ownership rules, CODEOWNERS and team channels over HTTP: who may change them, and in which project."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.postgres import (
    FailureCluster,
    FeatureFlag,
    GitHubIntegration,
    ProjectActivityEvent,
    ProjectMember,
    ServiceOwnershipRule,
    TeamNotificationChannel,
    TestCase,
    TestRun,
    UserRole,
)
from app.services import codeowners_service
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

RULE = {"match_type": "suite_name", "match_pattern": "checkout*", "service_name": "shop", "team_name": "Payments"}


@pytest.fixture
async def sessions():
    async with database(
        ServiceOwnershipRule, TeamNotificationChannel, TestRun, TestCase, FailureCluster, FeatureFlag,
        GitHubIntegration,
    ) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def lead(sessions, project):
    return await make_user(sessions, UserRole.QA_LEAD, project)


def _url(project, tail="/rules") -> str:
    return f"/api/v1/projects/{project.id}/ownership{tail}"


async def _rule(sessions, project, **values) -> ServiceOwnershipRule:
    return await save(sessions, ServiceOwnershipRule(id=uuid.uuid4(), project_id=project.id, **{**RULE, **values}))


async def _rows(sessions, model=ServiceOwnershipRule, project=None):
    async with sessions() as db:
        query = select(model) if project is None else select(model).where(model.project_id == project.id)
        return (await db.execute(query)).scalars().all()


async def _patterns(sessions, project) -> set[str]:
    return {r.match_pattern for r in await _rows(sessions, project=project)}


async def _events(sessions) -> list[str]:
    return [e.event_type for e in await _rows(sessions, ProjectActivityEvent)]


# -- rules ------------------------------------------------------------------------


async def test_a_lead_creates_edits_and_deletes_a_rule(client, sessions, project, lead):
    created = await client.post(_url(project), headers=auth(lead), json={**RULE, "priority": 7})
    assert created.status_code == 201, created.text
    rule = created.json()
    assert (rule["project_id"], rule["created_by"], rule["priority"], rule["is_active"]) == (
        str(project.id), str(lead.id), 7, True)

    path = _url(project, f"/rules/{rule['id']}")
    edited = await client.patch(path, headers=auth(lead), json={"team_name": "Billing", "is_active": False})
    assert (edited.status_code, edited.json()["team_name"], edited.json()["is_active"]) == (200, "Billing", False)
    assert edited.json()["match_pattern"] == "checkout*"
    # Saving the same values again changes nothing, so the project's history does not grow.
    assert (await client.patch(path, headers=auth(lead), json={"team_name": "Billing"})).status_code == 200

    assert (await client.delete(path, headers=auth(lead))).status_code == 204
    assert (await client.delete(path, headers=auth(lead))).status_code == 404
    assert await _rows(sessions) == []
    assert await _events(sessions) == ["ownership_rule.created", "ownership_rule.updated", "ownership_rule.deleted"]


async def test_members_read_their_own_projects_rules_by_priority(client, sessions, project):
    other = await make_project(sessions)
    for owner, pattern, priority in ((project, "low", 1), (project, "high", 9), (other, "foreign", 5)):
        await _rule(sessions, owner, match_pattern=pattern, priority=priority)
    viewer = await make_user(sessions, UserRole.VIEWER, project)
    for tail in ("/rules", "/rules/export"):
        listed = await client.get(_url(project, tail), headers=auth(viewer))
        assert (listed.status_code, [r["match_pattern"] for r in listed.json()]) == (200, ["high", "low"])
        assert (await client.get(_url(other, tail), headers=auth(viewer))).status_code == 403


async def test_a_rule_of_another_project_is_not_reachable_through_mine(client, sessions, project, lead):
    foreign = await _rule(sessions, await make_project(sessions))
    path = _url(project, f"/rules/{foreign.id}")
    assert (await client.patch(path, headers=auth(lead), json={"team_name": "Mine"})).status_code == 404
    assert (await client.delete(path, headers=auth(lead))).status_code == 404
    [kept] = await _rows(sessions)
    assert (kept.id, kept.team_name) == (foreign.id, "Payments")


@pytest.mark.parametrize("change", [
    {"match_type": "colour"}, {"match_pattern": ""}, {"team_name": ""}, {"priority": 3_000_000_000}, {"priority": -1}])
async def test_an_invalid_rule_is_refused_and_nothing_is_stored(client, sessions, project, lead, change):
    assert (await client.post(_url(project), headers=auth(lead), json={**RULE, **change})).status_code == 422
    rule = await _rule(sessions, project)
    path = _url(project, f"/rules/{rule.id}")
    assert (await client.patch(path, headers=auth(lead), json=change)).status_code == 422
    [kept] = await _rows(sessions)
    assert (kept.match_type, kept.match_pattern, kept.team_name, kept.priority) == (
        "suite_name", "checkout*", "Payments", 0)
    assert await _events(sessions) == []


# -- importing many rules ---------------------------------------------------------


async def _bulk(client, user, project, *patterns, **values):
    rules = [{**RULE, "match_pattern": p} for p in patterns]
    return await client.post(
        _url(project, "/rules/bulk-import"), headers=auth(user), json={"rules": rules, **values})


@pytest.mark.parametrize("field", ["match_pattern", "team_name", "priority", "is_active"])
@pytest.mark.xfail(strict=True, raises=IntegrityError, reason=(
    "BUG: OwnershipRuleUpdate takes null for fields the table requires, and the edit stores it: 500, not 422"))
async def test_an_edit_refuses_null_where_a_rule_needs_a_value(client, sessions, project, lead, field):
    rule = await _rule(sessions, project)
    answer = await client.patch(_url(project, f"/rules/{rule.id}"), headers=auth(lead), json={field: None})
    assert answer.status_code == 422


@pytest.mark.xfail(strict=True, reason=(
    "BUG: a CODEOWNERS import numbers its rules 0..N (N up to 4999) and tells the operator to give a hand-made rule "
    "a priority of 1,000,000 to win over them, but the rule schema refuses anything above 1000"))
async def test_a_hand_made_rule_can_be_given_the_priority_that_beats_codeowners(client, project, lead):
    answer = await client.post(_url(project), headers=auth(lead), json={
        **RULE, "match_type": "path", "priority": codeowners_service.HAND_AUTHORED_PRIORITY_BAND})
    assert answer.status_code == 201


async def test_an_import_adds_to_or_replaces_only_this_projects_rules(client, sessions, project):
    admin = await make_user(sessions, UserRole.ADMIN)
    other = await make_project(sessions)
    await _rule(sessions, project, match_pattern="old")
    await _rule(sessions, other, match_pattern="theirs")

    added = await _bulk(client, admin, project, "a", "b")
    assert added.status_code == 201 and [r["match_pattern"] for r in added.json()] == ["a", "b"]
    assert await _patterns(sessions, project) == {"old", "a", "b"}
    assert (await _bulk(client, admin, project, "c", replace_existing=True)).status_code == 201
    assert await _patterns(sessions, project) == {"c"}
    assert await _patterns(sessions, other) == {"theirs"}
    [first, second] = [e for e in await _rows(sessions, ProjectActivityEvent)]
    assert sorted((e.context["count"], e.context["replace_existing"]) for e in (first, second)) == [
        (1, True), (2, False)]


async def test_an_import_with_one_bad_rule_or_none_replaces_nothing(client, sessions, project):
    admin = await make_user(sessions, UserRole.ADMIN)
    await _rule(sessions, project, match_pattern="old")
    assert (await _bulk(client, admin, project, "good", "", replace_existing=True)).status_code == 422
    assert (await _bulk(client, admin, project, replace_existing=True)).status_code == 422
    assert await _patterns(sessions, project) == {"old"}


# -- CODEOWNERS -------------------------------------------------------------------


async def _codeowners(client, user, project, text=None, source="text"):
    return await client.post(
        _url(project, "/codeowners/import"), headers=auth(user), json={"source": source, "text": text})


async def test_a_codeowners_file_replaces_only_the_rules_that_came_from_one(client, sessions, project, lead):
    other = await make_project(sessions)
    await _rule(sessions, project, match_pattern="by-hand")
    for owner in (project, other):
        await _rule(sessions, owner, match_type="path", match_pattern="/gone", service_name="CODEOWNERS")

    text = "# owners\n*  @acme/everyone\n/docs/  not-an-owner\n/api/  @ann bob@example.test\n"
    response = await _codeowners(client, lead, project, text)

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["imported"], body["rules_created"], body["rules_replaced"], body["source"]) == (2, 2, 1, "text")
    assert (body["coverage"]["path_rules"], body["coverage"]["codeowners_rules"]) == (2, 2)
    stored = {r.match_pattern: r for r in await _rows(sessions, project=project)}
    assert set(stored) == {"by-hand", "*", "/api/"}
    # The last matching line of a CODEOWNERS file wins, so a later line outranks an earlier one.
    assert stored["/api/"].priority > stored["*"].priority
    assert (stored["/api/"].team_name, stored["/api/"].team_contact) == ("@ann", "@ann bob@example.test")
    assert await _patterns(sessions, other) == {"/gone"}


async def test_an_import_that_cannot_be_used_keeps_the_rules_there_are(client, sessions, project, lead, monkeypatch):
    await _rule(sessions, project, match_type="path", match_pattern="/kept", service_name="CODEOWNERS")
    for text in (None, "", "  \n "):
        blank = await _codeowners(client, lead, project, text)
        assert blank.status_code == 422 and "non-empty" in blank.json()["detail"]
    monkeypatch.setattr(codeowners_service, "MAX_IMPORT_ENTRIES", 1)
    too_long = await _codeowners(client, lead, project, "/a @ann\n/b @bob\n")
    assert too_long.status_code == 422 and "cap is 1" in too_long.json()["detail"]
    assert (await _codeowners(client, lead, project, "/a @ann", source="ftp")).status_code == 422
    # No GitHub connection for this project: the answer names the reason, and nothing is fetched.
    not_connected = await _codeowners(client, lead, project, source="github")
    assert not_connected.status_code == 422 and "GitHub" in not_connected.json()["detail"]
    assert await _patterns(sessions, project) == {"/kept"}
    assert await _events(sessions) == []


async def test_a_file_from_github_is_imported_like_a_pasted_one(client, sessions, project, lead, monkeypatch):
    asked = []

    async def _fetch(_db, project_id, *, user):
        asked.append((project_id, user.id))
        return "/api/ @ann\n", "fetched:.github/CODEOWNERS"

    monkeypatch.setattr(codeowners_service, "fetch_codeowners_text", _fetch)
    response = await _codeowners(client, lead, project, "/ignored/ @bob", source="github")
    assert (response.status_code, response.json()["source"]) == (201, "github")
    assert await _patterns(sessions, project) == {"/api/"}
    assert asked == [(project.id, lead.id)]


async def test_source_roots_belong_to_a_project_that_exists(client, sessions):
    administrator = await make_user(sessions, UserRole.ADMIN)
    answer = await client.put(
        f"/api/v1/projects/{uuid.uuid4()}/ownership/source-roots", headers=auth(administrator), json={
            "roots": [{"prefix": "com.example", "root": "src/test/java"}]})
    assert (answer.status_code, answer.json()["detail"]) == (404, "Project not found")


# -- team channels ----------------------------------------------------------------


async def _channel(sessions, project, team="Payments") -> TeamNotificationChannel:
    return await save(sessions, TeamNotificationChannel(
        id=uuid.uuid4(), project_id=project.id, team_name=team, channel_type="email", target="team@example.test"))


async def test_removing_a_teams_channel_leaves_the_same_team_elsewhere_alone(client, sessions, project, lead):
    other = await make_project(sessions)
    theirs = await _channel(sessions, other)
    path = _url(project, "/team-channels/Payments")
    assert (await client.delete(path, headers=auth(lead))).status_code == 404
    await _channel(sessions, project)
    await _channel(sessions, project, "Search")
    assert (await client.delete(_url(project, "/team-channels/ Payments "), headers=auth(lead))).status_code == 204
    assert (await client.delete(path, headers=auth(lead))).status_code == 404
    assert {(c.project_id, c.team_name) for c in await _rows(sessions, TeamNotificationChannel)} == {
        (project.id, "Search"), (theirs.project_id, "Payments")}
    assert await _events(sessions) == ["team_channel.removed"]


async def test_a_team_name_is_one_to_255_characters(client, sessions, project, lead):
    body = {"channel_type": "email", "target": "team@example.test"}
    for name in ("%20", "x" * 256):
        refused = await client.put(_url(project, f"/team-channels/{name}"), headers=auth(lead), json=body)
        assert refused.status_code == 422, refused.text
    assert (await client.put(_url(project, f"/team-channels/{'x' * 255}"), headers=auth(lead), json=body)
            ).status_code == 200
    assert [len(c.team_name) for c in await _rows(sessions, TeamNotificationChannel)] == [255]


# -- who owns a failure cluster ---------------------------------------------------


async def test_a_clusters_owner_is_read_from_this_projects_newest_run(client, sessions, project):
    other, now = await make_project(sessions), datetime.now(timezone.utc)
    await _rule(sessions, project)

    async def _cluster(owner, suite, age):
        run = await save(sessions, TestRun(
            id=uuid.uuid4(), project_id=owner.id, build_number=suite, status="FAILED"))
        case = await save(sessions, TestCase(
            id=uuid.uuid4(), test_run_id=run.id, test_name="pays", suite_name=suite, status="FAILED",
            test_fingerprint=uuid.uuid4().hex))
        await save(sessions, FailureCluster(
            id=uuid.uuid4(), test_run_id=run.id, cluster_id="cl_001", label="x", member_test_ids=[str(case.id)],
            size=1, created_at=now - age))

    await _cluster(project, "inventory", timedelta(days=2))
    await _cluster(project, "checkout-web", timedelta(days=1))
    await _cluster(other, "inventory", timedelta(0))
    viewer = await make_user(sessions, UserRole.VIEWER, project)

    owned = await client.get(_url(project, "/resolve/cl_001"), headers=auth(viewer))
    assert (owned.status_code, owned.json()["team_name"], owned.json()["match_source"]) == (
        200, "Payments", "suite_name"), owned.text
    assert (await client.get(_url(project, "/resolve/cl_404"), headers=auth(viewer))).status_code == 404
    assert (await client.get(_url(other, "/resolve/cl_001"), headers=auth(viewer))).status_code == 403


# -- who may write ----------------------------------------------------------------

LEAD_WRITES = [
    ("POST", "/rules", RULE), ("PATCH", "/rules/{rule}", {"team_name": "Mine"}), ("DELETE", "/rules/{rule}", None),
    ("POST", "/codeowners/import", {"source": "text", "text": "* @ann"}),
    ("DELETE", "/team-channels/Payments", None),
]
ADMIN_WRITES = [("POST", "/rules/bulk-import", {"rules": [RULE], "replace_existing": True})]


@pytest.mark.parametrize("method,tail,body", [*LEAD_WRITES, *ADMIN_WRITES], ids=lambda v: v if isinstance(v, str) else "")
async def test_changes_need_the_role_in_this_project(client, sessions, project, method, tail, body):
    rule, channel = await _rule(sessions, project), await _channel(sessions, project)
    path = _url(project, tail.format(rule=rule.id))
    other = await make_project(sessions)
    callers = [await make_user(sessions, role, project) for role in (
        UserRole.VIEWER, UserRole.TESTER, UserRole.QA_ENGINEER, UserRole.RELEASE_MANAGER, UserRole.DEVELOPER)]
    callers.append(await make_user(sessions, UserRole.QA_LEAD, other))
    # A lead of the instance who is only a viewer here.
    guest = await make_user(sessions, UserRole.QA_LEAD)
    await save(sessions, ProjectMember(user_id=guest.id, project_id=project.id, role="VIEWER"))
    callers.append(guest)
    if (method, tail, body) in ADMIN_WRITES:
        callers.append(await make_user(sessions, UserRole.QA_LEAD, project))

    for caller in callers:
        response = await client.request(method, path, headers=auth(caller), json=body)
        assert response.status_code == 403, (caller.role, response.text)
    assert (await client.request(method, path, json=body)).status_code == 401
    assert [(r.id, r.team_name) for r in await _rows(sessions)] == [(rule.id, "Payments")]
    assert [c.id for c in await _rows(sessions, TeamNotificationChannel)] == [channel.id]
    assert await _events(sessions) == []
