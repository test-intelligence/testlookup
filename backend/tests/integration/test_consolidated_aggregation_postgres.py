"""Validate execution grain and the bounded suite table against actual PostgreSQL."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.models.postgres import TestRun as Run
from app.services import consolidated_email_report as report
from tests.integration.defect_w06_world import StatementCounter, defect_world

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
END = datetime(2026, 2, 10, 17, 0, tzinfo=timezone.utc)
START = END.replace(hour=0) - timedelta(days=6)


async def test_cross_project_window_effective_suites_and_counts_at_their_own_grain():
    async with defect_world() as w:
        async with w.sessions.begin() as db:
            p, q, hidden = [await w.project(db) for _ in range(3)]

            async def run(pid, at, primary, counts, cases=(), *, trigger="ci", created=None):
                row = Run(id=uuid4(), project_id=pid, build_number=uuid4().hex, start_time=at, created_at=created or at,
                          primary_suite_name=primary, trigger_source=trigger, total_tests=sum(counts),
                          passed_tests=counts[0], failed_tests=counts[1], broken_tests=counts[2], skipped_tests=counts[3])
                db.add(row)
                await db.flush()
                for suite, status in cases:
                    await w.case(db, row.id, suite_name=suite, status=status)

            # One upload matches two selected suites. Its 'Ignore' rows and its
            # run-level counters must not enter the filtered result.
            await run(p, START, "Alpha", (3, 2, 1, 1), [
                (" Alpha ", "PASSED"), ("alpha", "FAILED"), ("Beta", "SKIPPED"), ("Ignore", "FAILED"),
                ("Ignore", "BROKEN"), ("Ignore", "PASSED"), ("Ignore", "PASSED"),
            ])
            # The live label owns all case rows. A rowless run contributes its totals once.
            await run(p, START + timedelta(days=1), " ALPHA ", (1, 0, 1, 0),
                      [("Ignore", "PASSED"), (None, "BROKEN")], trigger="live_stream")
            await run(p, END - timedelta(seconds=1), "Beta", (2, 0, 0, 0))
            await run(p, START - timedelta(seconds=1), "Beta", (121, 0, 0, 0), created=START)
            await run(p, END, "Beta", (370, 0, 0, 0))
            # Q is unfiltered. Its run total counts each execution once even
            # though a join to every case in the run would multiply the aggregate.
            await run(q, START, "Alpha", (9, 1, 0, 0),
                      [("Alpha", "PASSED")] * 7 + [("Other", "PASSED")] * 2 + [("Other", "FAILED")])
            await run(hidden, START, "Private suite", (0, 410, 0, 0))
        async with w.sessions() as db:
            with StatementCounter(w.engine) as counter:
                built = await report.build_consolidated_report(
                    db, project_suites={p: ("Alpha", " ALPHA ", "Beta"), q: (), hidden: ()},
                    sections_by_project={p: report.SUPPORTED_SECTIONS, q: report.SUPPORTED_SECTIONS, hidden: {"ai"}},
                    days=7, as_of=END,
                )
            assert len(counter.statements) == 1
        assert (built.start, built.end) == (START, END)
        assert len(built.projects) == 2
        first, second = built.projects
        assert first.selected_suites == ("Alpha", "Beta")
        assert first.runs == 3 and first.counts == report.Counts(7, 4, 1, 1, 1)
        assert first.suite_count == 2 and {s.name.lower(): s.counts.total for s in first.suites} == {"alpha": 4, "beta": 3}
        assert second.runs == 1 and second.counts == report.Counts(10, 9, 1)
        assert {s.name: s.counts.total for s in second.suites} == {"Alpha": 7, "Other": 3}
        _, html, text = report.render_consolidated_email(built)
        for body in (html, text):
            assert "13 of 16 evaluated executions passed." in body and "81.2%" in body
            assert "Private suite" not in body and "410" not in body


async def test_sql_caps_detail_without_affecting_totals_and_no_matching_suite_stays_empty():
    async with defect_world() as w:
        async with w.sessions.begin() as db:
            pid, empty = await w.project(db), await w.project(db)
            run = Run(id=uuid4(), project_id=pid, build_number=uuid4().hex, primary_suite_name="common",
                      start_time=START, total_tests=30, passed_tests=28, failed_tests=2)
            db.add(run)
            await db.flush()
            for n in range(30):
                await w.case(db, run.id, suite_name=f"Suite {n:02}", status="FAILED" if n >= 28 else "PASSED")
        async with w.sessions() as db:
            built = await report.build_consolidated_report(db, project_suites={pid: (), empty: ("No match",)},
                                                          sections_by_project={pid: report.SUPPORTED_SECTIONS,
                                                                               empty: report.SUPPORTED_SECTIONS},
                                                          days=7, as_of=END)
            with pytest.raises(report.ConsolidatedProjectUnavailable):
                await report.build_consolidated_report(db, project_suites={w.D: ()}, sections_by_project={w.D: {"results"}},
                                                       days=7, as_of=END)
        first, second = built.projects
        assert first.counts == report.Counts(30, 28, 2)
        assert len(first.suites) == report.MAX_SUITE_ROWS and first.suite_count == 30
        assert [s.name for s in first.suites[:2]] == ["Suite 28", "Suite 29"]
        assert second.counts == report.Counts() and second.runs == 0 and second.suite_count == 0
