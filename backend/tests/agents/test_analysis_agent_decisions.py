"""What the root-cause stage decides for a failure, and what of it is stored for the people who read the run.

The real stage on real rows (SQLite): the project's history, human corrections, the rules engine, the upsert and its version
history. Replaced: the documents (an in-memory Mongo), the object store, the live feed, and the stage's bookkeeping, which is
recorded. No test here may reach a model: every answer comes from a person or from the rules.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select, text, update

from app.agents import analysis_agent as module
from app.db import postgres
from app.models import postgres as m
from app.services.ml.classifier import MLClassifier
from tests.agents.agent_sqlite import accept_str_uuids
from tests.fakes import fake_ai_history_store as documents
from tests.integration_world_fakes import add_project, add_run, open_world

REFUSED = "ConnectException: Connection refused: payments:8443"
UNCLEAR = "the cart total is wrong"


class Stage(SimpleNamespace):
    async def failing(self, days_ago: float, message: str | None = REFUSED, *, project: uuid.UUID | None = None,
                      status: str = "FAILED", **case: Any) -> str:
        """One run of the project in which only ``pays`` ran; the id of that result."""
        when = datetime.now(timezone.utc) - timedelta(days=days_ago)
        run = await add_run(self.maker, project or self.project, {"pays": (status, message)}, start_time=when, created_at=when)
        async with self.maker() as db:
            await db.execute(update(m.TestCase).where(m.TestCase.test_run_id == run).values(**{"duration_ms": 900, **case}))
            await db.commit()
            return str(await db.scalar(select(m.TestCase.id).where(m.TestCase.test_run_id == run)))

    async def analyse(self, case: str, *, mode: str = "rules", project: uuid.UUID | None = None, **state: Any) -> dict[str, Any]:
        self.trail.clear()
        module._METADATA_CACHE.clear()
        return await self.agent.run({
            "pipeline_run_id": str(uuid.uuid4()), "project_id": str(project or self.project), "test_run_id": str(uuid.uuid4()),
            "failed_test_ids": [case], "analysis_mode_requested": mode, "analysis_mode_resolved": mode,
            "_cost_budget_prechecked": True, **state})

    async def stored(self, case: str) -> m.AIAnalysis | None:
        async with self.maker() as db:
            return await db.scalar(select(m.AIAnalysis).where(m.AIAnalysis.test_case_id == case))

    async def label(self, case: str) -> tuple[str | None, str | None]:
        async with self.maker() as db:
            row = await db.get(m.TestCase, uuid.UUID(case))
            return row.failure_category, row.failure_category_source

    async def correct(self, case: str, category: str, cause: str, *, hours: int = 0) -> None:
        """A person marks the stored answer as wrong and says what it was."""
        analysis = await self.stored(case)
        async with self.maker() as db:
            db.add(m.AIFeedback(analysis_id=analysis.id, test_case_id=uuid.UUID(case), rating="incorrect", corrected_category=category,
                                corrected_root_cause=cause, created_at=datetime.now(timezone.utc) + timedelta(hours=hours)))
            await db.commit()


@pytest.fixture
async def stage(monkeypatch):
    accept_str_uuids(monkeypatch)
    here = Stage(agent=module.AnalysisAgent(), trail=[], ended=[], models=[])

    async def quiet(*_a: Any, **_kw: Any) -> None:
        return None

    async def ended(_pipeline: str, result_data: Any = None, **details: Any) -> None:
        here.ended.append({**result_data, **details})

    async def decide(_pipeline: str, *, decision_point: str, chosen: str, rationale: str = "", **_kw: Any) -> None:
        here.trail.append((decision_point, chosen, rationale))

    async def model(**question: Any) -> None:
        here.models.append(question)
        raise ConnectionError("no model in this test")

    async def one_by_one(cursor: Any) -> Any:
        for document in await cursor.to_list():
            yield document

    async def settings_of_the_installation(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return {}

    for name, fake in (("mark_stage_running", quiet), ("broadcast_progress", quiet), ("mark_stage_done", ended), ("log_decision", decide)):
        monkeypatch.setattr(here.agent, name, fake)
    monkeypatch.setattr(module, "_ANALYSIS_LATENCY_EWMA_BY_PROVIDER", {})
    monkeypatch.setattr(module, "run_triage_agent", model)
    monkeypatch.setattr(module, "store_artifact", quiet)
    monkeypatch.setattr("app.services.analysis_router.classify_root_cause_tiered", model)
    monkeypatch.setattr("app.services.cache_service.bump_analytics_epoch", quiet)
    for reader in ("ai_config_resolver", "agent_config_resolver"):
        monkeypatch.setattr(f"app.services.{reader}.get_effective_ai_config", settings_of_the_installation)
    monkeypatch.setattr("app.db.mongo.get_mongo_db", documents.FakeMongo)
    monkeypatch.setattr(documents._Cursor, "__aiter__", one_by_one, raising=False)
    async with open_world() as maker:
        monkeypatch.setattr(postgres, "get_session_factory", lambda: maker)
        monkeypatch.setattr(postgres, "AsyncSessionLocal", postgres._session_factory_proxy)
        here.maker, here.project, here.other = maker, await add_project(maker), await add_project(maker, "Other")
        yield here
    module._METADATA_CACHE.clear()


def answer(row: m.AIAnalysis) -> tuple[Any, ...]:
    return row.failure_category, row.requires_human_review, row.routing_metadata["analysis_mode"]


# ── which engine answers ─────────────────────────────────────────────────────


async def test_a_spent_budget_puts_the_rules_in_the_place_of_the_model(stage):
    case = await stage.failing(1)
    out = await stage.analyse(case, mode="llm", _cost_budget_mode_override="rules", _cost_budget_action="DOWNGRADE")
    row = await stage.stored(case)
    assert (row.failure_category, row.routing_metadata["analysis_mode"], row.routing_metadata["fallback_from"]) == ("INFRASTRUCTURE", "rules", None)
    assert (stage.models, await stage.label(case)) == ([], ("INFRASTRUCTURE", "corroborated"))
    assert ("route_analysis_mode", "rules", "LLM cost budget override forced this engine") in stage.trail
    assert (out["analyses"][case]["test_name"], stage.ended[0]["analysis_mode"]) == ("test_pays", "rules")


async def test_without_a_trained_model_the_rules_answer_and_the_reader_is_told(stage, monkeypatch):
    def untrained(*_a: Any, **_kw: Any) -> None:
        raise RuntimeError("no trained model")

    monkeypatch.setattr(MLClassifier, "classify", untrained)
    case = await stage.failing(1)
    await stage.analyse(case, mode="ml")
    metadata = (await stage.stored(case)).routing_metadata
    assert [metadata[key] for key in ("analysis_mode", "fallback_from", "fallback_reason")] == [
        "rules", "ml", "ml_model_unavailable: no trained model"]
    assert ("analysis_engine_fallback", "rules", "ml_model_unavailable: no trained model") in stage.trail
    assert stage.ended[0]["fallback_reason"] == "1/1 tests fell back from requested engine"


# ── a person's correction ────────────────────────────────────────────────────


async def test_the_latest_correction_of_a_person_answers_the_next_failure_of_that_test(stage):
    first = await stage.failing(3)
    await stage.analyse(first)
    await stage.correct(first, "AUTOMATION_DEFECT", "The locator is old.", hours=2)
    await stage.correct(first, "PRODUCT_BUG", "First guess.", hours=1)
    second = await stage.failing(1)
    await stage.analyse(second, mode="llm", _cost_budget_mode_override="rules")
    row = await stage.stored(second)
    assert answer(row) == ("AUTOMATION_DEFECT", False, "human_corrected") and row.root_cause_summary == "The locator is old."
    assert await stage.label(second) == ("AUTOMATION_DEFECT", "human")
    assert [(point, chosen) for point, chosen, _ in stage.trail if point == "apply_human_correction"] == [
        ("apply_human_correction", "AUTOMATION_DEFECT")]


async def test_a_correction_stays_in_its_own_project(stage):
    theirs = await stage.failing(3, project=stage.other)
    await stage.analyse(theirs, project=stage.other)
    await stage.correct(theirs, "TEST_DATA", "Their seed data expired.")
    ours = await stage.failing(1)
    await stage.analyse(ours)
    assert answer(await stage.stored(ours)) == ("INFRASTRUCTURE", True, "rules")


# ── the step's own budget ────────────────────────────────────────────────────


@pytest.mark.parametrize(("given", "handed_on"), [
    ({"limit": 3, "used": 1}, {"limit": 3, "used": 1, "remaining": 2, "reasons": []}),
    ({"limit": "many"}, {"limit": 0, "used": 0, "remaining": 0, "reasons": []}), (None, None),
], ids=["readable", "unreadable means none", "no limit"])
async def test_the_calls_a_step_may_make_are_handed_on(given, handed_on, stage):
    out = await stage.analyse(await stage.failing(1), step_llm_budget=given)
    assert out.get("step_llm_budget") == handed_on


# ── when something is missing ────────────────────────────────────────────────


async def test_an_analysis_that_could_not_read_the_failure_does_not_replace_the_answer_there_is(stage, monkeypatch):
    case = await stage.failing(1)
    await stage.analyse(case)
    before = answer(await stage.stored(case))
    monkeypatch.setattr(module, "_metadata_cache_set", lambda *_a: (_ for _ in ()).throw(ConnectionError("reset by peer")))
    out = await stage.analyse(case)
    assert (out["analyses"][case]["failure_category"], out["analyses"][case]["requires_human_review"]) == ("UNKNOWN", True)
    assert answer(await stage.stored(case)) == before == ("INFRASTRUCTURE", True, "rules")
    async with stage.maker() as db:
        kept = (await db.execute(select(m.AIAnalysisVersion.failure_category).order_by(m.AIAnalysisVersion.version))).scalars().all()
    assert kept == ["INFRASTRUCTURE", "UNKNOWN"], "the attempt is in the history"


async def test_an_answer_survives_when_its_evidence_cannot_be_weighed(stage, monkeypatch):
    def broken(*_a: Any, **_kw: Any) -> None:
        raise KeyError("signal")

    monkeypatch.setattr("app.services.kind_evidence.assemble_kind_evidence", broken)
    case = await stage.failing(1)
    await stage.analyse(case)
    row = await stage.stored(case)
    assert (row.failure_category, "kind_evidence" in row.routing_metadata) == ("INFRASTRUCTURE", False)


@pytest.mark.parametrize(("content", "chosen"), [(b"LLM_MAX_CONCURRENT_ANALYSES=4\n", True), (b"LLM_MAX_CONCURRENT_ANALYSES=\n", False),
                                                 (b"\xff\xfeLLM_MAX_CONCURRENT_ANALYSES=4\n", False)], ids=["set", "empty", "unreadable"])
def test_only_a_readable_setting_counts_as_the_operators_choice(content, chosen, tmp_path, monkeypatch):
    (tmp_path / "app.env").write_bytes(content)
    monkeypatch.delenv(module._CONCURRENCY_ENV, raising=False)
    monkeypatch.setattr(module, "_ENV_FILES", (str(tmp_path / "missing.env"), str(tmp_path / "app.env")))
    assert module._concurrency_set_by_operator() is chosen


# ── what the stage did not say or did not read ───────────────────────────────


async def test_a_stage_whose_answers_could_not_be_stored_says_so(stage):
    """It ended as complete with '1 analysed' and no error, while the run showed no analysis at all."""
    async with stage.maker() as db:
        await db.execute(text("CREATE TRIGGER full BEFORE INSERT ON ai_analysis BEGIN SELECT RAISE(ABORT, 'disk full'); END"))
        await db.commit()
    case = await stage.failing(1)
    answer = await stage.analyse(case)
    assert await stage.stored(case) is None
    assert (stage.ended[0]["errors"], stage.ended[0]["not_saved"], stage.ended[0]["stage_quality"]) == (1, 1, "degraded")
    assert answer["errors"] == ["1 of 1 analyses could not be saved, so the run does not show them"]


async def test_the_model_is_shown_the_stack_trace_that_the_report_carried(stage):
    """The stage looked for it in the documents of earlier answers, where nothing writes one."""
    case = await stage.failing(1, "Payment failed", stack_trace="at com.shop.Payments.pay(Payments.java:42)")
    await stage.analyse(case, mode="llm")
    [question] = stage.models
    assert "Payment failed" in str(question)
    assert "Payments.java:42" in str(question)


async def test_a_trace_is_read_up_to_what_a_prompt_can_hold_and_one_that_cannot_be_read_is_left_out(stage, monkeypatch):
    case = await stage.failing(1, stack_trace="at com.shop.Pay" + "x" * 40_000)
    await stage.analyse(case)
    [(_when, kept)] = module._METADATA_CACHE.values()
    assert kept[case]["has_stack_trace"] is True and "stack_trace" not in kept[case], "thousands of traces would be kept"
    trace = await stage.agent._stack_trace_of(case)
    assert len(trace) == 16_001 and trace.startswith("at com.shop.Pay")

    def down() -> None:
        raise ConnectionError("no route to 10.0.0.5")

    monkeypatch.setattr(module, "AsyncSessionLocal", down)
    assert await stage.agent._stack_trace_of(case) is None


async def test_a_test_that_took_sixty_times_longer_than_usual_is_put_down_to_the_environment(stage):
    """The rule had neither the test's time nor its usual one, and could never answer."""
    for days_ago in (3, 2):
        await stage.failing(days_ago, status="PASSED", message=None, duration_ms=1_000)
    slow = await stage.failing(1, UNCLEAR, duration_ms=61_000)
    await stage.analyse(slow)
    row = await stage.stored(slow)
    assert row.failure_category == "INFRASTRUCTURE" and "61000ms" in row.root_cause_summary
