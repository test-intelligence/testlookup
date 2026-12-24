"""The AI decision trail of a run as one document (``decision_trail_service.build_trail``).

The drawer prints it as it comes, so the wrong pipeline, a stage out of order or a wrong total is what the reader
believes about how a verdict was reached. How the route events and the per-test rows are read is in
``test_memory_evidence_and_pack_rows.py``.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.postgres import AgentInvocation, AgentPipelineRun, AgentStageResult, AIAnalysis
from app.models.postgres import TestCase as CaseRow
from app.models.schemas import DecisionTrailResponse
from app.services import decision_trail_service as trail
from tests.integration_world_fakes import T0, add_project, add_run, open_world


@pytest.fixture(autouse=True)
def no_event_log(monkeypatch):
    def down():
        raise ConnectionError("the event log is not part of this test")

    monkeypatch.setattr("app.db.mongo.get_mongo_db", down)


@pytest.fixture
async def world():
    async with open_world() as maker:
        project = await add_project(maker, "Ours")
        run = await add_run(maker, project, {name: ("FAILED", "x") for name in ("a", "b", "c", "d", "e")})
        yield SimpleNamespace(maker=maker, project=project, run=run)


async def add_pipeline(world, minutes: int, stages=(), *, run=None, **fields) -> uuid.UUID:
    pipeline = AgentPipelineRun(id=uuid.uuid4(), test_run_id=run or world.run, started_at=T0 + timedelta(minutes=minutes),
                                **{"status": "completed", "workflow_type": "offline", **fields})
    async with world.maker() as db:
        db.add(pipeline)
        db.add_all(AgentStageResult(pipeline_run_id=pipeline.id, **stage) for stage in stages)
        await db.commit()
    return pipeline.id


async def build(world, run=None):
    async with world.maker() as db:
        return await trail.build_trail(db, run or world.run)


async def test_the_trail_is_the_latest_pipelines_stages_in_the_order_they_ran(world):
    decision = {"at": "2026-11-02T09:10:01+00:00", "decision_point": "route", "chosen": "rules", "rationale": "small run"}
    await add_pipeline(world, 0, [{"stage_name": "old", "status": "completed", "cost_usd": 5.0, "total_tokens": 999}])
    latest = await add_pipeline(world, 10, [
        {"stage_name": "never started", "status": "skipped", "skipped_reason": "no failures left"},
        {"stage_name": "summary", "status": "completed", "started_at": T0 + timedelta(minutes=12),
         "completed_at": T0 + timedelta(minutes=12, milliseconds=1500), "cost_usd": 0.25, "total_tokens": 300},
        {"stage_name": "analysis", "status": "completed", "started_at": T0 + timedelta(minutes=10),
         "completed_at": T0 + timedelta(minutes=11), "cost_usd": 0.5, "total_tokens": 700, "decision_log": [decision],
         "result_data": {"mode_distribution": {"llm": 3, "rules": 2, "odd": True}}, "fallback_used": False},
    ], execution_metadata={"workflow_route_decisions": [decision]})

    document = await build(world)

    assert document["pipeline_run_id"] == latest
    assert [(s["stage_name"], s["duration_seconds"]) for s in document["stages"]] == [
        ("analysis", 60.0), ("summary", 1.5), ("never started", None)]
    assert (document["total_cost_usd"], document["total_tokens"]) == (0.75, 1000)
    analysis, _summary, skipped = document["stages"]
    assert (analysis["mode_distribution"], analysis["fallback_used"]) == ({"llm": 3, "rules": 2}, False)
    assert (skipped["skipped_reason"], skipped["fallback_used"], skipped["cost_usd"]) == ("no failures left", None, None)
    answer = DecisionTrailResponse.model_validate(document)
    assert answer.stages[0].decision_log[0].chosen == answer.workflow_events[0].chosen == "rules"


async def test_neither_another_run_nor_an_inline_question_is_this_runs_trail(world):
    """An inline invocation analyses text somebody typed in; it only borrows the run as its address."""
    ours = await add_pipeline(world, 1)
    other = await add_run(world.maker, world.project, {"z": ("FAILED", "x")}, minutes=5)
    await add_pipeline(world, 20, run=other)
    inline = await add_pipeline(world, 30)
    async with world.maker() as db:
        db.add(AgentInvocation(project_id=world.project, agent_id="agent.summary.v1", stage_name="summary",
                               test_run_id=world.run, pipeline_run_id=inline, workflow_type="offline", input_sha256="a" * 64))
        await db.commit()
    assert (await build(world))["pipeline_run_id"] == ours

    stored = await add_pipeline(world, 40)
    async with world.maker() as db:
        db.add(AgentInvocation(project_id=world.project, agent_id="agent.summary.v1", stage_name="summary",
                               test_run_id=world.run, pipeline_run_id=stored, workflow_type="offline"))
        await db.commit()
    assert (await build(world))["pipeline_run_id"] == stored, "an invocation on the run's own facts is its trail"


async def test_the_per_test_rows_are_counted_by_engine_fallback_and_confidence_gate(world):
    await add_run(world.maker, world.project, {"elsewhere": ("FAILED", "x")}, minutes=5)
    async with world.maker() as db:
        cases = {c.test_fingerprint: c.id for c in (await db.execute(select(CaseRow))).scalars().all()}
        for name, routing in {
            "a": {"analysis_mode": "llm", "threshold_check": {"passed": False, "threshold": 70, "observed_confidence": 40}},
            "b": {"analysis_mode": "llm", "threshold_check": {"passed": True, "threshold": 70, "observed_confidence": 90}},
            "c": {"analysis_mode": "rules", "fallback_from": "llm", "threshold_check": {"passed": False}},
            "d": {"retry_count": 2, "threshold_check": {"passed": None, "threshold": 70}},
            "elsewhere": {"analysis_mode": "llm", "fallback_from": "rules", "threshold_check": {"passed": False}},
        }.items():
            db.add(AIAnalysis(test_case_id=cases[name], routing_metadata=routing))
        db.add(AIAnalysis(test_case_id=cases["e"], failure_category="PRODUCT_BUG"))
        await db.commit()

    document = await build(world)

    assert document["mode_distribution"] == {"llm": 2, "rules": 1, "unknown": 1}
    assert (document["fallback_count"], document["below_threshold_count"]) == (1, 2)
    assert sorted(row["test_name"] for row in document["per_test"]) == ["test_a", "test_b", "test_c", "test_d"], (
        "an analysis that kept no route, or one of another run, is not part of this trail")


async def test_a_run_that_was_never_analysed_has_an_empty_trail_and_an_unknown_run_has_none(world):
    document = await build(world)
    assert {key: value for key, value in document.items() if value} == {"run_id": world.run}
    assert DecisionTrailResponse.model_validate(document).stages == []
    assert await build(world, uuid.uuid4()) is None


@pytest.mark.parametrize(("start", "end", "seconds"), [
    ("2026-11-02T09:00:00+00:00", "2026-11-02T09:00:01.2345+00:00", 1.234),
    (T0, "2026-11-02T10:00:00+00:00", 3600.0),
    ("yesterday", T0, None),
    (None, T0, None),
    (T0, None, None),
])
def test_a_duration_needs_two_readable_times(start, end, seconds):
    assert trail._duration_seconds(start, end) == seconds
