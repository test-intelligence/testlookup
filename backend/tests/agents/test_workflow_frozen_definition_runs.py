"""Pipelines from creation to their last stage, on the real tables and the real compiled graph.

Real: ``_create_pipeline_run`` (it freezes the workflow, the agent settings and the plan), the checkpoints, the resume
claim, the compiler and the terminal write, in SQLite with PostgreSQL's advisory lock functions stubbed. Scripted: what
each agent answers. ``test_workflow_entry_points.py`` covers the same entry points with a scripted graph.
"""
from __future__ import annotations

import uuid
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from app.agents import workflow as wf
from app.agents.base import BaseAgent
from app.db import postgres as pg
from app.models.postgres import AgentConfig, AgentInvocation, AgentPipelineRun, AgentStageResult
from app.services import workflow_definition_service as definitions
from app.services.agent_config_resolver import freeze_for_invocation, resolve
from app.services.agent_config_service import default_config
from app.services.inline_invocation import prepare
from app.services.llm_cost_budget import CapDecision
from tests.agents.agent_sqlite import EventLog, accept_str_uuids, one_at_a_time
from tests.integration_world_fakes import add_project, add_run, open_world

MODE = {"requested": "rules", "resolved": "rules", "resolution_reason": "configured"}
RUN = {"offline": wf.run_offline_pipeline, "deep": wf.run_deep_pipeline}
ROOT_CAUSE = "agent.root_cause_analysis.v1"
FOUND = {
    "ingestion": {"failed_test_ids": ["t-1"], "total_tests": 2, "pass_rate": 50.0,
                  "test_run_data": {"build_number": "b-1", "total_tests": 2, "failed_tests": 1}},
    "root_cause_analysis": {"analyses": {"t-1": {"confidence_score": 90, "root_cause_summary": "null cart"}}},
    "summary": {"executive_summary": "One test failed."},
}


@pytest.fixture
async def world(monkeypatch):
    accept_str_uuids(monkeypatch)
    async with open_world() as sessions:
        async with sessions.kw["bind"].connect() as connection:
            raw = (await connection.get_raw_connection()).driver_connection
            await raw.create_function("hashtextextended", 2, lambda _key, _seed: 0)
            await raw.create_function("pg_advisory_xact_lock", 1, lambda _key: None)
        one = one_at_a_time(sessions)
        monkeypatch.setattr(pg, "get_session_factory", lambda: one)
        monkeypatch.setattr(pg, "AsyncSessionLocal", pg._session_factory_proxy)
        project = await add_project(sessions)
        run = await add_run(sessions, project, {"ok": ("PASSED", None), "bad": ("FAILED", "boom")})
        box = SimpleNamespace(sessions=sessions, project=project, run=run, events=EventLog(), ran=[], states={},
                              answers=deepcopy(FOUND), cap=CapDecision(action="UNLIMITED"),
                              fresh={"test_run_id": str(run), "project_id": str(project), "build_number": "b-1"})

        def script(agent: BaseAgent) -> Any:
            async def answer(state: dict[str, Any]) -> dict[str, Any]:
                box.ran.append(agent.stage_name)
                box.states[agent.stage_name] = dict(state)
                await agent.mark_stage_running(state["pipeline_run_id"])
                said = box.answers.get(agent.stage_name, {})
                if isinstance(said, Exception):
                    raise said
                await agent.mark_stage_done(state["pipeline_run_id"], result_data={"found": sorted(said)})
                return {"completed_stages": [agent.stage_name], "errors": [], **said}

            return answer

        for agent in [value for value in vars(wf).values() if isinstance(value, BaseAgent)]:
            monkeypatch.setattr(agent, "run", script(agent))

        async def cap(_project: str) -> CapDecision:
            return box.cap

        async def mode() -> dict[str, Any]:
            return dict(MODE)

        async def nothing(*_a: Any, **_kw: Any) -> int:
            return 0

        def no_redis() -> Any:
            raise ConnectionError("no Redis in these tests")

        monkeypatch.setattr(wf, "emit_event", box.events.emit)
        monkeypatch.setattr("app.agents.base.emit_event", nothing)
        monkeypatch.setattr("app.db.redis_client.get_redis", no_redis)
        monkeypatch.setattr(wf, "_resolve_analysis_mode_snapshot", mode)
        monkeypatch.setattr("app.services.llm_cost_budget.check_and_apply_cap", cap)
        monkeypatch.setattr("app.services.agent_memory_service.persist_pipeline_memory", nothing)
        monkeypatch.setattr("app.services.cache_service.bump_analytics_epoch", nothing)

        async def pipelines() -> list[AgentPipelineRun]:
            async with sessions() as db:
                return list((await db.execute(select(AgentPipelineRun).order_by(AgentPipelineRun.started_at))).scalars())

        async def change(model: Any, change_row: Any, *where: Any) -> None:
            async with sessions() as db:
                for row in (await db.execute(select(model).where(*where))).scalars().all():
                    change_row(row)
                await db.commit()

        async def workflow(workflow_id: str = "wf.checkout", base: str = "offline", **tools: list[str]) -> str:
            """Publish the project's own copy of a built-in workflow, with ``tools`` by step."""
            item = deepcopy(definitions.builtin(base))
            for step in item["definition"]["steps"]:
                step["tools"] = tools.get(step["id"], [])
            async with sessions() as db:
                body = definitions.WorkflowForkV1(workflow_id=workflow_id, name="Checkout")
                await definitions.publish_definition(
                    db, await definitions.fork_definition(db, project, item, body, actor_id=None))
                await db.commit()
            return workflow_id

        async def failed_run(kind: str = "offline", **kwargs: Any) -> str:
            """One run whose summary fails; everything before it is stored."""
            good, box.answers["summary"] = box.answers["summary"], RuntimeError("model refused")
            with pytest.raises(RuntimeError, match="model refused"):
                await RUN[kind](**{**box.fresh, **kwargs})
            box.answers["summary"] = good
            [*_, last] = await pipelines()
            assert last.status == "failed"
            return str(last.id)

        box.pipelines, box.change, box.workflow, box.failed_run = pipelines, change, workflow, failed_run
        yield box


def _metadata(row: AgentPipelineRun, **changes: Any) -> None:
    row.execution_metadata = {**deepcopy(row.execution_metadata), **changes}


# ── going on after a failure ─────────────────────────────────────────────────


async def test_a_failed_run_can_be_finished_under_its_own_id(world):
    pipeline_id = await world.failed_run()
    final = await wf.resume_pipeline(pipeline_id)
    [run] = await world.pipelines()
    assert (str(run.id), run.attempt, run.error) == (pipeline_id, 2, None) and run.status in ("completed", "passed")
    assert final["executive_summary"] == "One test failed."


async def test_a_resumed_run_does_not_pay_again_for_the_stages_it_had_finished(world):
    """The claim had set the run to running, and a running run was thought to have nothing to restore."""
    pipeline_id = await world.failed_run()
    first = await stage_times(world)
    for _attempt in range(2):
        world.ran.clear()
        good, world.answers["summary"] = world.answers["summary"], RuntimeError("model refused again")
        with pytest.raises(RuntimeError, match="refused again"):
            await wf.resume_pipeline(pipeline_id)
        assert world.ran == ["summary"]
        world.answers["summary"] = good
    world.ran.clear()
    await wf.resume_pipeline(pipeline_id)
    assert world.ran == ["summary", "triage"]
    assert world.states["summary"]["analyses"] == FOUND["root_cause_analysis"]["analyses"]
    last = await stage_times(world)
    assert {name: last[name] for name in first} == first, "a finished stage still says when it ran"


async def stage_times(world: Any) -> dict[str, tuple[Any, Any]]:
    async with world.sessions() as db:
        rows = (await db.execute(select(AgentStageResult).where(AgentStageResult.status == "completed"))).scalars()
        return {row.stage_name: (row.started_at, row.completed_at) for row in rows}


@pytest.mark.parametrize("way", ["the same run", "a new run"])
async def test_what_was_built_without_a_failed_stage_is_built_again_with_it(way, world, monkeypatch):
    """The anomaly check failed, the run went on and its summary was written without it."""
    check = wf._anomaly.run

    async def fails(state: dict[str, Any]) -> dict[str, Any]:
        await wf._anomaly.mark_stage_running(state["pipeline_run_id"])
        await wf._anomaly.mark_stage_done(state["pipeline_run_id"], error="history could not be read")
        return {"completed_stages": ["anomaly_detection"], "errors": ["history could not be read"]}

    monkeypatch.setattr(wf._anomaly, "run", fails)
    await wf.run_offline_pipeline(**world.fresh)
    [run] = await world.pipelines()
    assert (run.status, run.execution_metadata["stage_quality"]) == ("completed", "degraded")
    monkeypatch.setattr(wf._anomaly, "run", check)
    world.ran.clear()
    await (wf.resume_pipeline(str(run.id)) if way == "the same run" else wf.run_offline_pipeline(**world.fresh))
    assert world.ran == ["anomaly_detection", "summary", "triage"]


@pytest.mark.parametrize("kind", ["offline", "deep"])
async def test_a_new_run_goes_on_from_the_stages_the_failed_one_had_finished(kind, world):
    await world.failed_run(kind)
    world.ran.clear()
    await RUN[kind](**world.fresh)
    assert world.ran[:2] == ["summary", "triage"], "nothing is paid for twice"
    assert not {"ingestion", "anomaly_detection", "root_cause_analysis"} & set(world.ran)
    told = world.states["summary"]
    assert told["analyses"] == FOUND["root_cause_analysis"]["analyses"] and told["failed_test_ids"] == ["t-1"]


@pytest.mark.parametrize("damage", [
    {"output_checksum_sha256": "0" * 64}, {"input_checksum_sha256": None}, {"runtime_versions": {}},
    {"runtime_versions": {"langgraph": "0.0.1"}}, {"attempt": 0}, {"attempt": "1"}, {"attempt_idempotency_key": "x" * 64},
], ids=["checksum", "input", "no versions", "other versions", "attempt 0", "attempt as text", "key"])
async def test_a_stored_stage_whose_receipt_does_not_hold_is_run_again(damage, world):
    await world.failed_run()

    def forge(stage: AgentStageResult) -> None:
        receipt = {**stage.result_data["_replay"], **damage}
        stage.result_data = {**stage.result_data, "_replay": receipt}

    await world.change(AgentStageResult, forge, AgentStageResult.stage_name == "root_cause_analysis")
    world.ran.clear()
    await wf.run_offline_pipeline(**world.fresh)
    assert "root_cause_analysis" in world.ran and "ingestion" not in world.ran


async def test_a_run_whose_frozen_workflow_was_changed_is_not_resumed(world):
    pipeline_id = await world.failed_run()

    def edit(row: AgentPipelineRun) -> None:
        plan = deepcopy(row.execution_metadata["initial_workflow_plan"])
        plan["stages"] = [stage for stage in plan["stages"] if stage["stage"] != "triage"]
        _metadata(row, initial_workflow_plan=plan)

    await world.change(AgentPipelineRun, edit)
    world.ran.clear()
    with pytest.raises(ValueError, match="pipeline_not_resumable"):
        await wf.resume_pipeline(pipeline_id)
    [run] = await world.pipelines()
    assert world.ran == [] and (run.status, run.attempt) == ("failed", 1)


async def test_an_id_that_names_no_run_is_said(world):
    with pytest.raises(ValueError, match="pipeline_not_found"):
        await wf.resume_pipeline(str(uuid.uuid4()))


async def test_stored_stages_of_another_workflow_are_not_taken_over(world):
    await world.failed_run(workflow_id=await world.workflow("wf.first"))
    world.ran.clear()
    await wf.run_offline_pipeline(**world.fresh, workflow_id=await world.workflow("wf.second"))
    assert "ingestion" in world.ran and "root_cause_analysis" in world.ran


# ── a workflow that may not run ──────────────────────────────────────────────


@pytest.mark.parametrize(("asked", "refusal"), [
    ({"workflow_id": "deep"}, "workflow_base_mismatch"),
    ({"invocation_config_snapshot": "summary"}, "invocation_stage_required_for_config_snapshot"),
    ({"invocation_config_snapshot": "summary", "invocation_stage": "triage"}, "invocation_config_snapshot_agent_mismatch"),
], ids=["other kind", "settings without a stage", "settings of another agent"])
async def test_a_request_that_does_not_fit_together_creates_no_run(asked, refusal, world):
    if "invocation_config_snapshot" in asked:
        settings = resolve("agent.summary.v1", global_ai_config={"provider": "ollama", "model": "m"})
        asked = {**asked, "invocation_config_snapshot": freeze_for_invocation(settings)}
    with pytest.raises(ValueError, match=refusal):
        await wf.run_offline_pipeline(**world.fresh, **asked)
    assert await world.pipelines() == [] and world.ran == []


@pytest.mark.parametrize("kind", ["offline", "deep"])
async def test_a_workflow_that_no_longer_compiles_fails_its_run_and_says_why(kind, world):
    """An admin took a tool out of the agent's settings after the workflow was published. The run stayed 'running'."""
    workflow_id = await world.workflow(base=kind, root_cause_analysis=["query_splunk_logs"])
    narrowed = default_config(ROOT_CAUSE)
    narrowed.tools.allowlist = []
    async with world.sessions() as db:
        db.add(AgentConfig(project_id=world.project, agent_id=ROOT_CAUSE, enabled=True, mode="shadow", config_version=2,
                           config=narrowed.model_dump(mode="json", exclude={"agent_id", "enabled", "mode"})))
        await db.commit()
    with pytest.raises(ValueError, match="not in the configured allowlist"):
        await RUN[kind](**world.fresh, workflow_id=workflow_id)
    [run] = await world.pipelines()
    assert run.status == "failed" and "not in the configured allowlist" in run.error


@pytest.mark.parametrize(("lost", "refusal"), [
    ({"workflow_definition": None}, "workflow_definition_snapshot_missing"),
    ({"workflow_agent_configs": {}}, "workflow_runtime_authority_mismatch"),
])
async def test_a_graph_is_not_built_from_an_incomplete_or_changed_snapshot(lost, refusal, world):
    setup = await wf._create_pipeline_run(str(uuid.uuid4()), str(world.run), str(world.project), "offline")
    assert wf._compile_frozen_workflow(setup) is not None
    with pytest.raises(ValueError, match=refusal):
        wf._compile_frozen_workflow({**setup, **lost})


# ── the monthly budget ───────────────────────────────────────────────────────


async def test_a_downgrade_decided_before_dispatch_holds_for_the_run_and_its_resume(world):
    world.cap = CapDecision(action="HARD_BLOCK", block=True, rationale="must not be asked again")
    pipeline_id = await world.failed_run(cost_budget_mode_override="rules")
    [run] = await world.pipelines()
    assert run.execution_metadata["cost_budget_decision"]["action"] == "PRECHECKED_DOWNGRADE"
    await wf.resume_pipeline(pipeline_id)
    assert world.states["summary"]["_cost_budget_mode_override"] == "rules"


async def test_a_run_blocked_by_the_budget_starts_no_stage_and_says_so(world):
    world.cap = CapDecision(action="HARD_BLOCK", block=True, rationale="cap reached")
    final = await wf.run_offline_pipeline(**world.fresh)
    [run] = await world.pipelines()
    assert world.ran == [] and final["cost_budget_blocked"] is True and run.status in ("completed", "passed")
    [(_, _, detail)] = [event for event in world.events if event[0] == "pipeline_completed"]
    assert (detail["cost_budget_blocked"], detail["budget_action"]) == (True, "HARD_BLOCK")


# ── one agent asked with its own input ───────────────────────────────────────


async def _ask_with_input(world: SimpleNamespace, **changes: Any) -> dict[str, Any]:
    payload, checksum = prepare({"failures": [{"test_name": "test_supplied", "root_cause": "supplied cause",
                                               "failure_category": "PRODUCT_BUG", "confidence_score": 80}]})
    pipeline_id = uuid.uuid4()
    async with world.sessions() as db:
        db.add(AgentInvocation(**{
            "project_id": world.project, "agent_id": "agent.summary.v1", "stage_name": "summary", "mode": "async",
            "test_run_id": world.run, "pipeline_run_id": pipeline_id, "workflow_type": "offline",
            "cancel_requested": False, "input_payload": payload, "input_sha256": checksum, **changes}))
        await db.commit()
    return {"pipeline_run_id": str(pipeline_id), "create_if_missing": True, "invocation_stage": "summary"}


async def test_an_agent_asked_with_an_input_works_on_that_input_and_not_on_the_run(world):
    await world.failed_run()
    asked = await _ask_with_input(world)
    await wf.run_offline_pipeline(**world.fresh, **asked)
    told = world.states["summary"]
    [analysis] = told["analyses"].values()
    assert "test_supplied" in analysis["test_name"] and "supplied cause" in analysis["root_cause_summary"]
    assert told["test_run_data"]["total_tests"] == 1 and "t-1" not in told["failed_test_ids"]


async def test_an_input_that_cannot_be_read_fails_the_run_instead_of_using_the_stored_results(world):
    asked = await _ask_with_input(world, input_payload=None)
    with pytest.raises(ValueError, match="inline_input_missing"):
        await wf.run_offline_pipeline(**world.fresh, **asked)
    [run] = await world.pipelines()
    assert run.status == "failed" and "setup error" in run.error and world.ran == []


# ── a finished run ───────────────────────────────────────────────────────────


async def test_actions_that_cannot_be_filed_do_not_undo_a_finished_run(world, monkeypatch):
    async def broken(*_a: Any, **_kw: Any) -> None:
        raise ConnectionError("ledger unavailable")

    monkeypatch.setattr("app.services.agent_action_ledger_service.persist_report_action_proposals", broken)
    await wf.run_offline_pipeline(**world.fresh)
    [run] = await world.pipelines()
    assert run.status in ("completed", "passed") and run.completed_at is not None and run.error is None


async def test_the_regression_check_is_done_without_asking_its_agent_when_there_is_nothing_to_compare(world, monkeypatch):
    async def only_this_one(flag: str, **_kw: Any) -> bool:
        return flag == "regression_watchman"

    monkeypatch.setattr("app.services.feature_flags.is_enabled", only_this_one)
    final = await wf.run_deep_pipeline(**world.fresh)
    assert "failure_clustering" in world.ran and "regression_watchman" not in world.ran
    assert "regression_watchman" in final["completed_stages"]
    assert "regression_watchman" not in final["skipped_stages"], "that is what a switched-off check says"
