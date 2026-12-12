"""A report cell is cut before it is redacted, not after.

The HTML and PDF report renderers redacted a whole value and then kept its
first few hundred characters. Redaction is pattern matching over text a CI
job chose, so a megabyte-sized error message cost a megabyte of matching for a
cell that shows one line. The value is now cut to ``REPORT_CELL_READ_LIMIT``
first. A secret the cut went through is never shown in part.
"""
from __future__ import annotations

import pytest

from app.services import privacy_service
from app.services import report_html_renderer, report_pdf_renderer, summary_report_pdf
from app.services.privacy_service import REPORT_CELL_READ_LIMIT, REPORT_CELL_TOO_LONG, sanitize_cell_for_report

KEY = "AKIAIOSFODNN7EXAMPLE"


def test_a_short_value_is_redacted_as_before():
    out = sanitize_cell_for_report(f"login failed for key {KEY} on host a")
    assert KEY not in out and out.startswith("login failed for key")
    assert out == privacy_service.sanitize_for_report(f"login failed for key {KEY} on host a")


@pytest.mark.parametrize("value", ["", None])
def test_nothing_stays_nothing(value):
    assert sanitize_cell_for_report(value) == value


def test_only_the_read_limit_reaches_the_redactor(monkeypatch):
    seen: list[int] = []
    real = privacy_service.redact_text

    def measuring(text):
        seen.append(len(text))
        return real(text)

    monkeypatch.setattr(privacy_service, "redact_text", measuring)
    sanitize_cell_for_report("word " * 400_000)
    assert seen and max(seen) <= REPORT_CELL_READ_LIMIT


def test_a_secret_the_cut_goes_through_is_not_shown_in_part():
    # The key straddles the read limit: its first ten characters are inside it.
    filler = "x " * ((REPORT_CELL_READ_LIMIT - 10) // 2)
    value = filler + KEY + " tail"
    assert value[:REPORT_CELL_READ_LIMIT].endswith(KEY[:10])
    out = sanitize_cell_for_report(value)
    assert KEY[:10] not in out and "AKIA" not in out


def test_a_secret_inside_the_limit_is_still_redacted():
    out = sanitize_cell_for_report(f"key {KEY} " + "word " * 100_000)
    assert KEY not in out


def test_one_unbroken_run_longer_than_the_limit_is_not_shown():
    assert sanitize_cell_for_report("A" * (REPORT_CELL_READ_LIMIT + 1)) == REPORT_CELL_TOO_LONG


@pytest.mark.parametrize(
    "render",
    [report_html_renderer._e, report_pdf_renderer._safe, summary_report_pdf._safe],
)
def test_each_renderer_cuts_first(render, monkeypatch):
    seen: list[int] = []
    real = privacy_service.redact_text

    def measuring(text):
        seen.append(len(text))
        return real(text)

    monkeypatch.setattr(privacy_service, "redact_text", measuring)
    out = render(f"key {KEY} " + "word " * 400_000)
    assert KEY not in out and len(out) < 600
    assert seen and max(seen) <= REPORT_CELL_READ_LIMIT
