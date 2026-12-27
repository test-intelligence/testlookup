"""Writes to a release (``/api/v1/releases``) and the rules that attribute runs to one (``.../attribution-rules``)."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select, text

from app.models.postgres import (
    Defect,
    FeatureFlag,
    ProjectActivityEvent,
    Release,
    ReleaseAttributionRule,
    ReleaseGateDecision,
    ReleaseGatePolicy,
    ReleasePhase,
    ReleaseTestRunLink,
    RetentionHold,
    TestCase,
    TestRun,
    UserRole,
)
from app.services import gitlab_release_sync
from tests.agents.agent_sqlite import accept_str_uuids
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

RELEASES = "/api/v1/releases"
DAY = datetime(2026, 6, 1, tzinfo=timezone.utc)


@pytest.fixture
async def sessions(monkeypatch):
    accept_str_uuids(monkeypatch)
    async with database(Release, ReleasePhase, ReleaseTestRunLink, ReleaseGateDecision, ReleaseAttributionRule,
                        ReleaseGatePolicy, RetentionHold, TestRun, TestCase, Defect, FeatureFlag) as maker:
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


@pytest.fixture
async def outsider(sessions):
    return await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))


@pytest.fixture
async def release(sessions, project):
    return await save(sessions, Release(id=uuid.uuid4(), project_id=project.id, name="2.4.0", status="planning"))


async def _rows(sessions, model):
    async with sessions() as db:
        return (await db.execute(select(model).order_by(text("rowid")))).scalars().all()


async def _events(sessions):
    return [(e.event_type, e.entity_label, e.context or {}) for e in await _rows(sessions, ProjectActivityEvent)]


# -- the release ------------------------------------------------------------------


async def test_closing_a_release_is_recorded_once_and_a_resent_value_never(client, sessions, lead, release):
    async def change(**body):
        answer = await client.put(f"{RELEASES}/{release.id}", headers=auth(lead), json=body)
        assert answer.status_code == 200, answer.text
        return answer.json()

    assert (await change(name="2.4.0", status=" Planning "))["status"] == "planning"
    assert await _events(sessions) == []
    assert (await change(status="Released"))["status"] == "released"
    await change(status="released")
    await change(name="2.4.0 GA")
    assert [(kind, label, context.get("changed")) for kind, label, context in await _events(sessions)] == [
        ("release.updated", "2.4.0", "status"), ("release.closed", "2.4.0", None),
        ("release.updated", "2.4.0 GA", "name")]
    closed = (await _rows(sessions, ProjectActivityEvent))[1]
    assert (closed.diff["before"], closed.diff["after"]) == ({"status": "planning"}, {"status": "released"})


async def test_the_list_refuses_an_id_that_is_no_project(client, lead):
    refused = await client.get(RELEASES, headers=auth(lead), params={"project_id": "not-an-id"})
    assert (refused.status_code, refused.json()["detail"]) == (400, "Invalid project_id")


async def test_phases_are_added_by_a_lead_and_removed_by_an_administrator(
        client, sessions, project, lead, outsider, release):
    phases, admin = f"{RELEASES}/{release.id}/phases", await make_user(sessions, UserRole.ADMIN)
    engineer = await make_user(sessions, UserRole.QA_ENGINEER, project)
    added = await client.post(phases, headers=auth(lead), json={"name": " Smoke ", "phase_type": "QA_Testing"})
    assert (added.status_code, added.json()["name"], added.json()["phase_type"]) == (201, "Smoke", "qa_testing"), added.text
    assert (await client.post(phases, headers=auth(lead), json={"name": "Soak"})).json()["order_index"] == 1
    assert (await client.post(phases, headers=auth(lead), json={"name": "SMOKE"})).status_code == 409
    for user in (engineer, outsider):
        assert (await client.post(phases, headers=auth(user), json={"name": "Mine"})).status_code == 403
    missing = await client.post(f"{RELEASES}/{uuid.uuid4()}/phases", headers=auth(admin), json={"name": "Lost"})
    assert missing.status_code == 404

    phase = f"{phases}/{added.json()['id']}"
    assert (await client.delete(phase, headers=auth(lead))).status_code == 403
    assert (await client.delete(f"{phases}/{uuid.uuid4()}", headers=auth(admin))).status_code == 404
    other = await save(sessions, Release(id=uuid.uuid4(), project_id=project.id, name="2.5.0", status="planning"))
    foreign = await client.delete(f"{RELEASES}/{other.id}/phases/{added.json()['id']}", headers=auth(admin))
    assert foreign.status_code == 404
    assert [row.name for row in await _rows(sessions, ReleasePhase)] == ["Smoke", "Soak"]
    assert (await client.delete(phase, headers=auth(admin))).status_code == 204
    assert [row.name for row in await _rows(sessions, ReleasePhase)] == ["Soak"]
    assert [(kind, label, context["phase"]) for kind, label, context in await _events(sessions)] == [
        ("release.phase_added", "2.4.0", "Smoke"), ("release.phase_added", "2.4.0", "Soak"),
        ("release.phase_deleted", "2.4.0", "Smoke")]


async def _verdicts(sessions):
    return [(row.verdict, row.created_by_id) for row in await _rows(sessions, ReleaseGateDecision)]


async def test_a_gate_preview_records_nothing_and_an_evaluation_does(
        client, sessions, project, lead, outsider, release):
    gate, admin = f"{RELEASES}/{release.id}/gate", await make_user(sessions, UserRole.ADMIN)
    preview = await client.post(f"{gate}/evaluate", headers=auth(lead), params={"record": "false"})
    assert (preview.status_code, preview.json()["recorded"], preview.json()["decision_id"]) == (200, False, None), preview.text
    by_agent = await client.post(f"{gate}/evaluate", params={"record": "false"}, headers={
        **auth(lead), "X-MCP-Write-Approval": str(uuid.uuid4())})
    assert (by_agent.status_code, "only dispatch a recorded" in by_agent.json()["detail"]) == (409, True)
    engineer = await make_user(sessions, UserRole.QA_ENGINEER, project)
    for user in (engineer, outsider):
        assert (await client.post(f"{gate}/evaluate", headers=auth(user))).status_code == 403
    assert await _verdicts(sessions) == []

    unread = await client.get(gate, headers=auth(engineer))
    assert (unread.status_code, unread.json()["detail"]) == (404, "This release has not been evaluated yet")
    for address in (f"{RELEASES}/{uuid.uuid4()}/gate", f"{RELEASES}/{uuid.uuid4()}/gate?project_id={project.id}",
                    f"{RELEASES}/2.4.0/gate?project_id={project.id}"):
        missing = await client.get(address, headers=auth(admin))
        assert (missing.status_code, missing.json()["detail"]) == (404, "Release not found"), address

    evaluated = await client.post(f"{gate}/evaluate", headers=auth(lead))
    assert (evaluated.status_code, evaluated.json()["recorded"]) == (200, True), evaluated.text
    assert await _verdicts(sessions) == [("NOT_EVALUATED", lead.id)]
    assert (await client.get(gate, headers=auth(engineer))).json()["verdict"] == "NOT_EVALUATED"
    mismatch = await client.get(gate, headers=auth(admin), params={"project_id": str(uuid.uuid4())})
    assert (mismatch.status_code, mismatch.json()["detail"]) == (409, "Release is outside the requested project")


async def test_pr_review_requires_project_opt_in_and_records_missing_evidence(client, sessions, project, lead, release):
    gate = f"{RELEASES}/{release.id}/gate/evaluate"

    def policy(project_id):
        return ReleaseGatePolicy(
            project_id=project_id, version=1, name="Review PR tests", created_by=lead.id,
            rules={"rules": [{"type": "pr_draft_review", "id": "pr", "name": "Review", "enabled": True}]},
            is_active=True, is_draft=False,
        )

    await save(sessions, policy(None))
    preview = await client.post(gate, headers=auth(lead), params={"record": "false"})
    assert preview.status_code == 200, preview.text
    assert preview.json()["pr_drafts"]["required"] is False
    local = await save(sessions, policy(project.id))
    result = await client.post(gate, headers=auth(lead))
    assert result.status_code == 200, result.text
    drafts = result.json()["pr_drafts"]
    assert drafts["required"] is True and drafts["verdict"] == "NOT_EVALUATED"
    assert "PR test evidence is incomplete." in result.json()["blocking_reasons"]
    [record] = await _rows(sessions, ReleaseGateDecision)
    assert record.policy_id == local.id and record.policy_snapshot["pr_drafts"] == drafts


async def test_a_release_nobody_has_is_not_evaluated(client, sessions):
    """Nobody looked the release up for an administrator: the verdict broke the foreign key, a 500."""
    admin = await make_user(sessions, UserRole.ADMIN)
    answer = await client.post(f"{RELEASES}/{uuid.uuid4()}/gate/evaluate", headers=auth(admin))
    assert (answer.status_code, await _verdicts(sessions)) == (404, [])


async def test_a_comparison_needs_a_baseline_with_enough_evidence(client, sessions, project, lead, outsider, release):
    async def compare(user=lead):
        return await client.get(f"{RELEASES}/{release.id}/gate/baseline", headers=auth(user))

    first = await compare()
    assert (first.status_code, first.json()) == (200, {"comparable": False, "reason": "this release has no baseline"})
    earlier = await save(sessions, Release(id=uuid.uuid4(), project_id=project.id, name="2.3.0", status="released"))
    async with sessions() as db:
        (await db.get(Release, release.id)).baseline_release_id = earlier.id
        await db.commit()
    thin = (await compare()).json()
    assert (thin["comparable"], thin["reason"]) == (False, "this release is below the evidence floor")
    assert (await compare(outsider)).status_code == 403


async def test_gitlab_milestones_become_releases(client, sessions, project, lead, outsider, monkeypatch):
    async def sync(user=lead):
        return await client.post(f"{RELEASES}/sync", headers=auth(user), json={
            "project_id": str(project.id), "source": "gitlab"})

    async def _found(_db, _project_id):
        return [{"id": 7, "iid": 1, "title": "3.0.0", "web_url": "https://gitlab.example.test/m/1"}]

    monkeypatch.setattr(gitlab_release_sync, "_milestones", _found)
    assert (await sync(outsider)).status_code == 403
    assert await _rows(sessions, Release) == []
    answer = await sync()
    assert (answer.status_code, answer.json()["source"], answer.json()["created"]) == (200, "gitlab", 1), answer.text
    [stored] = await _rows(sessions, Release)
    assert (stored.name, stored.project_id, stored.source_system) == ("3.0.0", project.id, "gitlab")
    assert await _events(sessions) == [("release.synced_external", "3.0.0", {"provider": "GitLab"})]

    for error, status, said in (
            (gitlab_release_sync.GitLabSyncUnavailable("No GitLab project is linked."), 503, "No GitLab project is linked."),
            (httpx.ConnectError("https://gitlab.example.test refused"), 502, "Could not reach GitLab: ConnectError")):
        async def _fails(_db, _project_id, error=error):
            raise error

        monkeypatch.setattr(gitlab_release_sync, "_milestones", _fails)
        failed = await sync()
        assert (failed.status_code, failed.json()["detail"]) == (status, said)
    assert len(await _rows(sessions, Release)) == 1


# -- attribution rules ------------------------------------------------------------


RULE = {"name": "Release branches", "match_field": "branch", "match_pattern": "release/2.5*",
        "target_release_name": "2.5"}


def _rules_url(project, rule=None):
    return f"/api/v1/projects/{project.id}/attribution-rules" + (f"/{getattr(rule, 'id', rule)}" if rule else "")


async def _rule(sessions, project, name, **values):
    return await save(sessions, ReleaseAttributionRule(**{
        **RULE, "id": uuid.uuid4(), "project_id": project.id, "name": name, "priority": 100, "is_enabled": True,
        "created_at": DAY, **values}))


async def _stored_rules(sessions):
    return [(r.name, r.match_field, r.match_pattern, r.priority, r.is_enabled)
            for r in await _rows(sessions, ReleaseAttributionRule)]


async def test_rules_are_listed_in_the_order_they_are_tried(client, sessions, project, lead, outsider):
    await _rule(sessions, project, "third", created_at=DAY + timedelta(days=1))
    await _rule(sessions, project, "second")
    await _rule(sessions, project, "first", priority=5, created_at=DAY + timedelta(days=9))
    await _rule(sessions, await make_project(sessions), "theirs")
    listed = await client.get(_rules_url(project), headers=auth(lead))
    assert ([r["name"] for r in listed.json()["items"]], listed.json()["total"]) == (["first", "second", "third"], 3)
    assert (await client.get(_rules_url(project), headers=auth(outsider))).status_code == 403


async def test_a_rule_is_created_edited_switched_and_deleted(client, sessions, project, lead):
    made = await client.post(_rules_url(project), headers=auth(lead), json=RULE)
    assert (made.status_code, made.json()["priority"], made.json()["is_enabled"]) == (201, 100, True), made.text
    path = _rules_url(project, made.json()["id"])

    async def change(**body):
        answer = await client.put(path, headers=auth(lead), json=body)
        assert answer.status_code == 200, answer.text
        return answer.json()

    assert (await change(priority=5, match_pattern="release/2.6*"))["priority"] == 5
    assert (await change(is_enabled=False))["is_enabled"] is False
    assert (await change(is_enabled=False, name=None))["name"] == RULE["name"]  # nothing changes, nothing is recorded
    assert (await change(is_enabled=True))["is_enabled"] is True
    await change(is_enabled=False, priority=6)
    assert await _stored_rules(sessions) == [("Release branches", "branch", "release/2.6*", 6, False)]
    assert (await client.delete(path, headers=auth(lead))).status_code == 204
    assert await _stored_rules(sessions) == []
    events = await _events(sessions)
    assert [(kind.removeprefix("attribution_rule."), context.get("changed")) for kind, _label, context in events] == [
        ("created", None), ("updated", "match_pattern, priority"), ("disabled", "is_enabled"),
        ("enabled", "is_enabled"), ("updated", "is_enabled, priority"), ("deleted", None)]
    assert {label for _kind, label, _context in events} == {"Release branches"}
    assert events[-1][2]["match_pattern"] == "release/2.6*"  # what was removed stays readable


@pytest.mark.parametrize("change,status", [
    ({"match_field": "commit"}, 422), ({"match_field": "BRANCH"}, 422), ({"match_pattern": ""}, 422),
    ({"priority": 10_001}, 422), ({"priority": -1}, 422), ({"target_release_name": ""}, 422), ({"name": ""}, 422)])
async def test_a_rule_that_could_never_match_is_refused(client, sessions, project, lead, change, status):
    rule = await _rule(sessions, project, "kept")
    before = await _stored_rules(sessions)
    assert (await client.post(_rules_url(project), headers=auth(lead), json={**RULE, **change})).status_code == status
    assert (await client.put(_rules_url(project, rule), headers=auth(lead), json=change)).status_code == status
    assert await _stored_rules(sessions) == before and await _events(sessions) == []


async def test_rules_belong_to_the_leads_of_their_project(client, sessions, project, lead, outsider):
    rule = await _rule(sessions, project, "ours")
    theirs = await _rule(sessions, await make_project(sessions), "theirs")
    before = await _stored_rules(sessions)
    engineer = await make_user(sessions, UserRole.QA_ENGINEER, project)
    for user in (engineer, outsider):
        assert (await client.post(_rules_url(project), headers=auth(user), json=RULE)).status_code == 403
        assert (await client.put(_rules_url(project, rule), headers=auth(user), json={"priority": 1})).status_code == 403
        assert (await client.delete(_rules_url(project, rule), headers=auth(user))).status_code == 403
    for unknown in (theirs, uuid.uuid4(), "not-an-id"):
        assert (await client.put(_rules_url(project, unknown), headers=auth(lead), json={"priority": 1})).status_code == 404
        assert (await client.delete(_rules_url(project, unknown), headers=auth(lead))).status_code == 404
    assert await _stored_rules(sessions) == before and await _events(sessions) == []
