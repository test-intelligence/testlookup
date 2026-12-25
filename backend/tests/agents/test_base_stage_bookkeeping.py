"""BaseAgent.mark_stage_running / mark_stage_done against real pipeline and stage rows.

The database is in-memory SQLite from the ORM models; only the event emitter and the usage meter's sink are
replaced. What matters: which status a stage ends in, what is written with it, and that the run budget is
reserved at the start and returned at the end.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.agents import base
from app.agents.base import BaseAgent
from app.models.postgres import AgentPipelineRun, AgentStageResult
from app.services import pipeline_budget_service as budget
from tests.agents.agent_sqlite import EventLog, accept_str_uuids, sqlite_sessions

BUDGET = {"max_llm_calls": 10, "max_tokens": 10_000, "max_cost_usd": 1.0, "max_seconds": 600}
STAGE_BUDGET = {"max_llm_calls": 4, "max_tokens": 4_000, "max_cost_usd": 0.4}


class Summary(BaseAgent):
    stage_name = "summary"  # an LLM capability: it reserves budget

    async def run(self, state):  # pragma: no cover - never run here
        raise NotImplementedError


@pytest.fixture
def events(monkeypatch):
    log = EventLog()
    monkeypatch.setattr(base, "emit_event", log.emit)
    return log


@pytest.fixture
async def db(monkeypatch, events):
    accept_str_uuids(monkeypatch)
    async with sqlite_sessions(AgentPipelineRun, AgentStageResult) as sessions:
        monkeypatch.setattr(base, "AsyncSessionLocal", sessions)
        yield sessions


@pytest.fixture(autouse=True)
def _no_budget_context_leak():
    token = budget.set_pipeline_budget_context()
    yield
    budget.reset_pipeline_budget_context(token)


async def seed(sessions, *, metadata=None, allocated=None, stages=("summary",)):
    pipeline_id = uuid.uuid4()
    async with sessions() as session:
        session.add(AgentPipelineRun(id=pipeline_id, test_run_id=uuid.uuid4(), status="running",
                                     execution_metadata=metadata))
        for stage in stages:
            session.add(AgentStageResult(pipeline_run_id=pipeline_id, stage_name=stage, allocated_budget=allocated))
        await session.commit()
    return str(pipeline_id)


async def read(sessions, pipeline_id, stage_name="summary"):
    from sqlalchemy import select

    async with sessions() as session:
        stage = (await session.execute(select(AgentStageResult).where(
            AgentStageResult.pipeline_run_id == pipeline_id, AgentStageResult.stage_name == stage_name,
        ))).scalar_one()
        pipeline = await session.get(AgentPipelineRun, uuid.UUID(pipeline_id))
        return stage, pipeline


async def test_a_started_stage_reads_running_and_only_that_stage(db, events):
    pipeline_id = await seed(db, stages=("summary", "triage"))
    other = await seed(db)

    await Summary().mark_stage_running(pipeline_id, input_keys=["analyses"])

    stage, _ = await read(db, pipeline_id)
    assert (stage.status, stage.completed_at) == ("running", None)
    assert stage.started_at is not None
    assert (await read(db, pipeline_id, "triage"))[0].status == "pending"
    assert (await read(db, other))[0].status == "pending", "another pipeline's stage moved"
    assert events == [("stage_started", "summary", {"input_state_keys": ["analyses"]})]


async def test_a_successful_stage_is_completed_with_its_result_and_usage(db, events):
    pipeline_id = await seed(db)
    agent = Summary()
    await agent.mark_stage_running(pipeline_id)
    await agent.log_decision(pipeline_id, "route", "ml", "model is trained", alternatives=["rules"],
                             test_case_id="tc-1", context={"n": 3, "dropped": object()})
    await agent.mark_stage_done(pipeline_id, result_data={"analysed": 3}, input_tokens=100, output_tokens=20,
                                llm_calls_count=2, cost_usd=0.01, confidence_score=80, evidence_count=4,
                                route_rationale="trained", analysis_mode="ml", fallback_reason="r" * 300)

    stage, _ = await read(db, pipeline_id)
    assert (stage.status, stage.error) == ("completed", None)
    assert stage.result_data == {"analysed": 3}
    assert (stage.input_tokens, stage.output_tokens, stage.total_tokens) == (100, 20, 120)
    assert (stage.llm_calls_count, stage.cost_usd, stage.confidence_score) == (2, 0.01, 80)
    assert (stage.evidence_count, stage.route_rationale, stage.analysis_mode) == (4, "trained", "ml")
    assert stage.fallback_used is True and stage.fallback_reason == "r" * 200
    assert stage.completed_at >= stage.started_at
    [decision] = stage.decision_log
    assert (decision["decision_point"], decision["chosen"], decision["alternatives"]) == ("route", "ml", ["rules"])
    assert decision["context"] == {"n": 3}, "a value that cannot be stored as JSON must be left out"
    assert events.types() == ["stage_started", "decision_made", "stage_completed"]


async def test_a_failed_stage_is_failed_never_completed(db, events):
    pipeline_id = await seed(db)
    agent = Summary()
    await agent.mark_stage_running(pipeline_id)
    await agent.mark_stage_done(pipeline_id, error="x" * 3000, error_category="timeout")

    stage, _ = await read(db, pipeline_id)
    assert stage.status == "failed"
    assert (len(stage.error), stage.error_category) == (2000, "timeout")
    assert events.types() == ["stage_started", "stage_failed"]
    assert len(events[-1][2]["error"]) == 500


async def test_an_error_without_a_message_is_still_a_failure(db, events):
    pipeline_id = await seed(db)
    agent = Summary()
    await agent.mark_stage_running(pipeline_id)
    await agent.mark_stage_done(pipeline_id, error=str(TimeoutError()))

    stage, _ = await read(db, pipeline_id)
    assert (stage.status, stage.error) == ("failed", "The stage failed without an error message.")
    assert events.types()[-1] == "stage_failed"


async def test_decisions_belong_to_the_pipeline_that_took_them(db):
    first, second = await seed(db), await seed(db)
    agent = Summary()  # one instance serves concurrent pipelines
    await agent.log_decision(first, "route", "ml", "why")
    await agent.mark_stage_done(second)
    await agent.mark_stage_done(first)

    assert (await read(db, second))[0].decision_log is None
    assert [d["chosen"] for d in (await read(db, first))[0].decision_log] == ["ml"]


async def test_without_a_pipeline_id_nothing_is_recorded(db, events):
    pipeline_id = await seed(db)
    agent = Summary()
    await agent.mark_stage_running("")
    await agent.mark_stage_done("", result_data={"a": 1})

    assert (await read(db, pipeline_id))[0].status == "pending"
    assert events == []


async def test_a_stage_reserves_its_budget_before_it_may_call_a_model(db):
    pipeline_id = await seed(db, metadata={"run_budget": BUDGET, "keep": 1}, allocated=STAGE_BUDGET)
    await Summary().mark_stage_running(pipeline_id)

    metadata = (await read(db, pipeline_id))[1].execution_metadata
    assert metadata["keep"] == 1
    spend = metadata["budget_spend"]
    assert (spend["reserved_llm_calls"], spend["reserved_tokens"]) == (4, 4_000)
    assert [r["stage_name"] for r in spend["reservations"].values()] == ["summary"]
    assert budget.get_pipeline_budget_context()["blocked"] is False


async def test_a_stage_over_the_run_budget_starts_blocked_and_says_why(db):
    pipeline_id = await seed(db, metadata={"run_budget": {**BUDGET, "max_llm_calls": 3}}, allocated=STAGE_BUDGET)
    await Summary().mark_stage_running(pipeline_id)

    context = budget.get_pipeline_budget_context()
    assert (context["blocked"], context["stop_reason"]) == (True, "llm_call_budget_exhausted")
    stage, pipeline = await read(db, pipeline_id)
    assert (stage.stop_reason, stage.fallback_reason) == ("llm_call_budget_exhausted",) * 2
    assert pipeline.execution_metadata["budget_spend"]["reservations"] == {}


async def test_a_stage_whose_budget_another_ledger_holds_is_not_blocked(db):
    pipeline_id = await seed(db, metadata={"run_budget": BUDGET, "budget_authority": "investigator_ledger"},
                             allocated=STAGE_BUDGET)
    agent = Summary()
    await agent.mark_stage_running(pipeline_id)
    assert budget.get_pipeline_budget_context()["blocked"] is False
    await agent.mark_stage_done(pipeline_id, input_tokens=5, llm_calls_count=1, cost_usd=0.01)

    stage, pipeline = await read(db, pipeline_id)
    assert (stage.status, stage.stop_reason) == ("completed", None)
    assert not {"budget_spend", "pending_settlements"} & set(pipeline.execution_metadata)


async def test_a_stage_that_calls_no_model_reserves_nothing(db):
    class Ingestion(Summary):
        stage_name = "ingestion"

    pipeline_id = await seed(db, metadata={"run_budget": BUDGET}, allocated=STAGE_BUDGET, stages=("ingestion",))
    await Ingestion().mark_stage_running(pipeline_id)
    assert "budget_spend" not in (await read(db, pipeline_id, "ingestion"))[1].execution_metadata


async def test_a_finished_stage_returns_its_reservation_and_books_what_it_used(db):
    pipeline_id = await seed(db, metadata={"run_budget": BUDGET}, allocated=STAGE_BUDGET)
    agent = Summary()
    await agent.mark_stage_running(pipeline_id)
    await agent.mark_stage_done(pipeline_id, input_tokens=100, output_tokens=50, llm_calls_count=1, cost_usd=0.02)

    stage, pipeline = await read(db, pipeline_id)
    metadata = pipeline.execution_metadata
    spend = metadata["budget_spend"]
    assert (spend["llm_calls"], spend["tokens"], spend["cost_usd"]) == (1, 150, 0.02)
    assert (spend["reserved_llm_calls"], spend["reserved_tokens"], spend["reservations"]) == (0, 0, {})
    assert not metadata.get("pending_settlements")
    assert (stage.stop_reason, stage.fallback_reason) == (None, None), "nothing is pending any more"


async def test_a_stage_that_spent_more_than_it_reserved_says_so(db):
    pipeline_id = await seed(db, metadata={"run_budget": BUDGET}, allocated=STAGE_BUDGET)
    agent = Summary()
    await agent.mark_stage_running(pipeline_id)
    await agent.mark_stage_done(pipeline_id, input_tokens=20_000, llm_calls_count=1, cost_usd=0.02)
    stage, pipeline = await read(db, pipeline_id)
    assert (stage.status, stage.stop_reason) == ("completed", "budget_overrun")
    assert pipeline.execution_metadata["budget_spend"]["tokens"] == 20_000


def refuse(*_a, **_k):
    raise ConnectionError("database went away")


async def test_a_settlement_that_fails_does_not_change_the_stage_outcome(db, monkeypatch):
    pipeline_id = await seed(db, metadata={"run_budget": BUDGET}, allocated=STAGE_BUDGET)
    agent = Summary()
    await agent.mark_stage_running(pipeline_id)
    monkeypatch.setattr(budget, "retry_pending_stage_settlements", refuse)
    await agent.mark_stage_done(pipeline_id, input_tokens=100, llm_calls_count=1, cost_usd=0.02)

    stage, _ = await read(db, pipeline_id)
    assert (stage.status, stage.total_tokens) == ("completed", 100)


@pytest.mark.parametrize("earlier", [{}, {"pending_settlements": {}}], ids=["first receipt", "a later one"])
async def test_a_settlement_that_fails_leaves_a_receipt_for_the_reaper(db, monkeypatch, earlier):
    pipeline_id = await seed(db, metadata={"run_budget": BUDGET, **earlier}, allocated=STAGE_BUDGET)
    agent = Summary()
    await agent.mark_stage_running(pipeline_id)
    monkeypatch.setattr(budget, "retry_pending_stage_settlements", refuse)
    await agent.mark_stage_done(pipeline_id, input_tokens=100, llm_calls_count=1, cost_usd=0.02)

    pending = (await read(db, pipeline_id))[1].execution_metadata.get("pending_settlements") or {}
    assert [(r["actual_llm_calls"], r["actual_tokens"]) for r in pending.values()] == [(1, 100)]


async def test_settling_a_deleted_pipeline_touches_no_other_pipeline(db):
    waiting = {"run_budget": BUDGET, "pending_settlements": {"reservation": {"settlement_attempts": 0}}}
    other = await seed(db, metadata=waiting)
    await Summary()._retry_pipeline_settlement(str(uuid.uuid4()), "reservation")
    assert (await read(db, other))[1].execution_metadata == waiting


async def test_tokens_without_a_price_are_priced_from_the_configured_model(db, monkeypatch):
    from app.services import ai_config_resolver, llm_pricing

    async def config():
        return {"provider": "OpenAI", "model": "m-1"}

    monkeypatch.setattr(ai_config_resolver, "get_effective_ai_config", config)
    monkeypatch.setattr(llm_pricing, "estimate_cost", lambda provider, model, *, input_tokens, output_tokens:
                        SimpleNamespace(cost_usd=0.5 if (provider, model, input_tokens, output_tokens)
                                        == ("openai", "m-1", 10, 5) else 9.0, source="table"))
    pipeline_id = await seed(db)
    await Summary().mark_stage_done(pipeline_id, input_tokens=10, output_tokens=5)
    assert (await read(db, pipeline_id))[0].cost_usd == 0.5


async def test_a_pricing_fault_never_fails_the_stage(db, monkeypatch):
    from app.services import llm_pricing

    monkeypatch.setattr(llm_pricing, "estimate_cost", lambda *_a, **_k: 1 / 0)
    pipeline_id = await seed(db)
    await Summary().mark_stage_done(pipeline_id, input_tokens=10)
    stage, _ = await read(db, pipeline_id)
    assert (stage.status, stage.cost_usd, stage.input_tokens) == ("completed", None, 10)


async def test_a_dead_websocket_never_fails_the_stage(monkeypatch):
    from app.streams import live_fanout

    sent = []

    async def publish(project_id, payload):
        sent.append((project_id, payload))
        raise ConnectionError("redis is down")

    monkeypatch.setattr(live_fanout, "publish_live_notification", publish)
    await Summary().broadcast_progress("p-1", {"status": "running"})
    assert sent == [("p-1", {"type": "pipeline_progress", "stage": "summary", "status": "running"})]
