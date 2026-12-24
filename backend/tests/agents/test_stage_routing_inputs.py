"""What the model router is told before a stage asks a model: the money and the calls that stage may still use.

Two stages compute it: the root-cause analysis and the run summary. The same rules must hold for both.

Real pipeline and stage rows in SQLite, with the budget ledger written by the real reservation function.
"""
from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.agents import analysis_agent, summary_agent
from app.models.postgres import AgentPipelineRun, AgentStageResult
from app.services.pipeline_budget_service import (
    reserve_stage_in_metadata,
    reset_pipeline_budget_context,
    set_pipeline_budget_context,
)
from tests.agents.agent_sqlite import accept_str_uuids, sqlite_sessions
from tests.agents.test_summary_agent_run import PIPELINE, PROJECT, _resolved


@pytest.fixture(params=[
    (summary_agent, summary_agent.SummaryAgent, "agent.summary.v1"),
    (analysis_agent, analysis_agent.AnalysisAgent, "agent.root_cause_analysis.v1"),
], ids=["summary", "root cause"])
async def routing(request, monkeypatch):
    """``routing(...)`` stores one pipeline with this stage in it and returns ``(dollars, calls)`` left."""
    module, agent_class, capability = request.param
    accept_str_uuids(monkeypatch)
    async with sqlite_sessions(AgentPipelineRun, AgentStageResult) as sessions:
        monkeypatch.setattr(module, "AsyncSessionLocal", sessions)

        async def inputs(*, metadata: dict[str, Any] | None = None, allocated: dict[str, Any] | None = None,
                         configured: int = 12, used: int = 0, reservation: str | None = None) -> tuple[Any, int]:
            config = _resolved()
            config.config.budget.max_llm_calls_per_run = configured

            async def resolve(_db: Any, pipeline: AgentPipelineRun, project: uuid.UUID, agent_id: str) -> Any:
                assert (str(pipeline.id), str(project), agent_id) == (PIPELINE, PROJECT, capability)
                return config

            monkeypatch.setattr("app.services.agent_config_resolver.resolve_for_pipeline", resolve)
            async with sessions() as db:
                db.add(AgentPipelineRun(id=uuid.UUID(PIPELINE), test_run_id=uuid.uuid4(), status="running",
                                        execution_metadata=metadata))
                others = {"anomaly_detection": {"max_llm_calls": 1}, "triage": {"max_llm_calls": 1}}
                for name, budget in {**others, agent_class.stage_name: allocated}.items():
                    db.add(AgentStageResult(pipeline_run_id=uuid.UUID(PIPELINE), stage_name=name, allocated_budget=budget))
                await db.commit()
            agent = agent_class()
            if reservation:
                agent._budget_reservations[PIPELINE] = reservation
            token = set_pipeline_budget_context(observed_llm_calls=used)
            try:
                resolved, dollars, calls = await agent._routing_inputs(project_id=PROJECT, pipeline_run_id=PIPELINE)
            finally:
                reset_pipeline_budget_context(token)
            assert resolved is config
            return dollars, calls

        yield inputs


def _ledger(**reserved: float) -> dict[str, Any]:
    metadata: dict[str, Any] = {"run_budget": {"max_llm_calls": 50, "max_tokens": 90_000, "max_cost_usd": 2.0,
                                               "max_seconds": 600}}
    for stage, cost in reserved.items():
        assert reserve_stage_in_metadata(metadata, reservation_id=stage, stage_name=stage, attempt=1, llm_calls=2,
                                         tokens=100, cost_usd=cost).allowed
    return metadata


async def test_the_money_this_stage_reserved_is_its_own_to_spend_and_that_of_other_stages_is_not(routing):
    dollars, _ = await routing(metadata=_ledger(own=0.4, triage=0.5), reservation="own")
    assert dollars == pytest.approx(1.5)


async def test_a_stage_that_reserved_nothing_sees_only_what_is_free(routing):
    dollars, _ = await routing(metadata=_ledger(own=0.4, triage=0.5))
    assert dollars == pytest.approx(1.1)


async def test_a_pipeline_without_a_ledger_has_no_money_limit(routing):
    assert (await routing(metadata=None))[0] is None


@pytest.mark.parametrize(("configured", "allocated", "used", "left"), [
    (12, None, 0, 12), (12, {"max_llm_calls": 5}, 2, 3), (4, {"max_llm_calls": 9}, 0, 4),
    (12, {"max_llm_calls": 0}, 0, 0), (12, {"max_llm_calls": 5}, 9, 0), (12, {"max_tokens": 10}, 0, 12),
])
async def test_the_calls_left_are_the_smaller_limit_minus_the_calls_made(configured, allocated, used, left, routing):
    assert (await routing(configured=configured, allocated=allocated, used=used))[1] == left
