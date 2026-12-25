"""Agent pipelines over HTTP: the list, one run's status, the runtime and replay documents, and bulk jobs."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.postgres import (
    AgentInvestigation,
    AgentInvocation,
    AgentPipelineRun,
    AgentStageResult,
    ProjectActivityEvent,
    ReviewRequest,
    TestRun,
    UserRole,
)
from app.services import bulk_pipeline_job_service as bulk
from app.services import pipeline_replay_service, runs_service
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

AGENTS = "/api/v1/agents"
START = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)


class _Hashes:
    """The Redis hash commands the bulk-job record uses, as bytes like the real client."""

    def __init__(self):
        self.data: dict[str, dict[bytes, bytes]] = {}

    async def hset(self, key, mapping):
        self.data.setdefault(key, {}).update({k.encode(): str(v).encode() for k, v in mapping.items()})

    async def hgetall(self, key):
        return dict(self.data.get(key, {}))

    async def hget(self, key, field):
        return self.data.get(key, {}).get(field.encode())

    async def exists(self, key):
        return int(key in self.data)


@pytest.fixture
async def sessions():
    async with database(TestRun, AgentPipelineRun, AgentStageResult, AgentInvestigation, AgentInvocation,
                        ReviewRequest) as maker:
        yield maker


@pytest.fixture
def jobs(monkeypatch):
    store = _Hashes()
    monkeypatch.setattr(bulk, "_redis", lambda: store)
    return store


@pytest.fixture
async def client(sessions, jobs, monkeypatch, fake_redis):
    async def _numbers(_db, run_ids):  # PostgreSQL regular expressions and arrays
        return {str(run_id): 7 for run_id in run_ids}

    monkeypatch.setattr(runs_service, "fetch_run_seq_map", _numbers)
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def viewer(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


async def _run(sessions, project, **values) -> TestRun:
    return await save(sessions, TestRun(**{
        "id": uuid.uuid4(), "project_id": project.id, "build_number": "b-1", "primary_suite_name": "Smoke",
        "status": "FAILED", "created_at": START, **values}))


async def _pipeline(sessions, run, **values) -> AgentPipelineRun:
    return await save(sessions, AgentPipelineRun(**{
        "id": uuid.uuid4(), "test_run_id": run.id, "workflow_type": "offline", "status": "completed",
        "created_at": START, "execution_metadata": {}, "spawn_depth": 0, "review_policy": "human_required", **values}))


async def _stage(sessions, pipeline, name, **values) -> AgentStageResult:
    return await save(sessions, AgentStageResult(**{
        "pipeline_run_id": pipeline.id, "stage_name": name, "status": "completed", "started_at": START, "attempt": 1,
        **values}))


async def _listed(client, user, query="") -> list[str]:
    response = await client.get(f"{AGENTS}/pipelines{query}", headers=auth(user))
    assert response.status_code == 200, response.text
    return [p["id"] for p in response.json()]


# -- GET /agents/pipelines --------------------------------------------------------


async def test_the_list_holds_only_the_callers_active_projects_newest_first(client, sessions, project, viewer):
    other, archived = await make_project(sessions), await make_project(sessions, is_active=False)
    run = await _run(sessions, project)
    old = await _pipeline(sessions, run)
    new = await _pipeline(sessions, run, created_at=START + timedelta(hours=1), workflow_type="deep")
    foreign = await _pipeline(sessions, await _run(sessions, other), created_at=START + timedelta(hours=2))
    await _pipeline(sessions, await _run(sessions, archived), created_at=START + timedelta(hours=3))

    assert await _listed(client, viewer) == [str(new.id), str(old.id)]
    assert await _listed(client, viewer, f"?project_id={project.id}&limit=1") == [str(new.id)]
    refused = await client.get(f"{AGENTS}/pipelines?project_id={other.id}", headers=auth(viewer))
    assert refused.status_code == 403
    admin = await make_user(sessions, UserRole.ADMIN)
    assert await _listed(client, admin) == [str(foreign.id), str(new.id), str(old.id)]
    assert await _listed(client, admin, f"?run_id={run.id}") == [str(new.id), str(old.id)]
    assert await _listed(client, await make_user(sessions, UserRole.QA_LEAD)) == []


async def test_the_status_filter_takes_public_and_stored_names(client, sessions, project, viewer):
    run = await _run(sessions, project)
    rows = {s: str((await _pipeline(sessions, run, status=s)).id) for s in ("pending", "running", "failed")}
    assert set(await _listed(client, viewer, "?status=in_progress")) == {rows["pending"], rows["running"]}
    assert await _listed(client, viewer, "?status=running") == [rows["running"]]
    assert (await client.get(f"{AGENTS}/pipelines?status=sideways", headers=auth(viewer))).status_code == 422


async def test_a_listed_pipeline_carries_its_run_review_and_what_degraded_it(client, sessions, project, viewer):
    run = await _run(sessions, project, build_number="build-9", primary_suite_name="Checkout")
    pipeline = await _pipeline(sessions, run, execution_metadata={"stage_quality": "degraded"})
    await _stage(sessions, pipeline, "ingestion")
    await _stage(sessions, pipeline, "analysis", status="failed", error_category="timeout")
    await _stage(sessions, pipeline, "analysis", attempt=2, fallback_used=True, fallback_reason="llm down")
    await save(sessions, *[
        ReviewRequest(id=uuid.uuid4(), project_id=project.id, pipeline_run_id=pipeline.id, kind="report", state=state,
                      subject_type="pipeline_run", subject_id=str(pipeline.id), ai_disclaimer_version="1",
                      created_at=START + timedelta(hours=n))
        for n, state in enumerate(("accepted", "superseded"))])

    [body] = (await client.get(f"{AGENTS}/pipelines", headers=auth(viewer))).json()

    assert (body["build_number"], body["suite_name"], body["run_seq"]) == ("build-9", "Checkout", 7)
    assert body["review_summary"]["state"] == "accepted"
    assert body["stage_quality_detail"]["stages_run"] == 2
    assert [(i["stage_name"], i["fallback_reason"]) for i in body["stage_quality_detail"]["issues"]] == [
        ("analysis", "llm down")]


# -- GET /agents/runs/{id}/pipeline-status ----------------------------------------


async def test_the_status_of_a_run_is_its_latest_pipeline_of_that_kind(client, sessions, project, viewer):
    run = await _run(sessions, project)
    path = f"{AGENTS}/runs/{run.id}/pipeline-status"
    never = (await client.get(path, headers=auth(viewer))).json()
    assert (never["status"], never["workflow_type"], never["pipeline_run_id"]) == ("never_run", "deep", None)

    await _pipeline(sessions, run, workflow_type="deep")
    latest = await _pipeline(
        sessions, run, workflow_type="deep", status="failed", error="boom", created_at=START + timedelta(hours=1),
        execution_metadata={"stage_quality": "degraded"}, completed_at=START + timedelta(hours=2))
    await _pipeline(sessions, run, workflow_type="offline", created_at=START + timedelta(hours=3))
    for name, status in (("a", "completed"), ("b", "failed"), ("c", "skipped"), ("d", "running"), ("e", "COMPLETED")):
        await _stage(sessions, latest, name, status=status)

    body = (await client.get(path, headers=auth(viewer))).json()
    assert (body["pipeline_run_id"], body["status"], body["error"], body["degraded"]) == (
        str(latest.id), "failed", "boom", True)
    assert body["stage_summary"] == {"completed": 2, "failed": 1, "skipped": 1, "pending": 1}
    offline = (await client.get(f"{path}?workflow_type=offline", headers=auth(viewer))).json()
    assert offline["status"] == "completed" and offline["degraded"] is False
    assert offline["stage_summary"] == {"completed": 0, "failed": 0, "skipped": 0, "pending": 0}
    assert (await client.get(f"{path}?workflow_type=other", headers=auth(viewer))).status_code == 422
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    assert (await client.get(path, headers=auth(outsider))).status_code in (403, 404)


# -- GET /agents/pipelines/{id}/agentic-runtime and /replay -----------------------


async def _child(sessions, project, run, parent, *, linked=True, child_run=None):
    child = await _pipeline(sessions, child_run or run, workflow_type="deep",
                            parent_pipeline_run_id=parent.id if linked else None)
    investigation_id = uuid.uuid4()
    async with sessions() as db:  # a child's pipeline id is derived from its investigation
        row = await db.get(AgentPipelineRun, child.id)
        row.id = uuid.uuid5(uuid.NAMESPACE_URL, f"testlookup:investigation:{investigation_id}")
        db.add(AgentInvestigation(id=investigation_id, project_id=project.id, run_id=run.id, scope_type="cluster",
                                  cluster_member_test_ids=[], parent_pipeline_run_id=parent.id, spawn_depth=1,
                                  created_at=START))
        await db.commit()
        return row


async def test_the_runtime_includes_the_children_this_pipeline_started(client, sessions, project, viewer):
    run = await _run(sessions, project)
    parent = await _pipeline(sessions, run)
    await _stage(sessions, parent, "ingestion")
    child = await _child(sessions, project, run, parent)
    await _stage(sessions, child, "evidence")
    unlinked = await _child(sessions, project, run, parent, linked=False)
    elsewhere = await _child(sessions, project, run, parent, child_run=await _run(sessions, project))

    response = await client.get(f"{AGENTS}/pipelines/{parent.id}/agentic-runtime", headers=auth(viewer))

    assert response.status_code == 200, response.text
    sources = {task["source_pipeline_run_id"] for task in response.json()["tasks"]}
    assert str(child.id) in sources
    assert not {str(unlinked.id), str(elsewhere.id)} & sources


async def test_a_replay_is_the_stored_stages_and_events(client, sessions, project, viewer, monkeypatch):
    async def _timeline(pipeline_id, *, db):
        return [{"event_type": "stage_completed", "stage_name": "ingestion", "pipeline_run_id": pipeline_id}]

    async def _no_memory(_db, _id):
        return []

    monkeypatch.setattr(pipeline_replay_service, "get_pipeline_timeline", _timeline)
    monkeypatch.setattr(pipeline_replay_service, "_load_pipeline_memory_references", _no_memory)
    run = await _run(sessions, project)
    pipeline = await _pipeline(sessions, run)
    await _stage(sessions, pipeline, "ingestion")

    first = await client.get(f"{AGENTS}/pipelines/{pipeline.id}/replay", headers=auth(viewer))
    second = await client.get(f"{AGENTS}/pipelines/{pipeline.id}/replay", headers=auth(viewer))

    assert first.status_code == 200, first.text
    assert first.json() == second.json()
    assert first.json()["test_run_id"] == str(run.id)
    assert [s["stage_name"] for s in first.json()["stage_replay"]] == ["ingestion"]
    assert "stage_completed" in [e["event_type"] for e in first.json()["events"]]


@pytest.mark.parametrize("tail", ["", "/stages", "/agentic-runtime", "/replay"])
async def test_a_pipeline_of_another_project_is_refused(client, sessions, project, tail):
    pipeline = await _pipeline(sessions, await _run(sessions, project))
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    path = f"{AGENTS}/pipelines/{pipeline.id}{tail}"
    assert (await client.get(path, headers=auth(outsider))).status_code == 403
    assert (await client.get(path)).status_code == 401
    unknown = await client.get(f"{AGENTS}/pipelines/{uuid.uuid4()}{tail}", headers=auth(outsider))
    assert unknown.status_code == 404


# -- bulk jobs --------------------------------------------------------------------


@pytest.fixture
async def engineer(sessions, project):
    return await make_user(sessions, UserRole.QA_ENGINEER, project)


async def _job(jobs, owner, runs, per_project, *, created=None, **values) -> str:
    job_id = str(uuid.uuid4())
    await jobs.hset(bulk.job_key(job_id), mapping={
        "requested_by": owner.id, "workflow_type": "deep", "source": "selection", "requested": len(runs),
        "queued": len(runs), "skipped_in_progress": 0, "not_found": 0, "matched": "", "truncated": "0",
        "created_at": (created or datetime.now(timezone.utc)).isoformat(), "state": "active",
        "run_ids": json.dumps([str(r.id) for r in runs]),
        "queued_per_project": json.dumps({str(p.id): n for p, n in per_project.items()}), **values})
    return job_id


async def _started(sessions, run, job_id, owner, **values):
    return await _pipeline(sessions, run, workflow_type="deep", requested_by=owner.id,
                           execution_metadata={"bulk_job_id": job_id}, **values)


async def _ledger(sessions):
    async with sessions() as db:
        return (await db.execute(select(ProjectActivityEvent))).scalars().all()


async def test_a_bulk_job_reports_progress_counted_from_its_pipelines(client, sessions, project, engineer, jobs):
    runs = [await _run(sessions, project) for _ in range(3)]
    job_id = await _job(jobs, engineer, runs, {project: 3})
    await _started(sessions, runs[0], job_id, engineer, status="running")
    await _started(sessions, runs[1], job_id, engineer, status="failed")
    await _started(sessions, await _run(sessions, project), job_id, engineer)      # not one of the job's runs
    await _started(sessions, runs[2], str(uuid.uuid4()), engineer)                 # another job
    body = (await client.get(f"{AGENTS}/pipelines/bulk-jobs/{job_id}", headers=auth(engineer))).json()
    assert (body["state"], body["counters_source"], body["queued"]) == ("active", "redis", 3)
    progress = body["progress"]
    assert (progress["started"], progress["in_progress"], progress["failed"], progress["not_started"]) == (2, 1, 1, 1)


async def test_without_its_record_a_job_is_counted_for_its_requester_only(client, sessions, project, engineer):
    job_id = str(uuid.uuid4())
    await _started(sessions, await _run(sessions, project), job_id, engineer)
    colleague = await make_user(sessions, UserRole.QA_LEAD, project)
    path = f"{AGENTS}/pipelines/bulk-jobs/{job_id}"
    mine = await client.get(path, headers=auth(engineer))
    assert (mine.json()["counters_source"], mine.json()["state"], mine.json()["progress"]["started"]) == (
        "postgres", "finished", 1)
    assert mine.json()["queued"] is None
    assert (await client.get(path, headers=auth(colleague))).status_code == 404
    assert (await client.post(f"{path}/cancel", headers=auth(engineer))).status_code == 404


async def test_cancelling_stops_what_has_not_started_and_is_recorded_once(client, sessions, project, engineer, jobs):
    second = await make_project(sessions)
    runs = [await _run(sessions, project), await _run(sessions, second)]
    job_id = await _job(jobs, engineer, runs, {project: 1, second: 1})
    path = f"{AGENTS}/pipelines/bulk-jobs/{job_id}/cancel"

    first = await client.post(path, headers=auth(engineer))
    again = await client.post(path, headers=auth(engineer))

    assert (first.status_code, first.json()["state"]) == (200, "cancelled"), first.text
    assert (again.status_code, again.json()["cancelled_at"]) == (200, first.json()["cancelled_at"])
    assert await bulk.is_cancelled(job_id) is True
    events = await _ledger(sessions)
    assert {e.event_type for e in events} == {"analysis.bulk_cancelled"}
    assert sorted(str(e.project_id) for e in events) == sorted([str(project.id), str(second.id)])


async def test_a_finished_job_cannot_be_cancelled(client, sessions, project, engineer, jobs):
    run = await _run(sessions, project)
    job_id = await _job(jobs, engineer, [run], {project: 1})
    await _started(sessions, run, job_id, engineer)
    response = await client.post(f"{AGENTS}/pipelines/bulk-jobs/{job_id}/cancel", headers=auth(engineer))
    assert response.status_code == 409 and await bulk.is_cancelled(job_id) is False


async def test_only_the_requester_or_an_admin_sees_or_cancels_a_job(client, sessions, project, engineer, jobs):
    job_id = await _job(jobs, engineer, [await _run(sessions, project)], {project: 1})
    path = f"{AGENTS}/pipelines/bulk-jobs/{job_id}"
    lead = await make_user(sessions, UserRole.QA_LEAD, project)
    assert (await client.get(path, headers=auth(lead))).status_code == 404
    assert (await client.post(f"{path}/cancel", headers=auth(lead))).status_code == 404
    for role in (UserRole.VIEWER, UserRole.TESTER):
        low = await make_user(sessions, role, project)
        assert (await client.post(f"{path}/cancel", headers=auth(low))).status_code == 403
    assert await bulk.is_cancelled(job_id) is False
    admin = await make_user(sessions, UserRole.ADMIN)
    assert (await client.get(path, headers=auth(admin))).status_code == 200
    assert (await client.post(f"{path}/cancel", headers=auth(admin))).json()["state"] == "cancelled"


async def test_a_job_whose_record_vanishes_while_cancelling_is_404(client, sessions, project, engineer, jobs):
    job_id = await _job(jobs, engineer, [await _run(sessions, project)], {project: 1})

    async def _gone(_key):
        return 0

    jobs.exists = _gone
    response = await client.post(f"{AGENTS}/pipelines/bulk-jobs/{job_id}/cancel", headers=auth(engineer))
    assert response.status_code == 404
