"""Run emails carry the whole run, so a reader need not open the dashboard.

Owner request 2026-10-10: a run email said one line ("2 failures detected in
E2E Lab (build #42)") plus four numbers. These tests pin what the email now
carries -- the run's facts, results against the previous build, the release
gate, the AI conclusions the review gate allows, every failing test with its
error and root cause, the suites and the links -- and the rules around it: the
report is escaped, a refused review gate withholds every AI conclusion, the
report never lands on the notification row, and a report that cannot be
built or rendered never stops the short email.

The SQL that gathers the report is covered against PostgreSQL in
``tests/integration/test_run_email_report_postgres.py``.
"""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.notification import email_service
from app.services.notification import run_report as rr

RUN = "11111111-1111-1111-1111-111111111111"


def _report(**overrides):
    report = {
        "project": {"id": "p1", "name": "Checkout Web"},
        "run": {
            "id": RUN, "build_number": "142", "status": "FAILED", "suite": "Checkout",
            "branch": "main", "commit": "a1b2c3d4e5f6", "environment": "staging",
            "framework": None, "trigger": "ci", "source": "upload",
            "ci_provider": "github_actions", "ci_repo": "acme/shop", "pr_number": 42,
            "ci_actor": "sara", "ci_run_url": "https://ci.example.com/run/1", "jenkins_job": None,
            "started_at": "2026-10-10T08:00:00+00:00", "finished_at": "2026-10-10T08:04:10+00:00",
            "duration_ms": 250_000, "ingestion_complete": True, "rejected_results": 0,
        },
        "counts": {"total": 6, "passed": 3, "failed": 2, "broken": 1, "skipped": 0, "pass_rate": 50.0},
        "links": {
            "run": f"https://tl.example.com/runs/{RUN}",
            "failures": f"https://tl.example.com/runs/{RUN}?status=FAILED",
            "analysis": f"https://tl.example.com/runs/{RUN}?tab=analysis",
            "release_gate": f"https://tl.example.com/release-gate/{RUN}",
        },
        "previous": {"build_number": "141", "pass_rate": 80.0, "failed": 1, "link": "https://tl.example.com/runs/prev"},
        "suites": [
            {"name": "Checkout", "total": 2, "passed": 0, "failed": 2, "broken": 0, "skipped": 0},
            {"name": "Payments", "total": 4, "passed": 3, "failed": 0, "broken": 1, "skipped": 0},
        ],
        "failures": [
            {"id": "c1", "name": "test_pay_<script>", "suite": "Checkout", "class_name": "PayTest",
             "status": "FAILED", "duration_ms": 1200, "error": "AssertionError: <b>total</b> != 40",
             "category": "PRODUCT_BUG", "is_new": True, "quarantined": False, "flaky": False,
             "assignee": "sara", "link": "https://tl.example.com/runs/r/tests/c1",
             "ai_root_cause": "Tax is applied twice", "ai_confidence": 82},
            {"id": "c2", "name": "test_cart", "suite": "Checkout", "class_name": None,
             "status": "BROKEN", "duration_ms": None, "error": None, "category": None,
             "is_new": False, "quarantined": True, "flaky": True, "assignee": None,
             "link": "https://tl.example.com/runs/r/tests/c2"},
        ],
        "failing_total": 30,
        "categories": {"PRODUCT_BUG": 1, "UNKNOWN": 1},
        "new_failures": 1,
        "ai_allowed": True,
        "ai_watermark": None,
        "ai_summary": {
            "headline": "Checkout totals regressed", "summary": "Two checkout tests fail on totals.",
            "takeaways": ["Tax doubled"], "actions": ["Revert the tax change"], "signal": "RED",
            "risk_score": 71, "dominant_failure": "Totals mismatch", "generated_at": None,
        },
        "release": {
            "name": "R-2026.10", "version": None, "status": "in_progress",
            "link": "https://tl.example.com/releases/rel", "verdict": "NO_GO", "live": True,
            "decided_at": None, "blocking_count": 12, "blocking_from_this_run": 2,
            "blocking_reasons": ["test_pay (Checkout) is FAILED", "CRITICAL defect open: Totals"],
            "pass_rate": 91.5, "distinct_tests": 120, "evidence_count": 118, "run_count": 7,
            "measured": True, "quarantined_failures": 1, "insufficient_reason": None,
            "open_defects": 3, "blocking_defects": 1,
        },
    }
    report.update(overrides)
    return report


# ── Rendering ────────────────────────────────────────────────────────────────


def test_the_html_report_carries_everything_a_reader_acts_on():
    html = rr.render_run_report_html(_report())

    for expected in (
        "Checkout Web", "#142", "Checkout", "main", "a1b2c3d4e5f6", "staging",
        "github_actions · acme/shop · PR #42", "ci · sara", "4m 10s",
        "The pass rate fell by 30.0 percentage points from 80.0% in build #141.",
        "That build had 1 failed or broken test.",
        "R-2026.10", "NO GO", "live preview including this run",
        "12 blocking (2 failing in this run)", "1 quarantined failure set aside",
        "3 open defects, 1 blocking", "test_pay (Checkout) is FAILED", "…and 10 more",
        "Checkout totals regressed", "RED · risk 71/100", "Tax doubled", "Revert the tax change",
        "Failing tests (30)", "1 of 30 failing tests is new since the previous build", "NEW", "still failing",
        "quarantined", "flaky", "product bug", "owner sara",
        "AI root cause (82% confidence)", "Tax is applied twice",
        "…and 28 more failing test(s) in the run.", "By test suite", "Payments",
        "https://ci.example.com/run/1", "Previous build #141", "/release-gate/",
    ):
        assert expected in html, expected


def test_the_html_report_escapes_test_names_and_errors():
    html = rr.render_run_report_html(_report())
    assert "<script>" not in html and "test_pay_&lt;script&gt;" in html
    assert "<b>total</b>" not in html and "&lt;b&gt;total&lt;/b&gt;" in html


def test_a_refused_gate_shows_the_notice_and_no_ai_summary():
    report = _report(ai_allowed=False, ai_withheld=rr.AI_WITHHELD_NOTICE)
    report.pop("ai_summary")
    html = rr.render_run_report_html(report)
    text = rr.render_run_report_text(report)
    for out in (html, text):
        assert "awaiting human review" in out
        assert "Checkout totals regressed" not in out


def test_a_draft_summary_carries_its_watermark():
    html = rr.render_run_report_html(_report(ai_watermark="DRAFT — not yet reviewed"))
    assert "DRAFT — not yet reviewed" in html


def test_the_ai_summary_can_be_left_to_the_message_above():
    html = rr.render_run_report_html(_report(), include_ai_summary=False)
    text = rr.render_run_report_text(_report(), include_ai_summary=False)
    for out in (html, text):
        assert "Checkout totals regressed" not in out
        assert "Tax is applied twice" in out  # per-test root causes stay


def test_the_text_report_mirrors_the_html():
    text = rr.render_run_report_text(_report())
    for expected in (
        "RESULTS", "Pass rate: 50.0%", "RUN DETAILS", "Project: Checkout Web", "Test suite: Checkout",
        "CI job: https://ci.example.com/run/1", "RELEASE IMPACT", "R-2026.10 gate: NO GO",
        "12 blocking (2 failing in this run)", "  - test_pay (Checkout) is FAILED",
        "AI SUMMARY", "Checkout totals regressed", "FAILING TESTS (30)",
        "- test_pay_<script> [FAILED, NEW, product_bug] — Checkout",
        "AI root cause (82% confidence): Tax is applied twice", "…and 28 more failing test(s).",
        "BY TEST SUITE", "- Payments: 4 total", f"Open the run: https://tl.example.com/runs/{RUN}",
    ):
        assert expected in text, expected


def test_an_unevaluated_release_says_so():
    html = rr.render_run_report_html(_report(release={"name": "R-1", "status": "planning", "link": None}))
    assert "the gate has not been evaluated yet" in html


def test_a_minimal_report_renders_without_optional_sections():
    report = _report(previous=None, release=None, ai_summary=None, failures=[], suites=[], categories={})
    html = rr.render_run_report_html(report)
    assert "Results" in html and "Release impact" not in html and "Failing tests (" not in html
    assert rr.render_run_report_html({}) == "" and rr.render_run_report_text({}) == ""


@pytest.mark.parametrize("render", [rr.render_run_report_text, rr.render_run_report_html])
def test_each_recipient_gets_a_separate_projection(render):
    from copy import deepcopy

    report = _report()
    report["project"]["description"] = "Checkout delivery across regions"
    original = deepcopy(report)
    results = render(rr.project_run_report(report, {"project", "results"}))
    assert "Checkout delivery across regions" in results and "50.0%" in results
    for detail in ("#142", "build #141", "acme/shop", "staging", "R-2026.10", "test_pay",
                   "Tax is applied twice", "Payments", "release-gate", "?tab=analysis"):
        assert detail not in results
    technical = render(rr.project_run_report(report, {"run", "failures"}))
    for detail in ("#142", "acme/shop", "AssertionError", "owner sara"):
        assert detail in technical
    for detail in ("Checkout Web", "Payments", "Test suite", "Tax is applied twice", "Release impact"):
        assert detail not in technical
    release = render(rr.project_run_report(report, {"release"}))
    assert "R-2026.10" in release and "test_pay" not in release
    trend = render(rr.project_run_report(report, {"trends"}))
    assert "fell by 30.0 percentage points from 80.0% in the previous build" in trend and "Checkout Web" not in trend
    assert "previous build" not in results and "still failing" not in technical
    first = render(rr.project_run_report(_report(previous=None), {"trends"}))
    assert "no earlier build" in first
    assert render(rr.project_run_report(report, set())) == ""
    assert render(rr.project_run_report(report, {"future_unknown_section"})) == ""
    assert report == original


@pytest.mark.parametrize("render", [rr.render_run_report_text, rr.render_run_report_html])
def test_projected_ai_remains_gated_and_draft_annotations_survive_without_a_summary(render):
    report = _report(ai_allowed=False, ai_withheld=rr.AI_WITHHELD_NOTICE)
    report["failures"][0].update(category="AI_CATEGORY", ai_category=True)
    text = render(rr.project_run_report(report, {"ai", "failures"}))
    assert "awaiting human review" in text
    assert "Tax is applied twice" not in text and "regressed" not in text
    assert "ai_category" not in text.lower() and "ai category" not in text.lower()
    report.update(ai_allowed=True, ai_watermark="DRAFT annotation", ai_summary=None, ai_withheld=None)
    text = render(rr.project_run_report(report, {"ai", "failures"}))
    assert "DRAFT annotation" in text and "Tax is applied twice" in text


def test_project_fields_are_bounded_and_escaped_and_run_times_are_utc():
    from datetime import datetime, timezone

    from app.services.notification.report_project import project_email_facts

    project = SimpleNamespace(id="p", name="Shop", slug="shop", is_active=False,
                              description="<em>test</em> token=hidden-value " + "x" * 550,
                              start_date=datetime(2026, 1, 3, tzinfo=timezone.utc), end_date=None)
    facts = project_email_facts(project)
    assert len(facts["description"]) == 500 and facts["description"].endswith("…")
    assert "hidden-value" not in facts["description"]
    html = rr.render_run_report_html(rr.project_run_report(_report(project=facts), {"project"}))
    assert "&lt;em&gt;test" in html and "Archived" in html and "2026-01-03" in html
    assert "<em>test" not in html
    assert rr._fmt_time("2026-05-01T14:00:00-05:00") == "2026-05-01 19:00 UTC"


def test_short_email_and_report_agree_when_all_tests_were_skipped():
    from app.models.email_report_content import SECTIONS
    from app.models.postgres import NotificationEventType
    from app.services.notification.manager import _run_email_content

    pid = uuid.uuid4()
    report = {"project": {"id": str(pid)}, "counts": {"total": 3, "passed": 0, "failed": 0, "broken": 0,
                                                      "skipped": 3, "pass_rate": None}}
    title, body, meta = _run_email_content(pid, report, frozenset(SECTIONS), NotificationEventType.RUN_PASSED,
                                          "Passed", "All tests passed", {"pass_rate": 0.0})
    assert title == "TestLookup run results" and meta["neutral_theme"]
    for part in (email_service._build_html(title, body, "run_passed", meta),
                 email_service._build_plain(title, body, meta, "run_passed")):
        assert part.count("No tests were evaluated.") == 1
        assert "All tests passed" not in part and "0.0%" not in part


@pytest.mark.parametrize("sections", [None, ["results"]])
def test_a_passed_event_with_a_broken_test_cannot_announce_a_clean_result(sections):
    from app.models.email_report_content import SECTIONS
    from app.models.postgres import NotificationEventType
    from app.services.notification.manager import _run_email_content

    pid = uuid.uuid4()
    report = {"project": {"id": str(pid)}, "counts": {"total": 3, "passed": 0, "failed": 0, "broken": 1,
                                                      "skipped": 2, "pass_rate": 0.0}}
    title, body, metadata = _run_email_content(
        pid, report, frozenset(SECTIONS if sections is None else sections), NotificationEventType.RUN_PASSED,
        "✅ Build #142 passed", "No failures were reported among 3 tests.", {"failed_tests": 0},
    )
    assert title == "TestLookup run results" and metadata["neutral_theme"]
    plain = email_service._build_plain(title, body, metadata, "run_passed")
    html = email_service._build_html(title, body, "run_passed", metadata)
    for part in (plain, html):
        assert "No failures were reported" not in part and "✅" not in part and "Build #142 passed" not in part
        assert "Run passed" not in part and "0 of 1 evaluated test passed" in part
    assert "Broken: 1" in plain


def test_a_passed_run_with_skips_uses_the_executed_denominator():
    from app.models.email_report_content import SECTIONS
    from app.models.postgres import NotificationEventType
    from app.services.notification.manager import _run_email_content

    pid = uuid.uuid4()
    report = {"project": {"id": str(pid)}, "counts": {"total": 3, "passed": 1, "failed": 0, "broken": 0,
                                                      "skipped": 2, "pass_rate": 100.0}}
    title, body, metadata = _run_email_content(
        pid, report, frozenset(SECTIONS), NotificationEventType.RUN_PASSED, "✅ Build #142 passed",
        "No failures were reported among 3 tests.", {"failed_tests": 0},
    )
    for part in (email_service._build_plain(title, body, metadata, "run_passed"),
                 email_service._build_html(title, body, "run_passed", metadata)):
        assert "1 of 1 evaluated test passed" in part and "100.0%" in part
        assert "3 of 3" not in part and "All tests passed" not in part


def test_skipped_only_build_preserves_the_unmeasured_rate():
    run = SimpleNamespace(total_tests=2, passed_tests=0, failed_tests=0, broken_tests=0,
                          skipped_tests=2, pass_rate=0.0)
    report = _report(counts=rr._counts(run))
    for render in (rr.render_run_report_text, rr.render_run_report_html):
        output = render(rr.project_run_report(report, {"results", "trends"}))
        assert "insufficient evaluated results" in output and "—" in output


def test_legacy_run_rate_agrees_with_the_reported_denominator():
    run = SimpleNamespace(total_tests=6, passed_tests=3, failed_tests=1, broken_tests=0,
                          skipped_tests=2, pass_rate=50.0)
    counts = rr._counts(run)
    assert counts["pass_rate"] == 75.0
    for render in (rr.render_run_report_text, rr.render_run_report_html):
        output = render({"counts": counts})
        assert "75.0%" in output and "3 of 4 evaluated tests passed" in output
        assert "50.0%" not in output


@pytest.mark.parametrize("detail_available", [True, False])
def test_legacy_queued_summary_cannot_contradict_the_current_snapshot(monkeypatch, detail_available):
    from app.models.email_report_content import SECTIONS
    from app.models.postgres import NotificationEventType
    from app.services.notification.manager import _run_email_content, _run_message

    pid = uuid.uuid4()
    event = NotificationEventType.RUN_FAILED
    # The outbox recorded the old pass rate before the canonical rule excluded skips.
    queued = _meta(pass_rate=50.0, total_tests=6, failed_tests=1)
    original_title, original_body = _run_message(event, **queued)
    report = {"project": {"id": str(pid)}, "counts": {"total": 6, "passed": 3, "failed": 1,
                                                       "broken": 0, "skipped": 2, "pass_rate": 75.0}}
    title, body, metadata = _run_email_content(pid, report, frozenset(SECTIONS), event,
                                               original_title, original_body, queued)
    if not detail_available:
        monkeypatch.setattr(rr, "render_run_report_html", lambda *_a, **_k: "")
        monkeypatch.setattr(rr, "render_run_report_text", lambda *_a, **_k: "")
    for part in (email_service._build_plain(title, body, metadata, event.value),
                 email_service._build_html(title, body, event.value, metadata)):
        assert "75.0%" in part and "50.0%" not in part


@pytest.mark.parametrize("render", [rr.render_run_report_text, rr.render_run_report_html])
def test_results_explain_the_evaluated_count_when_some_outcomes_are_unknown(render):
    report = {"counts": {"total": 8, "passed": 3, "failed": 0, "broken": 1, "skipped": 2, "pass_rate": 75.0}}
    result = render(report)
    for detail in ("75.0%", "3 of 4 evaluated tests passed", "2 results had an unclassified outcome",
                   "8 tests in total", "Excluded from the pass rate"):
        assert detail in result
    partial = render({"counts": {"total": 8}})
    assert "8 tests in total" in partial and "—" in partial
    assert "No tests were evaluated" not in partial and "0.0%" not in partial


@pytest.mark.parametrize("render", [rr.render_run_report_text, rr.render_run_report_html])
def test_findings_explain_stored_verdict_and_partial_ingestion_without_false_precision(render):
    report = _report(
        run={"ingestion_complete": False, "rejected_results": 1},
        release={"name": "Checkout release", "verdict": "NO_GO", "live": False, "blocking_count": 2,
                 "decided_at": "2026-10-09T09:00:00Z"},
        previous={"build_number": "141", "pass_rate": 50.04, "failed": 1},
    )
    result = render(rr.project_run_report(report, {"run", "release", "trends"}))
    for detail in ("rejected 1 result", "incomplete", "At its last evaluation, Checkout release",
                   "last evaluated 2026-10-09 09:00 UTC", "held at 50.0%"):
        assert detail in result
    assert "live preview" not in result and "0.0 percentage points" not in result


@pytest.mark.parametrize("render", [rr.render_run_report_text, rr.render_run_report_html])
def test_gated_review_provenance_and_section_links(render):
    report = _report(ai_notice="AI-generated; reviewed and accepted by a person.")
    report["links"]["broken"] = "https://tl.example.com/runs/1?status=BROKEN"
    ai = render(rr.project_run_report(report, {"ai"}))
    assert "reviewed and accepted by a person" in ai and "?tab=analysis" in ai
    assert "status=BROKEN" not in ai
    failures = render(rr.project_run_report(report, {"failures"}))
    assert "status=BROKEN" in failures and "status=FAILED" in failures
    assert "reviewed and accepted" not in failures


def test_a_non_http_ci_link_is_dropped():
    run = SimpleNamespace(
        id=uuid.uuid4(), build_number="1", status="FAILED", primary_suite_name=None, branch=None,
        commit_hash=None, environment=None, trigger_source=None, ingestion_source=None,
        ci_provider=None, ci_repo=None, pr_number=None, ci_actor=None,
        ci_run_url="javascript:alert(1)", jenkins_job=None, start_time=None, created_at=None,
        end_time=None, duration_ms=None, ingestion_complete=None, ingestion_rejected_tests=None,
    )
    assert rr._run_facts(run)["ci_run_url"] is None


# ── Release reasons ──────────────────────────────────────────────────────────


def test_a_gate_reason_splits_into_suite_fingerprint_and_status():
    assert rr._reason_key("Checkout::abc123 is FAILED") == ("Checkout", "abc123", "FAILED")
    assert rr._reason_key("::abc123 is BROKEN") == ("", "abc123", "BROKEN")
    assert rr._reason_key("CRITICAL defect open: Totals") == (None, None, "CRITICAL defect open: Totals")


@pytest.mark.asyncio
async def test_gate_reasons_name_the_test_and_pass_others_through():
    db = MagicMock()
    db.execute = AsyncMock(return_value=SimpleNamespace(all=lambda: [("abc123", "test_pay")]))
    out = await rr._readable_reasons(
        db, "p1", ["Checkout::abc123 is FAILED", "Checkout::zzz is BROKEN", "CRITICAL defect open: Totals"]
    )
    assert out == ["test_pay (Checkout) is FAILED", "Checkout::zzz is BROKEN", "P0 defect open: Totals"]


# ── The email around it ──────────────────────────────────────────────────────


def _meta(**extra):
    return {"project_name": "Checkout Web", "build_number": "142", "pass_rate": 50.0,
            "failed_tests": 3, "dashboard_url": "https://tl.example.com/runs/x", **extra}


def test_a_run_email_carries_the_report_in_both_parts():
    meta = _meta(run_report=_report())
    html = email_service._build_html("Run failed", "3 failures", "run_failed", meta)
    plain = email_service._build_plain("Run failed", "3 failures", meta, "run_failed")
    assert "Tax is applied twice" in html and "Release impact" in html
    assert "RELEASE IMPACT" in plain and "Tax is applied twice" in plain
    assert "Checkout totals regressed" in html and "Checkout totals regressed" in plain


def test_an_email_without_a_report_is_unchanged():
    meta = _meta()
    html = email_service._build_html("Run failed", "3 failures", "run_failed", meta)
    plain = email_service._build_plain("Run failed", "3 failures", meta, "run_failed")
    assert "Release impact" not in html and "RELEASE IMPACT" not in plain
    assert "Failed tests: 3" in plain


def test_the_ai_summary_email_does_not_repeat_its_summary():
    meta = _meta(run_report=_report(), executive_panel={"headline": "Panel headline"})
    plain = email_service._build_plain("AI summary", "body", meta, "ai_analysis_complete")
    assert "Checkout totals regressed" not in plain
    assert "FAILING TESTS (30)" in plain


def test_a_report_that_cannot_render_leaves_the_short_email(monkeypatch):
    def boom(*_a, **_k):
        raise ValueError("bad report")

    monkeypatch.setattr(rr, "render_run_report_html", boom)
    monkeypatch.setattr(rr, "render_run_report_text", boom)
    meta = _meta(run_report=_report())
    html = email_service._build_html("Run failed", "3 failures", "run_failed", meta)
    plain = email_service._build_plain("Run failed", "3 failures", meta, "run_failed")
    assert "3 failures" in html and "3 failures" in plain


@pytest.mark.asyncio
@pytest.mark.parametrize("role,preference", [
    ("VIEWER", None), ("TESTER", None), ("DEVELOPER", None),
    ("RELEASE_MANAGER", None), ("QA_LEAD", None),
    ("QA_LEAD", ["project"]), ("QA_LEAD", ["trends"]), ("QA_LEAD", []),
])
async def test_findings_respect_the_selected_topics_in_both_mime_parts(monkeypatch, role, preference):
    from app.models.postgres import NotificationEventType, UserRole
    from app.services.notification.manager import _run_email_content
    from app.services.notification.report_content import effective_settings

    pid = uuid.uuid4()
    report = _report(project={"id": str(pid), "name": "Checkout Web"},
                     counts={"total": 8, "passed": 3, "failed": 2, "broken": 1, "skipped": 2, "pass_rate": 50.0},
                     failing_total=3)
    report["suites"][1].update(total=6, skipped=2)
    roles = (UserRole(role),)
    topics = effective_settings(roles, roles, {}, preference).selected
    title, body, metadata = _run_email_content(
        pid, report, topics, NotificationEventType.RUN_FAILED, "🚨 Build #142 failed — Checkout Web",
        "2 of 8 tests failed (pass rate: 50.0%). Review the test results for details.", _meta(),
    )
    capture = AsyncMock()
    monkeypatch.setattr(email_service, "_assert_smtp_allowed", AsyncMock())
    monkeypatch.setattr(email_service.aiosmtplib, "send", capture)
    await email_service.send_notification(
        "reader@example.test", title, body, "run_failed", metadata,
        smtp_cfg={"enabled": True, "host": "test.invalid", "from_address": "reports@example.test"},
    )
    message = capture.await_args.args[0]
    parts = {part.get_content_type(): part.get_payload(decode=True).decode("utf-8")
             for part in message.get_payload()}
    assert set(parts) == {"text/plain", "text/html"}
    for part in parts.values():
        # Trends alone can identify the magnitude and direction of the change.
        # Test names, new failures, release blockers and AI explanations have
        # independent rules even when they appear inside a findings summary.
        for topic, value in (("run", "a1b2c3d4e5f6"), ("suites", "Payments"),
                             ("project", "Checkout Web"), ("failures", "AssertionError"),
                             ("release", "R-2026.10"), ("ai", "Tax is applied twice"),
                             ("trends", "80.0%"), ("results", "3 of 6 evaluated tests passed")):
            assert (value in part) == (topic in topics), (topic, value)
        assert ("#141" in part) == ({"run", "trends"} <= topics)
        assert ("CRITICAL defect open: Totals" in part) == ({"release", "failures", "suites"} <= topics)
        assert "Failed tests: 3" not in part and "🚨 🚨" not in part
        if "results" not in topics and "trends" not in topics:
            assert "50.0%" not in part and "Run failed" not in part


@pytest.mark.parametrize("bad_format", ["html", "text"])
def test_one_broken_mime_renderer_leaves_the_other_report_available(monkeypatch, bad_format):
    from app.models.email_report_content import SECTIONS
    from app.models.postgres import NotificationEventType
    from app.services.notification.manager import _run_email_content

    def fail(*_args, **_kwargs):
        raise ValueError("bad report")

    monkeypatch.setattr(rr, f"render_run_report_{bad_format}", fail)
    pid = uuid.uuid4()
    report = _report(project={"id": str(pid), "name": "Checkout Web"})
    title, body, metadata = _run_email_content(pid, report, frozenset(SECTIONS), NotificationEventType.RUN_FAILED,
                                               "Run failed", "Fallback event detail", _meta())
    html = email_service._build_html(title, body, "run_failed", metadata)
    text = email_service._build_plain(title, body, metadata, "run_failed")
    fallback, rich = (html, text) if bad_format == "html" else (text, html)
    if bad_format == "text":
        assert "Failed tests: 2" in fallback and "Broken tests: 1" in fallback
    assert "Fallback event detail" in fallback and "50.0%" in fallback
    assert "Tax is applied twice" not in fallback and "Tax is applied twice" in rich


# ── The relay builds it once per run ────────────────────────────────────────


def _savepoint_db():
    db = MagicMock()
    db.savepoints = 0

    @asynccontextmanager
    async def begin_nested():
        db.savepoints += 1
        yield

    db.begin_nested = begin_nested
    return db


@pytest.mark.asyncio
async def test_the_relay_builds_one_report_per_run_and_survives_a_failure(monkeypatch):
    from app.services.notification import manager

    runs = [uuid.uuid4() for _ in range(3)]
    run_ids = [runs[0], runs[0], runs[1], runs[2]]
    built = []

    async def fake_build(db, run_id, *, base_url, channel, sections):
        built.append(run_id)
        assert sections == {"project", "results"}
        if run_id == runs[1]:
            raise RuntimeError("read failed")
        return {"project": {"id": "p1"}}, SimpleNamespace(audit_action=None)

    monkeypatch.setattr(rr, "build_run_report", fake_build)
    db = _savepoint_db()
    reports, decisions = await manager._build_run_reports(db, run_ids, sections_by_run={
        run_id: {"project", "results"} for run_id in runs
    })

    assert built == runs                       # one build per distinct run
    assert set(reports) == {str(runs[0]), str(runs[2])}
    assert [d[1] for d in decisions] == [runs[0], runs[2]]
    assert db.savepoints == 3                   # each read under its own savepoint


@pytest.mark.asyncio
async def test_the_relay_caps_the_reports_one_batch_builds(monkeypatch):
    from app.services.notification import manager

    run_ids = [uuid.uuid4() for _ in range(manager._MAX_RUN_REPORTS_PER_BATCH + 5)]
    build = AsyncMock(return_value=({"project": {"id": "p1"}}, None))
    monkeypatch.setattr(rr, "build_run_report", build)
    reports, _ = await manager._build_run_reports(_savepoint_db(), run_ids)
    assert build.await_count == manager._MAX_RUN_REPORTS_PER_BATCH == len(reports)


@pytest.mark.asyncio
async def test_an_unbound_team_address_receives_a_neutral_notification(monkeypatch):
    from app.models.postgres import NotificationChannel, NotificationEventType
    from app.services.notification import manager

    run_id = uuid.uuid4()
    row_metadata = {
        "build_number": "142",
        manager._TEAM_ROUTE_METADATA_KEY: {
            "team_name": "payments",
            "channel_type": NotificationChannel.EMAIL.value,
            "target": "team@example.com",
        },
    }
    row = SimpleNamespace(
        id=uuid.uuid4(), project_id=uuid.uuid4(), run_id=run_id, preference_id=None,
        delivery_attempts=1, delivery_token=uuid.uuid4(),
        event_type=NotificationEventType.RUN_FAILED.value, title="Run failed", body="3 failures",
        delivery_metadata=row_metadata, delivery_key="k" * 64,
    )
    claim_db = MagicMock()
    claim_db.commit = AsyncMock()
    outcome_db = MagicMock()
    outcome_db.execute = AsyncMock(return_value=SimpleNamespace(rowcount=1))
    outcome_db.commit = AsyncMock()
    sessions = iter([claim_db, outcome_db])

    class _SessionContext:
        async def __aenter__(self):
            return next(sessions)

        async def __aexit__(self, *_args):
            return False

    report = {"project": {"id": str(row.project_id)}, "counts": {"total": 6}}
    decision = SimpleNamespace(audit_action="distributed_unreviewed")
    monkeypatch.setattr(manager, "AsyncSessionLocal", lambda: _SessionContext())
    monkeypatch.setattr(manager, "claim_pending_notification_deliveries", AsyncMock(return_value=[row]))
    monkeypatch.setattr(manager, "_build_run_reports",
                        AsyncMock(return_value=({str(run_id): report}, [(decision, run_id, str(row.project_id))])))
    monkeypatch.setattr(manager.email_service, "_get_smtp_cfg", AsyncMock(return_value={"enabled": True}))
    send = AsyncMock()
    monkeypatch.setattr(manager.email_service, "send_notification", send)
    recorded = AsyncMock()
    monkeypatch.setattr("app.services.report_distribution_policy.record_distribution_detached", recorded)

    result = await manager.relay_pending_notification_deliveries()

    assert result["sent"] == 1, result
    assert send.await_args.kwargs["metadata"] == {"neutral_theme": True}
    assert "3 failures" not in send.await_args.kwargs["body"]
    assert "run_report" not in row.delivery_metadata
    recorded.assert_not_awaited()
    manager._build_run_reports.assert_not_awaited()


@pytest.mark.parametrize("report", [None, {"project": {"id": "project"}, "ai_allowed": False}])
def test_ai_envelope_filters_stored_narrative_when_review_cannot_release_it(report):
    from app.models.email_report_content import SECTIONS
    from app.models.postgres import NotificationEventType
    from app.services.notification import manager

    title, body, meta = manager._run_email_content(
        "project", report, frozenset(SECTIONS), NotificationEventType.AI_ANALYSIS_COMPLETE,
        "legacy AI verdict", "legacy diagnosis", {"executive_panel": {"headline": "legacy diagnosis"}},
        ai_rechecked=report is not None,
    )
    assert "legacy" not in repr((title, body, meta))
