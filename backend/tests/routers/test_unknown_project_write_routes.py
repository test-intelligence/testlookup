"""An administrator is a member of nothing and may write everywhere: to a project that exists, that is."""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from app.models.postgres import (
    FeatureFlag,
    InstanceRetentionPolicy,
    NotificationTransitionPolicy,
    ProjectRetentionPolicy,
    ReleaseAttributionRule,
    ReleaseGatePolicy,
    RunCadence,
    SavedView,
    ServiceOwnershipRule,
    TeamNotificationChannel,
    TestCase,
    TestRun,
    TestSuite,
    TestSuiteOwner,
    TimelineNote,
    UserRole,
    ValueMetricAssumptions,
    WorkflowDefinition,
)
from tests.agents.agent_sqlite import accept_str_uuids
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user

OWNER = {"match_type": "suite_name", "match_pattern": "checkout*", "service_name": "shop", "team_name": "Payments"}
#: address -> (method, what it stores, body); PROJECT and WRITER stand for the ids of the project and the administrator
WRITES = {
    "projects/PROJECT/ownership/rules": ("POST", ServiceOwnershipRule, OWNER),
    "projects/PROJECT/ownership/rules/bulk-import": ("POST", ServiceOwnershipRule, {"rules": [OWNER]}),
    "projects/PROJECT/ownership/codeowners/import": ("POST", ServiceOwnershipRule, {
        "source": "text", "text": "src/pay/ @example/payments"}),
    "projects/PROJECT/ownership/team-channels/Payments": ("PUT", TeamNotificationChannel, {
        "channel_type": "email", "target": "payments@example.com"}),
    "projects/PROJECT/attribution-rules": ("POST", ReleaseAttributionRule, {
        "name": "main", "match_field": "branch", "match_pattern": "main", "target_release_name": "R1"}),
    "projects/PROJECT/run-cadences": ("POST", RunCadence, {
        "timezone": "UTC", "weekdays": ["mon"], "expected_by": "09:00"}),
    "projects/PROJECT/timeline-notes": ("POST", TimelineNote, {"starts_on": "2026-11-03", "text": "Code freeze"}),
    "projects/PROJECT/workflows": ("POST", WorkflowDefinition, {
        "workflow_id": "wf.team.small", "name": "Small", "base": "offline",
        "steps": [{"id": "ingest", "agent_id": "agent.ingestion.v1"}]}),
    "projects/PROJECT/value-metrics/assumptions": ("PUT", ValueMetricAssumptions, {"triage_minutes_per_failure": 5}),
    "projects/PROJECT/retention-policy": ("PUT", ProjectRetentionPolicy, {"enabled": False, "runs_days": 90}),
    "notifications/projects/PROJECT/transition-policy": ("PUT", NotificationTransitionPolicy, {
        "transitions_enabled": False}),
    "release-gate-policies": ("POST", ReleaseGatePolicy, {"name": "Gate", "project_id": "PROJECT"}),
    "suites": ("POST", TestSuite, {"name": "Checkout", "project_id": "PROJECT"}),
    "saved-views": ("POST", SavedView, {"name": "Mine", "page": "trends", "project_id": "PROJECT"}),
    "test-management/suite-owners/API?project_id=PROJECT": ("PUT", TestSuiteOwner, {"owner_user_id": "WRITER"}),
}


@pytest.fixture
async def sessions(monkeypatch):
    accept_str_uuids(monkeypatch)
    async with database(FeatureFlag, InstanceRetentionPolicy, TestCase, TestRun,
                        *(model for _, model, _ in WRITES.values())) as maker:
        yield maker


@pytest.fixture
async def write(sessions, monkeypatch, fake_redis):
    """One administrator's write; the answer's status and the projects of the rows it left."""
    async with deployed_app(sessions, monkeypatch, fake_redis) as client:
        writer = await make_user(sessions, UserRole.ADMIN)

        async def _write(project_id, address):
            method, model, body = WRITES[address]
            content = json.dumps(body).replace("PROJECT", str(project_id)).replace("WRITER", str(writer.id))
            answer = await client.request(method, f"/api/v1/{address}".replace("PROJECT", str(project_id)), headers={
                **auth(writer), "Content-Type": "application/json"}, content=content)
            async with sessions() as db:
                return answer.status_code, list((await db.execute(select(model.project_id))).scalars())

        yield _write


@pytest.mark.parametrize("address", WRITES)
async def test_an_administrator_writes_to_a_project_without_being_a_member(sessions, write, address):
    project = await make_project(sessions)
    status, projects = await write(project.id, address)
    assert status in (200, 201)
    assert projects == [project.id]


@pytest.mark.parametrize("address", WRITES)
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "BUG: require_project_access and resolve_project_scope let an administrator through without looking the project "
    "up, and these routes do not look it up either: PostgreSQL's foreign key turns the write into a 500, not a 404"))
async def test_an_administrators_write_to_an_unknown_project_is_not_found(write, address):
    assert await write(uuid.uuid4(), address) == (404, [])
