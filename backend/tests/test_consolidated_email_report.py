from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.services import consolidated_email_report as report

CUTOFF = datetime(2026, 12, 11, 14, 8, tzinfo=timezone.utc)


def summary(name, counts, *, sections=report.SUPPORTED_SECTIONS, suites=(), filters=(), runs=1):
    return report.project_summary(
        name=name, runs=runs, counts=counts, selected_suites=filters, suites=suites,
        suite_count=len(suites), sections=sections,
    )


def parts(*projects):
    _, html, text = report.render_consolidated_email(
        report.ConsolidatedReport(*report.reporting_window(7, CUTOFF), projects),
    )
    return html, text


def test_totals_weight_executions_and_only_include_each_projects_permitted_values():
    p = summary("App <West>", report.Counts(5, 1, 2, 1, 1),
                suites=(report.SuiteSummary("Shared", report.Counts(5, 1, 2, 1, 1)),))
    q = summary("Private name", report.Counts(102, 99, 0, 1, 1),
                sections={"results", "suites"}, suites=(report.SuiteSummary("Shared", report.Counts(102, 99, 0, 1, 1)),))
    r = summary("Names only", report.Counts(15000, 0, 15000), sections={"project"}, runs=919)
    html, text = parts(p, q, r)
    for body in (html, text):
        for marker in ("96.2%", "100 of 104 evaluated executions passed", "107 total executions across 2 projects",
                       "1 matching run across 1 project", "accounted for 3 of 4 failed or broken executions",
                       "1 unclassified", "Names only", "Project scope 2"):
            assert marker in body
        assert body.count("Shared") == 2
        assert all(marker not in body for marker in ("Private name", "15000", "15,000", "919"))
    assert "App &lt;West&gt;" in html and "App <West>" not in html
    assert "App <West>" in text


def test_empty_unmeasured_hidden_and_tied_findings():
    a = summary("A", report.Counts(2, skipped=2))
    b = summary("B", report.Counts())
    for body in parts(a, b):
        assert "Unmeasured" in body and "No executions were evaluated." in body
        assert "no failed or broken executions" not in body
        assert "0.0%" not in body and "No suite results" in body
    a = summary("secret", report.Counts(1, failed=1), sections={"results"})
    b = summary("other", report.Counts(1, broken=1))
    for body in parts(a, b):
        assert "2 of 2 projects" in body
        assert "accounted for" not in body and "secret" not in body
    assert summary("Secret", report.Counts(1), sections={"ai", "failures"}) is None
    with pytest.raises(ValueError, match="Suite selection"):
        summary("Secret", report.Counts(1), sections={"results"}, filters=("hidden",))


def test_bound_the_display_without_truncating_aggregate_or_revealing_hidden_suite_names():
    rows = tuple(report.SuiteSummary(f"Suite <{n}>", report.Counts(1, passed=1)) for n in range(50))
    rows += (report.SuiteSummary("Urgent & important", report.Counts(8, broken=8)),)
    p = summary("One", report.Counts(58, 50, broken=8), suites=rows)
    assert p.suites[0].name == "Urgent & important"
    html, text = parts(p)
    for body in (html, text):
        assert "58 total executions" in body and "Showing 6 of 51 suites" in body
    assert "Urgent &amp; important" in html
    assert len(p.suites) == report.MAX_SUITE_ROWS
    p = summary("One", report.Counts(58, 50, broken=8), suites=rows, sections={"project", "results"})
    for body in parts(p):
        assert "Urgent" not in body and "Suite breakdown" not in body and "51 suites" not in body


def test_shared_window_converts_to_utc_before_applying_calendar_days():
    local_end = datetime(2026, 12, 8, 23, 30, tzinfo=timezone(timedelta(hours=-6)))
    start, end = report.reporting_window(7, local_end)
    assert start.isoformat() == "2026-12-03T00:00:00+00:00"
    assert end.isoformat() == "2026-12-09T05:30:00+00:00"


@pytest.mark.asyncio
async def test_missing_selection_and_invalid_filters_never_read_reporting_data():
    pid = uuid4()
    db = AsyncMock()
    empty = await report.build_consolidated_report(db, project_suites={pid: ()}, sections_by_project={}, days=7)
    assert not empty.projects
    for filters, topics in ((("  ",), {"suites"}), (("S",), {"results"})):
        with pytest.raises(ValueError):
            await report.build_consolidated_report(db, project_suites={pid: filters}, sections_by_project={pid: topics}, days=7)
    db.execute.assert_not_called()
