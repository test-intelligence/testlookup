"""run_offline_pipeline / run_deep_pipeline: who may start or resume a run, and how it ends.

Real: the resume claim, the terminal write, the setup-failure path, the pipeline and stage rows (in-memory
SQLite). Replaced: the compiled graph (scripted) and run creation, which freezes catalogue and settings
snapshots and has its own tests. The rule: a run that failed is ``failed``, its error reaches the caller, and
nothing it left behind is reported as done.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.agents import workflow as wf
from app.models.postgres import (
    AgentInvocation,
    AgentPipelineRun,
    AgentStageResult,
    ReviewRequest,
    TestRun,
)
from tests.agents.agent_sqlite import EventLog, accept_str_uuids, sqlite_sessions
from tests.session_factory_fakes import use_sessions

MODE = {"requested": "rules", "resolved": "rules", "resolution_reason": "configured"}
PLAN = {"stages": [{"stage": "ingestion"}, {"stage": "summary"}]}


class World(SimpleNamespace):
    async def run_row(self, pipeline_id):
        async with self.db() as session:
            return await session.get(AgentPipelineRun, uuid.UUID(str(pipeline_id)))

    async def runs(self):
        async with self.db() as session:
            return (await session.execute(select(AgentPipelineRun))).scalars().all()

    async def stages(self, pipeline_id):
        async with self.db() as session:
            rows = (await session.execute(select(AgentStageResult).where(
                AgentStageResult.pipeline_run_id == str(pipeline_id)))).scalars().all()
            return {row.stage_name: row for row in rows}

    async def seed(self, status="failed", *, metadata=None, stages=(), **fields):
        pipeline_id = uuid.uuid4()
        async with self.db() as session:
            session.add(AgentPipelineRun(
                id=pipeline_id, test_run_id=self.test_run, workflow_type=fields.pop("workflow_type", "offline"),
                status=status, execution_metadata=metadata if metadata is not None else {
                    "initial_workflow_plan": PLAN, "analysis_mode_resolution": MODE}, **fields))
            for name, stage_status in stages:
                session.add(AgentStageResult(pipeline_run_id=pipeline_id, stage_name=name, status=stage_status))
            await session.commit()
        return str(pipeline_id)


@pytest.fixture
async def world(monkeypatch):
    accept_str_uuids(monkeypatch)
    events = EventLog()
    monkeypatch.setattr(wf, "emit_event", events.emit)
    async with sqlite_sessions(TestRun, AgentPipelineRun, AgentStageResult, AgentInvocation, ReviewRequest) as db:
        w = World(db=db, events=events, states=[], test_run=uuid.uuid4(), project=uuid.uuid4(),
                  graph=None, cancelled=[], memory=[])
        async with db() as session:
            session.add(TestRun(id=w.test_run, project_id=w.project, build_number="b-1"))
            await session.commit()

        async def create(pipeline_run_id, test_run_id, project_id, workflow_type, **_kw):
            async with db() as session:
                session.add(AgentPipelineRun(id=uuid.UUID(pipeline_run_id), test_run_id=uuid.UUID(test_run_id),
                                             workflow_type=workflow_type, status="running"))
                for stage in PLAN["stages"]:
                    session.add(AgentStageResult(pipeline_run_id=uuid.UUID(pipeline_run_id),
                                                 stage_name=stage["stage"]))
                await session.commit()
            return {"test_run_id": test_run_id, "project_id": project_id, "workflow_type": workflow_type,
                    "initial_workflow_plan": PLAN, "cluster_child_settings": {}}

        async def ainvoke(state):
            w.states.append(state)
            return await w.graph(state)

        async def allow_cost(_project_id):
            from app.services.llm_cost_budget import CapDecision
            return CapDecision(action="UNLIMITED")

        async def mode():
            return dict(MODE)

        async def cancel(pipeline_run_id, *, reason):
            w.cancelled.append((str(pipeline_run_id), reason))
            raise ConnectionError("redis is down")  # must never replace the run's own error

        async def remember(_db, project_id, test_run_id, pipeline_run_id, _state):
            w.memory.append((project_id, test_run_id, pipeline_run_id))
            raise ConnectionError("vector store is down")  # non-critical

        monkeypatch.setattr(wf, "AsyncSessionLocal", db)
        use_sessions(monkeypatch, db)
        monkeypatch.setattr(wf, "_create_pipeline_run", create)
        monkeypatch.setattr(wf, "_compile_frozen_workflow", lambda _setup: SimpleNamespace(ainvoke=ainvoke))
        monkeypatch.setattr(wf, "_resolve_analysis_mode_snapshot", mode)
        monkeypatch.setattr("app.services.llm_cost_budget.check_and_apply_cap", allow_cost)
        monkeypatch.setattr("app.services.cluster_investigation_orchestrator.cancel_cluster_children", cancel)
        monkeypatch.setattr("app.services.agent_memory_service.persist_pipeline_memory", remember)
        w.fresh = {"test_run_id": str(w.test_run), "project_id": str(w.project), "build_number": "b-1"}
        yield w


async def explode(_state):
    raise RuntimeError("graph exploded")


both = pytest.mark.parametrize("start", [wf.run_offline_pipeline, wf.run_deep_pipeline], ids=["offline", "deep"])


# ── A run that fails ─────────────────────────────────────────────────────────


@both
async def test_a_graph_failure_marks_the_run_failed_and_reaches_the_caller(world, start):
    world.graph = explode
    with pytest.raises(RuntimeError, match="graph exploded"):
        await start(**world.fresh)

    [run] = await world.runs()
    assert run.status == "failed"
    assert "execution error" in run.error
    assert run.completed_at is not None
    assert {row.status for row in (await world.stages(run.id)).values()} == {"skipped"}
    assert "error_occurred" in world.events.types() and "pipeline_completed" not in world.events.types()
    assert world.memory == [], "a failed run must not be remembered as a result"
    deep = start is wf.run_deep_pipeline
    assert world.cancelled == ([(str(run.id), "parent_pipeline_failed")] if deep else [])


@both
async def test_a_setup_failure_does_not_leave_the_run_running(world, start, monkeypatch):
    async def broken():
        raise ConnectionError("settings unavailable")

    monkeypatch.setattr(wf, "_resolve_analysis_mode_snapshot", broken)
    with pytest.raises(ConnectionError):
        await start(**world.fresh)
    [run] = await world.runs()
    assert (run.status, world.states) == ("failed", [])
    assert run.error.startswith("Pipeline setup error: ")


# ── A run that finishes ──────────────────────────────────────────────────────


async def finish(state):
    return {**state, "completed_stages": ["ingestion"], "skipped_stages": ["summary"]}


@both
async def test_a_finished_run_is_settled_and_its_unreached_stages_are_skipped(world, start):
    world.graph = finish
    final = await start(**world.fresh)

    [run] = await world.runs()
    assert run.status in ("completed", "passed") and run.error is None
    assert final["pipeline_run_id"] == str(run.id)
    stage = (await world.stages(run.id))["summary"]
    assert (stage.status, stage.skipped_reason) == ("skipped", "Stage not on active pipeline branch")
    # The memory store failed above; the finished run still counts, for its own project and test run.
    assert world.memory == [(str(world.project), str(world.test_run), str(run.id))]


async def test_a_finished_run_with_a_failed_stage_is_marked_degraded(world):
    async def graph(state):
        async with world.db() as session:
            row = (await session.execute(select(AgentStageResult).where(
                AgentStageResult.stage_name == "ingestion"))).scalar_one()
            row.status = "failed"
            await session.commit()
        return await finish(state)

    world.graph = graph
    await wf.run_offline_pipeline(**world.fresh)
    [run] = await world.runs()
    assert run.status == "completed", "a degraded run must not settle as passed"
    assert run.execution_metadata["stage_quality"] == "degraded"


# ── Who may start or resume ──────────────────────────────────────────────────


@both
@pytest.mark.parametrize("missing", ["test_run_id", "project_id"])
async def test_a_new_run_needs_a_test_run_and_a_project(world, start, missing):
    with pytest.raises(ValueError, match="test_run_and_project_required"):
        await start(**{**world.fresh, missing: None})
    assert await world.runs() == []


@both
async def test_an_unknown_pipeline_id_is_refused_unless_it_may_be_created(world, start):
    pipeline_id = str(uuid.uuid4())
    with pytest.raises(ValueError, match="pipeline_not_resumable"):
        await start(**world.fresh, pipeline_run_id=pipeline_id)
    with pytest.raises(ValueError, match="test_run_and_project_required"):
        await start(pipeline_run_id=pipeline_id, create_if_missing=True)

    world.graph = finish
    await start(**world.fresh, pipeline_run_id=pipeline_id, create_if_missing=True)
    assert [str(run.id) for run in await world.runs()] == [pipeline_id]


@both
@pytest.mark.parametrize("status,extra", [
    ("running", {}), ("failed", {"cancel_requested": True}), ("failed", {"error": "review_rejected: no"}),
], ids=["running", "cancelled", "review rejected"])
async def test_a_run_that_may_not_resume_is_refused_and_left_alone(world, start, status, extra):
    from app.services.review_request_service import REVIEW_REJECTED_ERROR_PREFIX

    if "error" in extra:
        extra = {"error": f"{REVIEW_REJECTED_ERROR_PREFIX} no"}
    pipeline_id = await world.seed(status, **extra)
    with pytest.raises(ValueError, match="pipeline_not_resumable"):
        await start(**world.fresh, pipeline_run_id=pipeline_id, create_if_missing=True)
    assert (await world.run_row(pipeline_id)).status == status
    assert world.states == []


async def test_a_redelivered_finished_run_is_a_duplicate_not_a_second_run(world):
    pipeline_id = await world.seed("completed")
    out = await wf.run_offline_pipeline(**world.fresh, pipeline_run_id=pipeline_id, create_if_missing=True)
    assert out["duplicate"] is True and out["pipeline_run_id"] == pipeline_id
    assert world.states == []


async def test_a_retry_queued_for_an_older_attempt_does_nothing(world):
    pipeline_id = await world.seed("failed", attempt=3)
    assert await wf._claim_pipeline_resume(pipeline_id, expected_attempt=3) is None
    claimed = await wf._claim_pipeline_resume(pipeline_id, expected_attempt=4)
    assert claimed["attempt"] == 4
    assert await wf._claim_pipeline_resume(pipeline_id, expected_attempt=4) is None, "claimed twice"


@both
async def test_a_resumed_run_uses_its_own_project_and_resets_only_unfinished_stages(world, start):
    pipeline_id = await world.seed(
        "failed", workflow_type="deep" if start is wf.run_deep_pipeline else "offline",
        stages=[("ingestion", "completed"), ("summary", "failed")])
    seen = {}

    async def graph(state):
        seen.update({name: (row.status, row.attempt) for name, row in (await world.stages(pipeline_id)).items()})
        return await finish(state)

    world.graph = graph
    await start(test_run_id=str(uuid.uuid4()), project_id="another-project", pipeline_run_id=pipeline_id)
    [state] = world.states
    assert (state["project_id"], state["test_run_id"]) == (str(world.project), str(world.test_run))
    assert seen == {"ingestion": ("completed", 1), "summary": ("pending", 2)}
    assert state["analysis_mode_resolved"] == "rules"


@pytest.mark.parametrize("metadata,stages", [
    ({"analysis_mode_resolution": MODE}, []),
    ({"initial_workflow_plan": PLAN}, []),
    ({"initial_workflow_plan": PLAN}, [("ingestion", "failed")]),
], ids=["no plan", "no routing and no stages", "no routing but a stage started"])
async def test_a_run_without_its_frozen_authority_cannot_resume(world, metadata, stages):
    from datetime import datetime, timezone

    pipeline_id = await world.seed("failed", metadata=metadata, stages=stages)
    if stages:
        async with world.db() as session:
            row = (await session.execute(select(AgentStageResult))).scalar_one()
            row.started_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
            await session.commit()
    assert await wf._claim_pipeline_resume(pipeline_id) is None
    assert (await world.run_row(pipeline_id)).status == "failed"


async def test_a_run_that_failed_before_any_stage_started_can_resume(world):
    pipeline_id = await world.seed("failed", metadata={"initial_workflow_plan": PLAN},
                                   stages=[("ingestion", "skipped")])
    claimed = await wf._claim_pipeline_resume(pipeline_id)
    assert claimed["analysis_mode_resolution"] is None
    assert (await world.run_row(pipeline_id)).status == "running"


# ── Deep results ─────────────────────────────────────────────────────────────


async def test_deep_findings_that_cannot_be_saved_do_not_fail_the_run(monkeypatch):
    from app.agents import deep_persistence

    async def save(_run, _pipeline, state):
        if state.get("bad"):
            raise ConnectionError("database went away")
        return state.get("found")

    monkeypatch.setattr(deep_persistence, "persist_deep_results", save)
    assert await wf._persist_deep_outputs("r", "p", {"found": {"c1": {}}}) == {
        "found": {"c1": {}}, "deep_findings": {"c1": {}}}
    assert await wf._persist_deep_outputs("r", "p", {"deep_findings": {"old": 1}}) == {"deep_findings": {"old": 1}}
    assert await wf._persist_deep_outputs("r", "p", {"bad": True}) == {"bad": True}
