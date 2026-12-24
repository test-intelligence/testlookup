"""A test that BROKE did not pass. Its run must read that way everywhere it is summarised or announced.

``TestRun.failed_tests`` counts FAILED only; ``broken_tests`` stands beside it. Whoever read the first alone called a
run with four broken tests "All 10 tests passed", told Slack the build had passed, and left "Failed only" readers out.
The same messages also lost, or made up, the release verdict of a run nobody had decided on yet.
"""
from __future__ import annotations

from io import BytesIO
import inspect
import re
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.agents.consistency import check_summary_consistency
from app.agents.decision_report_agent import _build_typed_claims
from app.agents.summary_agent import _format_results_line
from app.core.pass_rate import failing_count, no_failure_text
from app.models.postgres import NotificationEventType as Event
from app.services import run_downstream_outbox
from app.services.executive_panel_builder import build_executive_panel
from app.services.notification import manager
from app.services.notification.email_templates import render_executive_panel_email
from app.services.report_composition_service import ReportData
from app.services.report_html_renderer import _render_executive_panel_html, render_report_html
from app.services.rules_engine import RulesEngine
from app.services.summary_assembler import assemble_context

BROKE = {"build_number": "42", "branch": "main", "total_tests": 10, "passed_tests": 6, "failed_tests": 0,
         "broken_tests": 4, "skipped_tests": 0, "pass_rate": 60.0}
SKIPPED = {**BROKE, "passed_tests": 0, "broken_tests": 0, "skipped_tests": 10, "pass_rate": 0.0}
GREEN = {**BROKE, "passed_tests": 10, "broken_tests": 0, "pass_rate": 100.0}


@pytest.mark.parametrize(("counts", "expected"), [
    ({"failed_tests": 2, "broken_tests": 3}, 5), ({"failed_tests": 2}, 2), ({"broken_tests": 3}, 3),
    ({"failed_tests": None, "broken_tests": None}, 0),
])
def test_failed_and_broken_tests_are_counted_together(counts, expected):
    assert failing_count(counts) == expected


def test_only_a_run_whose_tests_all_passed_says_so():
    assert no_failure_text(10, 10, 0) == "All 10 tests passed"
    assert no_failure_text(10, 8, 2) == "No failures among 10 tests (8 passed, 2 skipped)"
    assert no_failure_text(10, 0) == "No failures among 10 tests (0 passed)"


# ── the summary ──────────────────────────────────────────────────────────────


def _panel(run: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    return build_executive_panel(run_data=run, category_counts={"INFRASTRUCTURE": 4}, **kwargs)


def test_the_panel_counts_broken_tests_as_failures():
    panel = _panel(BROKE)
    assert panel["headline"] == "Build 42 — 4 failures detected"
    assert (panel["metrics"]["passed"], panel["metrics"]["failed"]) == (6, 4)
    assert panel["dominant_failure"]["percentage"] == 100.0
    assert panel["next_actions"] == ["Check infrastructure health and service connectivity"]
    assert _panel(GREEN)["headline"] == "Build 42 — All 10 tests passed"


def test_the_panel_of_a_run_that_only_skipped_does_not_claim_a_pass():
    panel = _panel(SKIPPED)
    assert panel["headline"] == "Build 42 — No failures among 10 tests (0 passed, 10 skipped)"
    assert panel["key_takeaways"] == ["No failures among 10 tests (0 passed, 10 skipped), 0.0% pass rate"]


def test_the_results_line_adds_up_to_its_total():
    line = _format_results_line({**BROKE, "total_tests": 14, "failed_tests": 1, "skipped_tests": 2, "unknown_tests": 1})
    assert "14 tests — 6 passed, 1 failed, 4 broken, 1 without a clear result, 2 skipped." in line
    assert "broken" not in _format_results_line(GREEN) and "clear result" not in _format_results_line(GREEN)


def test_the_rules_engine_gives_a_broken_run_no_go_ahead():
    report = RulesEngine.generate_summary(BROKE, {"t": {"failure_category": "INFRASTRUCTURE"}})
    assert (report["layer2_incident_view"]["criticality"], report["layer2_incident_view"]["release_impact"]) == (
        "CRITICAL", "NO_GO")
    assert "4 failing tests out of 10" in report["layer1_executive_summary"]
    skipped = RulesEngine.generate_summary(SKIPPED, {})["layer1_executive_summary"]
    assert "No failures among 10 tests (0 passed, 10 skipped)" in skipped


def test_the_role_summaries_and_the_decision_report_count_them():
    assert assemble_context(BROKE, [], {})["facts"]["failed_tests"] == 4
    [claim] = [c for c in _build_typed_claims(BROKE, {}, {}, [], "a" * 64) if c["claim_id"] == "fact.metrics.test_outcome"]
    assert claim["text"] == "4 of 10 tests failed."


def test_a_no_go_beside_broken_tests_is_no_contradiction():
    def signal(run: dict[str, Any]) -> bool:
        checks = check_summary_consistency({"layer2_incident_view": {"release_impact": "NO_GO"}}, run, [], {}).checks
        return next(check.passed for check in checks if check.name == "cross_layer_release_signal")

    assert signal(BROKE) and not signal(GREEN)


# ── the report file ──────────────────────────────────────────────────────────


def _report(**kwargs: Any) -> ReportData:
    return ReportData(**{
        "run_id": "r", "build_number": "42", "branch": "main", "project_name": "Shop", "generated_at": "now",
        "layout": "executive", "pass_rate": 60.0, "total_tests": 10, "passed_tests": 6, "failed_tests": 0,
        "skipped_tests": 0, **kwargs,
    })


def test_the_report_names_broken_tests_when_there_are_any(monkeypatch):
    from reportlab import platypus

    from app.services.report_pdf_renderer import render_report_pdf

    assert "6 passed | 0 failed | 4 broken | 0 skipped" in render_report_html(_report(broken_tests=4))
    assert "broken" not in render_report_html(_report())
    tables: list[Any] = []
    real = platypus.Table

    def keep(data: Any, *args: Any, **kwargs: Any) -> Any:
        tables.append(data)
        return real(data, *args, **kwargs)

    monkeypatch.setattr(platypus, "Table", keep)
    assert render_report_pdf(_report(broken_tests=4))[:5] == b"%PDF-"
    assert tables[0] == [["Pass Rate", "Total", "Passed", "Failed", "Broken", "Skipped"], ["60.0%", "10", "6", "0", "4", "0"]]


# ── a panel without a release decision ───────────────────────────────────────


def test_a_panel_without_a_stored_decision_shows_no_release_badge():
    """The summary is written before the release decision, so its panel carries none (``None``, or no entry at all)."""
    from pypdf import PdfReader

    from app.services.report_pdf_renderer import render_report_pdf

    def pdf_text(panel: dict[str, Any]) -> str:
        pages = PdfReader(BytesIO(render_report_pdf(_report(executive_panel=panel)))).pages
        return " ".join(" ".join(page.extract_text() for page in pages).split())

    panel = _panel(BROKE)
    assert panel["status_signal"] is None
    undecided = {key: value for key, value in panel.items() if key != "status_signal"}
    for show in (render_executive_panel_email, _render_executive_panel_html, pdf_text):
        for page in (show(panel), show(undecided)):
            assert "4 failures detected" in page
            assert not any(guess in page for guess in ("None", "CONDITIONAL", "detected — "))
            assert not re.search(r">\s*</span>", page), "an empty badge"
        assert "NO GO" in show({**panel, "status_signal": "NO_GO"})


# ── the messages ─────────────────────────────────────────────────────────────


@pytest.fixture
def sent(monkeypatch) -> list[SimpleNamespace]:
    out: list[SimpleNamespace] = []

    async def stage(_project: Any, _run: Any, events: list[Event], message: Any, metadata: dict, **_kwargs: Any) -> None:
        out.extend(SimpleNamespace(event=event, title=message(event)[0], body=message(event)[1], metadata=metadata)
                   for event in events)

    monkeypatch.setattr(manager, "_load_and_notify", stage)
    monkeypatch.setattr(manager, "_per_run_events_enabled", AsyncMock(return_value=True))
    return out


def _announce(**counts: Any) -> Any:
    return manager.dispatch_run_notifications(uuid.uuid4(), uuid.uuid4(), "42", project_name="Shop", **{
        "pass_rate": 60.0, "total_tests": 10, "failed_tests": 0, **counts})


async def test_a_build_whose_tests_broke_is_announced_as_failed(sent):
    await _announce(broken_tests=4)
    assert [message.event for message in sent] == [Event.RUN_FAILED, Event.HIGH_FAILURE_RATE]
    assert all(message.body.startswith("4 of 10 tests failed (pass rate: 60.0%)") for message in sent)
    assert sent[0].metadata["broken_tests"] == 4
    sent.clear()
    await _announce(pass_rate=100.0)
    assert [message.event for message in sent] == [Event.RUN_PASSED]
    assert "broken_tests" not in sent[0].metadata


async def test_its_intent_reaches_the_task_with_the_broken_tests(monkeypatch):
    staged = AsyncMock(return_value=True)
    monkeypatch.setattr(run_downstream_outbox, "stage_downstream_operation", staged)

    async def payload(**counts: Any) -> dict[str, Any]:
        staged.reset_mock()
        run = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4(), build_number="42", pass_rate=60.0,
                              total_tests=10, failed_tests=0, end_time=None, **counts)
        await run_downstream_outbox.stage_finalize_operations(
            MagicMock(), run=run, project=SimpleNamespace(name="Shop"), run_ai=False)
        return {call.kwargs["operation"]: call.kwargs["payload"] for call in staged.await_args_list}["run_notifications"]

    broke = await payload(broken_tests=4)
    assert broke["broken_tests"] == 4
    inspect.signature(run_downstream_outbox.downstream_tasks()["run_notifications"].run).bind(**broke)
    assert "broken_tests" not in await payload(broken_tests=0), "an unchanged run keeps its payload and input version"


def _tell(**kwargs: Any) -> Any:
    return manager.dispatch_ai_summary_notifications(uuid.uuid4(), uuid.uuid4(), "42", "Shop", "Checkout broke.", **{
        "pass_rate": 60.0, "total_tests": 10, "failed_tests": 0, "broken_tests": 4, "passed_tests": 6,
        "skipped_tests": 0, **kwargs})


@pytest.mark.parametrize("panel", [{"headline": "4 failures", "status_signal": None}, None], ids=["no decision", "no panel"])
async def test_a_summary_without_a_release_decision_is_sent_and_names_none(sent, panel):
    """It was never sent: the panel's empty verdict was read as text and the task failed on every try."""
    await _tell(executive_panel=panel)
    assert sent[0].body == "4 failures detected in Shop (build 42, 60.0% pass rate).\n\nCheckout broke."
    assert sent[0].metadata["broken_tests"] == 4


async def test_a_summary_with_a_release_decision_names_it(sent):
    await _tell(executive_panel={"status_signal": "NO_GO", "risk_score": 81})
    assert "Release signal: NO GO (risk 81/100).\n\nCheckout broke." in sent[0].body


async def test_text_withheld_for_review_still_counts_the_broken_tests(sent):
    await _tell(executive_panel=None, original_executive_summary="Checkout broke.",
                original_executive_panel={"status_signal": "NO_GO"}, summary_is_ai=True)
    held = sent[0].metadata[manager._REVIEW_GATE_METADATA_KEY]
    facts = "4 failures detected in Shop (build 42, 60.0% pass rate).\n\n"
    assert held["withheld_body_prefix"] == facts
    assert manager._safe_withheld_body_prefix(sent[0].metadata) == facts


@pytest.mark.parametrize(("counts", "body"), [
    ({"passed_tests": 10, "pass_rate": 100.0}, "All 10 tests passed in Shop (build 42). No issues detected."),
    ({"passed_tests": 0, "skipped_tests": 10, "pass_rate": 0.0},
     "No failures among 10 tests (0 passed, 10 skipped) in Shop (build 42)."),
])
async def test_a_run_without_a_failing_test_says_what_happened(sent, counts, body):
    await _tell(broken_tests=0, **counts)
    assert sent[0].body == body and manager._REVIEW_GATE_METADATA_KEY not in sent[0].metadata


def test_the_queued_alert_of_a_broken_run_is_recognised_and_corrected():
    """The email replaces its own stock sentence by the run's stored counts; one with broken tests is stock too."""
    from app.models.email_report_content import SECTIONS

    project = uuid.uuid4()
    queued = {"pass_rate": 60.0, "total_tests": 10, "failed_tests": 0, "broken_tests": 4}
    title, body = manager._run_message(Event.RUN_FAILED, "Shop", "42", 60.0, 10, 4, "")
    counts = {"total": 10, "passed": 6, "failed": 0, "broken": 4, "skipped": 0, "pass_rate": 60.0}
    _title, text, _metadata = manager._run_email_content(
        project, {"project": {"id": str(project)}, "counts": counts}, frozenset(SECTIONS), Event.RUN_FAILED, title, body,
        queued)
    assert text == "The run recorded 10 tests, with 0 failed, 4 broken and 0 skipped."
    _title, _text, bare = manager._run_email_content(
        project, None, frozenset({"results"}), Event.RUN_FAILED, title, body, queued)
    assert bare["broken_tests"] == 4


@pytest.mark.parametrize("channel", ["slack", "teams"])
def test_slack_and_teams_name_the_broken_tests(channel):
    import json

    from app.services.notification import slack_service, teams_service

    build = slack_service._build_blocks if channel == "slack" else teams_service._build_adaptive_card
    metadata = {"pass_rate": 60.0, "total_tests": 10, "failed_tests": 0, "broken_tests": 4}
    assert "Broken" in json.dumps(build("t", "b", metadata=metadata, event_type="run_failed"))
    assert "Broken" not in json.dumps(build("t", "b", metadata={**metadata, "broken_tests": 0}, event_type="run_failed"))
