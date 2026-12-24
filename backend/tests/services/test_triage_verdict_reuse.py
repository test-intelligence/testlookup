"""When the triage agent answers from a cache, and what it answers when no engine works.

A reused verdict must be the project's own, must say that it was reused, and must not quote evidence
nobody collected this time. A cache or model that is down costs time, never the analysis.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from langchain_core.language_models import FakeListChatModel
from langchain_core.tools import tool

from app.services import agent
from app.services.workflow_step_context import workflow_step_scope

OURS, THEIRS = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
ERROR = "ConnectionError: checkout-db refused the connection"


class Cache:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.up = True

    async def get(self, key):
        if not self.up:
            raise ConnectionError("redis is down")
        return self.values.get(key)

    async def set(self, key, value, ex=None):
        if not self.up:
            raise ConnectionError("redis is down")
        self.values[key] = value
        return True


@pytest.fixture
def world(monkeypatch):
    """The triage agent with real caching around a scripted fast classifier."""
    state = SimpleNamespace(
        cache=Cache(), audit={}, events=[], classified=[], similar=None, summary="The database refused connections.",
        model_is_down=False,
    )

    async def classify(*, test_name, **_inputs):
        if state.model_is_down:
            raise ConnectionError("model host unreachable at 10.0.0.5")
        state.classified.append(test_name)
        return {
            "root_cause_summary": state.summary, "failure_category": "INFRASTRUCTURE", "confidence_score": 91,
            "recommended_actions": ["Restart checkout-db"], "classified_by": "fast_classifier",
        }, "classified"

    async def similar(_test_name, _error, _trace, project_id=None):
        if isinstance(state.similar, Exception):
            raise state.similar
        return dict(state.similar) if state.similar else None

    async def keep_for_similar(*_inputs, **_scope):
        if isinstance(state.similar, Exception):
            raise state.similar

    async def emit(pipeline_run_id, event_type, **fields):
        state.events.append((pipeline_run_id, event_type, fields))

    class Audit:
        async def update_one(self, query, update, upsert=False):
            state.audit[query["test_case_id"]] = update["$set"]

    async def gate(score):
        return {"passed": (score or 0) >= 70, "threshold": 70, "score": score}

    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: state.cache)
    monkeypatch.setattr("app.services.training.classifier.FastClassifier.classify_with_outcome", classify)
    monkeypatch.setattr("app.services.semantic_cache.semantic_cache_lookup", similar)
    monkeypatch.setattr("app.services.semantic_cache.semantic_cache_store", keep_for_similar)
    monkeypatch.setattr("app.services.confidence_gate.check_confidence", gate)
    monkeypatch.setattr(agent, "_emit_event", emit)
    monkeypatch.setattr(agent, "get_mongo_db", lambda: {agent.Collections.AI_ANALYSIS_PAYLOADS: Audit()})
    return state


async def triage(case="case-1", *, project=OURS, error=ERROR, **options):
    return await agent.run_triage_agent(
        test_case_id=case, test_name="test_checkout", error_message=error, project_id=project,
        pipeline_run_id="pipe-1", **options,
    )


# ── The same failure again ───────────────────────────────────────────────


async def test_the_same_failure_in_the_same_project_reuses_the_verdict_and_says_so(world):
    first = await triage("case-1")
    assert first["evidence_references"], "the first verdict cites the error text it read"

    again = await triage("case-2")

    assert world.classified == ["test_checkout"], "the second analysis paid for the model again"
    assert (again["failure_category"], again["confidence_score"]) == ("INFRASTRUCTURE", 91)
    assert again["root_cause_summary"] == first["root_cause_summary"]
    assert again["cache_hit"] is True and "cache_hit" not in first
    assert again["evidence_references"] == [], "evidence of another test case was passed off as this one's"
    assert world.events == [
        ("pipe-1", "cache_hit",
         {"test_case_id": "case-2", "detail": {"type": "redis_exact", "test_name": "test_checkout"}}),
    ]
    assert world.audit["case-2"]["prompt"] == "cache_hit:test_checkout"


async def test_the_same_failure_in_another_project_is_analysed_on_its_own(world):
    await triage("case-1", project=OURS)

    theirs = await triage("case-2", project=THEIRS)

    assert len(world.classified) == 2 and "cache_hit" not in theirs


async def test_a_step_with_fewer_tools_does_not_reuse_what_the_full_set_produced(world):
    await triage("case-1")

    with workflow_step_scope("narrow", allowed_tools=["check_test_flakiness"]):
        narrow = await triage("case-2")

    assert len(world.classified) == 2 and "cache_hit" not in narrow


async def test_a_caller_can_ask_for_a_fresh_analysis(world):
    await triage("case-1")
    world.similar = {"failure_category": "FLAKY", "confidence_score": 80}

    fresh = await triage("case-2", skip_cache=True)

    assert len(world.classified) == 2 and fresh["failure_category"] == "INFRASTRUCTURE"


async def test_a_verdict_that_was_cut_to_fit_is_not_served_to_the_next_test(world):
    world.summary = "The database refused connections. " * 1_000

    await triage("case-1")
    await triage("case-2")

    assert world.cache.values == {} and len(world.classified) == 2


async def test_a_cache_outage_costs_a_model_call_not_the_analysis(world):
    world.cache.up = False

    verdict = await triage()

    assert verdict["failure_category"] == "INFRASTRUCTURE" and world.classified == ["test_checkout"]


@pytest.mark.xfail(
    strict=True,
    reason="product bug: agent.py _store_analysis_cache keeps _classifier_outcome, so every reused verdict is "
    "written to the decision log as another successful classifier call",
)
async def test_a_reused_verdict_is_not_counted_as_another_classifier_call(world):
    """``AnalysisAgent`` logs ``_classifier_outcome`` as one classifier call; none was made here."""
    assert (await triage("case-1"))["_classifier_outcome"] == "classified"

    again = await triage("case-2")

    assert again["cache_hit"] is True and world.classified == ["test_checkout"]
    assert again.get("_classifier_outcome") is None


# ── A similar failure ────────────────────────────────────────────────────


async def test_a_similar_failure_reuses_the_verdict_without_its_evidence(world):
    world.similar = {
        "failure_category": "FLAKY", "confidence_score": 74, "semantic_similarity": 0.93,
        "evidence_references": [{"source": "query_splunk_logs", "excerpt": "another test's log line"}],
    }

    verdict = await triage("case-9")

    assert (verdict["failure_category"], verdict["confidence_score"]) == ("FLAKY", 74)
    assert verdict["evidence_references"] == [] and world.classified == []
    assert world.events == [
        ("pipe-1", "cache_hit",
         {"test_case_id": "case-9",
          "detail": {"type": "semantic_chromadb", "test_name": "test_checkout", "similarity": 0.93}}),
    ]
    assert world.audit["case-9"]["prompt"] == "semantic_cache_hit:test_checkout"


async def test_a_broken_similarity_search_falls_through_to_the_classifier(world):
    world.similar = RuntimeError("the vector store is down")

    assert (await triage())["failure_category"] == "INFRASTRUCTURE"
    assert world.classified == ["test_checkout"] and world.events == []


# ── No engine ────────────────────────────────────────────────────────────


@pytest.fixture
def no_model(world, monkeypatch):
    """The classifier's call fails, and the main model answers every call with ``world.broken``."""
    world.model_is_down, world.broken = True, ConnectionError("model host unreachable at 10.0.0.5")

    class DownModel(FakeListChatModel):
        async def _acall(self, *_args, **_kwargs):
            if world.broken is None:
                await asyncio.Event().wait()  # it never answers
            raise world.broken

        async def _astream(self, *_args, **_kwargs):
            yield await self._acall()

    async def get_llm(**_options):
        return DownModel(responses=[""])

    monkeypatch.setattr(agent, "get_llm", get_llm)
    monkeypatch.setattr(agent, "_get_tools", list)
    return world


@pytest.mark.parametrize(("broken", "reason"), [
    (ConnectionError("model host unreachable at 10.0.0.5"), "llm_error: ConnectionError"),
    (ValueError("This model's maximum context length is 8192, you sent 9000"), "context_window_exceeded"),
    (None, "llm_error: TimeoutError"),
], ids=["unreachable", "too much text", "no answer in time"])
async def test_without_a_model_the_rules_answer_and_the_failed_calls_are_on_record(no_model, monkeypatch, broken, reason):
    no_model.broken = broken
    monkeypatch.setattr(agent, "llm_call_timeout", lambda _llm: 0.05 if broken is None else 60)

    verdict = await triage()

    assert (verdict["analysis_engine"], verdict["failure_category"]) == ("rules", "INFRASTRUCTURE")
    assert verdict["_routing"]["mode_used"] == "rules" and verdict["_routing"]["fallback_from"] == "llm"
    assert verdict["_routing"]["fallback_reason"] == reason
    assert verdict["_classifier_outcome"] == "call_failed", "a dead classifier would look like one that never ran"


async def test_with_the_vector_store_down_too_the_rules_still_answer(no_model):
    """It is asked for a similar failure first, and to keep the answer last."""
    no_model.similar = RuntimeError("the vector store is down")
    assert (await triage())["analysis_engine"] == "rules"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "product bug: agent.py (777) keeps the rules engine's stand-in answer in both caches as if the model had given it, so the "
    "same failure is told that the model is unavailable for another hour, and longer from the similarity cache, also when a "
    "person asks for a new analysis"))
async def test_an_answer_given_while_the_model_was_down_is_not_reused_when_it_is_back(no_model):
    assert (await triage("case-1"))["_routing"]["fallback_from"] == "llm"
    no_model.model_is_down = False
    again = await triage("case-2")
    assert "cache_hit" not in again and again["_routing"]["fallback_from"] is None


async def test_when_the_rules_fail_too_nobody_claims_the_empty_verdict(no_model, monkeypatch):
    def broken(**_inputs):
        raise ValueError("bad rule file /etc/rules.yml")

    monkeypatch.setattr("app.services.rules_engine.RulesEngine.classify_test", broken)

    verdict = await triage()

    assert (verdict["failure_category"], verdict["confidence_score"]) == ("UNKNOWN", 0)
    assert verdict["requires_human_review"] is True
    assert verdict["_routing"]["mode_used"] is None
    assert verdict["_routing"]["fallback_reason"] == "llm_error: ConnectionError; rules_failed"
    shown = json.dumps(verdict)
    assert "10.0.0.5" not in shown and "/etc/rules.yml" not in shown
    assert no_model.cache.values == {}, "the next identical failure would be served the empty verdict"


async def test_a_tool_that_breaks_is_something_the_model_reads_and_not_the_end():
    @tool
    async def fetch_logs(service_name: str) -> str:
        """The log lines of a service."""
        raise ValueError(f"no index for {service_name} " + "and a long page about it " * 200)

    read = await agent._single_input(fetch_logs).ainvoke({"tool_input": "service_name=cart"})

    assert "fetch_logs could not run with that input: no index for cart" in read
    assert len(read) < 500, "an error page would fill the model's window"
    assert read.startswith(agent.UNTRUSTED_OPEN), "text of the system under test was not marked as such"
