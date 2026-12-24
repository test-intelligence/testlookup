"""Project workflows over HTTP: create, edit, fork, delete, and the project's default per base."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import MissingGreenlet

from app.models.postgres import (
    AgentConfig,
    ProjectActivityEvent,
    ProjectWorkflowDefault,
    UserRole,
    WorkflowDefinition,
)
from tests.routers.router_app import auth, database, make_project, make_user, running_app

FORK = {"workflow_id": "wf.team.fork", "name": "Team fork"}
BODY = {
    "workflow_id": "wf.team.small", "name": "Small", "base": "offline",
    "steps": [{"id": "summary", "agent_id": "agent.summary.v1"}],
}


@pytest.fixture
async def sessions():
    async with database(WorkflowDefinition, ProjectWorkflowDefault, AgentConfig) as maker:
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


def _url(project, tail="") -> str:
    return f"/api/v1/projects/{project.id}/workflows{tail}"


async def _fork(client, lead, project, source="offline", **values):
    response = await client.post(_url(project, f"/{source}/fork"), headers=auth(lead), json={**FORK, **values})
    assert response.status_code == 201, response.text
    return response.json()


async def _publish(sessions, project, workflow_id=FORK["workflow_id"], version=1):
    """The publish route needs a G4 evaluation; these tests start after it."""
    async with sessions() as db:
        row = (await db.execute(select(WorkflowDefinition).where(
            WorkflowDefinition.project_id == project.id, WorkflowDefinition.workflow_id == workflow_id,
            WorkflowDefinition.version == version))).scalar_one()
        row.status, row.published_at = "published", datetime.now(timezone.utc)
        await db.commit()


async def _rows(sessions, model):
    async with sessions() as db:
        return (await db.execute(select(model))).scalars().all()


async def _events(sessions):
    return [e.event_type for e in await _rows(sessions, ProjectActivityEvent)]


async def test_a_created_workflow_is_a_draft_of_this_project_only(client, sessions, project, lead):
    created = await client.post(_url(project), headers=auth(lead), json=BODY)
    assert created.status_code == 201, created.text
    assert (created.json()["version"], created.json()["status"]) == (1, "draft")
    again = await client.post(_url(project), headers=auth(lead), json=BODY)
    assert again.status_code == 409 and "already exists" in again.json()["detail"]
    reserved = await client.post(_url(project), headers=auth(lead), json={**BODY, "workflow_id": "offline"})
    assert reserved.status_code == 409

    other = await make_project(sessions)
    elsewhere = await make_user(sessions, UserRole.QA_LEAD, other)
    assert (await client.get(_url(other, "/wf.team.small"), headers=auth(elsewhere))).status_code == 404
    assert (await client.post(_url(other), headers=auth(elsewhere), json=BODY)).status_code == 201
    assert await _events(sessions) == ["workflow.created", "workflow.created"]


@pytest.mark.xfail(strict=True, raises=MissingGreenlet, reason=(
    "update_definition flushes an UPDATE, which expires updated_at (onupdate=now()); serialize() then lazy-loads "
    "it outside the greenlet, so saving a changed draft is a 500 and nothing is stored"))
async def test_editing_a_draft_keeps_its_version(client, sessions, project, lead):
    await client.post(_url(project), headers=auth(lead), json=BODY)
    draft = await client.put(
        _url(project, "/wf.team.small"), headers=auth(lead), json={**BODY, "name": "Renamed"})
    assert (draft.status_code, draft.json()["version"], draft.json()["created_version"]) == (200, 1, False)
    assert [(r.version, r.name) for r in await _rows(sessions, WorkflowDefinition)] == [(1, "Renamed")]


async def test_editing_a_published_workflow_starts_the_next_version(client, sessions, project, lead):
    await client.post(_url(project), headers=auth(lead), json=BODY)
    await _publish(sessions, project, "wf.team.small")
    following = await client.put(
        _url(project, "/wf.team.small"), headers=auth(lead), json={**BODY, "name": "Second"})
    assert (following.status_code, following.json()["version"], following.json()["created_version"]) == (200, 2, True)
    rows = sorted(await _rows(sessions, WorkflowDefinition), key=lambda r: r.version)
    assert [(r.version, r.name, r.status) for r in rows] == [(1, "Small", "published"), (2, "Second", "draft")]


async def test_an_edit_that_names_another_or_no_workflow_is_refused(client, sessions, project, lead):
    missing = await client.put(_url(project, "/wf.team.small"), headers=auth(lead), json=BODY)
    assert missing.status_code == 404
    await client.post(_url(project), headers=auth(lead), json=BODY)
    mismatch = await client.put(
        _url(project, "/wf.team.small"), headers=auth(lead), json={**BODY, "workflow_id": "wf.other"})
    assert mismatch.status_code == 409
    assert (await client.put(_url(project, "/offline"), headers=auth(lead), json=BODY)).status_code == 405
    assert [r.name for r in await _rows(sessions, WorkflowDefinition)] == ["Small"]


async def test_a_draft_can_be_deleted_and_a_published_version_cannot(client, sessions, project, lead):
    await _fork(client, lead, project)
    await _publish(sessions, project)
    path = _url(project, f"/{FORK['workflow_id']}")
    refused = await client.delete(path, headers=auth(lead))
    assert refused.status_code == 409 and len(await _rows(sessions, WorkflowDefinition)) == 1

    draft = await _fork(client, lead, project, workflow_id="wf.team.draft")
    assert (await client.delete(_url(project, "/wf.team.draft"), headers=auth(lead))).status_code == 204
    assert (await client.delete(_url(project, "/wf.team.draft"), headers=auth(lead))).status_code == 404
    assert (await client.delete(_url(project, "/deep"), headers=auth(lead))).status_code == 405
    assert [r.workflow_id for r in await _rows(sessions, WorkflowDefinition)] == [FORK["workflow_id"]]
    deleted = [e for e in await _rows(sessions, ProjectActivityEvent) if e.event_type == "workflow.deleted"]
    assert [str(e.entity_id) for e in deleted] == [draft["id"]]


async def test_a_fork_copies_the_steps_under_its_own_name(client, sessions, project, lead):
    source = (await client.get(_url(project, "/offline"), headers=auth(lead))).json()
    fork = await _fork(client, lead, project, description="ours")
    assert (fork["workflow_id"], fork["name"], fork["base"], fork["status"], fork["version"]) == (
        "wf.team.fork", "Team fork", "offline", "draft", 1)
    assert [(x["id"], x["agent_id"]) for x in fork["definition"]["steps"]] == [
        (x["id"], x["agent_id"]) for x in source["definition"]["steps"]]
    taken = await client.post(_url(project, "/deep/fork"), headers=auth(lead), json=FORK)
    assert taken.status_code == 409
    unknown = await client.post(_url(project, "/wf.nope/fork"), headers=auth(lead), json={**FORK, "workflow_id": "wf.x"})
    assert unknown.status_code == 404


async def test_a_workflow_of_another_project_cannot_be_forked_or_made_the_default(client, sessions, project, lead):
    await _fork(client, lead, project)
    await _publish(sessions, project)
    other = await make_project(sessions)
    elsewhere = await make_user(sessions, UserRole.QA_LEAD, other)
    forked = await client.post(
        _url(other, f"/{FORK['workflow_id']}/fork"), headers=auth(elsewhere), json={**FORK, "workflow_id": "wf.copy"})
    default = await client.put(
        _url(other, "/defaults/offline"), headers=auth(elsewhere), json={"workflow_id": FORK["workflow_id"]})
    assert (forked.status_code, default.status_code) == (404, 404)
    assert await _rows(sessions, ProjectWorkflowDefault) == []


async def _defaults(client, user, project) -> dict:
    body = (await client.get(_url(project, "/defaults"), headers=auth(user))).json()
    return {d["base"]: d for d in body["defaults"]}


async def test_a_default_is_set_replaced_and_cleared(client, sessions, project, lead):
    await _fork(client, lead, project)
    await _publish(sessions, project)
    path = _url(project, "/defaults/offline")

    latest = await client.put(path, headers=auth(lead), json={"workflow_id": FORK["workflow_id"]})
    assert latest.status_code == 200, latest.text
    assert (latest.json()["source"], latest.json()["resolved_ref"], latest.json()["workflow_version"]) == (
        "project_default", "wf.team.fork@1", None)
    pinned = await client.put(path, headers=auth(lead), json={"workflow_id": FORK["workflow_id"], "workflow_version": 1})
    assert pinned.json()["workflow_version"] == 1
    assert [(r.project_id, r.base, r.updated_by) for r in await _rows(sessions, ProjectWorkflowDefault)] == [
        (project.id, "offline", lead.id)]
    assert (await _defaults(client, lead, project))["deep"]["source"] == "builtin"

    assert (await client.delete(path, headers=auth(lead))).status_code == 204
    assert (await client.delete(path, headers=auth(lead))).status_code == 204  # nothing left: nothing recorded
    assert (await _defaults(client, lead, project))["offline"]["resolved_ref"].startswith("offline@")
    assert (await _events(sessions))[1:] == [
        "workflow.default_set", "workflow.default_set", "workflow.default_cleared"]
    set_events = [e for e in await _rows(sessions, ProjectActivityEvent) if e.event_type == "workflow.default_set"]
    assert sorted((str(e.context["previous"]), str(e.context["version"])) for e in set_events) == [
        ("builtin", "latest"), ("wf.team.fork", "1")]


async def test_a_default_whose_workflow_is_gone_can_still_be_cleared(client, sessions, project, lead):
    async with sessions() as db:
        db.add(ProjectWorkflowDefault(project_id=project.id, base="deep", workflow_id="wf.gone", workflow_version=4,
                                      updated_at=datetime.now(timezone.utc)))
        await db.commit()
    assert (await _defaults(client, lead, project))["deep"]["state"] == "unavailable"
    assert (await client.delete(_url(project, "/defaults/deep"), headers=auth(lead))).status_code == 204
    assert await _rows(sessions, ProjectWorkflowDefault) == []
    [event] = await _rows(sessions, ProjectActivityEvent)
    assert event.entity_label == "wf.gone"


async def test_what_cannot_be_a_default(client, sessions, project, lead):
    await _fork(client, lead, project)  # a draft of the offline base
    draft = await client.put(
        _url(project, "/defaults/offline"), headers=auth(lead), json={"workflow_id": FORK["workflow_id"]})
    await _publish(sessions, project)
    wrong_base = await client.put(
        _url(project, "/defaults/deep"), headers=auth(lead), json={"workflow_id": FORK["workflow_id"]})
    live = await client.put(
        _url(project, "/defaults/live"), headers=auth(lead), json={"workflow_id": FORK["workflow_id"]})
    builtin = await client.put(_url(project, "/defaults/offline"), headers=auth(lead), json={"workflow_id": "offline"})
    unknown_pin = await client.put(_url(project, "/defaults/offline"), headers=auth(lead),
                                   json={"workflow_id": FORK["workflow_id"], "workflow_version": 9})
    assert [r.status_code for r in (draft, wrong_base, live, builtin)] == [422] * 4
    assert unknown_pin.status_code in (404, 422)
    assert (await client.delete(_url(project, "/defaults/live"), headers=auth(lead))).status_code == 422
    assert await _rows(sessions, ProjectWorkflowDefault) == []


async def test_a_default_that_no_longer_validates_is_refused_with_the_errors(client, sessions, project, lead):
    fork = await _fork(client, lead, project)
    await _publish(sessions, project)
    async with sessions() as db:
        row = await db.get(WorkflowDefinition, uuid.UUID(fork["id"]))
        row.definition = {**row.definition, "steps": [{"id": "x", "agent_id": "agent.no-such.v1"}], "edges": []}
        await db.commit()
    response = await client.put(
        _url(project, "/defaults/offline"), headers=auth(lead), json={"workflow_id": FORK["workflow_id"]})
    assert response.status_code == 422 and response.json()["detail"]["errors"]
    assert await _rows(sessions, ProjectWorkflowDefault) == []


WRITES = [
    ("POST", "", BODY), ("PUT", "/wf.team.fork", {**BODY, "workflow_id": "wf.team.fork"}),
    ("DELETE", "/wf.team.fork", None), ("POST", "/offline/fork", {**FORK, "workflow_id": "wf.more"}),
    ("PUT", "/defaults/offline", {"workflow_id": "wf.team.fork"}), ("DELETE", "/defaults/offline", None),
]


@pytest.mark.parametrize("method,tail,body", WRITES, ids=[f"{m} {t}" for m, t, _ in WRITES])
async def test_writes_need_a_lead_of_this_project(client, sessions, project, lead, method, tail, body):
    await _fork(client, lead, project)
    other = await make_project(sessions)
    callers = [await make_user(sessions, role, project) for role in (
        UserRole.VIEWER, UserRole.TESTER, UserRole.QA_ENGINEER, UserRole.PROJECT_MANAGER, UserRole.DEVELOPER)]
    callers.append(await make_user(sessions, UserRole.QA_LEAD, other))
    before = [(r.workflow_id, r.name) for r in await _rows(sessions, WorkflowDefinition)]
    for caller in callers:
        response = await client.request(method, _url(project, tail), headers=auth(caller), json=body)
        assert response.status_code == 403, (caller.role, response.text)
    assert [(r.workflow_id, r.name) for r in await _rows(sessions, WorkflowDefinition)] == before
    assert (await client.get(_url(project), headers=auth(callers[-1]))).status_code == 403
    assert (await client.get(_url(project), headers=auth(callers[0]))).status_code == 200
