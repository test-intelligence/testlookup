"""One recipient's project and suite report, on a single UTC window."""
from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any

from sqlalchemy import String, and_, case, distinct, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pass_rate import canonical_pass_rate, executed_count
from app.models.postgres import Project, TestCase, TestRun
from app.services.analytics_scope import (
    effective_suite_clause, effective_suite_expr, parse_days, parse_suite_names, suite_label_clause,
)

SUPPORTED_SECTIONS = frozenset({"project", "run", "results", "suites"})
MAX_PROJECTS = 10
MAX_SUITE_ROWS = 6
_STATUSES = ("passed", "failed", "broken", "skipped")
_COUNTERS = ("total", *_STATUSES)


class ConsolidatedProjectUnavailable(ValueError):
    """A selected project was archived or removed during preparation."""


@dataclass(frozen=True)
class Counts:
    total: int = 0
    passed: int = 0
    failed: int = 0
    broken: int = 0
    skipped: int = 0

    @property
    def evaluated(self) -> int:
        return executed_count(self.passed, self.failed, self.broken)

    @property
    def rate(self) -> float | None:
        return canonical_pass_rate(self.passed, self.failed, self.broken) if self.evaluated else None


@dataclass(frozen=True)
class SuiteSummary:
    name: str
    counts: Counts


@dataclass(frozen=True)
class ProjectSummary:
    name: str | None
    selected_suites: tuple[str, ...]
    runs: int | None
    counts: Counts | None
    suites: tuple[SuiteSummary, ...]
    suite_count: int | None


@dataclass(frozen=True)
class ConsolidatedReport:
    start: datetime
    end: datetime
    projects: tuple[ProjectSummary, ...]


def reporting_window(days: int, as_of: datetime | None = None) -> tuple[datetime, datetime]:
    days = parse_days(days, max_days=90)
    end = as_of if as_of is not None else datetime.now(timezone.utc)
    if end.tzinfo is None:
        raise ValueError("A reporting cutoff must include its time zone.")
    end = end.astimezone(timezone.utc)
    return end.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1), end


def project_summary(
    *, name: str, selected_suites: tuple[str, ...], runs: int, counts: Counts, suites: tuple[SuiteSummary, ...],
    suite_count: int, sections: Collection[str],
) -> ProjectSummary | None:
    """Drop all disabled data before this project can contribute to the combined report."""
    if selected_suites and "suites" not in sections:
        raise ValueError("Suite selection requires the suite breakdown section.")
    if not SUPPORTED_SECTIONS.intersection(sections):
        return None
    ranked = sorted(suites, key=lambda s: (-(s.counts.failed + s.counts.broken), -s.counts.total, s.name))
    return ProjectSummary(
        name if "project" in sections else None, selected_suites, runs if "run" in sections else None,
        counts if "results" in sections else None, tuple(ranked[:MAX_SUITE_ROWS]) if "suites" in sections else (),
        suite_count if "suites" in sections else None,
    )


def _suite_source(filters: Mapping[uuid.UUID, tuple[str, ...]], window: tuple[Any, ...]):
    """One row per (run, effective suite). A rowless run uses its primary suite once."""
    case_scopes, rowless_scopes = [], []
    for pid, names in filters.items():
        match_rows = match_label = TestRun.project_id == pid
        if names:
            rows, label = effective_suite_clause(names), suite_label_clause(TestRun.primary_suite_name, names)
            if rows is None or label is None:
                raise ValueError("A suite filter must include a nonblank name.")
            match_rows, match_label = and_(match_rows, rows), and_(match_label, label)
        case_scopes.append(match_rows)
        rowless_scopes.append(match_label)
    suite = effective_suite_expr()
    detailed = (
        select(TestRun.project_id, TestRun.id.label("run_id"), suite.label("suite"), func.count().label("total"),
               *(func.count().filter(TestCase.status == key.upper()).label(key) for key in _STATUSES))
        .join_from(TestRun, TestCase, TestCase.test_run_id == TestRun.id)
        .where(*window, or_(*case_scopes)).group_by(TestRun.project_id, TestRun.id, suite)
    )
    has_cases = select(TestCase.id).where(TestCase.test_run_id == TestRun.id).correlate(TestRun).exists()
    rowless = select(
        TestRun.project_id, TestRun.id, func.nullif(func.trim(TestRun.primary_suite_name), ""),
        *(getattr(TestRun, key + "_tests") for key in _COUNTERS),
    ).where(*window, or_(*rowless_scopes), ~has_cases)
    return union_all(detailed, rowless).cte("run_suite_counts")


def _metric_statement(scopes: dict[uuid.UUID, tuple[str, ...]], sections: Mapping[uuid.UUID, Collection[str]],
                      start: datetime, end: datetime):
    clock = func.coalesce(TestRun.start_time, TestRun.created_at)
    window = (clock >= start, clock < end)
    unfiltered = [pid for pid, names in scopes.items() if not names and {"results", "run"}.intersection(sections[pid])]
    by_suite = {pid: names for pid, names in scopes.items() if "suites" in sections[pid]}
    parts = []
    if unfiltered:
        # Run counters are already totals; joining case rows here multiplies them.
        parts.append(select(
            TestRun.project_id, literal("project").label("kind"), literal(None, String).label("suite"),
            func.count().label("runs"), literal(0).label("suite_count"),
            *(func.sum(getattr(TestRun, key + "_tests")).label(key) for key in _COUNTERS),
        ).where(TestRun.project_id.in_(unfiltered), *window).group_by(TestRun.project_id))
    if by_suite:
        source = _suite_source(by_suite, window)
        c = source.c
        filtered = [pid for pid, names in by_suite.items() if names and {"results", "run"}.intersection(sections[pid])]
        sums = [func.sum(c[key]).label(key) for key in _COUNTERS]
        if filtered:
            parts.append(select(
                c.project_id, literal("project").label("kind"), literal(None, String).label("suite"),
                func.count(distinct(c.run_id)).label("runs"), literal(0).label("suite_count"), *sums,
            ).where(c.project_id.in_(filtered)).group_by(c.project_id))

        grouped = select(c.project_id, func.min(c.suite).label("suite"), *sums).group_by(
            c.project_id, func.lower(c.suite),
        ).subquery()
        g = grouped.c
        order = ((g.failed + g.broken).desc(), g.total.desc(), g.suite.asc().nulls_last())
        ranked = select(grouped, func.row_number().over(partition_by=g.project_id, order_by=order).label("rank"),
                        func.count().over(partition_by=g.project_id).label("suite_count")).subquery()
        r = ranked.c
        parts.append(select(r.project_id, literal("suite").label("kind"), r.suite, literal(0).label("runs"),
                            r.suite_count, *(r[key] for key in _COUNTERS)).where(r.rank <= MAX_SUITE_ROWS))
    # UNION results have no order; re-sort the bounded suite rows during assembly.
    return union_all(*parts) if len(parts) > 1 else parts[0] if parts else None


async def build_consolidated_report(
    db: AsyncSession, *, project_suites: Mapping[uuid.UUID, Sequence[str]],
    sections_by_project: Mapping[uuid.UUID, Collection[str]], days: int, as_of: datetime | None = None,
) -> ConsolidatedReport:
    """Project policy is resolved by the caller for the specific mailbox, before any reads."""
    start, end = reporting_window(days, as_of)
    if len(project_suites) > MAX_PROJECTS:
        raise ValueError(f"Select at most {MAX_PROJECTS} projects.")
    scopes = {}
    for pid, selected in project_suites.items():
        sections = sections_by_project.get(pid, ())
        if selected and ("suites" not in sections or not all(isinstance(s, str) and s.strip() for s in selected)):
            raise ValueError("Suite filters require named suites and permission for the suite breakdown.")
        if SUPPORTED_SECTIONS.intersection(sections):
            # Collapse names under the same match rule as the SQL, preserving the first spelling.
            names = parse_suite_names(selected)
            distinct_names: dict[str, str] = {}
            for name in names:
                distinct_names.setdefault(name.strip().lower(), name)
            scopes[pid] = tuple(distinct_names.values())
    if not scopes:
        return ConsolidatedReport(start, end, ())
    named = [pid for pid in scopes if "project" in sections_by_project[pid]]
    visible_name = case((Project.id.in_(named), Project.name), else_=None).label("name")
    # Resolve active identity, metrics and suite ranks in the same SQL snapshot.
    # The outer join preserves an active project with no runs in this window.
    read = select(Project.id, visible_name).where(Project.id.in_(scopes), Project.is_active.is_(True))
    metrics = _metric_statement(scopes, sections_by_project, start, end)
    if metrics is not None:
        rows = metrics.subquery()
        read = read.add_columns(rows).outerjoin(rows, rows.c.project_id == Project.id)
    projects: dict[uuid.UUID, str | None] = {}
    totals: dict[uuid.UUID, Counts] = {}
    runs: dict[uuid.UUID, int] = {}
    suite_rows: dict[uuid.UUID, list[SuiteSummary]] = {}
    suite_counts: dict[uuid.UUID, int] = {}
    for row in (await db.execute(read)).mappings():
        pid = row["id"]
        projects[pid] = row["name"]
        if not row.get("kind"):
            continue
        counters = Counts(**{key: int(row[key] or 0) for key in _COUNTERS})
        if row["kind"] == "project":
            totals[pid], runs[pid] = counters, int(row["runs"])
        else:
            suite_counts[pid] = int(row["suite_count"])
            suite_rows.setdefault(pid, []).append(SuiteSummary(row["suite"] or "(Unassigned suite)", counters))
    if set(projects) != set(scopes):
        raise ConsolidatedProjectUnavailable("One or more selected projects are unavailable.")
    projected = []
    for pid, names in scopes.items():
        item = project_summary(name=projects[pid] or "", selected_suites=names, runs=runs.get(pid, 0),
                               counts=totals.get(pid, Counts()), suites=tuple(suite_rows.get(pid, [])),
                               suite_count=suite_counts.get(pid, 0), sections=sections_by_project[pid])
        if item is not None:
            projected.append(item)
    return ConsolidatedReport(start, end, tuple(projected))


def _label(value: str) -> str:
    text = " ".join(value.split())
    return text[:95] + "…" if len(text) > 96 else text


def _scope_label(project: ProjectSummary) -> str:
    if project.suite_count is None:
        return ""
    names = project.selected_suites
    if not names:
        return "All suites"
    shown = ", ".join(_label(name) for name in names[:4])
    if len(names) > 4:
        shown += f" and {len(names) - 4} more"
    return f"Selected suites · {shown}"


def _outcomes(counts: Counts) -> str:
    values = [f"{getattr(counts, key):,} {key}" for key in _STATUSES]
    unknown = counts.total - counts.evaluated - counts.skipped
    if unknown > 0:
        values.append(f"{unknown:,} unclassified")
    return " · ".join(values)


def _rate(counts: Counts) -> str:
    return f"{counts.rate:.1f}%" if counts.rate is not None else "Unmeasured"


def _project_count(n: int) -> str:
    return f"{n:,} project" + ("" if n == 1 else "s")


def render_consolidated_email(report: ConsolidatedReport) -> tuple[str, str, str]:
    """Render only projected data, with a neutral subject independent of the selected projects."""
    subject = "TestLookup · Consolidated test report"
    title = "Consolidated test report"
    h = escape
    html: list[str] = []
    text = [title]

    def heading(label: str) -> None:
        text.extend(("", label))
        html.append(f'<h2 style="margin:24px 0 8px;padding-top:14px;border-top:1px solid #d6e2e2;'
                    f'font-size:19px;line-height:1.3;color:#182b40;">{h(label)}</h2>')

    def paragraph(line: str) -> None:
        text.append(line)
        html.append(f'<p style="margin:4px 0 8px;color:#475c6b;font-size:14px;line-height:1.55;">{h(line)}</p>')

    if report.projects:
        window = f"{report.start:%d %b %Y, %H:%M} – {report.end:%d %b %Y, %H:%M} UTC"
        paragraph(window)
    contributing = [p.counts for p in report.projects if p.counts is not None]
    if contributing:
        counts = Counts(**{key: sum(getattr(c, key) for c in contributing) for key in _COUNTERS})
        heading("Combined results")
        rate = _rate(counts)
        basis = (f"{counts.passed:,} of {counts.evaluated:,} evaluated executions passed." if counts.evaluated
                 else "No executions were evaluated.")
        scope = f"{counts.total:,} total executions across {_project_count(len(contributing))} with result totals enabled."
        text.extend((f"Pass rate: {rate}", basis, scope, _outcomes(counts)))
        html.append(f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;">'
                    f'<tr><td bgcolor="#f1f7f6" style="padding:16px;border:1px solid #d6e2e2;color:#182b40;">'
                    f'<strong style="font-size:14px;">Pass rate</strong><br><strong style="font-size:36px;line-height:1.2;">'
                    f'{h(rate)}</strong><br>{h(basis)}<br>{h(scope)}</td></tr>'
                    f'<tr><td style="padding:12px 16px;border:1px solid #d6e2e2;">{h(_outcomes(counts))}</td></tr></table>')
        paragraph("Each test execution counts once. Passed, failed and broken executions form the pass-rate denominator.")
        if counts.evaluated:
            affected = sum(c.failed + c.broken > 0 for c in contributing)
            finding = (f"{affected} of {_project_count(len(contributing))} reported a failed or broken execution."
                       if affected else "The reported results contain no failed or broken executions.")
            heading("Report findings")
            paragraph(finding)
            impacting = [(p.counts.failed + p.counts.broken, p.name) for p in report.projects if p.counts is not None]
            largest = max(n for n, _ in impacting)
            leaders = [name for n, name in impacting if n == largest]
            if len(impacting) > 1 and largest and len(leaders) == 1 and leaders[0]:
                paragraph(f"{_label(leaders[0])} accounted for {largest:,} of {counts.failed + counts.broken:,} "
                          "failed or broken executions.")
    run_scopes = [p.runs for p in report.projects if p.runs is not None]
    if run_scopes:
        n = sum(run_scopes)
        paragraph(f"{n:,} matching {'run' if n == 1 else 'runs'} across {_project_count(len(run_scopes))} with run counts enabled.")
    for index, project in enumerate(report.projects, start=1):
        heading(_label(project.name) if project.name else f"Project scope {index}")
        if scope_label := _scope_label(project):
            paragraph(scope_label)
        if project.runs is not None:
            n = project.runs
            paragraph(f"{n:,} matching {'run' if n == 1 else 'runs'}")
        if project.counts is not None:
            c = project.counts
            paragraph(f"{c.total:,} executions · Pass rate: {_rate(c)}")
            paragraph(_outcomes(c))
        if project.suite_count is not None:
            if not project.suites:
                paragraph("No suite results in this reporting window.")
                continue
            text.append("Suite breakdown")
            html.append('<table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;table-layout:fixed;">'
                        '<tr><th width="35%" align="left" scope="col" style="padding:8px;color:#475c6b;font-size:13px;">Suite</th>'
                        '<th align="left" scope="col" style="padding:8px;color:#475c6b;font-size:13px;">Execution results</th></tr>')
            for suite in project.suites:
                name = _label(suite.name)
                c = suite.counts
                metric = f"{c.total:,} executions · Pass rate: {_rate(c)}"
                detail = _outcomes(c)
                text.append(f"- {name} — {metric} · {detail}")
                html.append(f'<tr><th scope="row" align="left" valign="top" style="padding:8px;border-top:1px solid #d6e2e2;'
                            f'overflow-wrap:anywhere;word-break:break-word;font-size:14px;">{h(name)}</th>'
                            f'<td style="padding:8px;border-top:1px solid #d6e2e2;font-size:13px;">{h(metric)}<br>{h(detail)}</td></tr>')
            html.append("</table>")
            if project.suite_count > len(project.suites):
                paragraph(f"Showing {len(project.suites)} of {project.suite_count:,} suites, ordered by failed and broken executions.")
            elif project.counts is not None and sum(s.counts.total for s in project.suites) != project.counts.total:
                paragraph("The available suite detail differs from the totals recorded on the test runs.")
    if not report.projects:
        paragraph("No report sections are enabled for this email.")
    body = "".join(html)
    document = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Consolidated test report</title></head><body style="margin:0;background:#f0f4f4;color:#182b40;'
        'font:15px/1.5 Arial,Helvetica,sans-serif;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0">'
        '<tr><td align="center" style="padding:16px 6px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="max-width:680px;background:#fff;border:1px solid #d6e2e2;border-top:4px solid #09685f;">'
        '<tr><td align="left" style="padding:22px 18px;overflow-wrap:anywhere;word-wrap:break-word;">'
        '<p style="margin:0 0 12px;color:#09685f;font-weight:bold;">TestLookup</p>'
        '<h1 style="margin:0;font:700 30px/1.2 Georgia,serif;color:#182b40;">Consolidated test report</h1>'
        + body + '</td></tr></table></td></tr></table></body></html>'
    )
    return subject, document, "\n".join(text)
