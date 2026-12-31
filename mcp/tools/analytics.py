"""Tools: get_flaky_tests, get_failure_categories, get_top_failing_tests,
get_coverage_report, get_defects, get_ai_analysis_summary, get_chart_data,
get_execution_metrics.

The leaderboard tools answer project-wide. ``get_chart_data`` (VIZ-211) is the
one that takes a release and a suite: it reads ``/api/v1/analytics/chart-data``
with the REST parameter names, so an agent, the CLI and the UI's charts get the
same series for the same scope. ``get_execution_metrics`` (EXEC-06) does the
same for execution time: ``/api/v1/analytics/execution-metrics``, the endpoint
the UI's Trends > Execution time and ``testlookup analytics execution`` read.
"""

from __future__ import annotations

from typing import Any, Optional

import httpx

import client as api  # type: ignore[import]
from tools.metrics import DEFAULT_WINDOW_DAYS  # type: ignore[import]
from tools.runs import FINGERPRINT_USE, fingerprint_text  # type: ignore[import]
from release_resolver import UnresolvedName, resolve_project, resolve_releases, unresolved_payload  # type: ignore[import]
import execution_format  # type: ignore[import]
import untrusted  # type: ignore[import]

_CATEGORY_ICON = {
    "PRODUCT_BUG": "🐛",
    "INFRASTRUCTURE": "🔧",
    "TEST_DATA": "📦",
    "AUTOMATION_DEFECT": "🤖",
    "FLAKY": "🎲",
    "UNKNOWN": "❓",
}

# The backend's defect statuses (``defect_status.DEFECT_STATUSES``). It has no
# DUPLICATE or WONTFIX: a filter on either always matched nothing (TL-QA-16).
_RESOLUTION_ICON = {
    "OPEN": "🔴",
    "IN_PROGRESS": "🟡",
    "RESOLVED": "✅",
    "INVALID": "🚫",
}


def _number(value: Any) -> Optional[float]:
    """A measured figure, or ``None`` when the API sent ``null`` (nothing to measure)."""
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _rate_cell(value: Any, digits: int = 1) -> str:
    """A 10-step bar and the rate; ``not measured`` for ``null``, never an empty bar at 0%."""
    rate = _number(value)
    if rate is None:
        return "not measured"
    filled = max(0, min(10, int(rate / 10)))
    return f"`{'█' * filled}{'░' * (10 - filled)}` {rate:.{digits}f}%"


def _safe_link(url: Any) -> bool:
    """Whether a stored ticket URL can sit in a markdown link: http(s), one token, no closing bracket."""
    return (
        isinstance(url, str)
        and url.startswith(("https://", "http://"))
        and not any(ch in url for ch in " \t\r\n()<>`")
    )


def _pass_rate_text(value: Any) -> str:
    rate = _number(value)
    return "not measured" if rate is None else f"{rate:.1f}%"

#: The ``metric`` values chart-data accepts (``chart_data_service.METRICS``).
#: This job cannot import the backend, so the backend's wire-contract test
#: holds the two lists together.
CHART_METRICS: tuple[str, ...] = (
    "broken",
    "duration_p50",
    "duration_p95",
    "duration_total",
    "executions",
    "failed",
    "failure_rate",
    "failures",
    "flaky_tests",
    "pass_rate",
    "passed",
    "retried_tests",
    "run_count",
    "skipped",
    "unique_tests",
    "unknown",
    "wall_clock_p50",
    "wall_clock_p95",
    "wall_clock_total",
)

#: The ``group_by`` values chart-data accepts (``chart_data_service.DIMENSIONS``).
CHART_DIMENSIONS: tuple[str, ...] = (
    "branch",
    "day",
    "environment",
    "failure_category",
    "ingestion_source",
    "project",
    "release",
    "status",
    "suite",
    "test",
    "week",
)


def _analytics_error(exc: Exception) -> dict[str, Any]:
    """``api.error_payload`` plus the fields of the analytics error contract.

    An analytics route refuses with ``code`` (the C1 rule id), ``param`` and
    ``allowed`` beside ``detail`` (VIZ-210), and those are what let an agent
    correct its own call: ``window_days_range`` with ``{"min": 1, "max": 365}``
    says what to send instead. The shared helper keeps only ``detail``, and
    every write tool's result shape rests on it, so the extra keys are added
    here rather than there. A 429 also carries ``retry_after`` in seconds.
    """
    payload = api.error_payload(exc)
    if not isinstance(exc, httpx.HTTPStatusError):
        return payload
    try:
        body = exc.response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        for key in ("code", "param", "allowed"):
            if key in body:
                payload[key] = body[key]
    retry_after = exc.response.headers.get("Retry-After")
    if retry_after:
        payload["retry_after"] = retry_after
    return payload


def register(mcp) -> None:  # noqa: ANN001

    @mcp.tool()
    async def get_flaky_tests(
        project_id: str,
        days: int = DEFAULT_WINDOW_DAYS,
        limit: int = 20,
    ) -> str:
        """
        Return the flakiness leaderboard — tests that alternate between passing and
        failing (5–95% failure rate) sorted by failure rate descending, then the
        tests a person flagged as flaky (no measured rate). Each row carries the
        test's fingerprint, the id the quarantine and feedback tools take.
        High values indicate tests that need stabilisation, not necessarily real bugs.

        Args:
            project_id: Project id or exact project name.
            days: Analysis window in days (1-365, default 30).
            limit: Maximum number of tests to return (1-100, default 20).
        
        Scope: this answers for the WHOLE PROJECT over the time window. The web
        UI can narrow the same data to a single release; this tool cannot, so
        a number here and a number on a release-filtered dashboard are answering
        different questions and will legitimately differ. For a release- or
        suite-scoped number, use `get_chart_data`, which takes `release_id` and
        `suite_name` and reads the endpoint the UI's charts read.
        """
        data = await api.get(
            api.path("/api/v1/analytics/flaky-tests"),
            params={"project_id": project_id, "days": days, "limit": limit},
        )

        items = data.get("items", [])
        if not items:
            return f"No flaky tests detected in the last {days} days. 🎉"

        # TL-QA-13: the API's ``total`` is the count; the page is cut at ``limit``.
        total = data.get("total")
        total = total if isinstance(total, int) and total >= len(items) else len(items)
        found = f"{total} found" if total == len(items) else f"showing {len(items)} of {total}"
        lines = [
            f"## 🎲 Flaky Tests — Last {days} Days ({found})\n",
            f"| # | Test Name | Suite | Fingerprint | Failure Rate | Runs | Fails | Last Seen |",
            f"|---|-----------|-------|-------------|-------------|------|-------|-----------|",
        ]
        manual = False
        for i, t in enumerate(items, 1):
            if t.get("source") == "manual":
                # A person's flag, not a measurement: the API's 100 is a placeholder.
                manual = True
                rate_cell = "flagged by a person†"
            else:
                rate_cell = _rate_cell(t.get("failure_rate_pct"), digits=0)
            lines.append(
                f"| {i} | {untrusted.inline(t.get('test_name'), limit=80)} "
                f"| {untrusted.inline(t.get('suite_name'), limit=40)} "
                f"| `{untrusted.short(t.get('test_fingerprint'), limit=64)}` "
                f"| {rate_cell} "
                f"| {t.get('total_runs', 0)} "
                f"| {t.get('fail_count', 0)} "
                f"| {(t.get('last_seen') or 'N/A')[:10]} |"
            )
        if manual:
            lines.append("\n*† Marked flaky in triage; no failure rate was measured for it in this window.*")
        if total > len(items):
            lines.append(f"\n*{total - len(items)} more not shown; raise `limit` (max 100).*")

        return "\n".join(untrusted.with_notice(lines))

    @mcp.tool()
    async def get_failure_categories(project_id: str, days: int = DEFAULT_WINDOW_DAYS) -> str:
        """
        Get the distribution of test failures by root cause category
        (PRODUCT_BUG, INFRASTRUCTURE, TEST_DATA, AUTOMATION_DEFECT, FLAKY, UNKNOWN).
        Helps distinguish real bugs from automation debt and infra noise.

        Args:
            project_id: Project id or exact project name.
            days: Analysis window in days (1-365, default 30).
        
        Scope: this answers for the WHOLE PROJECT over the time window. The web
        UI can narrow the same data to a single release; this tool cannot, so
        a number here and a number on a release-filtered dashboard are answering
        different questions and will legitimately differ. For a release- or
        suite-scoped number, use `get_chart_data`, which takes `release_id` and
        `suite_name` and reads the endpoint the UI's charts read.
        """
        data = await api.get(
            api.path("/api/v1/analytics/failure-categories"),
            params={"project_id": project_id, "days": days},
        )

        items = data.get("items", [])
        if not items:
            return "No failure data available for this period."

        # TL-QA-19: the API sends one row per (category, kind); a category is one line here.
        by_category: dict[str, int] = {}
        for item in items:
            cat = str(item.get("category") or "UNKNOWN")
            by_category[cat] = by_category.get(cat, 0) + int(_number(item.get("count")) or 0)
        total = sum(by_category.values())
        lines = [f"## Failure Category Distribution — Last {days} Days\n"]

        for cat, count in sorted(by_category.items(), key=lambda pair: (-pair[1], pair[0])):
            pct = (count / total * 100) if total else 0
            bar = "█" * int(pct / 5) + "░" * (20 - int(pct / 5))
            icon = _CATEGORY_ICON.get(cat, "❓")
            lines.append(f"{icon} **{untrusted.short(cat)}**: {count} ({pct:.1f}%)  `{bar}`")

        lines += [
            "",
            f"**Total failures categorised:** {total}",
            "",
            "**Legend:**",
            "🐛 PRODUCT_BUG — Defects in application code",
            "🔧 INFRASTRUCTURE — Pod crashes, OOM, network timeouts",
            "📦 TEST_DATA — Missing fixtures, stale test data",
            "🤖 AUTOMATION_DEFECT — Test code issues (fragile selectors, bad waits)",
            "🎲 FLAKY — Non-deterministic failures",
            "❓ UNKNOWN — Not yet triaged by AI",
        ]
        return "\n".join(untrusted.with_notice(lines))

    @mcp.tool()
    async def get_top_failing_tests(
        project_id: str,
        days: int = DEFAULT_WINDOW_DAYS,
        limit: int = 15,
    ) -> str:
        """
        Return tests with the highest raw failure count in a period.
        Unlike flaky tests, these fail consistently — likely real product bugs.
        Each row has the test's fingerprint: the id `propose_quarantine`,
        `correct_classification`, `record_fix_outcome` and `create_defect` take.

        Args:
            project_id: Project id or exact project name.
            days: Analysis window in days (1-365, default 30).
            limit: Maximum tests to return (1-50, default 15).
        
        Scope: this answers for the WHOLE PROJECT over the time window. The web
        UI can narrow the same data to a single release; this tool cannot, so
        a number here and a number on a release-filtered dashboard are answering
        different questions and will legitimately differ. For a release- or
        suite-scoped number, use `get_chart_data`, which takes `release_id` and
        `suite_name` and reads the endpoint the UI's charts read.
        """
        data = await api.get(
            api.path("/api/v1/analytics/top-failing"),
            params={"project_id": project_id, "days": days, "limit": limit},
        )

        items = data.get("items", [])
        if not items:
            return f"No consistently failing tests in the last {days} days."

        lines = [
            f"## Top Failing Tests — Last {days} Days\n",
            f"| # | Test Name | Suite | Category | Failures | Last Failed | Fingerprint |",
            f"|---|-----------|-------|----------|----------|-------------|-------------|",
        ]
        for i, t in enumerate(items, 1):
            cat = t.get("failure_category") or "UNKNOWN"
            icon = _CATEGORY_ICON.get(cat, "❓")
            lines.append(
                f"| {i} | {untrusted.inline(t.get('test_name'), limit=80)} "
                f"| {untrusted.inline(t.get('suite_name'), limit=40)} "
                f"| {icon} {untrusted.short(cat)} "
                f"| {t.get('fail_count', 0)} "
                f"| {(t.get('last_failed') or 'N/A')[:10]} "
                f"| {fingerprint_text(t) or 'not sent'} |"
            )
        lines += ["", f"*Fingerprint: {FINGERPRINT_USE}.*"]

        return "\n".join(untrusted.with_notice(lines))

    @mcp.tool()
    async def get_coverage_report(project_id: str, days: int = DEFAULT_WINDOW_DAYS) -> str:
        """
        Get test suite coverage: how many unique tests ran in each suite,
        per-suite pass rates, and overall execution statistics.

        Args:
            project_id: Project id or exact project name.
            days: Analysis window in days (1-365, default 30).
        
        Scope: this answers for the WHOLE PROJECT over the time window. The web
        UI can narrow the same data to a single release; this tool cannot, so
        a number here and a number on a release-filtered dashboard are answering
        different questions and will legitimately differ. For a release- or
        suite-scoped number, use `get_chart_data`, which takes `release_id` and
        `suite_name` and reads the endpoint the UI's charts read.
        """
        data = await api.get(
            api.path("/api/v1/analytics/coverage"),
            params={"project_id": project_id, "days": days},
        )

        summary = data.get("summary", {})
        suites = data.get("suites", [])

        lines = [
            f"## Coverage Report — Last {days} Days",
            "",
            "### Summary",
            f"- **Unique Tests:** {summary.get('unique_tests', 0)}",
            f"- **Suite Count:** {summary.get('suite_count', 0)}",
            f"- **Total Executions:** {summary.get('total_executions', 0)}",
            f"- **Avg Pass Rate:** {_pass_rate_text(summary.get('avg_pass_rate'))}",
            f"- **Days with Runs:** {summary.get('days_with_runs', 0)} / {days}",
            "",
            "### Per-Suite Breakdown",
            f"| Suite | Tests | ✅ Pass | ❌ Fail | ⏭ Skip | Pass Rate |",
            f"|-------|-------|--------|--------|--------|-----------|",
        ]

        # TL-QA-12: a suite of skipped tests has a null rate. Worst first, unmeasured last.
        def worst_first(suite: dict) -> tuple:
            rate = _number(suite.get("pass_rate"))
            return (rate is None, rate or 0.0, str(suite.get("suite_name") or ""))

        for s in sorted(suites, key=worst_first):
            lines.append(
                f"| {untrusted.inline(s.get('suite_name'), limit=60)} "
                f"| {s.get('unique_tests', 0)} "
                f"| {s.get('passed', 0)} "
                f"| {s.get('failed', 0)} "
                f"| {s.get('skipped', 0)} "
                f"| {_rate_cell(s.get('pass_rate'))} |"
            )

        suite_count = _number(summary.get("suite_count"))
        if suite_count is not None and suite_count > len(suites):
            lines.append(f"\n*{len(suites)} of {int(suite_count)} suites shown; the list is capped.*")

        return "\n".join(untrusted.with_notice(lines))

    @mcp.tool()
    async def get_defects(
        project_id: str,
        resolution_status: Optional[str] = None,
        page: int = 1,
        size: int = 20,
    ) -> str:
        """
        List defects linked to test failures, optionally filtered by resolution status.
        Each defect is linked to a Jira ticket and a specific test case.

        Args:
            project_id: Project id or exact project name.
            resolution_status: Filter by OPEN, IN_PROGRESS, RESOLVED or INVALID, or
                ACTIVE for every live defect (OPEN and IN_PROGRESS, the ones
                that block a release gate).
            page: Page number.
            size: Results per page.
        """
        data = await api.get(
            api.path("/api/v1/analytics/defects"),
            params={
                "project_id": project_id,
                "resolution_status": resolution_status,
                "page": page,
                "size": size,
            },
        )

        items = data.get("items", [])
        total = data.get("total", 0)
        pages = data.get("pages", 1)

        if not items:
            return "No defects found with the given filters."

        lines = [
            f"## Defects — Page {page}/{pages} ({total} total)\n",
            f"| Jira | Test | Category | Resolution | Confidence | Created |",
            f"|------|------|----------|------------|------------|---------|",
        ]
        for d in items:
            cat = d.get("failure_category") or "UNKNOWN"
            res = d.get("resolution_status") or "OPEN"
            res_icon = _RESOLUTION_ICON.get(res, "❓")
            jira_id = untrusted.short(d.get("jira_ticket_id"))
            jira_url = d.get("jira_ticket_url")
            jira_cell = f"[{jira_id}]({jira_url})" if _safe_link(jira_url) and untrusted.OPEN not in jira_id else jira_id
            conf = d.get("ai_confidence_score")
            conf_str = f"{conf}%" if conf is not None else "N/A"
            lines.append(
                f"| {jira_cell} "
                f"| {untrusted.inline(d.get('test_name'), limit=80)} "
                f"| {_CATEGORY_ICON.get(cat, '❓')} {untrusted.short(cat)} "
                f"| {res_icon} {untrusted.short(res)} "
                f"| {conf_str} "
                f"| {(d.get('created_at') or 'N/A')[:10]} |"
            )

        return "\n".join(untrusted.with_notice(lines))

    @mcp.tool()
    async def get_ai_analysis_summary(project_id: str, days: int = DEFAULT_WINDOW_DAYS) -> str:
        """
        Get statistics on AI triage coverage: how many failures were auto-analysed,
        confidence distribution, and how many require human review.

        Args:
            project_id: Project id or exact project name.
            days: Analysis window in days (1-365, default 30).
        """
        data = await api.get(
            api.path("/api/v1/analytics/ai-summary"),
            params={"project_id": project_id, "days": days},
        )

        total = data.get("total_analysed", 0)
        high = data.get("high_confidence", 0)
        needs_review = data.get("needs_review", 0)
        # TL-QA-11: the average over no analyses is null, not 0.
        avg_conf = _number(data.get("avg_confidence"))
        avg_text = "n/a" if avg_conf is None else f"{avg_conf:.0f}%"

        auto_rate = (high / total * 100) if total else 0
        review_rate = (needs_review / total * 100) if total else 0

        lines = [
            f"## AI Triage Summary — Last {days} Days",
            "",
            f"| Metric | Value |",
            f"|--------|-------|",
            f"| Total Failures Analysed | **{total}** |",
            f"| High-Confidence Results (≥threshold) | {high} ({auto_rate:.0f}%) |",
            f"| Requires Human Review | {needs_review} ({review_rate:.0f}%) |",
            f"| Avg Confidence Score | **{avg_text}** |",
            f"| 🎲 Flaky Tests Detected | {data.get('flaky_detected', 0)} |",
            f"| 🔥 Backend Errors Found | {data.get('backend_errors', 0)} |",
            f"| 🔧 Pod Issues Found | {data.get('pod_issues', 0)} |",
        ]

        if total == 0:
            lines.append("\n*No AI analyses recorded yet. Use `trigger_ai_analysis` on failing tests.*")

        return "\n".join(untrusted.with_notice(lines))

    @mcp.tool()
    async def get_chart_data(
        group_by: list[str],
        metric: str = "executions",
        project_id: Optional[str] = None,
        release_id: Optional[list[str]] = None,
        suite_name: Optional[list[str]] = None,
        days: int = DEFAULT_WINDOW_DAYS,
        top_n: Optional[int] = None,
        facet_dimension: Optional[str] = None,
        facet_value: Optional[str] = None,
    ) -> dict:
        """
        Return one metric grouped by one or two dimensions: the same series the
        REST API (GET /api/v1/analytics/chart-data) and the web UI's charts
        draw, returned verbatim with its `meta` envelope.

        This tool is release- and suite-scoped: pass `release_id` and/or
        `suite_name` to narrow it exactly as a release-filtered dashboard
        does. Without `project_id` it is project-wide over every project you
        can read. Any release or project you cannot read refuses the whole
        request with 403; there are never partial results.

        Args:
            group_by: 1-2 dimensions, the time dimension first, e.g. ["day"]
                or ["day", "suite"] (the second keys the series). One of:
                branch, day, environment, failure_category, ingestion_source,
                project, release, status, suite, test, week.
            metric: What to measure (default executions). One of: broken,
                duration_p50, duration_p95, duration_total, executions, failed,
                failure_rate, failures, flaky_tests, pass_rate, passed,
                retried_tests, run_count, skipped, unique_tests, unknown,
                wall_clock_p50, wall_clock_p95, wall_clock_total.
                The three wall_clock_* metrics are how long whole RUNS took
                on the clock (ms; a run that did not report one is left out,
                never counted as 0). They are run-level only, not per suite:
                group_by suite, status, failure_category or test, or any
                suite_name, is refused with 422 run_only_metric. For a
                suite's wall clock use get_execution_metrics.
            project_id: Project id or exact project name. Omit for every
                project you can read.
            release_id: Release ids or names (exact name, else exact version,
                case-insensitive), or "unattributed" for runs no release claims
                (OR, at most 20). A name that matches several releases is an
                error listing them with their ids: never a guess.
            suite_name: Suite names, matched case-insensitively (OR, at most 50).
            days: Window in days ending today, UTC (1-365, default 30).
            top_n: Keep the N largest keys and merge the rest into "other".
                Required for group_by test outside a single suite.
            facet_dimension: With facet_value, draw one panel of a small
                multiple: count only the executions whose value of this
                dimension is facet_value. One of: branch, environment,
                status, failure_category, ingestion_source. run_count with
                status or failure_category is refused (422
                facet_metric_grain); a wall_clock_* metric with either is
                run_only_metric.
            facet_value: The panel's key as the chart buckets it (a branch, an
                environment or failure category lower-cased, a status of
                passed / failed / broken / skipped / unknown). Sent with
                facet_dimension (one without the other is 422 facet_pair);
                meta.definitions.facet states the panel.

        Reading it: every point has `y` and `n` (the sample behind it). A
        `y` of null with `measured: false` means no data, never 0. Rates are
        percentages (0-100) and durations are milliseconds. `meta.scope` is
        what the server applied, `meta.totals` how much the filters kept and
        `meta.definitions` what the numbers mean.

        Size: 365 days by eight series is about 200 KB, over the server's
        limit, and then `series` is left out whole (`cut_to_fit` says so).
        For a long window, group by `week` or pass `top_n`.

        Errors come back as {ok: false, status_code, detail} plus `code`,
        `param` and `allowed` from the server (a 422 names the parameter and
        what it accepts), and `retry_after` on a 429 (120 requests a minute).
        """
        try:
            project_id = await resolve_project(project_id)
            release_id = await resolve_releases(release_id, project_id)
        except UnresolvedName as exc:
            return unresolved_payload(exc)
        except Exception as exc:
            return _analytics_error(exc)
        params = {
            "metric": metric,
            "group_by": group_by,
            "project_id": project_id,
            "release_id": release_id,
            "suite_name": suite_name,
            "days": days,
            "top_n": top_n,
            "facet_dimension": facet_dimension,
            "facet_value": facet_value,
        }
        try:
            return await api.get(api.path("/api/v1/analytics/chart-data"), params=params)
        except Exception as exc:
            return _analytics_error(exc)

    @mcp.tool()
    async def get_execution_metrics(
        project_id: str,
        days: int = DEFAULT_WINDOW_DAYS,
        suite_name: Optional[list[str]] = None,
        release_id: Optional[list[str]] = None,
        branch: Optional[str] = None,
        top: Optional[int] = None,
    ) -> dict:
        """
        How long a project's test runs and suites take, and what got slower:
        wall clock (how long runs took on the clock) and test time (the sum of
        test durations) per suite as p50/p95 for this window against the
        previous window of the same length, suites whose recent runs got
        slower (median of the last 5 runs vs the 20 before, same branch),
        tests slower than their duration baseline, the slowest tests by p95,
        and a histogram of test durations. Use it for "how long does the
        checkout suite take?" or "what got slower this week?" (pass
        suite_name=["checkout"]). Read-only.

        Returns {ok, summary, metrics}: `summary` is compact markdown,
        `metrics` the REST body of GET /api/v1/analytics/execution-metrics
        verbatim (with `meta`). Reading it: a null figure means the test
        reports did not carry it -- "not reported", NEVER 0 (JUnit reports
        have no timestamps, so their suites have a test time but no wall
        clock). A block with `measured: false` says why in `reason` ("not
        enough history (7 of 15)"); do not read it as "nothing got slower".
        Durations are milliseconds, `*_change_pct` percent. A project you
        cannot read answers the empty shape (measured: false), never its data.
        For one run's breakdown use `get_run_timing`.

        Args:
            project_id: Project id or exact project name (required: one project).
            days: Window in days ending now, UTC (1-365, default 30).
            suite_name: Suite names, matched case-insensitively (OR, at most
                50). Narrows every block to those suites.
            release_id: Release ids or exact names / versions, or "unattributed" (OR, at most 20).
            branch: Only runs of this branch (exact). Omit for every branch.
            top: Rows in each regressions list and the slowest tests (1-100,
                default 20).

        Errors come back as {ok: false, status_code, detail} plus `code`,
        `param` and `allowed` from the server (a 422 names the parameter and
        what it accepts), and `retry_after` on a 429.
        """
        params = {
            "project_id": project_id,
            "days": days,
            "suite_name": suite_name,
            "release_id": release_id,
            "branch": branch,
            "top": top,
        }
        try:
            body = await api.get(api.path("/api/v1/analytics/execution-metrics"), params=params)
        except Exception as exc:
            return _analytics_error(exc)
        if not isinstance(body, dict):
            return {"ok": False, "error": "unexpected response from the execution-metrics endpoint"}
        return {
            "ok": True,
            "summary": execution_format.execution_metrics_markdown(body),
            "metrics": body,
        }
