"""Regression tests for AI Agents & Workflows Audit Batch 4 (#1051, #1059)."""
from __future__ import annotations

import inspect

from app.agents import reviewer_agent
from app.services import (
    prompt_registry,
    rag_faithfulness_service,
    rag_generation_service,
    retro_digest_service,
)


# ── #1051: ReviewerAgent enforces StepLLMBudget, timeouts, and wrap_untrusted ─


def test_reviewer_agent_uses_timeouts_and_conservative_second_model():
    src_run = inspect.getsource(reviewer_agent.ReviewerAgent.run)
    assert "observed_model.agreement_score < second_model.agreement_score" in src_run

    for fn in (reviewer_agent._self_consistency_check, reviewer_agent._second_model_check):
        src = inspect.getsource(fn)
        assert "asyncio.wait_for(" in src


# ── #1059: Three formerly inline prompts are registered & in sync ────────────


def test_inline_prompts_registered_and_manifest_in_sync():
    for prompt_id in (
        "retro_digest_narrative",
        "rag_faithfulness_judge",
        "rag_grounded_case_instructions",
    ):
        text = prompt_registry.get_prompt_text(prompt_id)
        assert text and len(text) > 20

    assert 'get_prompt_text("retro_digest_narrative")' in inspect.getsource(
        retro_digest_service
    )
    assert 'get_prompt_text("rag_faithfulness_judge")' in inspect.getsource(
        rag_faithfulness_service._evaluate_via_ollama
    )
    assert 'get_prompt_text("rag_grounded_case_instructions")' in inspect.getsource(
        rag_generation_service._build_grounded_prompt
    )
    assert prompt_registry.check_manifest() == []
    assert prompt_registry.check_attestation() == []
