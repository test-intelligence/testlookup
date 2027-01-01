"""Regression tests for AI Agents & Workflows Audit Batch 3 (#1047, #1053, #1058, #1063, #1064, #1065, #1068, #1069)."""
from __future__ import annotations

import inspect
from types import SimpleNamespace

from app.agents import conversation
from app.agents import workflow as wf
from app.agents.fixer import pipeline as fixer_pipeline
from app.services import eval_gate_service
from app.services import rag_retrieval_service
from app.services import rag_staleness_service
from app.services import retry_policy
from app.tools import fetch_stacktrace
from app.tools import query_splunk


# ── #1047: _evaluate_rules fails closed when required baseline metrics missing ─


def test_eval_gate_rules_fail_closed_on_missing_metrics():
    baseline = SimpleNamespace(
        min_accuracy=0.80,
        min_f1=0.75,
        baseline_accuracy=0.85,
        max_regression_pct=5.0,
    )
    rules = eval_gate_service._evaluate_rules({"total": 10, "accuracy": None, "f1_score": None}, baseline)
    by_name = {r["rule"]: r for r in rules}
    assert by_name["min_accuracy"]["passed"] is False
    assert by_name["min_f1"]["passed"] is False


# ── #1053: ConversationAgent hardening ───────────────────────────────────────


def test_conversation_prompt_budget_covers_hosted_providers():
    openai_llm = SimpleNamespace(provider_name="openai")
    anthropic_llm = SimpleNamespace(provider_name="anthropic")
    assert conversation._prompt_budget_tokens(openai_llm) > 0
    assert conversation._prompt_budget_tokens(anthropic_llm) > 0


def test_conversation_lock_release_uses_atomic_lua_and_shields_save_stopped():
    assert "redis.call('DEL', KEYS[1])" in conversation._RELEASE_LOCK_LUA
    src_turn = inspect.getsource(conversation.ConversationAgent._run_turn)
    assert "asyncio.shield(self._save_stopped(" in src_turn


# ── #1058: External tools sanitize reference output before returning ─────────


def test_external_tools_sanitize_output():
    assert "sanitize_reference_text(" in inspect.getsource(fetch_stacktrace.fetch_allure_stacktrace.coroutine)
    assert "sanitize_reference_text(" in inspect.getsource(query_splunk.splunk_correlation)


# ── #1063: RAG staleness batches sources & retrieval uses $in ────────────────


def test_rag_staleness_batches_sources_and_checks_is_archived():
    src = inspect.getsource(rag_staleness_service.check_batch_staleness)
    assert "KnowledgeSource.is_archived" in src
    assert "KnowledgeSource.id.in_(source_ids)" in src
    assert "update(ManagedTestCase)" in src


def test_rag_retrieval_queries_sources_concurrently():
    src = inspect.getsource(rag_retrieval_service._retrieve_vector_chunks)
    assert "asyncio.gather(" in src


# ── #1064 & #1065: run_deep_pipeline duplicate parity & no import-time compile ─


def test_deep_pipeline_returns_duplicate_on_completed_and_no_import_compile():
    src = inspect.getsource(wf.run_deep_pipeline)
    assert '"duplicate": True' in src
    assert wf._offline_app is None
    assert wf._live_app is None
    assert wf._deep_app is None


# ── #1068: pipeline_retry_policy only tightens per-row max_attempts ──────────


def test_pipeline_retry_policy_only_tightens(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "AGENT_PIPELINE_MAX_ATTEMPTS", 5)
    monkeypatch.setattr(settings, "AGENT_MAX_ATTEMPTS_CEILING", 10)
    assert retry_policy.pipeline_retry_policy(max_attempts=9).max_attempts == 5
    assert retry_policy.pipeline_retry_policy(max_attempts=2).max_attempts == 2


# ── #1069: Fixer _extract_json delegates to shared parse_llm_json ────────────


def test_fixer_extract_json_uses_shared_parser():
    assert fixer_pipeline._extract_json('```json\n{"can_fix": true}\n```') == {"can_fix": True}
    assert fixer_pipeline._extract_json("not json") is None
