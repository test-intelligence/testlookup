"""What a project's people see of its AI agents: remembered failures, proposed actions, configuration, principals."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select, text

from app.core.config import settings
from app.models.postgres import (
    AccessAuditLog,
    AgentActionDispatchOutbox,
    AgentActionLedger,
    AgentConfig,
    AgentInvestigation,
    AgentMemoryEntry,
    AgentPermissionGrant,
    AgentPipelineRun,
    AIEvalGateRun,
    FeatureFlag,
    ProjectActivityEvent,
    ReviewRequest,
    TestRun as RunRow,
    UserRole,
)
from app.services import agent_action_queue_service, agent_config_service, agent_memory_service
from app.services import pipeline_event_log
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

NOW = datetime(2026, 10, 1, 9, tzinfo=timezone.utc)
AGENT = "agent.summary.v1"


@pytest.fixture
async def sessions():
    async with database(RunRow, AgentMemoryEntry, AgentActionLedger, AgentActionDispatchOutbox, AgentPipelineRun,
                        ReviewRequest, AgentConfig, AIEvalGateRun, AgentPermissionGrant, AgentInvestigation,
                        FeatureFlag) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def team(sessions):
    ours, theirs = await make_project(sessions), await make_project(sessions)
    return SimpleNamespace(
        ours=ours, theirs=theirs, url=f"/api/v1/projects/{ours.id}", admin=await make_user(sessions, UserRole.ADMIN),
        lead=await make_user(sessions, UserRole.QA_LEAD, ours), viewer=await make_user(sessions, UserRole.VIEWER, ours),
        engineer=await make_user(sessions, UserRole.QA_ENGINEER, ours),
        outsider=await make_user(sessions, UserRole.QA_LEAD, theirs))


# -- remembered failures ------------------------------------------------------------------------------------------


@pytest.fixture
async def memory(sessions, team):
    """Three live entries of our run (one per minute), two that are no longer in force, one of another project."""
    run, empty = [RunRow(id=uuid.uuid4(), project_id=team.ours.id, build_number=b, status="FAILED") for b in "12"]
    foreign = RunRow(id=uuid.uuid4(), project_id=team.theirs.id, build_number="9", status="FAILED")

    def _entry(name, minute, kind="cluster", of=run, **values):
        return AgentMemoryEntry(id=uuid.uuid4(), project_id=of.project_id, run_id=of.id, entity_type=kind, entity_id=name,
                                source_type="pipeline_agent", trust_level="derived", error_signature=f"timeout {name}",
                                created_at=NOW + timedelta(minutes=minute), **{"lifecycle_status": "active", **values})

    rows = {e.entity_id: e for e in (
        _entry("a", 0), _entry("b", 1, "analysis"), _entry("c", 2),
        _entry("replaced", 3, lifecycle_status="superseded"),
        _entry("old", 4, expires_at=datetime.now(timezone.utc) - timedelta(days=1)), _entry("foreign", 5, of=foreign))}
    await save(sessions, run, empty, foreign, *rows.values())
    return SimpleNamespace(run=run, empty=empty, foreign=foreign, rows=rows)


async def test_the_memory_of_a_project_is_paged_and_leaves_out_what_is_no_longer_true(client, team, memory):
    url = f"/api/v1/memory/projects/{team.ours.id}"

    async def _page(**params):
        body = (await client.get(url, params=params, headers=auth(team.viewer))).json()
        return [e["entity_id"] for e in body["items"]], body["total"]

    assert await _page() == (["c", "b", "a"], 3)
    assert await _page(entity_type="cluster") == (["c", "a"], 2)
    assert await _page(page=2, size=2) == (["a"], 3)
    assert (await client.get(url, headers=auth(team.outsider))).status_code == 403


async def test_a_runs_memory_is_grouped_by_kind_in_the_order_it_was_learned(client, team, memory):
    url = "/api/v1/memory/runs/{}/timeline"
    body = (await client.get(url.format(memory.run.id), headers=auth(team.viewer))).json()

    assert {kind: [e["entity_id"] for e in entries] for kind, entries in body["entries_by_type"].items()} == {
        "cluster": ["a", "c"], "analysis": ["b"]}
    assert (body["total_entries"], body["project_id"]) == (3, str(team.ours.id))
    for run, said in ((memory.empty, "No memory entries found for this run"), (memory.foreign, "Test run not found")):
        response = await client.get(url.format(run.id), headers=auth(team.viewer))
        assert (response.status_code, response.json()["detail"]) == (404, said)


async def test_a_similar_failure_is_recalled_from_this_project_only(client, team, memory, monkeypatch):
    asked = []

    async def _nearest(**query):
        asked.append(query)
        return [{"entry_id": str(memory.rows[name].id), "similarity": s, "distance": 1 - s}
                for name, s in (("a", 0.5), ("foreign", 0.99), ("c", 0.9), ("old", 0.8))]

    monkeypatch.setattr(agent_memory_service, "_query_similar_vectors", _nearest)
    url = f"/api/v1/memory/projects/{team.ours.id}/recall"
    body = (await client.post(url, json={"error_signature": "timeout x", "limit": 5}, headers=auth(team.viewer))).json()

    assert [(r["memory"]["entity_id"], r["similarity"]) for r in body["results"]] == [("c", 0.9), ("a", 0.5)]
    assert body["total_found"] == 2 and body["results"][0]["retrieval_audit"]["rank"] == 2  # behind the foreign one
    assert (asked[0]["project_id"], asked[0]["limit"]) == (str(team.ours.id), 5)
    assert (await client.post(url, json={"error_signature": "tim"}, headers=auth(team.viewer))).status_code == 422
    assert (await client.post(url, json={"error_signature": "timeout"}, headers=auth(team.outsider))).status_code == 403

    async def _nothing(**_query):
        return []

    monkeypatch.setattr(agent_memory_service, "_query_similar_vectors", _nothing)
    empty = (await client.post(url, json={"error_signature": "timeout x"}, headers=auth(team.viewer))).json()
    assert (empty["results"], empty["total_found"], empty["retrieval_audit"]) == ([], 0, None)


# -- proposed actions ----------------------------------------------------------------------------------------------------


def _action(project, target, status="pending_review", minute=0, **values):
    return AgentActionLedger(
        id=uuid.uuid4(), project_id=project.id, action_type="decision_report_action", target_type="release_item",
        target_id=target, status=status, approval_required=True, idempotency_key=uuid.uuid4().hex, request_sha256="a" * 64,
        request_payload={"proposing_agent_id": "agent.decision_report.v1", "action_id": target, "title": target},
        created_at=NOW + timedelta(minutes=minute), updated_at=NOW + timedelta(minutes=minute), **values)


async def test_the_action_queue_shows_the_oldest_first_and_only_this_projects(client, sessions, team):
    await save(sessions, _action(team.ours, "late", minute=5), _action(team.ours, "early"),
               _action(team.ours, "done", "rejected"), _action(team.theirs, "foreign"))

    async def _targets(**params):
        body = (await client.get(f"{team.url}/agent-actions", params=params, headers=auth(team.lead))).json()
        return [a["target_id"] for a in body["items"]], body["total"]

    assert await _targets(view="pending") == (["early", "late"], 2)
    assert await _targets(view="pending", limit=1) == (["early"], 2)
    assert await _targets(view="decided") == (["done"], 1)
    assert await _targets(status="rejected") == (["done"], 1)


async def test_only_a_lead_of_the_project_reads_the_queue_or_decides(client, sessions, team):
    row = _action(team.ours, "waiting")
    await save(sessions, row)
    for person in (team.viewer, team.engineer, team.outsider):
        assert (await client.get(f"{team.url}/agent-actions", headers=auth(person))).status_code == 403
        assert (await _decide(client, team, row, person=person)).status_code == 403
    assert await _written(sessions, row) == ("pending_review", [], [])


@pytest.mark.parametrize("params,code", [
    ({"view": "all"}, "view_invalid"), ({"status": "open"}, "status_invalid"),
    ({"view": "pending", "status": "rejected"}, "view_and_status")])
async def test_a_queue_filter_that_means_nothing_is_refused_with_its_code(client, team, params, code):
    response = await client.get(f"{team.url}/agent-actions", params=params, headers=auth(team.lead))
    assert (response.status_code, response.json()["detail"]["code"]) == (422, code)


async def _decide(client, team, row, status="approved", person=None, **body):
    return await client.patch(f"{team.url}/agent-actions/{row.id}", json={"status": status, **body},
                              headers=auth(person or team.lead))


async def _written(sessions, row) -> tuple:
    async with sessions() as db:
        audits = (await db.execute(select(AccessAuditLog.action))).scalars().all()
        events = (await db.execute(select(ProjectActivityEvent.event_type))).scalars().all()
        return (await db.get(AgentActionLedger, row.id)).status, audits, events


async def test_an_action_is_decided_even_when_its_pipelines_log_cannot_be_written(client, sessions, team, monkeypatch):
    async def _down(*_args, **_kwargs):
        raise ConnectionError("no event log")

    monkeypatch.setattr(pipeline_event_log, "emit_event", _down)
    alone = _action(team.ours, "alone")
    of_a_pipeline = _action(team.ours, "of a pipeline", pipeline_run_id=uuid.uuid4())
    await save(sessions, alone, of_a_pipeline)

    approved = await _decide(client, team, alone)
    denied = await _decide(client, team, of_a_pipeline, "rejected", reason_code="other")

    assert (approved.status_code, approved.json()["status"], approved.json()["approved_by"]) == (
        200, "approved", str(team.lead.id)), approved.text
    assert (denied.status_code, denied.json()["rejection_reason_code"]) == (200, "other"), denied.text
    status, audits, events = await _written(sessions, of_a_pipeline)
    assert status == "rejected" and sorted(audits) == ["agent_action.approved", "agent_action.rejected"]
    assert sorted(events) == ["agent.action_approved", "agent.action_denied"]


@pytest.mark.parametrize("meanwhile,answer,code", [
    ("rejected", 409, "action_transition_invalid"), ("deleted", 404, "action_not_found")])
async def test_a_decision_that_lost_a_race_changes_nothing(client, sessions, team, monkeypatch, meanwhile, answer, code):
    row = _action(team.ours, "raced")
    await save(sessions, row)

    async def _decided_first(db, *, action, spec, approver):
        if meanwhile == "deleted":
            await db.execute(delete(AgentActionLedger).where(AgentActionLedger.id == action.id))
        else:
            action.status = meanwhile

    monkeypatch.setattr(agent_action_queue_service, "approval_refusal", _decided_first)
    response = await _decide(client, team, row)

    assert (response.status_code, response.json()["detail"]["code"]) == (answer, code)
    async with sessions() as db:
        assert (await db.execute(select(AccessAuditLog.id))).all() == []
        assert (await db.execute(select(AgentActionDispatchOutbox.id))).all() == []


# -- configuration ---------------------------------------------------------------------------------------------------------


@pytest.fixture
async def configs(sessions, team):
    """The unique key a save's upsert relies on, which the bare test tables do not have."""
    async with sessions() as db:
        await db.execute(text("CREATE UNIQUE INDEX uq_agent_configs_project_agent ON agent_configs (project_id, agent_id)"))
        await db.commit()
    return f"{team.url}/agent-configs/{AGENT}"


def _document(**values) -> dict:
    return {**agent_config_service.default_config(AGENT).model_dump(mode="json"), **values}


async def test_a_configuration_is_saved_over_the_version_that_was_read(client, sessions, team, configs):
    async def _save(document, match):
        return await client.put(configs, json=document, headers={**auth(team.lead), "If-Match": match})

    unset = (await client.get(configs, headers=auth(team.viewer))).json()
    first = await _save(_document(timeout_seconds=50), '"0"')
    stale = await _save(_document(timeout_seconds=40), "0")
    second = await _save(_document(timeout_seconds=30), 'W/"1"')
    stored = (await client.get(configs, headers=auth(team.viewer))).json()

    assert (unset["source"], unset["config_version"]) == ("default", 0)
    assert [r.status_code for r in (first, stale, second)] == [200, 409, 200], (first.text, second.text)
    assert stale.json()["detail"]["current_version"] == 1
    assert (stored["source"], stored["config_version"], stored["config"]["timeout_seconds"]) == ("project", 2, 30)
    assert stored["updated_by"] == str(team.lead.id)
    async with sessions() as db:
        events = (await db.execute(select(ProjectActivityEvent))).scalars().all()
    assert [e.context["changed"] for e in events] == ["timeout_seconds"] * 2


@pytest.mark.parametrize("match,answer", [(None, 428), ("latest", 400), ("-1", 400), ('""', 400)])
async def test_a_save_must_say_which_version_it_replaces(client, team, configs, match, answer):
    headers = {**auth(team.lead), **({"If-Match": match} if match is not None else {})}
    assert (await client.put(configs, json=_document(), headers=headers)).status_code == answer
    assert (await client.get(configs, headers=auth(team.viewer))).json()["config_version"] == 0


async def _stored_above_the_ceiling(sessions, team, monkeypatch, model):
    await save(sessions, AgentConfig(
        id=uuid.uuid4(), project_id=team.ours.id, agent_id=AGENT, enabled=True, mode="shadow", config_version=1,
        config={"timeout_seconds": 90, "model": model}, updated_at=NOW))
    monkeypatch.setattr(settings, "AGENT_MAX_TIMEOUT_CEILING", 60)


@pytest.mark.parametrize("stored_tier,problem", [
    ("llm", "AGENT_MAX_TIMEOUT_CEILING"), ("retired", "Input should be 'auto', 'deterministic', 'slm' or 'llm'")])
async def test_a_configuration_the_deployment_no_longer_allows_can_be_repaired(
    client, sessions, team, configs, monkeypatch, stored_tier, problem,
):
    await _stored_above_the_ceiling(sessions, team, monkeypatch, {"tier": stored_tier})
    shown = (await client.get(configs, headers=auth(team.viewer))).json()
    assert (shown["valid"], shown["config"]["timeout_seconds"]) == (False, 90) and problem in " ".join(shown["errors"])

    keeps_tier = _document(timeout_seconds=50, model={"tier": "llm"})
    repaired = await client.put(configs, json=keeps_tier, headers={**auth(team.lead), "If-Match": "1"})
    assert (repaired.status_code, repaired.json()["valid"]) == (200, True), repaired.text


async def test_repairing_a_configuration_is_no_way_around_the_evidence_for_a_smaller_model(
    client, sessions, team, configs, monkeypatch,
):
    await _stored_above_the_ceiling(sessions, team, monkeypatch, {"tier": "llm"})
    smaller = _document(timeout_seconds=50, model={"tier": "slm"})
    response = await client.put(configs, json=smaller, headers={**auth(team.lead), "If-Match": "1"})
    assert response.status_code == 422 and "passing G2 comparison" in response.json()["detail"]["reason"]
    assert (await client.get(configs, headers=auth(team.viewer))).json()["config_version"] == 1


async def test_a_configuration_belongs_to_one_known_agent_of_ones_own_project(client, team, configs):
    assert (await client.get(f"{team.url}/agent-configs/agent.nobody.v1", headers=auth(team.viewer))).status_code == 404
    assert (await client.get(configs, headers=auth(team.outsider))).status_code == 403
    refused = await client.put(configs, json=_document(), headers={**auth(team.viewer), "If-Match": "0"})
    assert refused.status_code == 403


# -- agents as principals, and investigations ------------------------------------------------------------------------------


async def test_an_administrator_narrows_the_agents_to_one_sponsor(client, sessions, team):
    await save(sessions, FeatureFlag(id=uuid.uuid4(), key="agent_principals", enabled_global=True, rollout_percent=100))
    for name, sponsor in (("Reader", team.lead), ("Other", team.outsider)):
        await make_user(sessions, UserRole.VIEWER, team.ours, full_name=name, principal_type="agent", sponsor_user_id=sponsor.id)
    url = "/api/v1/agent-principals"

    async def _names(person, **params):
        return {a["name"] for a in (await client.get(url, params=params, headers=auth(person))).json()}

    assert await _names(team.admin) == {"Reader", "Other"}
    assert await _names(team.admin, sponsor_user_id=str(team.lead.id)) == {"Reader"}
    assert await _names(team.lead, mine=True, sponsor_user_id=str(team.outsider.id)) == {"Reader"}
    for nobody in (uuid.uuid4(), team.lead.id):  # a person is not an agent
        assert (await client.get(f"{url}/{nobody}", headers=auth(team.admin))).status_code == 404


async def test_an_investigation_is_opened_by_its_id_inside_its_project(client, sessions, team):
    row = AgentInvestigation(id=uuid.uuid4(), project_id=team.theirs.id, run_id=uuid.uuid4(), scope_type="run", status="completed",
                             cluster_member_test_ids=[], spawn_depth=0, created_at=NOW)
    await save(sessions, row)
    answers = {str(i): (await client.get(f"/api/v1/investigations/{i}", headers=auth(team.viewer))).status_code
               for i in (row.id, "42", uuid.UUID(int=9))}
    assert answers == {str(row.id): 403, "42": 400, str(uuid.UUID(int=9)): 404}
    assert (await client.get(f"/api/v1/investigations/{row.id}", headers=auth(team.outsider))).status_code == 200
