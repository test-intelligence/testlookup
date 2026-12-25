"""Workflow validation, the outcome of an assistant's approved write, and what a browser reports about itself."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    AgentConfig,
    FlakyQuarantineRequest,
    McpWriteApproval,
    ProductUsageEvent,
    ProjectActivityEvent,
    ProjectMember,
    SettingsAuditLog,
    UserRole,
    WorkflowDefinition,
)
from app.routers import observability
from app.services import workflow_definition_service
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

APPROVALS = "/api/v1/mcp/write-approvals"
BROKEN = {"workflow_id": "wf.team.small", "name": "Small", "base": "offline",
          "steps": [{"id": "plan", "agent_id": "agent.investigator_plan.v1"}]}
SOUND = {**BROKEN, "steps": [{"id": "ingest", "agent_id": "agent.ingestion.v1"}]}
NO_EXECUTOR = "step plan: capability 'agent.investigator_plan.v1' has no workflow runtime executor"


@pytest.fixture
async def sessions():
    async with database(
            AgentConfig, FlakyQuarantineRequest, McpWriteApproval, ProductUsageEvent, WorkflowDefinition) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def viewer(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


@pytest.fixture
async def lead(sessions, project):
    return await make_user(sessions, UserRole.QA_LEAD, project)


async def _rows(sessions, model):
    async with sessions() as db:
        return (await db.execute(select(model))).scalars().all()


# ── workflow validation ──────────────────────────────────────────────────────


def _url(project, tail=""):
    return f"/api/v1/projects/{project.id}/workflows{tail}"


async def test_any_member_can_check_a_workflow_and_reads_what_is_wrong(client, sessions, project, lead, viewer):
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    await client.post(_url(project), json=BROKEN, headers=auth(lead))
    await client.post(_url(project), json={**SOUND, "workflow_id": "wf.team.sound"}, headers=auth(lead))

    async def check(workflow_id, person=viewer):
        return await client.post(_url(project, f"/{workflow_id}/validate"), headers=auth(person))

    broken = (await check("wf.team.small")).json()
    assert (broken["valid"], broken["errors"], broken["version"]) == (False, [NO_EXECUTOR], 1)
    assert [(await check(name)).json()["valid"] for name in ("wf.team.sound", "offline")] == [True, True]
    assert (await check("wf.none")).status_code == 404
    assert (await check("wf.team.small", outsider)).status_code == 403


async def test_a_broken_draft_is_neither_evaluated_nor_published(client, sessions, project, lead):
    draft = (await client.post(_url(project), json=BROKEN, headers=auth(lead))).json()
    (row,) = await _rows(sessions, WorkflowDefinition)
    digest = workflow_definition_service.definition_checksum(row.definition)

    evaluated = await client.post(_url(project, "/wf.team.small/evaluate"), json={}, headers=auth(lead))
    published = await client.post(_url(project, "/wf.team.small/publish"), headers=auth(lead), json={
        "version": draft["version"], "definition_sha256": digest})

    assert [(answer.status_code, answer.json()["detail"]["errors"]) for answer in (evaluated, published)] == [
        (422, [NO_EXECUTOR])] * 2
    (stored,) = await _rows(sessions, WorkflowDefinition)
    assert (stored.status, stored.eval_verdict, stored.published_at) == ("draft", None, None)
    assert [event.event_type for event in await _rows(sessions, ProjectActivityEvent)] == ["workflow.created"]


# ── an approved write that failed ────────────────────────────────────────────


async def test_the_assistant_reports_once_that_an_approved_write_failed(client, sessions, project, lead):
    request = await save(sessions, FlakyQuarantineRequest(
        id=uuid.uuid4(), project_id=project.id, test_fingerprint="fp-1", test_name="pays", status="QUARANTINED"))
    session, colleague = auth(lead), auth(await make_user(sessions, UserRole.QA_LEAD, project))
    proposal = (await client.post(APPROVALS, headers=session, json={
        "action": "quarantine.release", "arguments": {"request_id": str(request.id)}})).json()
    url, failure = f"{APPROVALS}/{proposal['approval_id']}/execution", {"succeeded": False, "backend_request_id": "r-1"}

    early = await client.post(url, json=failure, headers=session)
    async with sessions() as db:  # approved in another browser and handed to the assistant
        (await db.get(McpWriteApproval, uuid.UUID(proposal["approval_id"]))).status = "consumed"
        await db.commit()
    foreign = await client.post(url, json=failure, headers=colleague)
    reported = await client.post(url, json=failure, headers=session)

    assert (early.status_code, early.json()["detail"]["code"]) == (409, "approval_not_consumed")
    assert foreign.status_code == 404
    assert (reported.status_code, reported.json()["status"]) == (200, "failed")
    assert "arguments" not in reported.json()
    (stored,) = await _rows(sessions, McpWriteApproval)
    assert (stored.status, stored.arguments, stored.backend_request_id) == ("failed", {}, "r-1")
    assert [entry.action for entry in await _rows(sessions, SettingsAuditLog)].count("failed") == 1


# ── what a person may do, and what a browser reports ─────────────────────────


async def test_a_project_role_this_version_does_not_know_counts_as_a_viewer(client, sessions, project):
    person = await make_user(sessions, UserRole.QA_LEAD)
    await save(sessions, ProjectMember(
        id=uuid.uuid4(), user_id=person.id, project_id=project.id, role="RETIRED_ROLE"))
    viewer = await make_user(sessions, UserRole.VIEWER, project)

    mine, theirs = [
        (await client.get(f"/api/v1/me/permissions?project_id={project.id}", headers=auth(user))).json()
        for user in (person, viewer)]

    assert (mine["role"], mine["project_role"]) == ("QA_LEAD", "VIEWER")
    assert mine["read_permissions"] == theirs["read_permissions"]
    assert mine["write_permissions"] == theirs["write_permissions"]


async def test_a_usage_event_that_cannot_be_stored_does_not_trouble_the_person(client, sessions, viewer):
    class _DiskFull(AsyncSession):
        async def commit(self):
            raise OSError("disk full")

    session, administrator = auth(viewer), auth(await make_user(sessions, UserRole.ADMIN))

    async def track(name):
        return await client.post("/api/v1/onboarding/track", json={"event_name": name}, headers=session)

    kept = await track("tour.opened")
    sessions.class_ = _DiskFull
    lost = await track("tour.closed")
    sessions.class_ = AsyncSession

    assert [(answer.status_code, answer.json()) for answer in (kept, lost)] == [(200, {"status": "tracked"})] * 2
    everything = await client.get("/api/v1/onboarding/events?project_id=all", headers=administrator)
    assert [event["event_name"] for event in everything.json()] == ["tour.opened"]


async def test_a_browser_error_is_logged_with_its_own_time_and_bounded_context(client, monkeypatch):
    logged = []

    class _Log:
        def warning(self, _event, **fields):
            logged.append((fields["occurred_at"], fields["context"]))

    monkeypatch.setattr(observability, "logger", _Log())
    error = {"type": "error", "message": "boom", "url": "https://app.example.com/runs"}

    answer = await client.post("/api/v1/observability/frontend", json={"errors": [
        {**error, "timestamp": "2026-11-03T09:00:00Z" + "x" * 90, "context": {}},
        {**error, "timestamp": "2026-11-03T09:00:01Z", "context": {"route": "runs"}},
    ]})

    assert answer.status_code == 202
    assert [(len(when), when[:20], context) for when, context in logged] == [
        (64, "2026-11-03T09:00:00Z", {}), (20, "2026-11-03T09:00:01Z", {"route": "runs"})]
