"""Regression tests for AI Agents & Workflows Audit P0 issues (#1032-#1040)."""
from __future__ import annotations

import inspect
import time
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.agents import workflow as wf
from app.agents.fixer import pipeline as fixer_pipeline
from app.agents.fixer.state import FixCandidate
from app.core import credential_context
from app.services import (
    input_sanitizer,
    llm_cost_reservation,
    llm_pricing,
    mcp_write_approval_service,
    rag_faithfulness_service,
)


# ── #1032: First-attempt pipeline fencing_token returned ─────────────────────


def test_create_pipeline_run_returns_fencing_token_in_source():
    src = inspect.getsource(wf._create_pipeline_run)
    assert '"fencing_token": _lease_token' in src


# ── #1033: Splunk SPL quote injection neutralized ────────────────────────────


def test_sanitize_query_param_strips_quotes_wildcards_and_newlines():
    payload = 'abc" OR index=* OR "xyz\n| delete'
    cleaned = input_sanitizer.sanitize_query_param(payload)
    assert '"' not in cleaned
    assert "'" not in cleaned
    assert "*" not in cleaned
    assert "|" not in cleaned
    assert "\n" not in cleaned
    assert "\r" not in cleaned


# ── #1034: Secret/PII redaction + non-ReDoS in input_sanitizer ───────────────


def test_sanitize_tool_output_redacts_pii_and_modern_provider_tokens():
    synthetic_tl_key = "qai_" + "x" * 43
    text = (
        "user=alice@example.com "
        "gh=ghp_1234567890abcdefghijklmnopqrstuv "
        "oai=sk-1234567890abcdefghijklmnopqrstuv "
        f"tl={synthetic_tl_key}"
    )
    out = input_sanitizer.sanitize_tool_output(text)
    assert "alice@example.com" not in out
    assert "ghp_1234567890" not in out
    assert "sk-1234567890" not in out
    assert synthetic_tl_key not in out


def test_sanitize_tool_output_no_redos_on_repeated_scheme():
    adversarial = "http://user:" + ("a://b:" * 2000)
    t0 = time.monotonic()
    input_sanitizer.sanitize_tool_output(adversarial, max_length=20_000)
    elapsed = time.monotonic() - t0
    assert elapsed < 0.5


# ── #1035: MCP write-approval enforces non-human/OAuth callers ───────────────


@pytest.mark.asyncio
async def test_enforce_execution_rejects_oauth_without_approval_header():
    user = SimpleNamespace(id=uuid.uuid4(), principal_type="human", role="QA_LEAD")
    token = credential_context.REQUEST_CREDENTIAL_CTX.set(
        (credential_context.KIND_OAUTH_GRANT, uuid.uuid4())
    )
    try:
        with pytest.raises(mcp_write_approval_service.ApprovalRefused) as exc_info:
            await mcp_write_approval_service.enforce_execution(
                AsyncMock(),
                approval_id=None,
                action="quarantine.approve",
                arguments={},
                user=user,
            )
        assert exc_info.value.status_code == 403
        assert exc_info.value.code == "approval_required"
    finally:
        credential_context.REQUEST_CREDENTIAL_CTX.reset(token)


@pytest.mark.asyncio
async def test_enforce_execution_rejects_agent_principal_without_approval_header():
    agent_user = SimpleNamespace(id=uuid.uuid4(), principal_type="agent", role="AGENT")
    token = credential_context.REQUEST_CREDENTIAL_CTX.set(
        (credential_context.KIND_API_KEY, uuid.uuid4())
    )
    try:
        with pytest.raises(mcp_write_approval_service.ApprovalRefused) as exc_info:
            await mcp_write_approval_service.enforce_execution(
                AsyncMock(),
                approval_id=None,
                action="quarantine.approve",
                arguments={},
                user=agent_user,
            )
        assert exc_info.value.status_code == 403
        assert exc_info.value.code == "approval_required"
    finally:
        credential_context.REQUEST_CREDENTIAL_CTX.reset(token)


@pytest.mark.asyncio
async def test_enforce_execution_allows_human_session_without_approval_header():
    human_user = SimpleNamespace(id=uuid.uuid4(), principal_type="human", role="QA_LEAD")
    token = credential_context.REQUEST_CREDENTIAL_CTX.set(
        (credential_context.KIND_SESSION, None)
    )
    try:
        res = await mcp_write_approval_service.enforce_execution(
            AsyncMock(),
            approval_id=None,
            action="quarantine.approve",
            arguments={},
            user=human_user,
        )
        assert res is None
    finally:
        credential_context.REQUEST_CREDENTIAL_CTX.reset(token)


# ── #1037: Hosted models (gpt-5*, gpt-4.1*, o3*, unknown) are priced ─────────


@pytest.mark.parametrize(
    "provider,model",
    [
        ("openai", "gpt-5.4-mini-2026-03-17"),
        ("openai", "gpt-5"),
        ("openai", "gpt-4.1-mini"),
        ("openai", "o3-mini"),
        ("anthropic", "claude-sonnet-4"),
        ("gemini", "gemini-2.5-pro"),
    ],
)
def test_hosted_models_never_bypass_cost_reservation(provider, model):
    est = llm_pricing.estimate_cost(provider, model, input_tokens=1000, output_tokens=500)
    assert est.source == "priced"
    assert est.cost_usd > 0.0
    assert llm_cost_reservation.price(provider, model, 1000, 500) > 0.0


# ── #1038: RAG faithfulness _parse_score refuses hallucination prose ─────────


@pytest.mark.parametrize(
    "prose",
    [
        "Step 1 and Step 2 are completely hallucinated.",
        "100% of claims are unsupported by the citations.",
        "All 3 assertions are ungrounded.",
        "Section 2 is fabricated.",
    ],
)
def test_parse_score_rejects_hallucination_prose(prose):
    score, _ = rag_faithfulness_service._parse_score(prose)
    assert score == 0.0


# ── #1039 & #1040: Fixer diff & candidate file path utilities ────────────────


def test_apply_unified_diff_handles_new_file_hunk():
    diff = "@@ -0,0 +1,2 @@\n+line one\n+line two\n"
    patched = fixer_pipeline.apply_unified_diff("", diff)
    assert patched == "line one\nline two"


def test_split_per_file_diffs_without_diff_git_header():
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
    parts = fixer_pipeline.split_per_file_diffs(patch_text)
    assert set(parts.keys()) == {"tests/test_a.py", "tests/test_b.py"}
    assert "+new_a" in parts["tests/test_a.py"]
    assert "+new_b" not in parts["tests/test_a.py"]
    assert "+new_b" in parts["tests/test_b.py"]


def test_extract_candidate_file_path_from_pytest_nodeid():
    cand = FixCandidate(
        test_fingerprint="abc123",
        test_name="tests/e2e/test_checkout.py::test_payment_retry",
        suite_name="checkout",
        flip_rate=0.4,
        flip_window_size=10,
    )
    assert fixer_pipeline.extract_candidate_file_path(cand, {}) == "tests/e2e/test_checkout.py"
