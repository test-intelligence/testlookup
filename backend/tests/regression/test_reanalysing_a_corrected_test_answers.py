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
from sqlalchemy.dialects import postgresql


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


@pytest.mark.asyncio
@pytest.mark.parametrize("accepted", [False, True], ids=["rejected", "accepted"])
async def test_manual_reanalysis_only_returns_feedback_id_for_an_accepted_result(monkeypatch, accepted):
    from app.core.deps import AuthorizedTestCaseContext
    from app.models.schemas import AnalyzeRequest
    from app.routers import analyze as route
    from app.services import classification_hint_service

    tc = SimpleNamespace(
        id=uuid.uuid4(),
        test_name="charges a saved card",
        suite_name="checkout",
        error_message="AssertionError: total differed",
        stack_trace=None,
        duration_ms=10,
        severity="P1",
        test_fingerprint="fp-saved-card-retry",
        class_name=None,
    )
    run = SimpleNamespace(
        end_time=None,
        start_time=None,
        ocp_pod_name=None,
        ocp_namespace=None,
    )
    authorized = AuthorizedTestCaseContext(
        test_case=tc,
        test_run=run,
        run_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
    )
    existing = SimpleNamespace(
        id=uuid.uuid4(),
        test_case_id=tc.id,
        root_cause_summary="Intermittent failures were confirmed from run history.",
        failure_category="FLAKY",
        backend_error_found=False,
        pod_issue_found=False,
        is_flaky=True,
        confidence_score=82,
        recommended_actions=["Stabilize the fixture."],
        evidence_references=[],
        tools_used=[],
        role_actions={},
        llm_provider="ollama",
        llm_model="available-model",
        requires_human_review=False,
        routing_metadata={"analysis_mode": "rules"},
    )
    retry = {
        "root_cause_summary": "Analysis service was unavailable.",
        "failure_category": "UNKNOWN",
        "backend_error_found": False,
        "pod_issue_found": False,
        "is_flaky": True,
        "confidence_score": 0,
        "recommended_actions": ["Review the failure manually."],
        "evidence_references": [],
        "tools_used": [],
        "role_actions": {},
        "llm_provider": "ollama",
        "llm_model": "unavailable-model",
        "requires_human_review": True,
        "_routing": {
            "mode_used": None,
            "fallback_from": "llm",
            "fallback_reason": "model unavailable",
        },
    }
    if accepted:
        retry.update(
            root_cause_summary="The checkout total changed after rounding.",
            failure_category="PRODUCT_BUG",
            confidence_score=90,
            llm_model="available-model",
            requires_human_review=False,
            _routing={"mode_used": "rules"},
        )

    monkeypatch.setattr(
        route, "resolve_authorized_test_case", AsyncMock(return_value=authorized)
    )
    monkeypatch.setattr(
        classification_hint_service,
        "load_enabled_hints",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        route, "_manual_analysis_context", AsyncMock(return_value=(None, None, "llm"))
    )
    monkeypatch.setattr(
        route, "_classify_for_manual_route", AsyncMock(return_value=retry)
    )
    monkeypatch.setattr(route, "validate_confidence", lambda analysis: analysis)
    monkeypatch.setattr(route, "apply_human_category", AsyncMock())
    monkeypatch.setattr(route, "mirror_release_category", AsyncMock())
    monkeypatch.setattr(route, "withhold_ai_category", AsyncMock())
    staged = object()
    monkeypatch.setattr(route, "snapshot_from_analysis_dict", MagicMock(return_value=staged))
    monkeypatch.setattr(route, "snapshot_from_orm", MagicMock(return_value=staged))
    monkeypatch.setattr(route, "stage_analysis_version", AsyncMock())
    monkeypatch.setattr(route, "get_mongo_db", MagicMock())
    monkeypatch.setattr(
        route,
        "_build_confidence_gate",
        AsyncMock(return_value=(None, False, "not_evaluated")),
    )
    from app.services import cache_service

    monkeypatch.setattr(cache_service, "bump_analytics_epoch", AsyncMock())
    result = MagicMock()
    result.scalar_one_or_none.return_value = existing
    db = MagicMock()
    db.execute = AsyncMock(return_value=result)
    db.commit = AsyncMock()

    answer = await route.analyze_test_case(
        AnalyzeRequest(test_case_id=tc.id),
        db=db,
        current_user=SimpleNamespace(id=uuid.uuid4()),
    )

    locked_latest = db.execute.await_args_list[0].args[0]
    assert "FOR UPDATE" in str(locked_latest.compile(dialect=postgresql.dialect()))
    route.apply_human_category.assert_not_awaited()
    route.withhold_ai_category.assert_not_awaited()
    route.stage_analysis_version.assert_awaited_once()
    assert answer.root_cause_summary == retry["root_cause_summary"]
    assert answer.is_flaky is False
    if accepted:
        assert existing.failure_category.value == "PRODUCT_BUG"
        assert answer.failure_category.value == "PRODUCT_BUG"
        assert answer.analysis_id == existing.id
        route.mirror_release_category.assert_awaited_once_with(db, tc.id, "PRODUCT_BUG")
        route.snapshot_from_orm.assert_called_once_with(existing)
        route.snapshot_from_analysis_dict.assert_not_called()
    else:
        assert existing.failure_category == "FLAKY"
        assert existing.root_cause_summary.startswith("Intermittent failures")
        assert answer.failure_category.value == "UNKNOWN"
        assert answer.analysis_id is None
        route.mirror_release_category.assert_not_awaited()
        route.snapshot_from_analysis_dict.assert_called_once()
        route.snapshot_from_orm.assert_not_called()
