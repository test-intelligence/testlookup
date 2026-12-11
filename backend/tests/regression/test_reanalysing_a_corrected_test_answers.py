"""Re-analysing a test that a person corrected answers with the correction.

``POST /api/v1/analyze`` replays a standing correction and runs no engine.
The replayed analysis carries only what the person decided. The response
model also requires three evidence fields, so the route stored the analysis,
committed it, then failed to build its answer: the caller got a 500 for a
request that had succeeded.

Found by release journey TL-AI-004 on the disposable stack. The older test of
this path (``test_a_correction_owns_the_category``) stops at the first step of
persisting, so nothing drove the route to its response.
"""
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.mark.asyncio
async def test_re_analysing_a_corrected_test_answers_with_what_was_stored(monkeypatch):
    from app.core.deps import AuthorizedTestCaseContext
    from app.models.schemas import AnalyzeRequest
    from app.routers import analyze as route
    from app.services import (
        analysis_corrections,
        cache_service,
        classification_hint_service,
        test_history_service,
    )

    tc = SimpleNamespace(
        id=uuid.uuid4(), test_name="pays with a saved card", suite_name="checkout",
        error_message="AssertionError", stack_trace=None, duration_ms=1, severity="P1",
        test_fingerprint="fp-saved-card", class_name=None,
    )
    run = SimpleNamespace(end_time=None, start_time=None, ocp_pod_name=None, ocp_namespace=None)
    authorized = AuthorizedTestCaseContext(
        test_case=tc, test_run=run, run_id=uuid.uuid4(), project_id=uuid.uuid4(),
    )
    monkeypatch.setattr(route, "resolve_authorized_test_case", AsyncMock(return_value=authorized))
    monkeypatch.setattr(classification_hint_service, "load_enabled_hints", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        analysis_corrections, "get_corrections_for_fingerprints",
        AsyncMock(return_value={"fp-saved-card": {
            "corrected_category": "AUTOMATION_DEFECT",
            "corrected_root_cause": "The locator changed.",
            "feedback_id": str(uuid.uuid4()),
        }}),
    )
    monkeypatch.setattr(test_history_service, "load_test_history", AsyncMock(return_value={}))
    monkeypatch.setattr(
        route.analysis_router, "resolve_effective_analysis_mode",
        AsyncMock(return_value=("rules", "stored", None)),
    )
    engine = AsyncMock(side_effect=AssertionError("the engine must not run"))
    monkeypatch.setattr(route.analysis_router, "classify_test", engine)
    monkeypatch.setattr(route, "apply_human_category", AsyncMock())
    monkeypatch.setattr(route, "stage_analysis_version", AsyncMock())
    monkeypatch.setattr(route, "snapshot_from_orm", MagicMock(return_value={}))
    monkeypatch.setattr(route, "get_mongo_db", MagicMock())
    monkeypatch.setattr(route, "_build_confidence_gate", AsyncMock(return_value=(None, False, "not_evaluated")))
    monkeypatch.setattr(cache_service, "bump_analytics_epoch", AsyncMock())

    no_row = MagicMock()
    no_row.scalar_one_or_none.return_value = None
    db = MagicMock()
    db.execute = AsyncMock(return_value=no_row)
    db.commit = AsyncMock()

    answer = await route.analyze_test_case(
        AnalyzeRequest(test_case_id=tc.id), db=db, current_user=SimpleNamespace(id=uuid.uuid4()),
    )

    engine.assert_not_awaited()
    db.commit.assert_awaited_once()
    stored = db.add.call_args.args[0]
    assert (
        answer.failure_category.value,
        answer.root_cause_summary,
        answer.requires_human_review,
        answer.provenance.mode_used,
    ) == ("AUTOMATION_DEFECT", "The locator changed.", False, "human_corrected")
    # The answer reports the evidence fields as the row stores them.
    assert (
        answer.backend_error_found, answer.pod_issue_found, answer.evidence_references,
    ) == (
        stored.backend_error_found, stored.pod_issue_found, stored.evidence_references,
    ) == (False, False, [])
