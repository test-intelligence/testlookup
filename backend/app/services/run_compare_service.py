"""
Two-run compare — Tier 2 item 8.

Compares two ``TestRun`` rows and produces a per-test diff classified
by how the test's status changed between the left and right run. The
user picks the two runs in the UI; the classifier does the pairing.

Pairing uses ``TestCase.test_fingerprint`` — the stable hash of test
name + suite + package — so the same logical test matches across
builds even when its UUID changes.

New failures and fixes require an observed failing outcome. A change involving
an unmeasured or skipped outcome is a coverage change. Added passing tests,
removals, persistent failures, renames and duration spikes keep their own
categories. Per-test comparisons require complete detail on both sides.

The response includes aggregate counts so the UI's summary tiles can
render without re-computing the classification client-side.
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Optional

import structlog
from sqlalchemy import func, or_, select, true
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import LaunchStatus, TestCase, TestRun

logger = structlog.get_logger("services.run_compare")


# Tests whose right-side duration is more than this multiple of the
# left-side duration count as duration_spikes — one of the release-gate
# signals planned in Tier 2 item 10.
_DURATION_SPIKE_MULTIPLIER = 3.0

#: VIZ-507: a test missing from one side of a comparison.
TRANSITION_ABSENT = "absent"
#: The status buckets a transition can name, in display order.
TRANSITION_ORDER = ("passed", "failed", "broken", "skipped", "unknown", TRANSITION_ABSENT)

# Hard cap on the number of per-test delta rows returned so a diff
# between two enormous runs doesn't DOS the frontend.
_MAX_DELTA_ROWS = 500

# Fuzzy-pair pass (carried-forward debt: "Run compare test pairing —
# stable fingerprint works, but tests that get renamed between runs
# don't pair. Consider a fuzzy match as a second pass."). Runs after
# the primary fingerprint match; only considers TestCases that landed
# as removed_test + new_test in the first pass.
_FUZZY_PAIR_THRESHOLD = 0.82

# Hard cap on how many unmatched rows we'll fuzzy-pair. The pairing is
# O(removed × added) so we bail out on huge runs rather than spending
# seconds in the matcher. Diff users looking at 500+ removed/added
# tests already have a bigger problem than rename tracking.
_FUZZY_PAIR_MAX_CANDIDATES = 500


def normalize_suite_name(suite_name: Optional[str]) -> str:
    """Canonical form for case-insensitive suite matching."""
    return (suite_name or "").strip().lower()


def _status_bucket(status: Optional[str]) -> str:
    """Collapse a TestStatus into ``passed`` | ``failed`` | ``skipped`` |
    ``broken`` | ``unknown`` for classification. Accepts None."""
    if not status:
        return "unknown"
    s = str(status).upper()
    if s in ("PASSED", "PASS"):
        return "passed"
    if s in ("FAILED", "FAIL"):
        return "failed"
    if s in ("BROKEN", "ERROR"):
        return "broken"
    if s in ("SKIPPED", "SKIP"):
        return "skipped"
    return "unknown"


def _classify(
    left_status: Optional[str],
    right_status: Optional[str],
    left_duration: Optional[int],
    right_duration: Optional[int],
) -> Optional[str]:
    """Return a classification label or ``None`` when there's no change
    worth surfacing (both sides identical pass + similar duration)."""
    lb = _status_bucket(left_status)
    rb = _status_bucket(right_status)
    if left_status is None:
        if right_status is None:
            return None
        if rb == "passed":
            return "new_test"
        return "new_failure" if rb in ("failed", "broken") else "coverage_change"
    if right_status is None:
        return "removed_test"
    if lb in ("skipped", "unknown") or rb in ("skipped", "unknown"):
        return None if lb == rb else "coverage_change"
    if rb in ("failed", "broken"):
        return "new_failure" if lb == "passed" else "still_failing"
    if lb in ("failed", "broken") and rb == "passed":
        return "fixed"
    if lb == "passed" and rb == "passed":
        # Same status — only surface on duration spike.
        if (
            left_duration is not None
            and right_duration is not None
            and left_duration > 0
            and right_duration >= left_duration * _DURATION_SPIKE_MULTIPLIER
        ):
            return "duration_spike"
        return None
    return None


def _similarity(
    left_name: Optional[str],
    left_suite: Optional[str],
    right_name: Optional[str],
    right_suite: Optional[str],
) -> float:
    """Weighted similarity score for rename detection.

    The naive ``SequenceMatcher.ratio()`` alone is the wrong metric
    here: its denominator is ``len(a) + len(b)``, so a common refactor
    like ``test_login`` → ``test_login_with_valid_credentials`` scores
    ~0.58 even though the shorter name is a full prefix of the longer
    one. Pure containment (``longest_block / shorter``) is the mirror
    image — it returns 1.0 whenever one string is a substring of the
    other, which is too permissive for tie-breaking between candidates
    that all happen to share a short common prefix.

    We combine both: ``0.7 * containment + 0.3 * ratio``. Containment
    carries the rename signal for suffix/prefix additions; ratio acts
    as a tie-breaker that favours pairs whose overall length is
    closer to equal. Empirically this lets ``test_login`` →
    ``test_login_with_valid_credentials`` pair at ~0.84 while
    unrelated tests that share a ``test_`` prefix stay below 0.5.

    Cross-suite pairs return 0.0 outright. 99% of renames keep the
    test in the same suite, and cross-suite pairs are too ambiguous
    to auto-pair — if a customer ever needs cross-suite rename
    tracking, relax this guard and raise the threshold.
    """
    left_n = left_name or ""
    right_n = right_name or ""
    if not left_n or not right_n:
        return 0.0
    if normalize_suite_name(left_suite) != normalize_suite_name(right_suite):
        return 0.0

    matcher = SequenceMatcher(None, left_n, right_n)
    ratio = matcher.ratio()
    blocks = matcher.get_matching_blocks()
    longest_block = max((b.size for b in blocks), default=0)
    shorter = min(len(left_n), len(right_n))
    containment = (longest_block / shorter) if shorter else 0.0
    return 0.7 * containment + 0.3 * ratio


def _greedy_fuzzy_pair(
    removed: list[TestCase],
    added: list[TestCase],
) -> list[tuple[TestCase, TestCase, float]]:
    """Greedy best-match pairing between unmatched removed and added tests.

    Returns a list of ``(left_tc, right_tc, score)`` triples. Each
    TestCase appears at most once in the result. Pairs are picked
    highest-score-first so the strongest rename signal wins a contested
    target. Scores below ``_FUZZY_PAIR_THRESHOLD`` are not considered.

    Returns an empty list when either side is empty or either side
    exceeds ``_FUZZY_PAIR_MAX_CANDIDATES`` — at that scale the
    O(n × m) scoring is too expensive for an interactive endpoint and
    the user's mental model of "these are the renamed tests" breaks
    down anyway.
    """
    if not removed or not added:
        return []
    if len(removed) > _FUZZY_PAIR_MAX_CANDIDATES or len(added) > _FUZZY_PAIR_MAX_CANDIDATES:
        logger.info(
            "run_compare fuzzy pair skipped: too many candidates",
            removed=len(removed),
            added=len(added),
            cap=_FUZZY_PAIR_MAX_CANDIDATES,
        )
        return []

    candidates: list[tuple[float, TestCase, TestCase]] = []
    for r in removed:
        for a in added:
            score = _similarity(
                r.test_name, r.suite_name,
                a.test_name, a.suite_name,
            )
            if score >= _FUZZY_PAIR_THRESHOLD:
                candidates.append((score, r, a))

    candidates.sort(key=lambda t: -t[0])
    used_removed: set[str] = set()
    used_added: set[str] = set()
    pairs: list[tuple[TestCase, TestCase, float]] = []
    for score, r, a in candidates:
        r_fp = r.test_fingerprint or ""
        a_fp = a.test_fingerprint or ""
        if r_fp in used_removed or a_fp in used_added:
            continue
        used_removed.add(r_fp)
        used_added.add(a_fp)
        pairs.append((r, a, score))
    return pairs


async def _load_summary(db: AsyncSession, run_id: uuid.UUID) -> Optional[TestRun]:
    result = await db.execute(select(TestRun).where(TestRun.id == run_id))
    return result.scalar_one_or_none()


def _scoped_test_query(run_id: uuid.UUID, suite_name: Optional[str]):
    stmt = select(TestCase).where(TestCase.test_run_id == run_id)
    suite_key = normalize_suite_name(suite_name)
    if suite_key:
        # Run-level match, restricted to ``live_stream`` runs — the case this
        # fallback was written for, and the only one where it is true that all
        # of a run's test cases belong to ``primary_suite_name``.
        #
        # Unrestricted, it over-matched: a file upload with several
        # ``<testsuite>`` blocks has an authoritative per-row ``suite_name``
        # AND a run-level ``primary_suite_name`` naming just one of them, so
        # scoping to that one returned the WHOLE run. Measured on the live
        # reference K3s install: run 101 (trigger_source=api, ingestion_source=upload,
        # primary_suite_name='api', per-row suites api/regression/smoke)
        # scoped to ``api`` returned all 12 rows instead of 5 — the diff for
        # suite "api" listed ``test_inventory_sync`` and
        # ``test_discount_stacking``, both of which are ``regression`` tests.
        # ``smoke`` and ``regression`` scoped correctly, so the same page
        # behaved differently depending on which suite you picked.
        #
        # This mirrors ``analytics_service._effective_suite_sql()``, the
        # canonical answer to "which suite does this test belong to": the
        # run-level label wins for live_stream runs (those SDKs stamp the test
        # class name on every per-event ``suite_name``, so per-row is
        # unreliable); per-row wins for everything else. Every NULL/blank
        # per-row suite on the deployment belongs to a live_stream run, so
        # nothing this fallback exists to serve stops being served.
        run_level_match = (
            select(TestRun.id)
            .where(
                TestRun.id == run_id,
                TestRun.trigger_source == "live_stream",
                func.lower(func.trim(TestRun.primary_suite_name)) == suite_key,
            )
            .exists()
        )
        stmt = stmt.where(
            or_(
                func.lower(func.trim(TestCase.suite_name)) == suite_key,
                run_level_match,
            )
        )
    return stmt


async def _load_test_rows(
    db: AsyncSession,
    run_id: uuid.UUID,
    suite_name: Optional[str] = None,
) -> dict[str, TestCase]:
    """Return a map keyed by ``test_fingerprint``.

    Same-fingerprint duplicates inside a single run (e.g. retries) are
    resolved by keeping the most recent row (highest ``created_at``) —
    matches how the release dashboards render the run. The query is
    ordered ``created_at, id`` ascending and we keep-last on insert, so
    the winner is deterministic instead of whatever order the DB happened
    to return.

    Suite scoping mirrors ``resolve_latest_suite_pair``'s union semantics
    so the compare path doesn't reject runs the resolver accepted. The
    SDK sends ``testlookup.suite`` once at session-create — it lands on
    ``TestRun.primary_suite_name`` but per-event ``TestCase.suite_name``
    stays NULL for live-stream runs. A pure ``TestCase.suite_name == X``
    filter then matches zero rows even though the run is correctly
    tagged at the run level. See ``feedback_live_stream_suite_name_nulls``.
    """
    # Ascending order so the keep-last loop below deterministically retains
    # the most recent execution per fingerprint (id breaks created_at ties).
    stmt = _scoped_test_query(run_id, suite_name).order_by(TestCase.created_at.asc(), TestCase.id.asc())
    result = await db.execute(stmt)
    rows: dict[str, TestCase] = {}
    for tc in result.scalars().all():
        fp = tc.test_fingerprint
        if not fp:
            continue
        rows[fp] = tc
    return rows


@dataclass
class _CompareRows:
    # Physical row count for the whole run, before suite filtering and retry deduplication.
    total: Optional[int]
    scoped: list[Any]


async def _load_compare_rows(db: AsyncSession, run_id: uuid.UUID, suite_name: Optional[str]) -> _CompareRows:
    counts = select(func.count(TestCase.id).label("n")).where(TestCase.test_run_id == run_id).subquery()
    scoped = _scoped_test_query(run_id, suite_name).with_only_columns(
        TestCase.id, TestCase.created_at, TestCase.test_fingerprint, TestCase.test_name,
        TestCase.suite_name, TestCase.status, TestCase.duration_ms,
    ).subquery()
    # One snapshot ties the raw intake count to the rows used for pairing.
    # The outer join also returns the count when the requested suite has no rows.
    stmt = select(counts.c.n, *scoped.c).select_from(counts.outerjoin(scoped, true())).order_by(
        scoped.c.created_at, scoped.c.id
    )
    try:
        async with db.begin_nested():
            rows = (await db.execute(stmt)).all()
    except DBAPIError as exc:
        if exc.connection_invalidated:
            raise
        logger.warning("run_compare_detail_unavailable", run_id=str(run_id), error_type=type(exc).__name__)
        return _CompareRows(None, [])
    return _CompareRows(rows[0].n, [row for row in rows if row.id is not None])


def _has_rollup(run: TestRun) -> bool:
    # Older terminal runs can have measured nonzero counts without an ingestion flag.
    return (run.total_tests is not None and run.status != LaunchStatus.IN_PROGRESS
            and run.ingestion_complete is not False
            and (run.total_tests > 0 or run.ingestion_complete is True))


def _is_gap_marker(run_id: uuid.UUID, test_name: str | None, fingerprint: str) -> bool:
    # Recovery creates one synthetic row per retained aggregate. These have
    # deliberately run-specific fingerprints and cannot be matched across runs.
    prefix = "[ingestion gap \u2014 per-test detail unavailable] #"
    name = test_name or ""
    if not name.startswith(prefix):
        return False
    number = name[len(prefix):]
    if not (number.isascii() and number.isdecimal() and 0 < len(number) <= 12):
        return False
    key = f"placeholder:{run_id}:{int(number) - 1}".encode()
    return fingerprint == hashlib.md5(key, usedforsecurity=False).hexdigest()


def _detail_availability(run: TestRun, rows: _CompareRows) -> str:
    if rows.total is None:
        return "unavailable"
    observed = sum(
        bool(row.test_fingerprint) and not _is_gap_marker(run.id, row.test_name, row.test_fingerprint)
        for row in rows.scoped
    )
    if _has_rollup(run) and rows.total == run.total_tests and observed == len(rows.scoped):
        return "complete" if observed else "empty"
    return "partial" if observed else "unavailable"


def _whole_run_scope(run: TestRun, suite_key: str) -> bool:
    if not suite_key:
        return True
    if run.trigger_source == "live_stream" and normalize_suite_name(run.primary_suite_name) == suite_key:
        return True
    return {normalize_suite_name(name) for name in run.suite_names or []} == {suite_key}


def _summary_dict(
    run: TestRun,
    scoped_tests: Optional[list[TestCase]] = None,
    suite_name: Optional[str] = None,
) -> dict[str, Any]:
    if scoped_tests is not None:
        total = len(scoped_tests)
        passed = sum(1 for tc in scoped_tests if _status_bucket(tc.status) == "passed")
        failed = sum(1 for tc in scoped_tests if _status_bucket(tc.status) == "failed")
        broken = sum(1 for tc in scoped_tests if _status_bucket(tc.status) == "broken")
        skipped = sum(1 for tc in scoped_tests if _status_bucket(tc.status) == "skipped")
        unknown = sum(1 for tc in scoped_tests if _status_bucket(tc.status) == "unknown")
        duration_ms = sum(int(tc.duration_ms or 0) for tc in scoped_tests)
        # Denominator is evaluated tests — passed + failed + broken — NOT
        # ``total``. Skips were never evaluated, so including them understates
        # the rate; see ``metrics_service._evaluated`` and the existing
        # ``test_pass_rate_excludes_skipped`` regression. Dividing by ``total``
        # here made the SAME comparison page report two different bases: the
        # unscoped branch below returns the stored ``run.pass_rate`` (canonical),
        # so on live run 101 (10 passed / 1 failed / 1 skipped) the page showed
        # 90.91% unscoped and 83.33% the moment a suite was selected, with no
        # pass or fail having changed.
        evaluated = passed + failed + broken
        pass_rate = round((passed / evaluated) * 100, 3) if evaluated else 0.0
        display_suite = suite_name or (scoped_tests[0].suite_name if scoped_tests else None)
        return {
            "id": run.id,
            "project_id": run.project_id,
            "build_number": run.build_number,
            "branch": run.branch,
            "commit_hash": run.commit_hash,
            "status": run.status,
            "total_tests": total,
            "passed_tests": passed,
            "failed_tests": failed,
            "broken_tests": broken,
            "skipped_tests": skipped,
            "unknown_tests": unknown,
            "pass_rate": pass_rate,
            "duration_ms": duration_ms,
            "start_time": run.start_time,
            "end_time": run.end_time,
            "primary_suite_name": display_suite,
            "suite_names": [display_suite] if display_suite else [],
        }

    return {
        "id": run.id,
        "project_id": run.project_id,
        "build_number": run.build_number,
        "branch": run.branch,
        "commit_hash": run.commit_hash,
        "status": run.status,
        "total_tests": int(run.total_tests or 0),
        "passed_tests": int(run.passed_tests or 0),
        "failed_tests": int(run.failed_tests or 0),
        "broken_tests": int(run.broken_tests or 0),
        "skipped_tests": int(run.skipped_tests or 0),
        "unknown_tests": int(getattr(run, "unknown_tests", 0) or 0),
        "pass_rate": float(run.pass_rate) if run.pass_rate is not None else None,
        "duration_ms": int(run.duration_ms) if run.duration_ms is not None else None,
        "start_time": run.start_time,
        "end_time": run.end_time,
        "primary_suite_name": run.primary_suite_name,
        "suite_names": run.suite_names or [],
    }


async def ensure_run_has_suite(
    db: AsyncSession,
    run_id: uuid.UUID,
    suite_name: str,
) -> bool:
    suite_key = normalize_suite_name(suite_name)
    if not suite_key:
        return False
    result = await db.execute(
        select(TestCase.id)
        .where(
            TestCase.test_run_id == run_id,
            func.lower(func.trim(TestCase.suite_name)) == suite_key,
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def resolve_latest_suite_pair(
    db: AsyncSession,
    *,
    project_id: uuid.UUID,
    suite_name: str,
) -> tuple[TestRun, TestRun]:
    """Return ``(previous, latest)`` completed runs for a suite on the latest branch.

    The latest run establishes the branch. The previous side is selected from
    the same branch by default so nightly branch comparisons do not silently
    cross streams.
    """
    suite_key = normalize_suite_name(suite_name)
    if not suite_key:
        raise ValueError("suite_name is required")

    # Match a run by either the run-level suite label (``TestRun.primary_suite_name``,
    # stamped by upsert_test_run on session-close for live runs) or by any
    # per-run TestCase row carrying the suite name. The TestCase-only path
    # used to miss live_stream runs whose per-test rows hadn't been
    # persisted (persist_live_session edge cases), even though the run's
    # primary_suite_name was set — producing a "No completed runs found
    # for suite …" 404 even when the user picked that suite from the runs
    # list.
    suite_exists = (
        select(TestCase.id)
        .where(
            TestCase.test_run_id == TestRun.id,
            func.lower(func.trim(TestCase.suite_name)) == suite_key,
        )
        .exists()
    )
    suite_match = or_(
        func.lower(func.trim(TestRun.primary_suite_name)) == suite_key,
        suite_exists,
    )
    latest_result = await db.execute(
        select(TestRun)
        .where(
            TestRun.project_id == project_id,
            TestRun.status != LaunchStatus.IN_PROGRESS,
            suite_match,
        )
        .order_by(func.coalesce(TestRun.end_time, TestRun.created_at).desc())
        .limit(1)
    )
    latest = latest_result.scalar_one_or_none()
    if latest is None:
        raise LookupError(f"No completed runs found for suite {suite_name}")

    branch_filter = (
        TestRun.branch.is_(None)
        if latest.branch is None
        else TestRun.branch == latest.branch
    )
    previous_result = await db.execute(
        select(TestRun)
        .where(
            TestRun.project_id == project_id,
            TestRun.id != latest.id,
            TestRun.status != LaunchStatus.IN_PROGRESS,
            branch_filter,
            suite_match,
        )
        .order_by(func.coalesce(TestRun.end_time, TestRun.created_at).desc())
        .limit(1)
    )
    previous = previous_result.scalar_one_or_none()
    if previous is None:
        branch_label = latest.branch or "no branch"
        raise LookupError(
            f"At least two completed runs are required to compare suite {suite_name} on branch {branch_label}"
        )
    return previous, latest


async def resolve_suite_pair_for_run(
    db: AsyncSession,
    *,
    project_id: uuid.UUID,
    suite_name: str,
    right_run_id: uuid.UUID,
) -> tuple[TestRun, TestRun]:
    """Resolve the predecessor of a fixed run for retry-stable precomputation.

    A later run may finish while a comparison task is retrying. Anchoring the
    right side prevents that later run from silently changing or suppressing
    the report the durable task was created to produce.
    """
    suite_key = normalize_suite_name(suite_name)
    if not suite_key:
        raise ValueError("suite_name is required")

    right_result = await db.execute(
        select(TestRun).where(
            TestRun.id == right_run_id,
            TestRun.project_id == project_id,
            TestRun.status != LaunchStatus.IN_PROGRESS,
        )
    )
    right = right_result.scalar_one_or_none()
    if right is None:
        raise LookupError(f"Completed run {right_run_id} was not found")
    run_level_match = normalize_suite_name(right.primary_suite_name) == suite_key
    if not run_level_match and not await ensure_run_has_suite(
        db, right_run_id, suite_name
    ):
        raise LookupError(f"Run {right_run_id} does not contain suite {suite_name}")

    suite_exists = (
        select(TestCase.id)
        .where(
            TestCase.test_run_id == TestRun.id,
            func.lower(func.trim(TestCase.suite_name)) == suite_key,
        )
        .exists()
    )
    suite_match = or_(
        func.lower(func.trim(TestRun.primary_suite_name)) == suite_key,
        suite_exists,
    )
    branch_filter = (
        TestRun.branch.is_(None)
        if right.branch is None
        else TestRun.branch == right.branch
    )
    right_time = right.end_time or right.created_at
    previous_result = await db.execute(
        select(TestRun)
        .where(
            TestRun.project_id == project_id,
            TestRun.id != right.id,
            TestRun.status != LaunchStatus.IN_PROGRESS,
            branch_filter,
            suite_match,
            func.coalesce(TestRun.end_time, TestRun.created_at) < right_time,
        )
        .order_by(
            func.coalesce(TestRun.end_time, TestRun.created_at).desc(),
            TestRun.id,
        )
        .limit(1)
    )
    previous = previous_result.scalar_one_or_none()
    if previous is None:
        branch_label = right.branch or "no branch"
        raise LookupError(
            f"At least two completed runs are required to compare suite "
            f"{suite_name} on branch {branch_label}"
        )
    return previous, right


async def compare_runs(
    db: AsyncSession,
    left_id: uuid.UUID,
    right_id: uuid.UUID,
    *,
    suite_name: Optional[str] = None,
    selection: Optional[dict[str, Any]] = None,
    ai_report: Optional[dict[str, Any]] = None,
    include_ai_analysis: bool = False,
) -> dict[str, Any]:
    """Build the compare document. Returns a plain dict suitable for
    passing straight into ``RunCompareResponse``.

    Caller is expected to have already enforced tenant isolation via
    ``resolve_project_scope`` on both runs' projects.

    ``include_ai_analysis`` (AIH-03) adds ``ai_analysis_diff``: how the AI
    analysis of the right run differs from the left run's (left = baseline).
    It never fails the compare: any error reads ``{"available": false,
    "reason": "ai_history_unavailable"}``. The Run Compare routes and the two
    compare-report tasks ask for it; the investigator and the chat tool do not.

    Raises ``LookupError`` when either run is missing.
    """
    left_run = await _load_summary(db, left_id)
    right_run = await _load_summary(db, right_id)
    if left_run is None:
        raise LookupError(f"Left run {left_id} not found")
    if right_run is None:
        raise LookupError(f"Right run {right_id} not found")

    left_rows = await _load_compare_rows(db, left_id, suite_name)
    right_rows = await _load_compare_rows(db, right_id, suite_name)
    sides = ((left_run, left_rows), (right_run, right_rows))
    suite_key = normalize_suite_name(suite_name)
    if suite_key:
        missing = [
            side for side, (run, rows) in zip(("left", "right"), sides)
            if rows.total is not None and not rows.scoped
            and suite_key not in {normalize_suite_name(name)
                                  for name in [run.primary_suite_name, *(run.suite_names or [])]}
        ]
        if missing:
            raise LookupError(f"Suite {suite_name} was not found in the {' and '.join(missing)} run")

    availability = {side: _detail_availability(run, rows)
                    for side, (run, rows) in zip(("left", "right"), sides)}
    data_gap = any(state not in ("complete", "empty") for state in availability.values())
    # A retained fingerprint on just one side cannot establish removal or addition.
    left_tests = {row.test_fingerprint: row for row in left_rows.scoped} if not data_gap else {}
    right_tests = {row.test_fingerprint: row for row in right_rows.scoped} if not data_gap else {}
    all_fingerprints = left_tests.keys() | right_tests.keys()

    counts = {
        "new_failure": 0,
        "fixed": 0,
        "still_failing": 0,
        "regressed": 0,
        "coverage_change": 0,
        "improved": 0,
        "new_test": 0,
        "removed_test": 0,
        "duration_spike": 0,
        # Second-pass fuzzy matcher bucket: a test whose fingerprint
        # doesn't match across the two runs but whose ``suite::name``
        # is similar enough that it's almost certainly the same
        # logical test after a rename/refactor. Landed delta entries
        # also carry ``paired_by``, ``previous_test_name``, and
        # ``previous_test_fingerprint`` so the UI can render a "was:"
        # label alongside the current name.
        "renamed": 0,
    }

    # VIZ-507: every test's (before -> after) status, for the status-flow
    # Sankey. Unlike ``deltas`` this counts the unchanged tests too, so the
    # flows conserve: each side's total is that run's test count. A test
    # missing from one side is ``absent`` there (new / removed).
    transitions: dict[tuple[str, str], int] = {}

    def _bump(before: str, after: str, by: int = 1) -> None:
        transitions[(before, after)] = transitions.get((before, after), 0) + by

    deltas: list[dict[str, Any]] = []
    for fp in all_fingerprints:
        left_tc = left_tests.get(fp)
        right_tc = right_tests.get(fp)
        left_status = left_tc.status if left_tc else None
        right_status = right_tc.status if right_tc else None
        left_duration = left_tc.duration_ms if left_tc else None
        right_duration = right_tc.duration_ms if right_tc else None
        _bump(
            _status_bucket(left_status) if left_tc else TRANSITION_ABSENT,
            _status_bucket(right_status) if right_tc else TRANSITION_ABSENT,
        )

        classification = _classify(
            (left_status or "UNKNOWN") if left_tc else None,
            (right_status or "UNKNOWN") if right_tc else None, left_duration, right_duration,
        )
        if classification is None:
            continue
        counts[classification] = counts.get(classification, 0) + 1

        # Prefer the right-side name/suite when available (the "target"
        # run reflects the current state).
        display_tc = right_tc or left_tc
        delta_duration = (
            (right_duration - left_duration)
            if right_duration is not None and left_duration is not None
            else None
        )
        deltas.append({
            "test_fingerprint": fp,
            "test_name": display_tc.test_name if display_tc else None,
            "suite_name": display_tc.suite_name if display_tc else None,
            "left_status": str(left_status) if left_status else None,
            "right_status": str(right_status) if right_status else None,
            "left_duration_ms": left_duration,
            "right_duration_ms": right_duration,
            "delta_duration_ms": delta_duration,
            "classification": classification,
            "paired_by": "fingerprint",
            "previous_test_name": None,
            "previous_test_fingerprint": None,
        })

    # Second pass — fuzzy-pair the leftover removed_test + new_test
    # buckets so renamed tests stop landing as "gone + appeared". The
    # matcher only considers TestCases whose first-pass classification
    # was removed_test or new_test; everything else is already paired.
    fuzzy_removed = [
        left_tests[d["test_fingerprint"]]
        for d in deltas
        if d["classification"] == "removed_test"
    ]
    fuzzy_added = [
        right_tests[d["test_fingerprint"]]
        for d in deltas
        if d["classification"] == "new_test"
    ]
    fuzzy_pairs = _greedy_fuzzy_pair(fuzzy_removed, fuzzy_added)

    if fuzzy_pairs:
        paired_removed_fps = {r.test_fingerprint for r, _, _ in fuzzy_pairs}
        paired_added_fps = {a.test_fingerprint for _, a, _ in fuzzy_pairs}

        # Remove the originals — they'll be replaced by one paired delta
        # per (left, right) tuple below.
        deltas = [
            d for d in deltas
            if not (
                (d["classification"] == "removed_test" and d["test_fingerprint"] in paired_removed_fps)
                or (d["classification"] == "new_test" and d["test_fingerprint"] in paired_added_fps)
            )
        ]
        counts["removed_test"] -= len(paired_removed_fps)
        counts["new_test"] -= len(paired_added_fps)
        # A renamed pair is one test, not a removal plus an addition.
        for left_tc, right_tc, _score in fuzzy_pairs:
            _bump(_status_bucket(left_tc.status), TRANSITION_ABSENT, -1)
            _bump(TRANSITION_ABSENT, _status_bucket(right_tc.status), -1)
            _bump(_status_bucket(left_tc.status), _status_bucket(right_tc.status))

        for left_tc, right_tc, score in fuzzy_pairs:
            base_class = _classify(
                left_tc.status or "UNKNOWN", right_tc.status or "UNKNOWN",
                left_tc.duration_ms, right_tc.duration_ms,
            )
            # Same-status-passed pairs return None from _classify. We
            # still surface them in the diff (tagged as ``renamed``) so
            # the user sees the rename.
            classification = base_class or "renamed"
            counts[classification] = counts.get(classification, 0) + 1

            delta_duration = (
                (right_tc.duration_ms - left_tc.duration_ms)
                if right_tc.duration_ms is not None and left_tc.duration_ms is not None
                else None
            )
            deltas.append({
                # Right-side fingerprint wins — the post-rename identity
                # is how the user now refers to the test.
                "test_fingerprint": right_tc.test_fingerprint,
                "test_name": right_tc.test_name,
                "suite_name": right_tc.suite_name,
                "left_status": str(left_tc.status) if left_tc.status else None,
                "right_status": str(right_tc.status) if right_tc.status else None,
                "left_duration_ms": left_tc.duration_ms,
                "right_duration_ms": right_tc.duration_ms,
                "delta_duration_ms": delta_duration,
                "classification": classification,
                "paired_by": "fuzzy_name_match",
                "previous_test_name": left_tc.test_name,
                "previous_test_fingerprint": left_tc.test_fingerprint,
            })

    # Sort: most urgent categories first, then by largest duration delta.
    priority = {
        "new_failure": 0,
        "regressed": 1,
        "still_failing": 2,
        "duration_spike": 3,
        "removed_test": 4,
        "fixed": 5,
        "improved": 6,
        "new_test": 7,
        "renamed": 8,
        "coverage_change": 9,
    }
    deltas.sort(
        key=lambda d: (
            priority.get(d["classification"], 99),
            -(d["delta_duration_ms"] if d["delta_duration_ms"] is not None else 0),
        )
    )

    truncated = len(deltas) > _MAX_DELTA_ROWS
    if truncated:
        deltas = deltas[:_MAX_DELTA_ROWS]

    summaries = []
    rollup_available = {}
    for side, (run, rows) in zip(("left", "right"), sides):
        whole_run = _whole_run_scope(run, suite_key)
        measured = _has_rollup(run) if whole_run else availability[side] in ("complete", "empty")
        rollup_available[side] = measured
        summaries.append(_summary_dict(run, scoped_tests=None if whole_run else rows.scoped, suite_name=suite_name))
    left_summary, right_summary = summaries
    measured_delta = all(rollup_available.values())

    delta_pass_rate: Optional[float] = None
    if measured_delta and left_summary["pass_rate"] is not None and right_summary["pass_rate"] is not None:
        delta_pass_rate = round(float(right_summary["pass_rate"]) - float(left_summary["pass_rate"]), 3)

    delta_duration_ms: Optional[int] = None
    if measured_delta and left_summary["duration_ms"] is not None and right_summary["duration_ms"] is not None:
        delta_duration_ms = int(right_summary["duration_ms"]) - int(left_summary["duration_ms"])

    payload: dict[str, Any] = {
        "left": left_summary,
        "right": right_summary,
        # Fixed order (before, then after, by status order), zero flows dropped.
        "transitions": [
            {"before": before, "after": after, "count": count}
            for (before, after), count in sorted(
                transitions.items(),
                key=lambda item: (TRANSITION_ORDER.index(item[0][0]), TRANSITION_ORDER.index(item[0][1])),
            )
            if count > 0
        ],
        "scope": "suite" if suite_name else "run",
        "suite_name": suite_name,
        "selection": selection,
        "ai_report": None if data_gap else ai_report,
        "detail_availability": availability,
        "rollup_available": rollup_available,
        "coverage_changes": counts["coverage_change"],
        "delta_total": right_summary["total_tests"] - left_summary["total_tests"] if measured_delta else 0,
        "delta_passed": right_summary["passed_tests"] - left_summary["passed_tests"] if measured_delta else 0,
        "delta_failed": right_summary["failed_tests"] - left_summary["failed_tests"] if measured_delta else 0,
        "delta_broken": right_summary["broken_tests"] - left_summary["broken_tests"] if measured_delta else 0,
        "delta_skipped": right_summary["skipped_tests"] - left_summary["skipped_tests"] if measured_delta else 0,
        "delta_pass_rate": delta_pass_rate,
        "delta_duration_ms": delta_duration_ms,
        "new_failures": counts["new_failure"],
        "fixed": counts["fixed"],
        "still_failing": counts["still_failing"],
        "regressed": counts["regressed"],
        "improved": counts["improved"],
        "new_tests": counts["new_test"],
        "removed_tests": counts["removed_test"],
        "duration_spikes": counts["duration_spike"],
        "renamed": counts["renamed"],
        "test_deltas": deltas,
        "truncated": truncated,
        "data_gap": data_gap,
    }
    if include_ai_analysis:
        payload["ai_analysis_diff"] = ({"available": False, "reason": "comparison_detail_incomplete"} if data_gap
                                       else await _ai_analysis_diff(db, left_run, right_run))
    return payload


async def _ai_analysis_diff(db: AsyncSession, left_run: TestRun, right_run: TestRun) -> dict[str, Any]:
    """AIH-03 ``ai_analysis_diff`` (left = baseline, right = current). Never raises."""
    try:
        # Function-local: the read service imports this module (suite rules).
        from app.db.mongo import get_mongo_db
        from app.services.ai_history_read_service import compare_brief

        return await compare_brief(db, get_mongo_db(), baseline=left_run, run=right_run)
    except Exception:  # noqa: BLE001 -- a compare must never fail because of AI history
        return {"available": False, "reason": "ai_history_unavailable"}
