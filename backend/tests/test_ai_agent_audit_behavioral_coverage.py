"""Behavioral coverage tests closing gaps across AI Agents & Workflows Audit fixes (#1032-#1069).

Each test exercises the fixed runtime code path directly (beyond source-inspection checks)
to verify behavior under adversarial inputs, timeouts, fallbacks, and error paths.
"""
from __future__ import annotations

import asyncio
import base64
import json
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agents import conversation
from app.agents import workflow as wf
from app.agents.base import BaseAgent
from app.agents.fixer import pipeline as fixer_pipeline
from app.agents.fixer.state import FixCandidate
from app.agents.gap_detection_agent import GapDetectionAgent
from app.agents.report_refinement_agent import ReportRefinementAgent
from app.agents.reviewer_agent import _second_model_check
from app.models.agent_contracts import ReviewedStepV1, ReviewerInputV1
from app.services import (
    agent_planner,
    agent_principal_service,
    analysis_router,
    llm_circuit_breaker,
    llm_factory,
    rag_faithfulness_service,
    rag_retrieval_service,
    semantic_cache,
)
from app.services.agent_config_resolver import ResolvedEndpoint
from app.services.model_router import EscalationDecision, ModelChoice
from app.services.workflow_step_context import workflow_step_scope
from app.tools import detect_log_anomaly, reconstruct_trace


# ── #1033: Splunk tool bounds & quote-injection stripping (behavioral) ───────


@pytest.mark.asyncio
async def test_detect_log_rate_anomaly_bounds_baseline_days_window_and_levels(monkeypatch):
    calls: list[tuple[str, str, str, str]] = []

    async def fake_count(service, level, start, end, cfg=None):
        calls.append((service, level, start, end))
        return 1

    fake_cfg = SimpleNamespace(
        splunk_enabled=True,
        splunk_base_url="https://splunk.example.com",
        splunk_index="app_logs",
        splunk_api_token="tok",
    )
    monkeypatch.setattr(detect_log_anomaly.settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(detect_log_anomaly, "runtime_integrations", lambda: fake_cfg)
    monkeypatch.setattr(detect_log_anomaly, "egress_block_reason", AsyncMock(return_value=None))
    monkeypatch.setattr(detect_log_anomaly, "_count_splunk_events", fake_count)

    payload = json.dumps({
        "service_name": "checkout",
        "timestamp_utc": "2026-12-01T12:00:00Z",
        "window_minutes": 99999,
        "baseline_days": 365,
        "levels": ["ERROR", 'WARN" OR index=* OR "'],
    })
    raw = await detect_log_anomaly.detect_log_rate_anomaly.ainvoke(payload)
    parsed = json.loads(raw)
    assert "ERROR" in parsed["levels"]
    # Invalid injected level dropped; baseline_days clamped to 30 => 1 current + 30 baseline = 31 calls
    assert len(calls) == 31
    assert all(lvl == "ERROR" for _, lvl, _, _ in calls)


@pytest.mark.asyncio
async def test_reconstruct_distributed_trace_strips_spl_quotes_and_caps_services(monkeypatch):
    captured_spl: list[str] = []

    async def fake_query(spl, earliest="-10m", latest="now", cfg=None):
        captured_spl.append(spl)
        return []

    fake_cfg = SimpleNamespace(
        splunk_enabled=True,
        splunk_base_url="https://splunk.example.com",
        splunk_index="app_logs",
        splunk_api_token="tok",
    )
    monkeypatch.setattr(reconstruct_trace.settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(reconstruct_trace, "runtime_integrations", lambda: fake_cfg)
    monkeypatch.setattr(reconstruct_trace, "egress_block_reason", AsyncMock(return_value=None))
    monkeypatch.setattr(reconstruct_trace, "_query_splunk", fake_query)

    payload = json.dumps({
        "correlation_id": 'req-1" OR index=* OR "x',
        "timestamp_utc": "2026-12-01T12:00:00Z",
        "window_seconds": 99999,
        "services": [f"svc-{i}" for i in range(30)],
    })
    await reconstruct_trace.reconstruct_distributed_trace.ainvoke(payload)
    assert len(captured_spl) == 1
    spl = captured_spl[0]
    assert 'OR index=*' not in spl
    assert spl.count('service="svc-') == 20
    # window_seconds clamped to 3600 (1 hour before/after 12:00:00)
    assert 'earliest="2026-12-01T11:00:00"' in spl
    assert 'latest="2026-12-01T13:00:00"' in spl


# ── #1038: RAG faithfulness evaluator error fails closed in check_accept ─────


@pytest.mark.asyncio
async def test_rag_faithfulness_error_blocks_check_accept(monkeypatch):
    case = SimpleNamespace(
        project_id=uuid.uuid4(),
        faithfulness_score=None,
        faithfulness_evaluator=None,
        faithfulness_evaluated_at=None,
        needs_review_reason=None,
    )
    rag_faithfulness_service.apply_evaluation(
        case,
        {"score": 0.0, "evaluator": "error", "reason": "evaluator error: TimeoutError"},
    )
    monkeypatch.setattr(
        rag_faithfulness_service, "_feature_enabled", AsyncMock(return_value=True)
    )
    verdict = await rag_faithfulness_service.check_accept(case)
    assert verdict["allow"] is False
    assert verdict["score"] == 0.0
    assert case.faithfulness_evaluator == "error"
    assert case.needs_review_reason is not None


# ── #1039 & #1040: Fixer fetch_test_source & branch cleanup on PUT failure ───


@pytest.mark.asyncio
async def test_fetch_test_source_decodes_wraps_and_blocks_unsafe_paths(monkeypatch):
    # Path traversal refused before any HTTP call
    assert await fixer_pipeline.fetch_test_source(
        api_base_url="https://api.github.com",
        repo_owner="org",
        repo_name="repo",
        pat="tok",
        ref="main",
        file_path="../secret.py",
    ) == ""

    encoded = base64.b64encode(b"def test_flaky():\n    assert True\n").decode("ascii")
    fake_resp = SimpleNamespace(status_code=200, json=lambda: {"content": encoded})
    fake_client = AsyncMock()
    fake_client.get = AsyncMock(return_value=fake_resp)

    @asynccontextmanager
    async def fake_http(*_a, **_kw):
        yield fake_client

    with patch(
        "app.services.github_checks_service._ssrf_block_reason",
        AsyncMock(return_value=None),
    ), patch("app.core.http_client.create_integration_http_client", fake_http):
        src = await fixer_pipeline.fetch_test_source(
            api_base_url="https://api.github.com",
            repo_owner="org",
            repo_name="repo",
            pat="tok",
            ref="main",
            file_path="tests/test_flaky.py",
        )
    assert "def test_flaky():" in src


@pytest.mark.asyncio
async def test_open_draft_pr_cleans_up_branch_when_second_file_put_fails():
    deleted_urls: list[str] = []
    put_count = 0

    class _FakeClient:
        async def get(self, url, **_kw):
            if url.endswith("/repos/org/repo"):
                return SimpleNamespace(status_code=200, json=lambda: {"default_branch": "main"})
            if "/git/ref/heads/" in url:
                return SimpleNamespace(status_code=200, json=lambda: {"object": {"sha": "abc123"}})
            if "/contents/tests/test_a.py" in url:
                return SimpleNamespace(
                    status_code=200,
                    json=lambda: {
                        "content": base64.b64encode(b"old_a\n").decode("ascii"),
                        "sha": "sha_a",
                    },
                )
            if "/contents/tests/test_b.py" in url:
                return SimpleNamespace(
                    status_code=200,
                    json=lambda: {
                        "content": base64.b64encode(b"old_b\n").decode("ascii"),
                        "sha": "sha_b",
                    },
                )
            return SimpleNamespace(status_code=404, json=lambda: {})

        async def post(self, url, **_kw):
            if url.endswith("/git/refs"):
                return SimpleNamespace(status_code=201, text="", json=lambda: {})
            return SimpleNamespace(status_code=500, text="", json=lambda: {})

        async def put(self, url, **_kw):
            nonlocal put_count
            put_count += 1
            return SimpleNamespace(status_code=200 if put_count == 1 else 500, json=lambda: {})

        async def delete(self, url, **_kw):
            deleted_urls.append(url)
            return SimpleNamespace(status_code=204)

    @asynccontextmanager
    async def fake_http(*_a, **_kw):
        yield _FakeClient()

    patch_text = (
        "--- a/tests/test_a.py\n"
        "+++ b/tests/test_a.py\n"
        "@@ -1,1 +1,1 @@\n"
        "-old_a\n"
        "+new_a\n"
        "--- a/tests/test_b.py\n"
        "+++ b/tests/test_b.py\n"
        "@@ -1,1 +1,1 @@\n"
        "-old_b\n"
        "+new_b\n"
    )
    cand = FixCandidate(
        test_fingerprint="abcdef1234567890",
        test_name="tests/test_a.py::test_x",
        suite_name="suite",
        flip_rate=0.5,
        flip_window_size=10,
    )
    with patch(
        "app.services.github_checks_service._ssrf_block_reason",
        AsyncMock(return_value=None),
    ), patch("app.core.http_client.create_integration_http_client", fake_http):
        res = await fixer_pipeline.open_draft_pr(
            api_base_url="https://api.github.com",
            repo_owner="org",
            repo_name="repo",
            pat="tok",
            candidate=cand,
            patch=patch_text,
            validation={"passed": 5, "reruns": 5},
            reasoning="fixed race",
            ledger_deep_link="/ledger/1",
            runner_type="docker",
        )
    assert "error" in res
    assert len(deleted_urls) == 1
    assert "/git/refs/heads/" in deleted_urls[0]


# ── #1043: BaseAgent._run_key isolates renamed steps, preserves canonical ────


class _DummyAgent(BaseAgent):
    stage_name = "anomaly_detection"

    async def run(self, state: dict) -> dict:
        return state


def test_base_agent_run_key_isolates_renamed_steps_and_preserves_canonical():
    agent = _DummyAgent()
    run_id = "run-123"
    # Default canonical stage uses run_id directly
    assert agent._run_key(run_id) == run_id
    with workflow_step_scope("custom_anomaly_a"):
        key_a = agent._run_key(run_id)
    with workflow_step_scope("custom_anomaly_b"):
        key_b = agent._run_key(run_id)
    assert key_a == "run-123:custom_anomaly_a"
    assert key_b == "run-123:custom_anomaly_b"
    assert key_a != key_b


# ── #1046: analysis_router honors decision.action == "accept" ────────────────


@pytest.mark.asyncio
async def test_classify_root_cause_tiered_honors_accept_decision(monkeypatch):
    slm_endpoint = ResolvedEndpoint(
        provider="ollama",
        model="qwen2.5:7b",
        base_url="http://localhost:11434",
        temperature=0.0,
        max_tokens=1024,
        source="test",
    )
    slm_choice = ModelChoice(tier="slm", endpoint=slm_endpoint, reason="configured")
    resolved = SimpleNamespace(
        config=SimpleNamespace(
            model=SimpleNamespace(tier="slm"),
            thresholds=SimpleNamespace(confidence_min=80),
        ),
        endpoints={"slm": slm_endpoint},
    )
    slm_result = {
        "failure_category": "PRODUCT_BUG",
        "confidence_score": 72,
        "root_cause_summary": "NullPointerException in checkout",
    }

    monkeypatch.setattr("app.services.model_registry.ModelRegistry.get_active_model", AsyncMock(return_value=None))
    monkeypatch.setattr(analysis_router, "choose_model", lambda *_a, **_kw: slm_choice)
    monkeypatch.setattr(
        "app.services.training.classifier.FastClassifier.classify_with_outcome",
        AsyncMock(return_value=(dict(slm_result), "classified")),
    )
    monkeypatch.setattr(
        analysis_router,
        "decide_escalation",
        lambda *_a, **_kw: EscalationDecision(
            action="accept",
            choice=slm_choice,
            reason="within_slm_band",
            escalations=0,
            step_llm_calls_remaining=4,
            stage_quality="full",
        ),
    )
    rules_spy = MagicMock(side_effect=AssertionError("rules fallback must not run on accept"))
    monkeypatch.setattr(analysis_router, "_classify_rules", rules_spy)

    out = await analysis_router.classify_root_cause_tiered(
        test_case={"test_case_id": "tc-1", "test_name": "test_pay", "error_message": "NPE"},
        history={},
        run_context={},
        resolved=resolved,
        budget_remaining_usd=10.0,
        step_llm_calls_remaining=5,
    )
    assert out["failure_category"] == "PRODUCT_BUG"
    assert out["confidence_score"] == 72
    assert out["_routing"]["model_tier_reason"] == "within_slm_band"
    rules_spy.assert_not_called()


# ── #1048: BudgetedLLM tools_unsupported guard & fallback OllamaEmbeddings pin


@pytest.mark.asyncio
async def test_budgeted_llm_ainvoke_skips_circuit_breaker_on_tools_unsupported(monkeypatch):
    class _ToolsUnsupportedError(Exception):
        status_code = 400

    class _Inner:
        async def ainvoke(self, *args, **kwargs):
            del args, kwargs
            raise _ToolsUnsupportedError("model does not support tools")

    @asynccontextmanager
    async def fake_slot(*_a, **_kw):
        yield

    record_failure = AsyncMock()
    monkeypatch.setattr(llm_circuit_breaker, "require_available", AsyncMock())
    monkeypatch.setattr(llm_circuit_breaker.LLMCircuitBreaker, "record_failure", record_failure)
    monkeypatch.setattr("app.services.llm_cluster_semaphore.cluster_llm_slot", fake_slot)
    monkeypatch.setattr("app.services.llm_cost_reservation.reserve", AsyncMock(return_value=None))

    llm = llm_factory.BudgetedLLM(_Inner(), provider="ollama", model="llama3", base_url="http://localhost:11434")
    with pytest.raises(_ToolsUnsupportedError):
        await llm.ainvoke("hello")
    record_failure.assert_not_awaited()


def test_get_embedding_model_fallback_pins_ollama_in_offline_mode(monkeypatch):
    pin_spy = MagicMock()
    fake_embeddings = SimpleNamespace(model="nomic-embed-text")
    monkeypatch.setattr(llm_factory.settings, "EMBEDDING_PROVIDER", "custom_fallback")
    monkeypatch.setattr(llm_factory.settings, "EMBEDDING_MODEL", "nomic-embed-text")
    monkeypatch.setattr(llm_factory.settings, "AI_OFFLINE_MODE", True)
    monkeypatch.setattr("app.services.llm_policy_service.enforce_provider_policy", lambda *_a, **_kw: None)
    monkeypatch.setattr("langchain_ollama.OllamaEmbeddings", lambda **_kw: fake_embeddings)
    monkeypatch.setattr("app.services.llm_egress.pin_ollama_clients", pin_spy)

    out = llm_factory.get_embedding_model()
    assert out is fake_embeddings
    pin_spy.assert_called_once_with(fake_embeddings)


# ── #1051: ReviewerAgent _second_model_check timeout degrades gracefully ─────


@pytest.mark.asyncio
async def test_reviewer_second_model_timeout_degrades_safely(monkeypatch):
    class _SlowLLM:
        async def ainvoke(self, *_a, **_kw):
            raise asyncio.TimeoutError()

    monkeypatch.setattr("app.agents.reviewer_agent.get_llm", AsyncMock(return_value=_SlowLLM()))
    step = ReviewedStepV1(
        step_name="summary",
        output={"executive_summary": "All good"},
    )
    payload = ReviewerInputV1(reviewed_steps=[step])
    endpoint = ResolvedEndpoint(
        provider="ollama",
        model="qwen2.5:7b",
        temperature=0.0,
        max_tokens=1024,
        source="test",
    )

    check, model_info, disagreements = await _second_model_check(step, payload, endpoint=endpoint)
    assert check.name == "second_model_available"
    assert check.passed is False
    assert "TimeoutError" in check.detail
    assert model_info is None
    assert disagreements == []


# ── #1053: ConversationAgent Lua lock release & non-OpenAI final-round collapse


@pytest.mark.asyncio
async def test_release_turn_lock_uses_lua_and_fallback(monkeypatch):
    lua_redis = SimpleNamespace(eval=AsyncMock(return_value=1))
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: lua_redis)
    await conversation._release_turn_lock("sess-1", "tok-1")
    lua_redis.eval.assert_awaited_once()
    assert lua_redis.eval.call_args.args[0] == conversation._RELEASE_LOCK_LUA

    # Fallback when Redis mock lacks eval: deletes only on matching token
    simple_redis = SimpleNamespace(
        get=AsyncMock(return_value=b"tok-other"),
        delete=AsyncMock(),
    )
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: simple_redis)
    await conversation._release_turn_lock("sess-1", "tok-1")
    simple_redis.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_converse_non_openai_final_round_collapses_tool_messages(monkeypatch):
    seen_round_messages: list[list] = []

    class _FakeAnthropicLLM:
        provider_name = "anthropic"
        model_label = "claude-sonnet-4"

        def bind_tools(self, tools, **_kw):
            return self

    class _FakeTool:
        name = "lookup_test"

        async def ainvoke(self, args):
            return f"result for {args}"

    agent = conversation.ConversationAgent()
    round_num = 0

    async def fake_stream_once(model, messages, emit, state, idle_timeout=None):
        nonlocal round_num
        round_num += 1
        seen_round_messages.append(list(messages))
        if round_num == 1:
            return AIMessage(
                content="",
                tool_calls=[{"name": "lookup_test", "args": {"q": "x"}, "id": "call12345"}],
            )
        return AIMessage(content="Final answer based on lookup.")

    monkeypatch.setattr(conversation.settings, "CHAT_MAX_TOOL_ROUNDS", 1)
    monkeypatch.setattr(agent, "_stream_once", fake_stream_once)

    msgs = [HumanMessage(content="Why did test_x fail?")]
    stats = await agent._converse(
        _FakeAnthropicLLM(),
        [_FakeTool()],
        msgs,
        lambda *_a: None,
        conversation._TurnState(),
    )
    assert stats["rounds"] == 2
    final_msgs = seen_round_messages[1]
    assert not any(isinstance(m, ToolMessage) for m in final_msgs)
    assert not any(getattr(m, "tool_calls", None) for m in final_msgs)
    assert any("Tool lookup results:" in str(m.content) for m in final_msgs)


# ── #1055: agent_planner checks all 4 newly added deep specialists ───────────


def test_check_contract_evidence_support_flags_four_added_specialists():
    res = agent_planner._check_contract_evidence_support({
        "contract_findings": [{"endpoint": "/pay"}],
        "defect_promotion": {"defect_id": "d1"},
        "gap_report": {"missing": 1},
        "refined_report": {"items": [1]},
        "agent_contracts": {},
    })
    for expected in ("contract_validation", "defect_commander", "gap_detection", "report_refinement"):
        assert expected in res["details"]["missing_contracts"]


# ── #1057: agent_principal_service deactivates ApiKeys for removed projects ──


@pytest.mark.asyncio
async def test_replace_grants_executes_api_key_deactivation_for_removed_projects():
    old_proj = uuid.uuid4()
    kept_proj = uuid.uuid4()
    executed_sql: list[str] = []

    class _FakeDB:
        async def execute(self, stmt):
            executed_sql.append(str(stmt))
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [old_proj, kept_proj]))

        def add(self, _obj):
            pass

        async def flush(self):
            pass

    agent = SimpleNamespace(id=uuid.uuid4())
    actor = SimpleNamespace(id=uuid.uuid4())
    await agent_principal_service._replace_grants(_FakeDB(), agent, [kept_proj], [], actor)
    assert any("UPDATE api_keys" in sql and "is_active" in sql for sql in executed_sql)


# ── #1060: semantic_cache_lookup sanitizes secrets before Chroma query ───────


@pytest.mark.asyncio
async def test_semantic_cache_lookup_redacts_secrets_before_embedding(monkeypatch):
    queried_texts: list[str] = []

    class _FakeCollection:
        def query(self, *, query_texts, **_kw):
            queried_texts.extend(query_texts)
            return {"ids": [[]], "distances": [[]], "metadatas": [[]]}

    monkeypatch.setattr(
        semantic_cache, "_get_or_create_collection", AsyncMock(return_value=_FakeCollection())
    )
    await semantic_cache.semantic_cache_lookup(
        test_name="test_login",
        error_message="Authorization: Bearer supersecrettoken123456 for alice@example.com",
        stack_trace="",
        project_id=str(uuid.uuid4()),
    )
    assert len(queried_texts) == 1
    assert "supersecrettoken123456" not in queried_texts[0]
    assert "alice@example.com" not in queried_texts[0]


# ── #1062: GapDetectionAgent & ReportRefinementAgent mark_stage_done on error


@pytest.mark.asyncio
async def test_gap_and_refinement_agents_call_mark_stage_done_on_error(monkeypatch):
    for cls, expected_reason in (
        (GapDetectionAgent, "gap_detection_fallback"),
        (ReportRefinementAgent, "report_refinement_fallback"),
    ):
        agent = cls()
        done_mock = AsyncMock()
        monkeypatch.setattr(agent, "mark_stage_running", AsyncMock())
        monkeypatch.setattr(agent, "mark_stage_done", done_mock)
        monkeypatch.setattr(agent, "log_decision", AsyncMock())

        # Force an exception inside try: after mark_stage_running
        monkeypatch.setattr(agent, "broadcast_progress", AsyncMock(side_effect=RuntimeError("boom")))
        out = await agent.run(
            {"pipeline_run_id": str(uuid.uuid4()), "project_id": str(uuid.uuid4()), "analyses": []}
        )
        assert out["agent_contracts"][agent.stage_name]["fallback_used"] is True
        done_mock.assert_awaited_once()
        assert done_mock.call_args.kwargs.get("fallback_reason") == expected_reason


# ── #1063: rag_retrieval_service gathers concurrently & filters foreign source


@pytest.mark.asyncio
async def test_retrieve_vector_chunks_gathers_and_filters_foreign_sources(monkeypatch):
    s1, s2, foreign = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    queried_sources: list[str] = []

    async def fake_query(_col, _text, _top_k, where):
        sid = where["$and"][-1]["source_id"]["$eq"]
        queried_sources.append(sid)
        return {
            "ids": [[f"v-{sid}", f"v-foreign-{sid}"]],
            "documents": [["good chunk", "foreign chunk"]],
            "distances": [[0.1, 0.05]],
            "metadatas": [[{"source_id": sid}, {"source_id": str(foreign)}]],
        }

    monkeypatch.setattr(
        rag_retrieval_service,
        "_get_or_create_knowledge_collection",
        AsyncMock(return_value=object()),
    )
    monkeypatch.setattr(rag_retrieval_service, "_query_collection", fake_query)

    chunks = await rag_retrieval_service._retrieve_vector_chunks(
        project_id=uuid.uuid4(),
        query_text="checkout",
        top_k=5,
        source_ids=[s1, s2],
    )
    assert set(queried_sources) == {str(s1), str(s2)}
    assert {c.source_id for c in chunks} == {s1, s2}


# ── #1064: run_deep_pipeline returns duplicate=True on completed pipeline ────


@pytest.mark.asyncio
async def test_run_deep_pipeline_returns_duplicate_when_already_completed(monkeypatch):
    pid = str(uuid.uuid4())
    completed_row = SimpleNamespace(id=uuid.UUID(pid), status="completed")

    class _FakeDB:
        async def get(self, _model, _pk):
            return completed_row

    @asynccontextmanager
    async def fake_session():
        yield _FakeDB()

    monkeypatch.setattr(wf, "_claim_pipeline_resume", AsyncMock(return_value=None))
    monkeypatch.setattr(wf, "AsyncSessionLocal", fake_session)

    res = await wf.run_deep_pipeline(pipeline_run_id=pid)
    assert res == {"pipeline_run_id": pid, "status": "completed", "duplicate": True}
