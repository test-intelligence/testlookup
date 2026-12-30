"""TL-07: no report must not be described as an AI draft; uncertain reads stay gated."""
from unittest.mock import AsyncMock

import pytest
from fastapi import Response

from app.routers import run_intelligence
from app.services.review_envelope import ReviewEnvelope, not_ai_generated


@pytest.mark.asyncio
@pytest.mark.parametrize("content,expected_ai", [
    ({"intelligence_available": False, "summary_modes": {
        "available": ["executive", "developer", "manager"], "default": "executive",
    }}, False),
    ({"intelligence_available": False, "top_analyses": [{"root_cause": "model output"}]}, True),
    ({"intelligence_available": False, "structured_summary": {"executive_summary": "stored"}}, True),
    ({"intelligence_available": False, "partial_errors": ["summary unavailable"]}, True),
    ({}, True),
])
async def test_empty_report_envelope_preserves_real_and_uncertain_content(monkeypatch, content, expected_ai):
    async def envelope(_db, _run, *, workflow_type, ai_generated):
        return (ReviewEnvelope(True, "pending_review", "Awaiting review")
                if ai_generated else not_ai_generated())

    spy = AsyncMock(side_effect=envelope)
    monkeypatch.setattr(run_intelligence, "review_envelope_for_run", spy)
    response = Response()
    result = await run_intelligence._with_review(None, response, "synthetic-run", content)
    assert result["requires_human_review"] is expected_ai
    assert result["review"]["state"] == ("pending_review" if expected_ai else "not_applicable")
    assert response.headers["X-TestLookup-AI-Generated"] == str(expected_ai).lower()
    if not expected_ai:
        assert result["ai_disclaimer"] is None
