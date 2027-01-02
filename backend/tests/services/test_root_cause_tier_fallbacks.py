"""What the root-cause step answers when a model could not (``classify_root_cause_tiered``, ``classify_test``).

The rules engine then gives the verdict. The record beside it must say so, and why: a rules answer stored as the
model's is counted as model quality, and a canned stub stored as a verdict is simply wrong.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.agents import analysis_agent
from app.models.postgres import TestCase as CaseRow
from app.services import analysis_router
from app.services.agent_capability_registry import CAPABILITY_REGISTRY
from app.services.agent_config_resolver import ResolvedAgentConfig, ResolvedEndpoint
from app.services.agent_config_service import default_config
from app.services.rules_engine import RulesEngine
from tests.agents.agent_sqlite import accept_str_uuids
from tests.integration_world_fakes import add_project, add_run, open_world
from tests.session_factory_fakes import use_sessions

PROJECT = uuid.UUID("5f0c2a51-0000-4000-8000-000000000002")
FAILURE = {"test_case_id": "tc-1", "test_name": "test_total", "error_message": "Connection refused by payments-db"}


@pytest.fixture(autouse=True)
def nothing_outside(monkeypatch):
    """No Redis and no database: each lookup fails at once and the code goes on with its defaults."""
    def refuse(*_args, **_options):
        raise ConnectionError("not in this test")

    monkeypatch.setattr("app.db.redis_client.get_redis", refuse)
    monkeypatch.setattr("app.db.mongo.get_mongo_db", refuse)
    use_sessions(monkeypatch, refuse)


def settings_for_root_cause(**model) -> ResolvedAgentConfig:
    agent_id = CAPABILITY_REGISTRY["root_cause_analysis"].capability_id
    config = default_config(agent_id)
    for name, value in model.items():
        setattr(config.model, name, value)
    ends = {
        tier: ResolvedEndpoint(provider="ollama", model=name, temperature=0.2, max_tokens=1024, source="project")
        for tier, name in (("slm", "small"), ("llm", "large"))
    }
    return ResolvedAgentConfig(
        agent_id=agent_id, source="default", config_version=0, config=config, endpoints=ends, offline_mode=True,
        offline_mode_source="env", offline_mode_env_pinned=True,
    )


@pytest.fixture
def models(monkeypatch):
    """The small model answers PRODUCT_BUG at 95 %; the large one explains it."""
    small = AsyncMock(return_value=({
        "failure_category": "PRODUCT_BUG", "confidence_score": 95, "root_cause_summary": "small words",
        "recommended_actions": ["look"], "evidence_references": [],
    }, "classified"))
    large = AsyncMock(return_value={
        "failure_category": "FLAKY", "confidence_score": 99, "root_cause_summary": "large words",
        "_routing": {"mode_used": "llm"},
    })
    queued: list[dict] = []
    monkeypatch.setattr("app.services.training.classifier.FastClassifier.classify_with_outcome", small)
    monkeypatch.setattr("app.services.model_registry.ModelRegistry.get_active_model", AsyncMock(return_value=None))
    monkeypatch.setattr("app.services.agent.run_triage_agent", large)
    monkeypatch.setattr("app.worker.tasks.persist_ai_eval_shadow_pair.apply_async",
                        lambda kwargs, **_options: queued.append(kwargs) or SimpleNamespace(id="task"))
    return SimpleNamespace(small=small, large=large, queued=queued)


async def ask(test=FAILURE, *, history=None, money=1.0, resolved=None) -> dict:
    return await analysis_router.classify_root_cause_tiered(
        test, history, None, resolved=resolved or settings_for_root_cause(), budget_remaining_usd=money,
        step_llm_calls_remaining=2,
    )


def rules_verdict(test=FAILURE) -> tuple:
    found = RulesEngine.classify_test(error_message=test["error_message"], test_name=test["test_name"])
    return found["failure_category"], found["confidence_score"]


async def test_with_the_budget_spent_the_rules_answer_and_no_model_is_called(models):
    answer = await ask(money=0.0)

    assert (answer["failure_category"], answer["confidence_score"]) == rules_verdict()
    assert answer["failure_category"] == "INFRASTRUCTURE"
    record = answer["_routing"]
    assert (record["mode_used"], record["fallback_reason"], record["tier_used"]) == ("rules", "budget", "deterministic")
    models.small.assert_not_awaited()
    models.large.assert_not_awaited()


async def test_when_the_small_model_fails_the_rules_answer_and_its_outcome_is_kept(models):
    models.small.return_value = (None, "timeout")

    answer = await ask()

    assert (answer["failure_category"], answer["confidence_score"]) == rules_verdict()
    assert (answer["_routing"]["mode_used"], answer["_routing"]["fallback_reason"]) == ("rules", "slm_timeout")
    assert answer["_classifier_outcome"] == "timeout", "the decision log counts classifier timeouts from this"
    models.large.assert_not_awaited()


@pytest.mark.parametrize(("agent_record", "reason"), [
    ({"mode_used": "rules", "fallback_reason": "llm_error: TimeoutError"}, "llm_error: TimeoutError"),
    ({"mode_used": "stub"}, "llm_explanation_unavailable"),
])
async def test_when_the_large_model_cannot_explain_its_stand_in_is_not_used(models, agent_record, reason):
    models.small.return_value[0]["confidence_score"] = 20
    models.large.return_value = {"root_cause_summary": "Analysis failed", "_routing": agent_record}

    answer = await ask()

    assert (answer["failure_category"], answer["confidence_score"]) == rules_verdict()
    assert answer["root_cause_summary"] not in ("Analysis failed", "small words")
    record = answer["_routing"]
    assert (record["mode_used"], record["fallback_reason"], record["escalations"]) == ("rules", reason, 1)
    assert (record["escalation_trigger"], answer["_classifier_outcome"]) == ("low_confidence", "low_confidence")


async def test_an_attached_log_is_a_second_kind_of_evidence_and_the_verdict_stays(models):
    """Both spellings of an attachment's kind count; an attachment without one is not evidence."""
    attached = [{"artifact_type": "log"}, {"type": "screenshot"}, {}, "a bare string"]

    answer = await ask({**FAILURE, "evidence_artifacts": attached})

    assert answer["_routing"]["escalation_trigger"] == "multi_artifact_evidence"
    assert answer["_routing"]["artifact_types"] == ["error_message", "log", "screenshot"]
    assert (answer["failure_category"], answer["confidence_score"]) == ("PRODUCT_BUG", 95)
    assert answer["root_cause_summary"] == "large words"

    await ask({**FAILURE, "evidence_artifacts": attached[2:]})
    assert models.large.await_count == 1


@pytest.mark.parametrize("confidence", [20, 95])
async def test_unreadable_explanation_never_inherits_the_classifiers_verdict(models, confidence):
    from app.services.agent import _parse_agent_output
    from app.services.confidence_validation import validate_confidence
    from app.services.same_failure import is_shareable

    models.small.return_value[0]["confidence_score"] = confidence
    # Even a failed read carries tool observations. They must not earn a
    # confidence bonus for a verdict the model could not supply.
    models.large.return_value = {
        **_parse_agent_output("no JSON here"),
        "_routing": {"mode_used": "llm"},
        "evidence_references": [{"source": "logs", "excerpt": "503"}] * 3,
    }
    answer = await ask({**FAILURE, "stack_trace": "orders.py"})
    assert answer["schema_validated"] is False
    assert not is_shareable(answer)
    assert (answer["failure_category"], answer["confidence_score"]) == ("UNKNOWN", 0)
    checked = validate_confidence(answer)
    assert checked["confidence_score"] == 0
    assert checked["requires_human_review"] is True
    assert checked["_routing"]["threshold_check"]["passed"] is False
    assert models.queued == []


async def history_of_a_failure(monkeypatch, *earlier: str) -> dict:
    """What the analysis step reads about a test that has just failed. ``earlier``: its results before that, oldest first."""
    now = datetime.now(timezone.utc)
    accept_str_uuids(monkeypatch)
    monkeypatch.setattr(analysis_agent, "_METADATA_CACHE", {})
    async with open_world() as maker:
        project = await add_project(maker)
        for hours, status in enumerate(reversed(earlier), start=1):
            await add_run(maker, project, {"total": (status, None)}, created_at=now - timedelta(hours=hours))
        run = await add_run(maker, project, {"total": ("FAILED", FAILURE["error_message"])}, created_at=now)
        monkeypatch.setattr(analysis_agent, "AsyncSessionLocal", maker)
        async with maker() as db:
            failed = str(await db.scalar(select(CaseRow.id).where(CaseRow.test_run_id == run)))
        return (await analysis_agent.AnalysisAgent()._fetch_test_metadata([failed], project))[failed]["flakiness_data"]


async def test_a_tests_earlier_results_are_a_second_kind_of_evidence(models, monkeypatch):
    history = await history_of_a_failure(monkeypatch, "PASSED", "PASSED")
    assert (history["pass_count"], history["fail_count"]) == (2, 1)

    answer = await ask(history=history)

    assert answer["_routing"]["escalation_trigger"] == "multi_artifact_evidence"
    assert answer["_routing"]["artifact_types"] == ["error_message", "test_history"]
    assert answer["root_cause_summary"] == "large words"


@pytest.mark.parametrize("tier", ["auto", "slm"])
async def test_the_first_failure_of_a_test_is_answered_by_a_small_model_that_is_sure(models, monkeypatch, tier):
    """The failure itself counted as earlier history, so the large model was asked about every failure."""
    history = await history_of_a_failure(monkeypatch)

    answer = await ask(history=history, resolved=settings_for_root_cause(tier=tier))

    assert (answer["root_cause_summary"], answer["failure_category"]) == ("small words", "PRODUCT_BUG")
    assert models.large.await_count == 0


async def test_a_shadowed_project_gets_both_answers_to_compare(models):
    """The pair is stored for the project of the test; a test of no known project has nowhere to put one."""
    resolved = settings_for_root_cause()
    resolved.config.mode = "shadow"
    resolved.config.shadow.sample_rate = 1.0
    test = {**FAILURE, "stack_trace": "at Payments.charge", "project_id": str(PROJECT)}

    await ask(test, resolved=resolved)
    [pair] = models.queued
    assert (pair["project_id"], pair["sample_key"]) == (str(PROJECT), "root_cause:tc-1")
    assert (pair["incumbent_tier"], pair["incumbent_output"]["root_cause_summary"]) == ("llm", "large words")
    assert (pair["candidate_tier"], pair["candidate_output"]["root_cause_summary"]) == ("slm", "small words")

    await ask({**test, "project_id": None}, resolved=resolved)
    assert len(models.queued) == 1


# ── One test, outside the pipeline ───────────────────────────────────────


@pytest.mark.parametrize(("agent_record", "stored"), [
    ({"mode_used": "rules", "fallback_from": "llm", "fallback_reason": "context_window_exceeded"},
     ("rules", "llm", "context_window_exceeded")),
    ({"mode_used": "stub", "fallback_from": "llm"}, ("stub", "llm", "llm_error")),
    ({"mode_used": "llm"}, ("llm", None, None)),
    ({"mode_used": "cache"}, ("llm", None, None)),
    (None, ("llm", None, None)),
], ids=["rules answered", "a stub answered", "the model answered", "a cached model answer", "no record"])
async def test_the_record_names_the_engine_that_really_answered(models, agent_record, stored):
    models.large.return_value["_routing"] = agent_record

    record = (await analysis_router.classify_test(FAILURE, mode="llm"))["_routing"]

    assert (record["mode_used"], record["fallback_from"], record["fallback_reason"]) == stored
    assert bool(record["prompt_versions"]) is (stored[0] == "llm"), "rules use no prompt"


async def test_a_trained_model_whose_maturity_is_unknown_still_answers(monkeypatch):
    from app.services.ml.classifier import MLClassifier

    def broken() -> dict:
        raise KeyError("no metadata")

    monkeypatch.setattr(MLClassifier, "classify", staticmethod(lambda _f: {
        "failure_category": "FLAKY", "confidence_score": 88}))
    monkeypatch.setattr(MLClassifier, "get_model_info", staticmethod(broken))

    answer = await analysis_router.classify_test(FAILURE, mode="ml")

    assert (answer["failure_category"], answer["_routing"]["mode_used"]) == ("FLAKY", "ml")
    assert answer["_routing"]["ml_maturity"] is None


@pytest.mark.parametrize("failing", [("set",), ("get", "set")])
async def test_the_saved_mode_holds_when_the_cache_does_not(monkeypatch, failing):
    """An admin chose rules; a Redis fault must not switch the project back to the model."""
    def command(name):
        return AsyncMock(side_effect=ConnectionError("away")) if name in failing else AsyncMock(return_value=None)

    monkeypatch.setattr("app.db.redis_client.get_redis",
                        lambda: SimpleNamespace(get=command("get"), set=command("set")))
    monkeypatch.setattr("app.services.ai_config_resolver.get_effective_ai_config",
                        AsyncMock(return_value={"analysis_mode": "rules", "analysis_mode_source": "ai_config"}))
    for name in ("_cached_mode", "_cached_mode_ts"):
        monkeypatch.setattr(analysis_router, name, getattr(analysis_router, name))

    assert await analysis_router.resolve_configured_analysis_mode() == ("rules", "ai_config")
