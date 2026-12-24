"""``/api/v1/agents``: starting a pipeline, opening one, the runs streaming now, and the written summary of a run."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import bson
import pytest
from sqlalchemy import select

from app.models.postgres import (
    AIAnalysis,
    AgentInvocation,
    AgentPipelineRun,
    AgentStageResult,
    LiveSession,
    PipelineEventOutbox,
    ProjectActivityEvent,
    ReleaseDecision,
    ReviewRequest,
    TestCase as CaseRow,
    TestRun as RunRow,
    UserRole,
    WorkflowDefinition,
)
from app.routers import agents as routes
from app.services import bulk_pipeline_job_service as bulk, runs_service
from app.services.stream_service import canonical_test_run_uuid
from app.streams import live_run_state
from app.worker import tasks
from tests.agents.agent_sqlite import accept_str_uuids
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

AGENTS = "/api/v1/agents"
START = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)


@pytest.fixture
async def sessions():
    async with database(RunRow, CaseRow, AIAnalysis, LiveSession, AgentPipelineRun, AgentStageResult, AgentInvocation,
                        ReviewRequest, ReleaseDecision, WorkflowDefinition, PipelineEventOutbox) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async def _numbers(_db, run_ids):  # PostgreSQL regular expressions and arrays
        return {str(run_id): 7 for run_id in run_ids}

    def _no_job_record():
        raise ConnectionError("redis is down")

    monkeypatch.setattr(runs_service, "fetch_run_seq_map", _numbers)
    monkeypatch.setattr(bulk, "_redis", _no_job_record)  # a batch is queued with or without its progress record
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
def queued(monkeypatch) -> list[dict]:
    sent: list[dict] = []

    def _send(_args=None, kwargs=None, queue=None, **named):
        sent.append(kwargs or named)
        return SimpleNamespace(id="task-1")

    monkeypatch.setattr(tasks.run_agent_pipeline, "delay", lambda **named: _send(kwargs=named))
    monkeypatch.setattr(tasks.run_agent_pipeline, "apply_async", _send)
    return sent


@pytest.fixture
async def team(sessions):
    ours, theirs = await make_project(sessions), await make_project(sessions)
    return SimpleNamespace(
        ours=ours, theirs=theirs, engineer=await make_user(sessions, UserRole.QA_ENGINEER, ours),
        lead=await make_user(sessions, UserRole.QA_LEAD, ours), viewer=await make_user(sessions, UserRole.VIEWER, ours),
        admin=await make_user(sessions, UserRole.ADMIN))


async def _run(sessions, project, **values) -> RunRow:
    return await save(sessions, RunRow(**{
        "id": uuid.uuid4(), "project_id": project.id, "build_number": "b-1", "primary_suite_name": "Smoke",
        "status": "FAILED", "created_at": START, **values}))


async def _pipeline(sessions, run, **values) -> AgentPipelineRun:
    return await save(sessions, AgentPipelineRun(**{
        "id": uuid.uuid4(), "test_run_id": run.id, "workflow_type": "offline", "status": "completed",
        "created_at": START, "execution_metadata": {}, "spawn_depth": 0, "review_policy": "human_required", **values}))


async def _events(sessions):
    async with sessions() as db:
        return (await db.execute(select(ProjectActivityEvent))).scalars().all()


# -- one pipeline ---------------------------------------------------------------------------------------


async def test_a_pipeline_opens_with_its_run_and_its_stages_in_the_order_they_started(client, sessions, team):
    run = await _run(sessions, team.ours, build_number="build-9", primary_suite_name="Checkout")
    pipeline, other = await _pipeline(sessions, run, status="failed"), await _pipeline(sessions, run)
    await save(sessions, *[
        AgentStageResult(pipeline_run_id=p.id, stage_name=name, status=status, attempt=1,
                         started_at=START + timedelta(minutes=minute), **values)
        for p, name, status, minute, values in (
            (pipeline, "summary", "failed", 2, {"error": "timeout", "error_category": "timeout"}),
            (pipeline, "analysis", "completed", 1, {"total_tokens": 120, "cost_usd": 0.02, "result_data": {"n": 3}}),
            (other, "ingestion", "completed", 0, {}))])

    body = (await client.get(f"{AGENTS}/pipelines/{pipeline.id}", headers=auth(team.viewer))).json()
    stages = (await client.get(f"{AGENTS}/pipelines/{pipeline.id}/stages", headers=auth(team.viewer))).json()

    assert (body["id"], body["build_number"], body["suite_name"], body["run_seq"], body["public_status"]) == (
        str(pipeline.id), "build-9", "Checkout", 7, "failed")
    assert [(s["stage_name"], s["error_category"], s["total_tokens"], s["cost_usd"]) for s in stages] == [
        ("analysis", None, 120, 0.02), ("summary", "timeout", None, None)]
    assert stages[0]["result_data"] == {"n": 3} and stages[1]["error"] == "timeout"


async def test_an_open_pipeline_says_how_its_report_was_judged_and_which_stage_fell_back(client, sessions, team):
    pipeline = await _pipeline(sessions, await _run(sessions, team.ours), execution_metadata={"stage_quality": "degraded"})
    judged = START + timedelta(hours=2)
    await save(sessions, *[
        ReviewRequest(id=uuid.uuid4(), project_id=team.ours.id, kind=kind, subject_type=subject, subject_id=str(pipeline.id),
                      pipeline_run_id=pipeline.id, state=state, reviewed_at=judged, ai_disclaimer_version="1",
                      created_at=START + timedelta(minutes=minute), updated_at=START)
        for minute, kind, subject, state in (
            (1, "report", "pipeline_run", "accepted"), (2, "report", "pipeline_run", "superseded"),
            (3, "report", "capability", "rejected"))
    ], *[
        AgentStageResult(pipeline_run_id=pipeline.id, stage_name=name, status="completed", attempt=1,
                         started_at=START + timedelta(minutes=minute), fallback_used=reason is not None, fallback_reason=reason)
        for minute, name, reason in ((1, "analysis", None), (2, "summary", "model_unavailable"))])

    body = (await client.get(f"{AGENTS}/pipelines/{pipeline.id}", headers=auth(team.viewer))).json()

    assert body["review_summary"]["state"] == "accepted"
    assert datetime.fromisoformat(body["review_summary"]["settled_at"]) == judged
    assert body["stage_quality_detail"] == {"stages_run": 2, "issues": [
        {"stage_name": "summary", "status": "completed", "fallback_reason": "model_unavailable", "error_category": None}]}


# -- starting pipelines -----------------------------------------------------------------------------------


async def test_a_pipeline_is_not_started_for_a_run_or_workflow_that_cannot_have_one(client, sessions, team, queued):
    run, foreign = await _run(sessions, team.ours), await _run(sessions, team.theirs)
    await save(sessions, *[
        WorkflowDefinition(id=uuid.uuid4(), project_id=project.id, workflow_id=name, version=1, name=name,
                           base="offline", definition={}, status=status)
        for project, name, status in ((team.ours, "wf.draft", "draft"), (team.theirs, "wf.theirs", "published"))])

    async def _trigger(person, **body):
        return (await client.post(f"{AGENTS}/pipelines/trigger", json=body, headers=auth(person))).status_code

    assert await _trigger(team.engineer, test_run_id=str(uuid.uuid4())) == 404
    assert await _trigger(team.engineer, test_run_id=str(foreign.id)) == 403
    assert await _trigger(team.viewer, test_run_id=str(run.id)) == 403
    assert await _trigger(team.engineer, test_run_id=str(run.id), workflow_id="wf.draft") == 409
    assert await _trigger(team.engineer, test_run_id=str(run.id), workflow_id="wf.theirs") == 404
    assert queued == [] and await _events(sessions) == []


async def test_a_batch_queues_the_callers_own_runs_and_calls_the_rest_not_found(client, sessions, team, queued):
    mine = [await _run(sessions, team.ours, build_number=f"b-{n}") for n in range(27)]  # more than one burst of 25
    foreign, unknown = await _run(sessions, team.theirs), uuid.uuid4()
    ids = [str(foreign.id), str(unknown), *(str(run.id) for run in mine)]

    response = await client.post(f"{AGENTS}/pipelines/bulk-trigger", json={"run_ids": ids}, headers=auth(team.engineer))

    assert response.status_code == 202, response.text
    body = response.json()
    assert (body["queued"], body["requested"], body["tracking"]) == (27, 29, False)
    assert body["not_found_ids"] == [str(foreign.id), str(unknown)]  # the two cannot be told apart
    assert sorted((t["test_run_id"], t["project_id"], t["build_number"]) for t in queued) == sorted(
        (str(run.id), str(team.ours.id), run.build_number) for run in mine)
    (event,) = await _events(sessions)
    assert (event.event_type, event.project_id, event.context["count"]) == (
        "analysis.bulk_triggered", team.ours.id, 27)


async def test_a_batch_whose_requester_was_never_recorded_is_an_administrators_only(client, team, monkeypatch):
    class _Record:
        async def hgetall(self, _key):
            return {b"requested_by": b"", b"state": b"active", b"queued": b"0", b"created_at": START.isoformat().encode()}

    monkeypatch.setattr(bulk, "_redis", _Record)
    url = f"{AGENTS}/pipelines/bulk-jobs/{uuid.uuid4()}"
    assert (await client.get(url, headers=auth(team.lead))).status_code == 404
    assert (await client.get(url, headers=auth(team.admin))).status_code == 200


async def test_an_event_is_not_requeued_while_its_projects_history_is_being_deleted(
    client, sessions, team, monkeypatch,
):
    event = await save(sessions, PipelineEventOutbox(
        id=uuid.uuid4(), project_id=team.ours.id, pipeline_run_id="p-1", payload={}, status="failed", attempts=5,
        created_at=START))
    monkeypatch.setattr("app.services.pipeline_event_admission.lock_project_event_history",
                        AsyncMock(return_value=False))

    response = await client.post(f"{AGENTS}/event-log/{event.id}/replay", params={"project_id": str(team.ours.id)},
                                 headers=auth(team.lead))

    assert (response.status_code, response.json()["detail"]) == (409, "Event history is busy; retry later.")
    async with sessions() as db:
        kept = (await db.execute(select(PipelineEventOutbox))).scalar_one()
    assert (kept.status, kept.attempts) == ("failed", 5) and await _events(sessions) == []


# -- the runs streaming now ----------------------------------------------------------------------------------


@pytest.fixture
def live(client, monkeypatch):
    """The live state of runs, as the ingest path keeps it: a set of names and a hash for each."""
    states: dict[str, dict] = {}

    class _Store:
        async def smembers(self, _key):
            return set(states)

        async def srem(self, _key, *names):
            for name in names:
                states.pop(name, None)

        async def hgetall(self, key):
            return next((dict(state) for name, state in states.items() if key == live_run_state._STATE_KEY(name)), {})

    monkeypatch.setattr(live_run_state, "get_redis", _Store)
    return states


async def test_live_runs_carry_their_run_number_even_beside_one_that_has_no_name(client, team, live):
    project = str(team.ours.id)
    live["local-1"] = {"run_id": "local-1", "project_id": project, "passed": "3", "failed": "1"}
    live["unnamed"] = {"project_id": project, "passed": "1"}
    live["theirs"] = {"run_id": "theirs", "project_id": str(team.theirs.id), "passed": "9"}

    rows = (await client.get(f"{AGENTS}/active-runs", headers=auth(team.viewer))).json()["active_runs"]

    assert sorted((r.get("run_id") or "", r["run_seq"], r["total"], r["pass_rate"]) for r in rows) == [
        ("", None, 1, 100.0), ("local-1", 7, 4, 75.0)]


async def test_one_live_run_is_shown_to_its_project_until_it_is_over(client, sessions, team, live):
    session = await save(sessions, LiveSession(
        id=canonical_test_run_uuid(str(uuid.uuid4())), project_id=team.ours.id, run_id="local-1", client_name="ci",
        session_token_hash="not looked at", started_at=START, status="active"))
    url = f"{AGENTS}/active-runs/{session.id}"
    outsider = await make_user(sessions, UserRole.QA_LEAD, team.theirs)
    live[str(session.id)] = {"run_id": str(session.id), "project_id": str(team.ours.id), "passed": "2"}

    assert (await client.get(url, headers=auth(team.viewer))).json()["passed"] == 2
    refused = await client.get(url, headers=auth(outsider))
    assert (refused.status_code, refused.json()["detail"]) == (404, "Test run not found")
    live.clear()
    over = await client.get(url, headers=auth(team.viewer))
    assert (over.status_code, over.json()["detail"]) == (404, "Live run not found or already completed")


# -- a run's status and its written summary ----------------------------------------------------------------------


async def test_the_status_of_something_that_is_not_a_run_id_is_a_400(client, team):
    response = await client.get(f"{AGENTS}/runs/local-1/pipeline-status", headers=auth(team.admin))
    assert (response.status_code, response.json()["detail"]) == (400, "Invalid run_id")


@pytest.fixture
def summaries(monkeypatch):
    stored: list[dict] = []

    class _Collection:
        async def find_one(self, query):
            bson.encode(query)  # the driver's own encoder: it refuses a native UUID with a ValueError
            return next((dict(d) for d in stored if d["test_run_id"] == query["test_run_id"]), None)

    monkeypatch.setattr("app.db.mongo.get_mongo_db", lambda: {"run_summaries": _Collection()})
    return stored


async def test_a_stored_summary_is_marked_as_unreviewed_ai_text(
    client, sessions, team, summaries,
):
    run = await _run(sessions, team.ours)
    summaries.append({"_id": 1, "test_run_id": str(run.id), "executive_summary": "Two checks fail.", "anomaly_count": 2})

    response = await client.get(f"{AGENTS}/runs/{run.id}/summary", headers=auth(team.viewer))

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["test_run_id"], body["executive_summary"], body["anomaly_count"]) == (
        str(run.id), "Two checks fail.", 2)
    assert body["requires_human_review"] is True and response.headers["X-TestLookup-AI-Generated"] == "true"


async def test_a_run_no_model_has_summarised_answers_with_the_counted_summary(
    client, sessions, team, summaries, monkeypatch,
):
    """The usual case before an analysis. A lookup under a native UUID made every such run a 500."""
    accept_str_uuids(monkeypatch)
    run = await _run(sessions, team.ours)

    response = await client.get(f"{AGENTS}/runs/{run.id}/summary", headers=auth(team.viewer))

    assert response.status_code == 200, response.text
    assert response.json()["test_run_id"] == str(run.id) and response.json()["executive_summary"]
    assert response.json()["requires_human_review"] is False
    assert response.headers["X-TestLookup-AI-Generated"] == "false"


async def test_a_run_with_neither_a_summary_nor_results_is_a_404(client, team, summaries, monkeypatch):
    monkeypatch.setattr(routes, "build_fallback_summary_with_origin", AsyncMock(return_value=None))
    response = await client.get(f"{AGENTS}/runs/{uuid.uuid4()}/summary", headers=auth(team.admin))
    assert (response.status_code, response.json()["detail"]) == (404, "No summary found for this run")


async def test_a_malformed_run_id_is_the_callers_mistake_for_an_administrator_too(client, team, summaries, monkeypatch):
    """An administrator's id went to the database unread: a 500, where the pipeline status beside it answers 400."""
    async def _database(_db, run_id):
        uuid.UUID(run_id)  # what PostgreSQL's driver does with a parameter compared with a uuid column

    monkeypatch.setattr(routes, "build_fallback_summary_with_origin", _database)
    assert (await client.get(f"{AGENTS}/runs/build-42/summary", headers=auth(team.lead))).status_code == 400
    assert (await client.get(f"{AGENTS}/runs/build-42/summary", headers=auth(team.admin))).status_code in (400, 404)
