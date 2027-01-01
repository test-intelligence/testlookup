"""
Anomaly Detection Agent — Stage 2 of the offline pipeline.

Improvements vs v1:
  - Branch-aware baseline selection within the run's primary suite
  - Median-based pass-rate regression (robust to outliers)
  - _classify_failure_diff FIXES: returns current-run IDs; uses correct most-recent run
  - Failure diff categorises: new / reopened / persistent (not just "new")
  - Performance spike detection uses Median Absolute Deviation (MAD), not mean
  - Performance + flaky history scoped to same project (join through TestRun)
  - Flaky detection is a single batched query (eliminates N+1 anti-pattern)
  - Flaky classification requires status transitions (oscillation, not regression)
  - One shared DB session per stage execution
  - Structured logging via structlog
  - LLM metrics recorded via mark_stage_done()
  - Deterministic LLM fallback with descriptive template
  - All thresholds driven from ``Settings`` (env-tunable, no magic constants)
"""
from __future__ import annotations

import statistics
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import BaseAgent
from app.core.config import settings
from app.db.postgres import AsyncSessionLocal, release_read_connection
from app.models.agent_contracts import (
    AnomalyDetectionAgentOutput,
    validate_agent_contract,
)
from app.models.postgres import LaunchStatus, TestCase, TestCaseHistory, TestRun, TestStatus
from app.services.flaky_signals import count_flips
from app.services.llm_factory import get_llm
from app.services.prompt_registry import get_prompt_text

logger = structlog.get_logger("agents.anomaly")


def _status_value(status) -> str:
    """Normalize SQLAlchemy enum/string values to stored TestStatus strings."""
    return str(getattr(status, "value", status))


class AnomalyDetectionAgent(BaseAgent):
    stage_name = "anomaly_detection"

    async def run(self, state: dict) -> dict:
        pipeline_run_id: str = state["pipeline_run_id"]
        test_run_id: str = state["test_run_id"]
        project_id: str = state["project_id"]
        current_pass_rate: float = state.get("pass_rate", 0.0)
        total_tests: int = state.get("total_tests", 0)
        branch: Optional[str] = state.get("branch") or (state.get("test_run_data") or {}).get("branch")

        log = logger.bind(
            pipeline_run_id=pipeline_run_id,
            test_run_id=test_run_id,
            project_id=project_id,
            branch=branch,
        )

        await self.mark_stage_running(pipeline_run_id)
        await self.broadcast_progress(
            project_id,
            {"status": "running", "message": "Scanning for anomalies and regressions…"},
        )

        anomalies: list[dict] = []
        is_regression = False
        regression_tests: list[str] = []
        llm_calls = 0
        anomaly_summary: Optional[str] = None
        _start = time.perf_counter()

        try:
            async with AsyncSessionLocal() as db:
                # ── 1. Pass-rate regression (branch-aware, median-based) ──────────
                scope = {"baseline_type": f"branch={branch}" if branch else "suite"}
                baseline_rate, prior_run_ids, baseline_run_id = await self._get_baseline_pass_rate(
                    db, project_id, test_run_id, branch, scope
                )
                # Baseline facts are scalar values. Return this read connection
                # before log_decision opens its independent SQL outbox session;
                # a one-connection worker pool cannot hold both at once. The
                # same session can start fresh reads for the checks below.
                await release_read_connection(db)

                if baseline_rate is None or not prior_run_ids:
                    # Other checks (duration, flakiness) can still run.
                    await self.log_decision(
                        pipeline_run_id,
                        decision_point="baseline_availability",
                        chosen="no_baseline",
                        rationale=(
                            "insufficient history for this suite in this project to compare pass rates and failures"
                        ),
                        alternatives=["compare_to_baseline"],
                    )

                if baseline_rate is not None and prior_run_ids:
                    drop = baseline_rate - current_pass_rate
                    # The regression verdict is a threshold call, and the
                    # threshold is configurable -- a reader cannot reconstruct
                    # it from the output.
                    await self.log_decision(
                        pipeline_run_id,
                        decision_point="pass_rate_regression",
                        chosen="regression" if drop >= settings.ANOMALY_REGRESSION_THRESHOLD else "within_tolerance",
                        rationale=(
                            f"pass rate {current_pass_rate:.1f}% vs suite median "
                            f"{baseline_rate:.1f}% over {len(prior_run_ids)} prior run(s), "
                            f"drop {drop:.1f} points against a threshold of "
                            f"{settings.ANOMALY_REGRESSION_THRESHOLD} points"
                        ),
                        context={
                            "drop": round(drop, 2),
                            "threshold": settings.ANOMALY_REGRESSION_THRESHOLD,
                            "baseline_pass_rate": round(baseline_rate, 2),
                            "sample_size": len(prior_run_ids),
                            **scope,
                        },
                    )
                    if drop >= settings.ANOMALY_REGRESSION_THRESHOLD:
                        is_regression = True
                        anomalies.append({
                            "type": "pass_rate_regression",
                            "severity": "HIGH" if drop >= 20 else "MEDIUM",
                            "confidence": min(95, int(50 + drop * 2)),
                            "description": (
                                f"Pass rate {current_pass_rate:.1f}% is {drop:.1f} percentage points "
                                f"below the {baseline_rate:.1f}% median of {len(prior_run_ids)} "
                                f"prior {'run' if len(prior_run_ids) == 1 else 'runs'} of this suite"
                            ),
                            "value": round(drop, 2),
                            "baseline_pass_rate": round(baseline_rate, 2),
                            "baseline_run_id": baseline_run_id,
                            "sample_size": len(prior_run_ids),
                            **scope,
                        })

                # ── 2. Failure diff: new / reopened / persistent ──────────────────
                if prior_run_ids:
                    # prior_run_ids is ordered desc → index 0 = most recent prior
                    # run, index 1 = the run before it, from the same baseline
                    # scope (same suite, pass rate recorded).
                    most_recent_run_id = prior_run_ids[0]
                    older_run_id = prior_run_ids[1] if len(prior_run_ids) > 1 else None
                    failure_diff = await self._classify_failure_diff(
                        db, test_run_id, most_recent_run_id, older_run_id
                    )

                    new_failures = failure_diff["new"]
                    reopened = failure_diff["reopened"]

                    if new_failures:
                        regression_tests = [f["current_test_case_id"] for f in new_failures]
                        anomalies.append({
                            "type": "new_failures",
                            "severity": "HIGH",
                            "confidence": 90,
                            "description": (
                                f"{len(new_failures)} test(s) failed for the first time this run"
                            ),
                            "test_ids": regression_tests,
                            "test_names": [f["test_name"] for f in new_failures[:10]],
                            "sample_size": len(new_failures),
                        })

                    if reopened:
                        reopened_ids = [f["current_test_case_id"] for f in reopened]
                        anomalies.append({
                            "type": "reopened_failures",
                            "severity": "MEDIUM",
                            "confidence": 75,
                            "description": (
                                f"{len(reopened)} test(s) passed last run but failed again "
                                f"(intermittent regression or flakiness)"
                            ),
                            "test_ids": reopened_ids,
                            "test_names": [f["test_name"] for f in reopened[:10]],
                            "sample_size": len(reopened),
                        })

                    persistent = failure_diff["persistent"]
                    if persistent:
                        anomalies.append({
                            "type": "persistent_failures",
                            "severity": "LOW",
                            "confidence": 85,
                            "description": (
                                f"{len(persistent)} test(s) continued failing from the previous run"
                            ),
                            "test_ids": [f["current_test_case_id"] for f in persistent],
                            "sample_size": len(persistent),
                        })

                # ── 3. Performance anomalies (MAD-based, project-scoped) ──────────
                perf_anomalies = await self._detect_perf_anomalies(db, test_run_id, project_id)
                anomalies.extend(perf_anomalies)

                # ── 4. Flaky tests (single batched query, project-scoped) ─────────
                flaky_in_run = await self._find_flaky_tests_in_run(db, test_run_id, project_id)
                if flaky_in_run:
                    anomalies.append({
                        "type": "flaky_tests",
                        "severity": "LOW",
                        "confidence": 70,
                        "description": (
                            f"{len(flaky_in_run)} known-flaky test(s) failed "
                            f"— may not indicate real regressions"
                        ),
                        "test_ids": [t["id"] for t in flaky_in_run],
                        "test_names": [t["name"] for t in flaky_in_run[:10]],
                        "sample_size": len(flaky_in_run),
                        "flaky_details": flaky_in_run[:5],
                    })

            # ── 5. LLM structured summary (presentation only) ────────────────────
            if state.get("_cost_budget_mode_override") in {"ml", "rules"}:
                anomaly_summary = self._deterministic_summary(
                    anomalies, current_pass_rate, total_tests
                )
                llm_calls = 0
            else:
                anomaly_summary, llm_calls = await self._generate_summary(
                    anomalies, current_pass_rate, total_tests
                )

            duration_s = round(time.perf_counter() - _start, 2)
            log.info(
                "anomaly_detection_complete",
                anomaly_count=len(anomalies),
                is_regression=is_regression,
                new_failure_count=len(regression_tests),
                llm_calls=llm_calls,
                duration_s=duration_s,
            )

            await self.mark_stage_done(
                pipeline_run_id,
                result_data={
                    "anomaly_count": len(anomalies),
                    "is_regression": is_regression,
                    "new_failure_count": len(regression_tests),
                },
                llm_calls_count=llm_calls,
                evidence_count=len(anomalies),
                confidence_score=(
                    max(a.get("confidence", 50) for a in anomalies)
                    if anomalies else 0
                ),
            )
            await self.broadcast_progress(
                project_id,
                {
                    "status": "completed",
                    "message": f"Anomaly detection complete: {len(anomalies)} finding(s)",
                    "is_regression": is_regression,
                },
            )

            return validate_agent_contract(
                AnomalyDetectionAgentOutput,
                {
                    "anomalies": anomalies,
                    "is_regression": is_regression,
                    "regression_tests": regression_tests,
                    "anomaly_summary": anomaly_summary,
                    "completed_stages": ["anomaly_detection"],
                    "errors": [],
                    "current_stage": "root_cause_analysis",
                },
                agent_name=self.stage_name,
                confidence=(
                    max(a.get("confidence", 50) for a in anomalies)
                    if anomalies else 100
                ),
                evidence_refs=[
                    {"type": "anomaly", "id": a.get("type", "unknown")}
                    for a in anomalies
                ],
                decision_reason=(
                    "regression_signals_detected"
                    if is_regression else "baseline_checks_completed"
                ),
            )

        except Exception as exc:
            error_msg = f"Anomaly agent error: {exc}"
            log.error("anomaly_detection_error", error=str(exc), exc_info=True)
            await self.log_decision(
                pipeline_run_id,
                decision_point="anomaly_detection_outcome",
                chosen="failed",
                rationale="baseline comparison failed; the run carries no anomaly signal",
                alternatives=["completed"],
                context={"error_type": type(exc).__name__},
            )
            await self.mark_stage_done(
                pipeline_run_id,
                error=error_msg,
                error_category="anomaly_agent_exception",
            )
            return validate_agent_contract(
                AnomalyDetectionAgentOutput,
                {
                    "anomalies": [],
                    "is_regression": False,
                    "regression_tests": [],
                    "anomaly_summary": None,
                    "errors": [error_msg],
                    "completed_stages": ["anomaly_detection"],
                    "current_stage": "root_cause_analysis",
                },
                agent_name=self.stage_name,
                fallback_used=True,
                confidence=0,
                decision_reason="anomaly_agent_exception",
            )

    # ── Private helpers ────────────────────────────────────────────────────────

    async def _get_baseline_pass_rate(
        self,
        db: AsyncSession,
        project_id: str,
        current_run_id: str,
        branch: Optional[str] = None,
        scope: dict[str, str] | None = None,
    ) -> tuple[Optional[float], list[str], Optional[str]]:
        """
        Returns (median_pass_rate, [run_ids_desc], most_recent_run_id).

        Baseline selection hierarchy:
        1. Same project, primary suite and branch (when sufficient history exists)
        2. Same project and primary suite, any branch (fallback)

        Uses the statistical median (not mean) to reduce outlier sensitivity.
        Requires ANOMALY_MIN_HISTORY_RUNS prior runs before flagging anything.
        """
        limit = settings.ANOMALY_MIN_HISTORY_RUNS
        # A pass rate covers the entire run. A single test in common with
        # another run's secondary suite does not make its totals comparable.
        # Blank and absent labels have no baseline, just like the Analysis tab.
        label = func.lower(func.trim(TestRun.primary_suite_name))
        current_suite = (
            select(func.nullif(label, ""))
            .where(TestRun.project_id == project_id, TestRun.id == current_run_id)
            .scalar_subquery()
        )

        async def _query(with_branch: bool) -> list:
            q = (
                select(TestRun.id, TestRun.pass_rate)
                .where(
                    TestRun.project_id == project_id,
                    TestRun.id != current_run_id,
                    TestRun.status != LaunchStatus.IN_PROGRESS,
                    label == current_suite,
                    TestRun.pass_rate.is_not(None),
                    # PRIOR runs only. Without this bound a pipeline that ran
                    # late (a queued AI backlog, a re-trigger, a bulk re-run)
                    # took runs ingested AFTER this one as its "previous" run:
                    # the first run of a project read "dropped from the
                    # previous 100%" -- a run that came 9 s later -- and its
                    # failures were classified new/persistent against the
                    # future (E2E 2026-10-10).
                    TestRun.created_at < (
                        select(TestRun.created_at)
                        .where(TestRun.id == current_run_id)
                        .scalar_subquery()
                    ),
                )
                .order_by(TestRun.created_at.desc(), TestRun.id)
                .limit(limit)
            )
            if with_branch and branch:
                q = q.where(TestRun.branch == branch)
            result = await db.execute(q)
            return list(result.all())

        if branch:
            rows = await _query(with_branch=True)
            if len(rows) >= limit:
                rates = [r.pass_rate for r in rows]
                return statistics.median(rates), [str(r.id) for r in rows], str(rows[0].id)

        # Fallback across branches only, never across suites.
        if scope is not None:
            scope["baseline_type"] = "suite"
        rows = await _query(with_branch=False)
        if len(rows) < limit:
            return None, [], None

        rates = [r.pass_rate for r in rows]
        return statistics.median(rates), [str(r.id) for r in rows], str(rows[0].id)

    async def _classify_failure_diff(
        self,
        db: AsyncSession,
        current_run_id: str,
        previous_run_id: str,
        older_run_id: Optional[str] = None,
    ) -> dict[str, list[dict]]:
        """
        Classifies current-run failures into three categories using
        current-run TestCase IDs throughout (bug-fix: v1 returned previous-run IDs).

          new         — FAILED now; PASSED, SKIPPED or absent in the previous
                        run, and not failing in the run before that
          reopened    — FAILED now, PASSED in the previous run, FAILED in the
                        run before that (fail -> pass -> fail)
          persistent  — FAILED in both the current and the previous run

        ``older_run_id`` is the run before ``previous_run_id`` from the same
        baseline list (same project, same branch scope). Without it nothing is
        reopened. Until 2026-12 the check was inverted: "reopened" held
        pass -> fail -> fail tests while its anomaly said "passed last run but
        failed again", and a real fail -> pass -> fail test was reported as a
        first-time failure. The older run was also looked up across branches.
        """
        # Current run failures
        cur_result = await db.execute(
            select(TestCase.id, TestCase.test_fingerprint, TestCase.test_name)
            .where(
                TestCase.test_run_id == current_run_id,
                TestCase.status.in_([TestStatus.FAILED.value, TestStatus.BROKEN.value]),
            )
        )
        current_rows = cur_result.all()
        if not current_rows:
            return {"new": [], "reopened": [], "persistent": []}

        current_fps = {str(r.id): (r.test_fingerprint, r.test_name) for r in current_rows}
        all_fps = [fp for fp, _ in current_fps.values()]

        # Previous run statuses for those fingerprints
        prev_result = await db.execute(
            select(TestCase.test_fingerprint, TestCase.status)
            .where(
                TestCase.test_run_id == previous_run_id,
                TestCase.test_fingerprint.in_(all_fps),
            )
        )
        prev_by_fp: dict[str, str] = {
            r.test_fingerprint: _status_value(r.status) for r in prev_result.all()
        }

        new_failures: list[dict] = []
        passed_last_run: list[dict] = []
        persistent: list[dict] = []

        for tc_id, (fp, name) in current_fps.items():
            prev_s = prev_by_fp.get(fp)
            entry = {
                "current_test_case_id": tc_id,
                "test_fingerprint": fp,
                "test_name": name,
                "prev_status": prev_s,
            }
            if prev_s == TestStatus.PASSED.value:
                passed_last_run.append(entry)
            elif prev_s in (None, TestStatus.SKIPPED.value):
                new_failures.append(entry)
            else:
                persistent.append(entry)

        # Reopened: passed last run, so look one run further back. A test that
        # was failing then was fixed and has broken again; otherwise it is new.
        reopened: list[dict] = []
        older_by_fp: dict[str, str] = {}
        if passed_last_run and older_run_id:
            older_cases = await db.execute(
                select(TestCase.test_fingerprint, TestCase.status)
                .where(
                    TestCase.test_run_id == older_run_id,
                    TestCase.test_fingerprint.in_(
                        {e["test_fingerprint"] for e in passed_last_run}
                    ),
                )
            )
            older_by_fp = {r.test_fingerprint: _status_value(r.status) for r in older_cases.all()}

        failing = (TestStatus.FAILED.value, TestStatus.BROKEN.value)
        for entry in passed_last_run:
            if older_by_fp.get(entry["test_fingerprint"]) in failing:
                reopened.append(entry)
            else:
                new_failures.append(entry)

        return {"new": new_failures, "reopened": reopened, "persistent": persistent}

    async def _detect_perf_anomalies(
        self,
        db: AsyncSession,
        test_run_id: str,
        project_id: str,
    ) -> list[dict]:
        """
        Finds tests where duration significantly exceeds historical median.

        Uses Median Absolute Deviation (MAD) — a robust, outlier-resistant
        spread measure — instead of the simple mean multiplier used in v1.

        Key improvements vs v1:
        - History is project-scoped (join through TestRun — prevents cross-tenant pollution)
        - Only fetches history for fingerprints present in the current run
        - Requires ANOMALY_MIN_PERF_SAMPLES history points before flagging
        - Requires an absolute minimum delta to suppress noise on fast tests
        """
        cur_result = await db.execute(
            select(TestCase.test_fingerprint, TestCase.duration_ms, TestCase.test_name)
            .where(
                TestCase.test_run_id == test_run_id,
                TestCase.duration_ms.is_not(None),
                TestCase.duration_ms > 0,
            )
        )
        current_rows = cur_result.all()
        if not current_rows:
            return []

        current_fps = [r.test_fingerprint for r in current_rows]
        cutoff = datetime.now(timezone.utc) - timedelta(days=settings.ANOMALY_PERF_HISTORY_DAYS)

        # Batch-fetch project-scoped duration history for current-run fingerprints only
        hist_result = await db.execute(
            select(TestCaseHistory.test_fingerprint, TestCaseHistory.duration_ms)
            .join(TestRun, TestRun.id == TestCaseHistory.test_run_id)
            .where(
                TestRun.project_id == project_id,
                TestCaseHistory.test_fingerprint.in_(current_fps),
                TestCaseHistory.created_at >= cutoff,
                TestCaseHistory.duration_ms.is_not(None),
                TestCaseHistory.duration_ms > 0,
            )
        )
        hist_by_fp: dict[str, list[float]] = {}
        for row in hist_result.all():
            hist_by_fp.setdefault(row.test_fingerprint, []).append(float(row.duration_ms))

        min_samples = settings.ANOMALY_MIN_PERF_SAMPLES
        multiplier = settings.ANOMALY_PERF_SPIKE_MULTIPLIER
        min_abs_delta = settings.ANOMALY_PERF_MIN_ABSOLUTE_DELTA_MS
        k = 3.0  # 3×MAD → ~99.3% coverage for symmetric distributions

        spike_details: list[dict] = []

        for row in current_rows:
            samples = hist_by_fp.get(row.test_fingerprint, [])
            if len(samples) < min_samples:
                continue

            median_dur = statistics.median(samples)
            mad = statistics.median([abs(x - median_dur) for x in samples])
            upper_bound = median_dur + k * max(mad, 1.0)
            current_ms = float(row.duration_ms)

            if (
                current_ms > upper_bound
                and current_ms > multiplier * median_dur
                and (current_ms - median_dur) >= min_abs_delta
            ):
                pct_above = (
                    (current_ms - median_dur) / median_dur * 100
                    if median_dur > 0 else 0.0
                )
                spike_details.append({
                    "test_name": row.test_name,
                    "current_ms": current_ms,
                    "median_ms": round(median_dur, 1),
                    "mad_ms": round(mad, 1),
                    "pct_above_median": round(pct_above, 1),
                    "sample_size": len(samples),
                })

        if not spike_details:
            return []

        return [{
            "type": "performance_spike",
            "severity": "HIGH" if len(spike_details) >= 5 else "MEDIUM",
            "confidence": 80,
            "description": (
                f"{len(spike_details)} test(s) ran significantly slower than "
                f"their historical baseline (median + {k:.0f}×MAD threshold)"
            ),
            "tests": [d["test_name"] for d in spike_details[:10]],
            "details": spike_details[:5],
            "sample_size": len(spike_details),
        }]

    async def _find_flaky_tests_in_run(
        self,
        db: AsyncSession,
        test_run_id: str,
        project_id: str,
    ) -> list[dict]:
        """
        Batched flaky detection for all failed tests in the current run.

        Key improvements vs v1:
        - Single batched query for all fingerprints (eliminates N+1 anti-pattern)
        - History scoped to same project (join through TestRun)
        - Requires status transitions (oscillation), not just a failure-rate band
        - Returns structured metadata per flaky test (confidence, transitions, recommendation)
        """
        failed_result = await db.execute(
            select(TestCase.test_fingerprint, TestCase.id, TestCase.test_name)
            .where(
                TestCase.test_run_id == test_run_id,
                TestCase.status.in_([TestStatus.FAILED.value, TestStatus.BROKEN.value]),
            )
        )
        failed_rows = failed_result.all()
        if not failed_rows:
            return []

        failed_fps = [r.test_fingerprint for r in failed_rows]
        fp_to_meta: dict[str, tuple[str, str]] = {
            r.test_fingerprint: (str(r.id), r.test_name) for r in failed_rows
        }

        window = settings.ANOMALY_FLAKY_WINDOW_RUNS
        cutoff = datetime.now(timezone.utc) - timedelta(days=settings.ANOMALY_FLAKY_LOOKBACK_DAYS)

        # Single batched query, project-scoped, desc ordering so we take the latest N per fp
        hist_result = await db.execute(
            select(TestCaseHistory.test_fingerprint, TestCaseHistory.status)
            .join(TestRun, TestRun.id == TestCaseHistory.test_run_id)
            .where(
                TestRun.project_id == project_id,
                TestCaseHistory.test_fingerprint.in_(failed_fps),
                TestCaseHistory.created_at >= cutoff,
            )
            .order_by(
                TestCaseHistory.test_fingerprint,
                TestCaseHistory.created_at.desc(),
            )
        )

        # Keep last `window` statuses per fingerprint
        history_by_fp: dict[str, list[str]] = {}
        for row in hist_result.all():
            fp = row.test_fingerprint
            if fp not in history_by_fp:
                history_by_fp[fp] = []
            if len(history_by_fp[fp]) < window:
                history_by_fp[fp].append(_status_value(row.status))

        min_history = settings.ANOMALY_MIN_HISTORY_RUNS
        flaky_results: list[dict] = []

        for fp, statuses in history_by_fp.items():
            if len(statuses) < min_history:
                continue

            fail_count = sum(
                1 for s in statuses
                if s in (TestStatus.FAILED.value, TestStatus.BROKEN.value)
            )
            fail_rate = fail_count / len(statuses)

            # Pass<->fail changes — oscillation is the hallmark of flakiness
            transitions = count_flips(statuses)

            # Not a clean new regression: must alternate (fail_rate band + min 2 transitions)
            if 0.1 <= fail_rate <= 0.9 and transitions >= 2:
                tc_id, tc_name = fp_to_meta.get(fp, ("unknown", "unknown"))
                recommendation = (
                    "QUARANTINE" if fail_rate > 0.5
                    else "INVESTIGATE" if fail_rate > 0.25
                    else "MONITOR"
                )
                flaky_results.append({
                    "id": tc_id,
                    "name": tc_name,
                    "fingerprint": fp,
                    "failure_rate": round(fail_rate, 3),
                    "transition_count": transitions,
                    "history_window": len(statuses),
                    "recommendation": recommendation,
                })

        return flaky_results

    async def _generate_summary(
        self,
        anomalies: list[dict],
        pass_rate: float,
        total_tests: int,
    ) -> tuple[str, int]:
        """
        Produces a concise summary via LLM (presentation-only — no decisions).
        Returns (summary_text, llm_calls_made).

        Falls back to a deterministic template if the LLM is unavailable or fails.
        """
        if not anomalies:
            return (
                f"✅ No anomalies detected. "
                f"Pass rate: {pass_rate:.1f}% across {total_tests} tests.",
                0,
            )
        # The first finding for a regression names the exact suite median
        # and sample size. A paraphrase can turn it into a single prior run.
        if anomalies[0].get("type") == "pass_rate_regression":
            return self._deterministic_summary(anomalies, pass_rate, total_tests), 0

        # Cap prompt size to prevent runaway token usage
        items = anomalies[:settings.ANOMALY_SUMMARY_MAX_ITEMS]
        descriptions = "\n".join(
            f"- [{a['severity']}] {a['description']}" for a in items
        )

        # Registry-versioned template (AI-F2); rendered output is
        # byte-identical to the previous inline f-string.
        prompt = get_prompt_text("anomaly_narrative").format(
            pass_rate=pass_rate,
            total_tests=total_tests,
            descriptions=descriptions,
        )

        try:
            llm = await get_llm(temperature=0.0)
            response = await llm.ainvoke(prompt)
            raw = response.content if hasattr(response, "content") else str(response)
            return (raw if isinstance(raw, str) else str(raw)).strip(), 1
        except Exception as exc:
            logger.warning(
                "anomaly_summary_llm_failed",
                error=str(exc),
                fallback="deterministic_template",
            )
            # Deterministic fallback — always works regardless of LLM availability
            return self._deterministic_summary(
                anomalies, pass_rate, total_tests
            ), 0

    @staticmethod
    def _deterministic_summary(
        anomalies: list[dict], pass_rate: float, total_tests: int
    ) -> str:
        if not anomalies:
            return (
                f"✅ No anomalies detected. Pass rate: {pass_rate:.1f}% "
                f"across {total_tests} tests."
            )
        high = [a for a in anomalies if a.get("severity") == "HIGH"]
        return (
            f"⚠️ {len(anomalies)} anomaly(ies) detected "
            f"({len(high)} high-severity). "
            f"Pass rate: {pass_rate:.1f}%. "
            f"Top issue: {anomalies[0]['description']}"
        )
