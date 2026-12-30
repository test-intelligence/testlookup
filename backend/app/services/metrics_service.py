"""Dashboard metrics aggregation service."""
import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Optional, cast

from sqlalchemy import ColumnElement, case, false, func, select
from sqlalchemy.ext.asyncio import AsyncSession


from app.models.postgres import Defect, Project, TestCase, TestRun
from app.services.defect_status import ACTIVE_STATUSES
from app.services.run_time import RUN_TIME_SQL, run_time_column
from app.services.analytics_scope import (
    ReleaseArg,
    SuiteArg,
    cache_identity,
    effective_suite_clause,
    release_filter_sql,
    row_or_live_label_clause,
    row_or_run_label_sql,
    run_touches_suite_clause,
    run_touches_suite_sql,
    scoped_text,
    suite_keys,
)

logger = logging.getLogger(__name__)


# The release-gate "P0" hard cap is expressed in the policy/UI's P0–P3
# vocabulary, but the ``defects.severity`` column only ever holds the values
# the promotion pipeline writes — CRITICAL/HIGH/MEDIUM/LOW (see
# ``defect_promotion_service._composite_to_severity`` and
# ``analytics_service._SEVERITY_FROM_PRIORITY``, where P0 → CRITICAL). No row is
# ever stored with the literal string "P0", so a ``severity == "P0"`` filter
# matches nothing and the cap can never fire. This constant is the single
# source of truth for that mapping; query with it, not the literal "P0".
P0_DEFECT_SEVERITY = "CRITICAL"


# ── STRAT-01: the member's own projects ─────────────────────────────────────
#
# ``allowed_project_ids`` on every query of the dashboard summary and the trend
# chart, with ``analytics_service._tenant_filter``'s semantics: a pinned
# ``project_id`` wins; otherwise ``None`` is the unrestricted ADMIN read, a set
# (a non-admin's All Projects) is ``IN`` that set, and an empty set reads
# nothing. Always ANDed with the unconditional active-project clause each query
# already carries. A non-admin must never reach these with ``None`` and no
# pinned project: ``None`` counts every project.


def _member_clause(column: Any, allowed_project_ids: frozenset[uuid.UUID]) -> ColumnElement[bool]:
    """The membership branch of ``_tenant_filter`` for an ORM column: ``IN``
    the sorted set, or FALSE for an empty one (fails closed)."""
    ids = sorted(allowed_project_ids, key=str)
    return column.in_(ids) if ids else false()


def _member_sql(params: dict, allowed_project_ids: Optional[frozenset[uuid.UUID]]) -> str:
    """The same for raw SQL on ``tr.project_id``, matching ``_tenant_filter``:
    ``""`` for ``None`` (the admin read), ``AND FALSE`` for an empty set, else
    ``AND tr.project_id IN (:pid_0, ...)`` with the ids bound as strings in
    sorted order. Mutates ``params``; a trailing space so it concatenates like
    the pinned fragment it replaces."""
    if allowed_project_ids is None:
        return ""
    ids = sorted(allowed_project_ids, key=str)
    if not ids:
        return "AND FALSE "
    for i, pid in enumerate(ids):
        params[f"pid_{i}"] = str(pid)
    placeholders = ", ".join(f":pid_{i}" for i in range(len(ids)))
    return f"AND tr.project_id IN ({placeholders}) "


def member_set_key(allowed_project_ids: frozenset[uuid.UUID]) -> str:
    """Cache-key material for a non-admin's aggregate: the first 16 hex of the
    sha256 of the sorted ids. Stable across processes (unlike ``hash()``), and
    two callers share an entry only when they can read exactly the same
    projects."""
    blob = ",".join(sorted(str(pid) for pid in allowed_project_ids))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


async def count_open_critical_defects(
    db: AsyncSession,
    project_id,
    release_id=None,
    *,
    allowed_project_ids: Optional[frozenset[uuid.UUID]] = None,
) -> int:
    """Count live (OPEN or IN_PROGRESS, ``ACTIVE_STATUSES``) CRITICAL defects
    (the canonical severity behind a policy "P0" hard cap) for a project. An
    in-progress P0 is not fixed, so it breaches the cap exactly like an open
    one (W06 DEF-01). Centralised so every release-gate call site
    counts the same set — the prior inline ``severity == "P0"`` filters
    (metrics readiness + release-council synth/deep) each matched nothing or
    the wrong severity, silently defeating the ``max_p0_defects`` cap.

    **``release_id`` narrows it to the defects that affect THAT release (F5).**
    Without it the release-scoped dashboard counted every open CRITICAL in the
    project, and a hard-cap breach forces NO_GO regardless of the pass-rate
    band — so asking about 2.4.0 returned red because of a P0 found in 2.3.0
    that nobody ever said affects 2.4.0. The release filter reached every
    number on that summary except the one able to veto all of them.

    Delegates rather than restating the rule. "Affects this release" is
    SQL narrowing PLUS a Python containment test, because ``affects_releases``
    is a portable JSON column whose search operators differ between Postgres
    and SQLite — a second copy of that would drift, and the two halves would
    stop agreeing about what blocks a release.

    Omitting ``release_id`` leaves the query below byte-identical, so every
    existing caller is unchanged.

    STRAT-01: ``allowed_project_ids`` (no project pinned) restricts every
    branch to the caller's projects. A release never widens it: the release
    branches drop any defect outside the set, whatever ``blocking_defects``
    returns.
    """
    from app.core.release_filter import is_unattributed

    member_ids = (
        None
        if project_id or allowed_project_ids is None
        else {str(pid) for pid in allowed_project_ids}
    )

    def _counts(defect: Any) -> bool:
        return (defect.severity or "").upper() == P0_DEFECT_SEVERITY and (
            member_ids is None or str(defect.project_id) in member_ids
        )

    if release_id is not None and not isinstance(release_id, (str, uuid.UUID)):
        # VIZ-201: several releases are OR. The Unattributed bucket among them
        # means "the project's open P0s" (below), which already contains every
        # release's blockers; otherwise the union of each release's blockers,
        # each defect counted once.
        ids = list(dict.fromkeys(str(item) for item in release_id))
        if len(ids) == 1:
            return await count_open_critical_defects(
                db, project_id, ids[0], allowed_project_ids=allowed_project_ids
            )
        if ids and not any(is_unattributed(item) for item in ids):
            from app.services.release_defect_service import blocking_defects

            seen: dict = {}
            for item in ids:
                for d in await blocking_defects(db, item, project_id):
                    if _counts(d):
                        seen[d.id] = d
            return len(seen)
        release_id = None

    if release_id is not None and not is_unattributed(release_id):
        from app.services.release_defect_service import blocking_defects

        # Not filtered by active project here: this path is already pinned to
        # one project_id, so the soft-deleted-project exclusion below (which
        # exists for the aggregate case) has nothing to protect against.
        found = await blocking_defects(db, release_id, project_id)
        return sum(1 for d in found if _counts(d))

    # The Unattributed bucket falls through on purpose: its runs belong to no
    # release, so the project's open P0s are the relevant set.
    conds = [
        Defect.resolution_status.in_(ACTIVE_STATUSES),
        Defect.severity == P0_DEFECT_SEVERITY,
        # Soft-deleted projects are excluded unconditionally. This feeds the
        # ``max_p0_defects`` hard cap, so without it a P0 on a project nobody
        # can open could block a release gate on a project that is live.
        Defect.project_id.in_(select(Project.id).where(Project.is_active.is_(True))),
    ]
    if project_id:
        conds.append(Defect.project_id == project_id)
    elif allowed_project_ids is not None:
        conds.append(_member_clause(Defect.project_id, allowed_project_ids))
    result = await db.execute(select(func.count(Defect.id)).where(*conds))
    return int(result.scalar() or 0)


# The canonical failed set, imported rather than re-declared: this constant
# already exists in four modules (flaky_signals, analysis_report_service,
# digest_content_service, agents.ingestion_agent) and they happen to agree
# today. A fifth copy is how they stop agreeing.
from app.services.flaky_signals import _FAILED_STATUSES  # noqa: E402


def _evaluated(passed: int, failed: int, broken: int) -> int:
    """Tests that actually produced a verdict — the pass-rate denominator.

    ``BROKEN`` (an infra/error result) MUST be in here. It was previously
    omitted, so a run of 10 passed / 0 failed / 2 broken reported a **100% pass
    rate** while a sixth of the suite never passed — a false headline, and one
    that feeds ``_compute_readiness()`` and the release-gate bands.

    Skips are excluded on purpose: a skipped test was never evaluated, so it
    belongs in neither numerator nor denominator.

    This matches the definition the rest of the codebase already uses --
    ``analysis_report_service`` ("evaluated = passed + failed + broken; skips
    don't count"), ``ingestion._executed`` and ``run_status`` -- and the same
    module's own flaky heuristic, which documents FAILED *or* BROKEN as "the
    canonical failed set used everywhere else".
    """
    return passed + failed + broken


def _suite_match_clause(suite_name: SuiteArg):
    """Match either per-case suite or run-level suite attribution.

    Live/SDK runs can stamp the suite on ``test_runs.primary_suite_name``
    before every test case has its own suite value, so dashboard filters need
    to honor both sources.

    The run-level arm is restricted to ``live_stream`` runs — the case it was
    written for, and the only one where "every case in this run belongs to
    ``primary_suite_name``" is actually true. Unrestricted it over-matched: a
    multi-``<testsuite>`` upload has an authoritative per-row ``suite_name``
    AND a run-level ``primary_suite_name`` naming just one of those suites, so
    filtering to that suite returned the WHOLE run.

    Measured on the live reference K3s install, project 2aefa4fa (Checkout Service), runs
    101+102 — ``trigger_source=api``, ``primary_suite_name='api'``, 12 cases
    each across suites api/regression/smoke. Scoped to ``api``: truth 10,
    this clause returned 24 (both runs entire), restricted clause returns 10.
    That fed ``active_defects`` and ``new_failures_24h``, and the latter drives
    the ``max_new_failures_24h`` release-gate cap.

    Nothing the fallback exists to serve is lost: on that deployment every
    NULL/blank per-row ``suite_name`` belongs to a ``live_stream`` run (13 of
    them; api and push have zero).

    Same shape as ``run_compare_service`` (#559) and ``test_management_service``
    (#560), and it mirrors ``analytics_service._effective_suite_sql()`` — the
    run-level label wins for live_stream, per-row wins for everything else.
    """
    return row_or_live_label_clause(suite_name)


#: TRND-05: the dashboard summary's payload shape, part of the cache key of the
#: routes that carry ``meta`` (``get_dashboard_summary``). Bump it when a field
#: those pages read is added, so an entry cached before it is never served.
SUMMARY_SHAPE_VERSION = 3


def pass_rate_delta_pp(cur: dict, prev: dict) -> Optional[float]:
    """TRND-05: the pass rate's move between two windows, in percentage points.

    ``trend`` beside it is the RELATIVE change, ``(cur - prev) / prev * 100``,
    which the Trends tile used to print as "pp": 80 % -> 88 % read "10pp"
    where the move is 8 pp. ``None`` when either window has no executions,
    because a 0 % read off an empty window is not a pass rate.
    """
    if not cur.get("total_executions") or not prev.get("total_executions"):
        return None
    return round(float(cur["pass_rate"]) - float(prev["pass_rate"]), 1)


#: D-25: a relative change ("Up 40% vs prev period") needs a previous window
#: with at least this many runs; below it the base is too thin to compare.
MIN_PREVIOUS_RUNS = 3
#: D-25: what a KPI says when there is no trustworthy previous window.
NO_EARLIER_PERIOD = "no earlier period to compare"


async def first_run_at(
    db: AsyncSession,
    project_id: str | uuid.UUID | None,
    *,
    allowed_project_ids: Optional[frozenset[uuid.UUID]] = None,
) -> Optional[datetime]:
    """D-24 / D-25: the scope's first run on the run clock (``start_time``,
    else ``created_at``), live projects only, or ``None`` with no run.

    Project-level: no suite or release filter, because "how long has this
    project existed" is what the minimum-history guards ask."""
    conditions: list[ColumnElement[bool]] = [
        TestRun.project_id.in_(select(Project.id).where(Project.is_active.is_(True)))
    ]
    if project_id:
        conditions.append(TestRun.project_id == project_id)
    elif allowed_project_ids is not None:
        conditions.append(_member_clause(TestRun.project_id, allowed_project_ids))
    result = await db.execute(select(func.min(run_time_column())).where(*conditions))
    value = result.scalar()
    # Not ``isinstance(value, datetime)``: a test that freezes the clock swaps
    # ``datetime`` for a subclass, and the driver's real datetime then fails it.
    if value is None or not hasattr(value, "tzinfo"):
        return None
    value = cast(datetime, value)
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def previous_window_comparable(
    first_run: Optional[datetime], prev_period_start: datetime, prev_runs: int
) -> bool:
    """D-25: a previous window is a fair base only when it lies wholly inside
    the project's history (its first run is no later than the window's start)
    and holds at least ``MIN_PREVIOUS_RUNS`` runs."""
    if first_run is None:
        return False
    return first_run <= prev_period_start and int(prev_runs or 0) >= MIN_PREVIOUS_RUNS


def relative_trend(cur_val: Any, prev_val: Any, *, comparable: bool) -> Optional[float]:
    """The relative change in percent, or ``None`` when there is nothing fair
    to compare against (``comparable`` false, or a zero base)."""
    if not comparable or not prev_val:
        return None
    return round(((float(cur_val) - float(prev_val)) / float(prev_val)) * 100, 1)


async def get_dashboard_summary(
    db: AsyncSession,
    project_id: str | None,
    days: int = 7,
    suite_name: SuiteArg = None,
    release_id: ReleaseArg = None,
    meta_builder: Optional[Callable[[], Awaitable[dict]]] = None,
    *,
    allowed_project_ids: Optional[frozenset[uuid.UUID]] = None,
) -> dict:
    """Compute all Executive Dashboard KPIs for a project.

    STRAT-01: with no ``project_id``, ``allowed_project_ids`` is the caller's
    horizon -- ``None`` the unrestricted ADMIN read (every active project), a
    set a non-admin's All Projects (only those projects, on every query and in
    the cache key), an empty set nothing. Ignored when a project is pinned.

    P3-6: Results are cached in Redis for 60 seconds to avoid re-aggregating
    thousands of test cases on every dashboard load.

    VIZ-204: ``meta_builder`` (the route's ``analytics_meta.build_meta``)
    makes the payload carry ``meta``, cached WITH it -- the totals query runs
    once per cache entry, not once per request. The payload's shape then
    differs from an entry written before ``meta`` existed, so the key carries
    ``schema=META_SCHEMA_VERSION``: an old entry is never served after a
    deploy. On a hit only ``meta.generated_at`` is refreshed; ``as_of`` stays
    the moment the numbers were read.
    """
    from app.services.cache_service import (
        CACHE_TTL_DASHBOARD,
        cache_get,
        cache_set,
        get_analytics_epoch,
    )

    # VIZ-201: the queries read these two; ``suite_key`` and ``release_id``
    # below are only the cache identity -- the single value itself (so a
    # single-value key is the pre-VIZ-201 key) or a canonical multi-value one.
    suite_filter = suite_keys(suite_name)
    release_filter = release_id
    suite_key = cache_identity(suite_filter)
    if release_filter is None or isinstance(release_filter, (str, uuid.UUID)):
        # One value (or none): exactly the object the key was built from before.
        release_id = release_filter
    else:
        release_id = cache_identity(str(item) for item in release_filter)
    # The release MUST reach the cache key, not only the query.
    #
    # This cache is Redis and the key carries no user identity, so a release
    # that scoped the query but not the key would serve one release's KPIs for
    # another ACROSS USERS for the whole TTL: the first reader to ask about a
    # release would poison the unfiltered dashboard for everyone else. That is
    # the same defect class as an SWR key missing a parameter, with a blast
    # radius of every viewer rather than one browser.
    #
    # Passed as a conditional kwarg rather than always-present, because
    # ``_build_cache_key`` renders every kwarg into the string: a permanent
    # ``release=`` segment would change the key for the no-release path and
    # orphan every existing entry, which is exactly the byte-identical
    # behaviour NFR1 promises callers who omit the axis.
    # Any: the values mix the release identity (str/UUID) and, conditionally,
    # an int schema version -- both are just cache-key material, never read
    # back typed.
    release_key: dict[str, Any] = {"release": release_id} if release_id else {}
    if meta_builder is not None:
        from app.services.analytics_meta import META_SCHEMA_VERSION

        # Conditional, like ``release`` above: a caller without ``meta`` keeps
        # the pre-VIZ-204 key and payload shape.
        release_key["schema"] = META_SCHEMA_VERSION
        # TRND-05: the payload grew ``avg_pass_rate_7d.pass_rate_delta_pp``,
        # which the pages behind this route (``meta``) read. An entry cached
        # before it carries no delta, so it is never served to them.
        release_key["shape"] = SUMMARY_SHAPE_VERSION
    # STRAT-01: the key's project slot is ``"all"`` for every unpinned read,
    # and nothing else in it names the caller. A non-admin's All Projects
    # (only their projects) must never share the admin's entry (every
    # project), nor another member's: the member set reaches the key. A
    # conditional kwarg like ``release`` above, so the admin and pinned keys
    # stay byte-identical. The epoch stays ``get_analytics_epoch(None)``, the
    # all-projects counter every project's mutation bumps.
    if not project_id and allowed_project_ids is not None:
        release_key["members"] = member_set_key(allowed_project_ids)
    # Read ONCE, before the query, and reuse for cache_set (VIZ-212).
    epoch = await get_analytics_epoch(project_id)
    cached: dict[str, Any] | None = await cache_get(
        "dashboard_summary_v2", project_id, epoch=epoch,
        days=days, suite=suite_key or "", **release_key
    )
    if cached is not None:
        if meta_builder is not None and isinstance(cached.get("meta"), dict):
            from app.services.analytics_meta import refreshed

            cached["meta"] = refreshed(cached["meta"])
        return cached

    now = datetime.now(timezone.utc)
    # Multi-day charts count exactly N UTC dates including today. Use that
    # same boundary for their headline, rather than an extra partial day.
    period_start = (
        now - timedelta(days=1)
        if days == 1
        else now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)
    )
    prev_period_start = period_start - timedelta(days=days)

    # ── Current period stats ──────────────────────────────
    cur = await _period_stats(
        db, project_id, period_start, now, suite_filter, release_filter,
        allowed_project_ids=allowed_project_ids,
    )
    prev = await _period_stats(
        db, project_id, prev_period_start, period_start, suite_filter, release_filter,
        allowed_project_ids=allowed_project_ids,
    )

    # D-25: "Up 2500%" against a previous window holding one partial day of a
    # new project is not a trend. The previous window must lie wholly inside
    # the project's history and hold MIN_PREVIOUS_RUNS runs; otherwise the
    # KPI has no trend and direction "none" ("no earlier period to compare").
    # ``pass_rate_delta_pp`` keeps its own guard too (both windows non-empty).
    comparable = previous_window_comparable(
        await first_run_at(db, project_id, allowed_project_ids=allowed_project_ids),
        prev_period_start,
        prev.get("total_runs") or 0,
    )

    def trend(cur_val, prev_val):
        return relative_trend(cur_val, prev_val, comparable=comparable)

    def direction(t):
        if not comparable:
            return "none"
        if t is None:
            return "flat"
        return "up" if t > 0 else "down"

    pass_rate = cur["pass_rate"]
    prev_pass_rate = prev["pass_rate"]
    pass_trend = trend(pass_rate, prev_pass_rate)
    # Review of D-25: the move in points follows the same rule, or Trends prints
    # "12 pp vs previous 7 days" beside Home's "no earlier period to compare".
    pass_delta_pp = pass_rate_delta_pp(cur, prev) if comparable else None

    # ``total_exec`` stays a RUN count: it is the "is there any evidence"
    # gate below (``if total_exec <= 0``) and the first argument of
    # ``_compute_readiness``, whose contract is runs. Changing it would alter
    # release-readiness semantics, which this fix deliberately does not touch.
    total_exec = cur["total_runs"]

    # The KPI is executions. It was previously fed ``total_runs``, so
    # "Total executions" showed 5 for 5 runs x 12 tests = 60 executions —
    # a 12x understatement against Coverage's ``total_executions`` on the
    # same data.
    total_executions = cur["total_executions"]
    total_exec_trend = trend(total_executions, prev["total_executions"])

    # Active defects (all open, not time-bounded)
    #
    # The live-project restriction is unconditional; the pin is added on top.
    # Previously the project filter existed only when one was named, so the
    # unscoped Overview KPI counted defects on soft-deleted projects. Measured
    # live: the KPI read **4** while the Defects page — which routes through
    # ``_tenant_filter`` and was fixed earlier — read **0**, because all four
    # OPEN defects belong to two deleted probe projects. Clicking the KPI
    # landed the user on an empty list.
    #
    # Sixth surface in this family, and the one the F-066 guard could not have
    # caught: that test scans for functions summing ``test_runs`` columns, and
    # this counts the ``defects`` table.
    defect_conditions: list[ColumnElement[bool]] = [
        # Live = OPEN or IN_PROGRESS (W06 DEF-01): an in-progress defect is still active.
        Defect.resolution_status.in_(ACTIVE_STATUSES),
        Defect.project_id.in_(select(Project.id).where(Project.is_active.is_(True))),
    ]
    if project_id:
        defect_conditions.append(Defect.project_id == project_id)
    elif allowed_project_ids is not None:
        defect_conditions.append(_member_clause(Defect.project_id, allowed_project_ids))
    defect_stmt = select(func.count(Defect.id))
    if suite_filter:
        defect_stmt = (
            defect_stmt
            .join(TestCase, Defect.test_case_id == TestCase.id)
            .join(TestRun, TestCase.test_run_id == TestRun.id)
        )
        defect_conditions.append(_suite_match_clause(suite_filter))
    defect_result = await db.execute(defect_stmt.where(*defect_conditions))
    active_defects = defect_result.scalar() or 0

    # Flaky tests (>20% failure rate over last 10 runs)
    flaky_count = await _count_flaky_tests(
        db, project_id, suite_filter, allowed_project_ids=allowed_project_ids
    )

    # New failures in last 24h.
    #
    # A "failure" is FAILED *or* BROKEN — the canonical set this module already
    # names three lines from here (see the ``_FLAKY_WINDOW_RUNS`` comment) and
    # applies in ``_evaluated`` and the trend query. This counter was the last
    # holdout: it matched FAILED only, so BROKEN results were absent from the
    # headline while simultaneously dragging the pass rate down beside it.
    #
    # Measured on a throwaway project holding 1 passed / 1 failed / 1 broken:
    # ``new_failures_24h`` reported **1** against a truth of 2, in the SAME
    # response where ``avg_pass_rate_7d`` reported 33.3% — i.e. 1/3, which only
    # works if BROKEN counts as a non-pass. One payload, two definitions.
    #
    # The trend query at ~line 328 carries a comment describing this exact bug
    # being fixed there ("a day whose only failures were BROKEN charted as a
    # flat 100%"); this is the same defect, one metric over.
    #
    # Second holdout, same shape, found 2026-08-16: this counter had no
    # active-project filter either, so DELETED projects kept voting. Measured
    # live on the unscoped dashboard: 301 reported against a truth of 23, with
    # 93 soft-deleted projects supplying the other 278. That is not a cosmetic
    # over-count — ``new_failures_24h`` feeds the ``max_new_failures_24h`` hard
    # cap below, so the headline verdict read **No-Go** on the strength of
    # failures belonging to projects the user had already deleted.
    #
    # ``_period_stats`` learned this in the same file ("44,315 executions where
    # only 192 belonged to live projects") and its comment says the filter is
    # unconditional on purpose. Same reasoning here: putting it behind
    # ``if project_id`` would guard only the branch that cannot over-count.
    yesterday = now - timedelta(hours=24)
    fail_conditions = [
        TestCase.status.in_(_FAILED_STATUSES),
        TestCase.created_at >= yesterday,
        TestRun.project_id.in_(select(Project.id).where(Project.is_active.is_(True))),
    ]
    if project_id:
        fail_conditions.append(TestRun.project_id == project_id)
    elif allowed_project_ids is not None:
        fail_conditions.append(_member_clause(TestRun.project_id, allowed_project_ids))
    if suite_filter:
        fail_conditions.append(_suite_match_clause(suite_filter))
    new_fail_result = await db.execute(
        select(func.count(TestCase.id))
        .join(TestRun)
        .where(*fail_conditions)
    )
    new_failures_24h = new_fail_result.scalar() or 0

    # Release readiness — None when there's no execution evidence so the UI /
    # CLI / MCP / report consumers can render a neutral "Pending" state instead
    # of falling through to RED on an empty dataset. When a per-project (or
    # system-default) ReleaseGatePolicy is active, its pass_rate_bands +
    # hard_caps drive the 4-colour band and the verdict so the dashboard
    # honours the configured thresholds.
    band: str | None = None
    downgrades: list[str] = []
    # W11 GATE-04: the policy is named beside its verdict, so the pages draw
    # its GO line and say which policy decided (None = the default bands).
    resolved: ReadinessPolicyResolved | None = None
    if total_exec <= 0:
        readiness = None
    else:
        # A policy LOOKUP, not a data read: with no project pinned the system
        # default policy applies, for an admin and a member alike (STRAT-01).
        resolved = await resolve_readiness_policy(db, project_id)
        policy_doc = resolved.rules if resolved else None
        if policy_doc is not None:
            bands_cfg = policy_doc.get("pass_rate_bands") or {}
            caps_cfg = policy_doc.get("hard_caps") or {}
            # Count open CRITICAL defects for the "P0" hard cap. The prior
            # ``severity == "P0"`` filter matched no rows (defects are stored
            # CRITICAL/HIGH/MEDIUM/LOW), so the cap silently never fired.
            active_p0 = await count_open_critical_defects(
                db, project_id, release_filter, allowed_project_ids=allowed_project_ids
            )
            classified = classify_with_policy(
                pass_rate=pass_rate,
                active_defects_p0=active_p0,
                flaky_count=flaky_count,
                new_failures_24h=new_failures_24h,
                bands=bands_cfg,
                hard_caps=caps_cfg,
            )
            band = classified["band"]
            downgrades = classified["downgrades"]
            verdict_to_legacy = {"GO": "GREEN", "CONDITIONAL": "AMBER", "NO_GO": "RED"}
            readiness = verdict_to_legacy[classified["verdict"]]
        else:
            readiness = _compute_readiness(total_exec, pass_rate, active_defects, flaky_count)

    result_dict = {
        "total_executions_7d": {
            "value": total_executions,
            "trend": total_exec_trend,
            "trend_direction": direction(total_exec_trend),
        },
        "avg_pass_rate_7d": {
            "value": round(pass_rate, 1),
            # ``trend`` stays the RELATIVE change in percent (other consumers
            # read it); a pass rate's move is told in percentage points.
            "trend": pass_trend,
            "trend_direction": direction(pass_trend),
            "pass_rate_delta_pp": pass_delta_pp,
            # F-067. This dashboard and the Summary Report legitimately compute
            # different pass rates — 81.0% here vs 83.3% there on the same
            # window — because they measure different populations. Both are
            # correct; the defect was that neither said so, leaving a user to
            # conclude one screen was lying.
            #
            # Neither was deleted: the unique-test basis is what makes the
            # Summary Report's counts agree with Coverage. So each surface now
            # declares its own basis, and the numbers stop looking like a
            # contradiction.
            "basis": PASS_RATE_BASIS_EXECUTIONS,
            "basis_label": PASS_RATE_BASIS_LABELS[PASS_RATE_BASIS_EXECUTIONS],
        },
        "active_defects": {
            "value": active_defects,
            "trend": None,
            "trend_direction": "flat",
        },
        "flaky_test_count": {
            "value": flaky_count,
            "trend": None,
            "trend_direction": "flat",
        },
        "new_failures_24h": {
            "value": new_failures_24h,
            "trend": None,
            "trend_direction": "flat",
        },
        "avg_duration_ms": {
            "value": cur["avg_duration_ms"],
            "trend": trend(cur["avg_duration_ms"] or 0, prev["avg_duration_ms"] or 0),
            "trend_direction": "flat",
        },
        "release_readiness": readiness,
        # 4-colour band + downgrade audit so the UI can render the
        # configured pass-rate verdict directly (and show *why* a band
        # was downgraded by hard caps). ``None`` when no policy is
        # resolved or when there's no run evidence.
        "release_readiness_band": band,
        "release_readiness_downgrades": downgrades,
        # W11 GATE-04: the policy the verdict above was decided by (cached
        # with it). None: no evidence in the window, or no policy resolved.
        "readiness_policy": resolved.public() if resolved else None,
    }
    if meta_builder is not None:
        result_dict["meta"] = await meta_builder()

    # P3-6: Cache the result for subsequent requests
    await cache_set(
        "dashboard_summary_v2",
        result_dict,
        project_id,
        ttl=CACHE_TTL_DASHBOARD,
        epoch=epoch,
        days=days,
        suite=suite_key or "",
        **release_key,
    )

    return result_dict


async def get_trend_data(
    db: AsyncSession,
    project_id: str | None,
    days: int = 7,
    suite_name: SuiteArg = None,
    release_id: ReleaseArg = None,
    *,
    allowed_project_ids: Optional[frozenset[uuid.UUID]] = None,
) -> list:
    """Return daily pass/fail/skip breakdown for the trend chart.

    ``allowed_project_ids``: as ``get_dashboard_summary`` (STRAT-01) -- with
    no project pinned, ``None`` is the admin read and a set restricts the
    series to those projects."""
    # The wire contract is UTC calendar-day buckets. A rolling ``now - N days``
    # cutoff can touch N+1 dates (the partial cutoff day plus today), while the
    # clients render exactly N cells and then sum every returned bucket. Start
    # at UTC midnight N-1 days ago so period_days and the payload agree.
    now = datetime.now(timezone.utc)
    period_start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
        days=days - 1
    )
    params: dict = {"period_start": period_start}
    # Soft-deleted projects are excluded UNCONDITIONALLY, and the pin is added
    # on top when a project is named.
    #
    # This previously read ``"AND tr.project_id = :project_id" if project_id
    # else ""`` — the exact shape ``_period_stats`` carried before it was fixed,
    # in this same module. Unscoped, nothing restricted the query, so the trend
    # chart aggregated every deleted project. Measured live at days=4:
    #
    #     trend series summed   44,061      <- all projects
    #     DB, live projects        192
    #     dashboard KPI            192      <- already fixed, so the chart and
    #                                          the number beside it disagreed
    #                                          by 229x on the same screen
    #
    # Fifth surface in this class (my_failures -> /runs -> dashboard summary ->
    # analytics -> ROI -> here). It survived the earlier pass because that pass
    # fixed the function the bug was measured in and did not sweep its
    # siblings in the same file.
    #
    # STRAT-01: unpinned, the caller's set (``_member_sql``: ``""`` for the
    # admin read, so that SQL is unchanged) takes the pin's place.
    project_filter = (
        "AND tr.project_id = :project_id "
        if project_id
        else _member_sql(params, allowed_project_ids)
    ) + "AND tr.project_id IN (SELECT id FROM projects WHERE is_active)"
    # Release scoping (S5-3b), same conditional-fragment shape as the project
    # pin above and as ``analytics_service._add_release_param``: appending
    # nothing when unasked keeps the plan — and the SQL text — identical to
    # what this function produced before the axis existed. The null-tolerant
    # alternative ``AND (:release_id IS NULL OR ...)`` cannot be resolved at
    # plan time and would cost the index on EVERY call, including the majority
    # that pass no release.
    release_filter = release_filter_sql(params, release_id)
    # 2026-05-15 bug fix: matching this filter via INNER JOIN test_cases
    # silently dropped every run whose ``test_cases`` rows weren't persisted
    # (a common state for live-stream ingest, which writes aggregates onto
    # ``test_runs`` first and per-case rows asynchronously). Filter via
    # ``primary_suite_name`` + EXISTS on test_cases as backup so runs with
    # valid aggregates but missing per-case rows still appear. Aggregates are
    # always read from ``tr.*`` since those columns are populated even when
    # ``test_cases`` is empty. The fragment lives in ``analytics_scope``.
    suite_filter = run_touches_suite_sql(params, suite_name)
    # Aggregates always come from ``test_runs`` columns. Even when a suite is
    # filtered, the run-level totals are correct for the runs that survive
    # the filter — and they exist whether or not test_cases rows do.
    select_values = """
        COALESCE(SUM(tr.passed_tests), 0)  AS passed,
        COALESCE(SUM(tr.failed_tests), 0)  AS failed,
        COALESCE(SUM(tr.skipped_tests), 0) AS skipped,
        COALESCE(SUM(tr.broken_tests), 0)  AS broken,
        COALESCE(SUM(tr.total_tests), 0)   AS total,
        -- Denominator is EVALUATED = passed + failed + broken, matching
        -- _evaluated() used by the dashboard headline. BROKEN was previously
        -- omitted here, so the trend line read 83.9% for the same window the
        -- headline reported 81.0% -- and a day whose only failures were BROKEN
        -- charted as a flat 100%. Skips stay out: never evaluated.
        COALESCE(
          SUM(tr.passed_tests) * 100.0
            / NULLIF(
                SUM(tr.passed_tests) + SUM(tr.failed_tests) + SUM(tr.broken_tests), 0
              ),
          0
        ) AS pass_rate
    """
    query = scoped_text(f"""
        SELECT
            DATE_TRUNC('day', {RUN_TIME_SQL} AT TIME ZONE 'UTC') AS day,
            {select_values}
        FROM test_runs tr
        WHERE {RUN_TIME_SQL} >= :period_start
          {project_filter}
          {release_filter}
          {suite_filter}
        GROUP BY day
        ORDER BY day ASC
    """, params)
    if project_id:
        params["project_id"] = str(project_id)
    result = await db.execute(query, params)
    rows = result.fetchall()

    # ISO yyyy-mm-dd is the wire format every consumer expects:
    # ``frontend/src/pages/CoveragePage.tsx::CadenceHeatmap`` and
    # ``frontend/src/pages/TrendsPage.tsx::buildCadenceCells`` both key
    # their date lookup with ``new Date().toISOString().slice(0, 10)``,
    # and ``OverviewPage`` builds ``${date}T00:00:00Z`` to compute
    # ``timeAgo``. Returning a locale-formatted ``"May 16"`` here made
    # every key miss, leaving the cadence heatmaps and trend timelines
    # empty even when run data existed.
    return [
        {
            "date": row.day.strftime("%Y-%m-%d"),
            "passed": int(row.passed),
            "failed": int(row.failed),
            "skipped": int(row.skipped),
            "broken": int(row.broken),
            "total": int(row.total),
            "pass_rate": round(float(row.pass_rate), 1),
        }
        for row in rows
    ]


# ── Pass-rate bases (F-067) ─────────────────────────────────────────────────
#
# Two surfaces compute a pass rate over different populations, and both are
# right for what they answer:
#
#   executions   — every test EXECUTION in the window. A test run 25 times
#                  contributes 25. This is what "how did CI behave?" means.
#   unique_tests — each distinct test once, carrying its latest status. This is
#                  what "how much of my suite is healthy?" means, and it is
#                  what makes the Summary Report agree with Coverage.
#
# Measured live on one project over 30 days: 47/58 executions = 81.0% against
# 10/12 unique tests = 83.3%. Neither is wrong. Shipping both UNLABELLED was.
PASS_RATE_BASIS_EXECUTIONS = "executions"
PASS_RATE_BASIS_UNIQUE_TESTS = "unique_tests"

PASS_RATE_BASIS_LABELS = {
    PASS_RATE_BASIS_EXECUTIONS: "per test execution",
    PASS_RATE_BASIS_UNIQUE_TESTS: "per unique test",
}


async def _period_stats(
    db: AsyncSession,
    project_id: str | None,
    start: datetime,
    end: datetime,
    suite_name: SuiteArg = None,
    release_id: ReleaseArg = None,
    *,
    allowed_project_ids: Optional[frozenset[uuid.UUID]] = None,
) -> dict:
    # D-19: the run time (start_time, else created_at), the clock of every chart.
    run_time = run_time_column()
    conditions = [run_time >= start, run_time < end]
    # Release scoping (S5-3b). Reads the DENORMALIZED column added in migration
    # 0152 rather than joining ``release_test_run_links``: a join would multiply
    # rows for a run linked to more than one release, inflating every SUM in
    # this function. Appended only when asked, so a caller that omits it builds
    # the identical statement it built before this axis existed.
    if release_id and not isinstance(release_id, (str, uuid.UUID)):
        # VIZ-201: several releases, OR within the dimension.
        from app.core.release_filter import release_predicate

        conditions.extend(release_predicate(list(release_id)))
    elif release_id:
        from app.core.release_filter import is_unattributed

        if is_unattributed(str(release_id)):
            conditions.append(TestRun.primary_release_id.is_(None))
        else:
            conditions.append(TestRun.primary_release_id == release_id)
    # DELETE /projects/{id} is a SOFT delete (is_active -> False). Scoped calls
    # already name one project, but the UNSCOPED dashboard aggregated over every
    # project ever created, deleted ones included: measured live at 44,315
    # executions where only 192 belonged to live projects — 99.6% of the
    # headline came from projects the user cannot open or navigate to.
    #
    # Unconditional on purpose. Sitting this behind `if project_id:` would put
    # it in the one branch that cannot over-count.
    conditions.append(
        TestRun.project_id.in_(select(Project.id).where(Project.is_active.is_(True)))
    )
    if project_id:
        conditions.append(TestRun.project_id == project_id)
    elif allowed_project_ids is not None:
        # STRAT-01: a non-admin's All Projects reads only their projects.
        conditions.append(_member_clause(TestRun.project_id, allowed_project_ids))
    suite_filter = suite_keys(suite_name)
    if suite_filter:
        # 2026-05-15 bug fix: live-stream runs persist their aggregates on
        # ``test_runs`` (passed_tests / failed_tests / total_tests) but
        # often DON'T persist per-test ``test_cases`` rows until later.
        # The previous implementation INNER-JOINed ``test_cases``, so a
        # legitimately populated suite returned 0 — dashboard panels +
        # trend chart all went blank when the user picked the suite.
        # Fix: filter by ``primary_suite_name`` directly (with EXISTS on
        # test_cases as a backup for older data where the run-level
        # suite label wasn't set), and read aggregates from ``test_runs``
        # columns which are always populated.
        from sqlalchemy import select as _select

        # ── F-080 ────────────────────────────────────────────────────────────
        # This branch used to select runs that TOUCH the suite and then sum
        # run-level aggregate columns (TestRun.passed_tests, .total_tests, …).
        # Those columns are whole-run totals and cannot be suite-scoped, so a
        # run containing three suites reported all three suites' tests under
        # every one of them: measured 60/60/60 executions where the truth was
        # 25/20/15, with an identical pass rate for each. The selector looked
        # like it worked and silently answered a different question.
        #
        # It was not a careless bug — the previous implementation INNER-JOINed
        # test_cases, and live-stream runs persist run aggregates BEFORE their
        # per-test rows, so a populated suite briefly returned 0 and blanked
        # the dashboard. That fix traded a wrong-zero for a wrong-total.
        #
        # Both are avoidable. Count per-test rows by EFFECTIVE suite (accurate
        # whenever rows exist), and fall back to run-level aggregates ONLY for
        # runs that have no per-test rows at all — which is exactly the
        # mid-ingest live-stream case the 2026-05-15 fix was protecting.
        # A bare ``exists()`` has no FROM of its own, so SQLAlchemy
        # auto-correlates EVERY table it mentions to the enclosing query --
        # here both TestCase and TestRun -- and the subquery is left with no
        # FROM at all. That raised InvalidRequestError ("returned no FROM
        # clauses due to auto-correlation") and 500'd every suite-filtered
        # dashboard request. Select from TestCase explicitly and correlate
        # ONLY TestRun, so TestCase stays the subquery's FROM in both the
        # TestCase-rooted query (a) and the TestRun-rooted queries below.
        # The run touches the suite (label, or an EXISTS on its rows) -- the
        # clause lives in ``analytics_scope`` with its correlation note.
        touches_suite = run_touches_suite_clause(suite_filter)
        in_suite = effective_suite_clause(suite_filter)
        assert touches_suite is not None and in_suite is not None  # suite_filter is non-empty
        conditions.append(touches_suite)

        # (a) Per-test rows, bucketed by effective suite. The effective-suite
        #     rule (run label wins for live_stream, per-case label otherwise)
        #     is the house pattern — see analytics_service._effective_suite_sql.
        case_row = (
            await db.execute(
                _select(
                    func.count(TestCase.id).label("total"),
                    func.coalesce(
                        func.sum(case((TestCase.status == "PASSED", 1), else_=0)), 0
                    ).label("passed"),
                    func.coalesce(
                        func.sum(case((TestCase.status == "FAILED", 1), else_=0)), 0
                    ).label("failed"),
                    func.coalesce(
                        func.sum(case((TestCase.status == "BROKEN", 1), else_=0)), 0
                    ).label("broken"),
                )
                .select_from(TestCase)
                .join(TestRun, TestRun.id == TestCase.test_run_id)
                .where(*conditions, in_suite)
            )
        ).one()

        # (b) Runs matching the suite that have NO per-test rows yet. Their
        #     run-level aggregates are the only evidence available, and
        #     excluding them is what blanked the dashboard before.
        no_rows = ~(
            _select(TestCase.id)
            .where(TestCase.test_run_id == TestRun.id)
            .correlate(TestRun)
            .exists()
        )
        pending_row = (
            await db.execute(
                _select(
                    func.coalesce(func.sum(TestRun.passed_tests), 0).label("passed"),
                    func.coalesce(func.sum(TestRun.failed_tests), 0).label("failed"),
                    func.coalesce(func.sum(TestRun.broken_tests), 0).label("broken"),
                    func.coalesce(func.sum(TestRun.total_tests), 0).label("total"),
                ).where(*conditions, no_rows)
            )
        ).one()

        # Run count and duration remain run-level facts — a run either is or is
        # not part of this suite's window; there is nothing to apportion.
        run_row = (
            await db.execute(
                _select(
                    func.count(TestRun.id).label("total_runs"),
                    func.avg(TestRun.duration_ms).label("avg_duration_ms"),
                ).where(*conditions)
            )
        ).one()

        sum_passed = int(case_row.passed or 0) + int(pending_row.passed or 0)
        sum_failed = int(case_row.failed or 0) + int(pending_row.failed or 0)
        sum_broken = int(case_row.broken or 0) + int(pending_row.broken or 0)
        sum_total = int(case_row.total or 0) + int(pending_row.total or 0)
        denom = _evaluated(sum_passed, sum_failed, sum_broken)
        pass_rate = (sum_passed / denom * 100.0) if denom else 0.0
        return {
            "total_runs": run_row.total_runs or 0,
            # MUST mirror the unscoped return below, key for key: the caller
            # reads ``cur["total_executions"]`` unconditionally. #492 added
            # that key to the unscoped branch and to the caller but not here,
            # so from 2026-08-08 every suite-filtered dashboard request raised
            # KeyError -> HTTP 500. Picking a suite on Overview took the whole
            # dashboard down.
            "total_executions": sum_total,
            "pass_rate": pass_rate,
            "avg_duration_ms": int(run_row.avg_duration_ms or 0),
        }
    # Weighted pass-rate across the period: sum of passed tests over the sum of
    # EVALUATED tests across every TestRun in the window. Weighted (not
    # ``AVG(TestRun.pass_rate)``) so a single tiny 0%-pass smoke run cannot drag
    # the headline down as if it were a full suite.
    result = await db.execute(
        select(
            func.count(TestRun.id).label("total_runs"),
            func.coalesce(func.sum(TestRun.passed_tests), 0).label("sum_passed"),
            func.coalesce(func.sum(TestRun.failed_tests), 0).label("sum_failed"),
            func.coalesce(func.sum(TestRun.broken_tests), 0).label("sum_broken"),
            func.coalesce(func.sum(TestRun.total_tests), 0).label("sum_total"),
            func.avg(TestRun.duration_ms).label("avg_duration_ms"),
        ).where(*conditions)
    )
    row = result.one()
    sum_passed = int(row.sum_passed or 0)
    sum_failed = int(row.sum_failed or 0)
    sum_broken = int(row.sum_broken or 0)
    denom = _evaluated(sum_passed, sum_failed, sum_broken)
    pass_rate = (sum_passed / denom * 100.0) if denom else 0.0
    return {
        "total_runs": row.total_runs or 0,
        # Test executions, NOT runs. These are different by a factor of the
        # suite size and were previously conflated: the dashboard KPI labelled
        # "Total executions" was fed ``total_runs`` and read 5 where Coverage
        # reported 60 for the same data.
        "total_executions": int(getattr(row, "sum_total", 0) or 0),
        "pass_rate": pass_rate,
        "avg_duration_ms": int(row.avg_duration_ms or 0),
    }


# A test is "flaky" for the dashboard headline when its recent history mixes
# passes and failures. Two invariants this heuristic must honour (both were
# silently broken before): the window is the most-recent N executions PER
# fingerprint (a test flaky months ago but stable since is NOT flaky now), and
# a "failure" is FAILED *or* BROKEN — the canonical failed set used everywhere
# else (see flaky_signals._FAILED_STATUSES). This is the cheap headline count;
# the Wilson-CI / ML flaky verdict lives in flaky_statistics / flaky_sentinel.
_FLAKY_WINDOW_RUNS = 10
_FLAKY_MIN_RUNS = 5
# The failure-ratio band. Below the floor the test is healthy; above the ceiling
# it is broken rather than intermittent.
#
# Named rather than inlined in the SQL because ``flaky_count_criteria()`` now
# publishes these to the summary report. A second literal would be a second
# source of truth for the same rule, and the report would keep claiming the old
# band the day someone widened the query.
_FLAKY_MIN_FAILURE_RATIO = 0.1
_FLAKY_MAX_FAILURE_RATIO = 0.9
# Minimum pass<->fail transitions ("flips") required inside the window.
#
# A failure RATIO alone is order-blind: a test that passed twice and has failed
# on every run since sits at 0.8 and used to be counted as flaky, even though it
# is a *persistent regression* — exactly the case flaky_signals._label() calls
# ``persistent_regression`` and explicitly refuses to put on the flake track.
#
# One flip is a state CHANGE (a test broke, or a test got fixed). Only from the
# second flip does the test return to a state it had already left, which is the
# actual signature of intermittency.
#
# Imported, not redefined: three read-path detectors independently re-derived
# flakiness from a ratio and each admitted stable regressions. flaky_signals owns
# the canonical value so they cannot drift apart again.
from app.services.flaky_signals import (  # noqa: E402
    MIN_FLIPS_FOR_INTERMITTENCY as _FLAKY_MIN_FLIPS,
)


def flaky_count_criteria() -> dict[str, int | float]:
    """The rule this count applies, as data, so a surface can publish it.

    BUG-007: a user read "0 flaky" on the summary report beside a flaky test on
    Flaky Coach and reasonably called it a contradiction. Both numbers were
    right under their own rule and neither rule was visible:

    * here — each test's last ``window_runs`` executions, needing at least
      ``min_runs`` of them, a failure ratio inside 10-90%, and ``min_flips``
      pass<->fail transitions;
    * Flaky Coach — a 30-day window needing only 3 runs.

    Measured live on 2026-09-21, the two disagreed on 2 of 5 projects. The
    project the user was looking at held one test with **3 runs**
    (FAILED/PASSED/FAILED): enough for Flaky Coach, below ``min_runs`` here.

    The thresholds are deliberately NOT unified. This count feeds the
    ``max_flaky_count`` hard cap (``_evaluate_hard_caps``) and the readiness
    score, so moving it moves release verdicts; a display problem must not be
    fixed by changing a gate. What was missing is the rule travelling with the
    number, which is what this returns.
    """
    return {
        "window_runs": _FLAKY_WINDOW_RUNS,
        "min_runs": _FLAKY_MIN_RUNS,
        "min_flips": _FLAKY_MIN_FLIPS,
        "min_failure_ratio": _FLAKY_MIN_FAILURE_RATIO,
        "max_failure_ratio": _FLAKY_MAX_FAILURE_RATIO,
    }


async def _count_flaky_tests(
    db: AsyncSession,
    project_id: str | None,
    suite_name: SuiteArg = None,
    *,
    allowed_project_ids: Optional[frozenset[uuid.UUID]] = None,
) -> int:
    """Count tests that show the flaky pattern over their last
    ``_FLAKY_WINDOW_RUNS`` executions.

    Two conditions, both required:

    * failure ratio inside 10%-90% (it neither always passes nor always fails), and
    * at least ``_FLAKY_MIN_FLIPS`` pass<->fail transitions *in run order*.

    The second condition is what separates a flake from a regression. Without it
    the count was order-blind and a permanently-broken test was reported as
    flaky, which points a QA lead away from a real bug (and inflates the
    "known flaky" figure on the summary report)."""
    # Third holdout of the soft-delete class (2026-08-16). DELETE /projects/{id}
    # only flips ``is_active``, so without this the flaky headline counted
    # fingerprints whose entire history belongs to deleted projects: measured
    # live at 27 against a truth of 24. Unconditional, like its siblings — the
    # scoped branch cannot over-count, so guarding only that one guards nothing.
    active_filter = (
        "tr.project_id IN (SELECT id FROM projects WHERE is_active)"
    )
    params: dict = {}
    if project_id:
        project_filter = f"WHERE {active_filter} AND tr.project_id = :project_id"
    elif allowed_project_ids is not None:
        # STRAT-01: a non-admin's All Projects counts only their projects.
        project_filter = f"WHERE {active_filter} {_member_sql(params, allowed_project_ids)}"
    else:
        project_filter = f"WHERE {active_filter}"
    suite_join = "JOIN test_cases tc ON tc.id = tch.test_case_id" if suite_keys(suite_name) else ""
    # ``project_filter`` now always emits a WHERE (the active-project clause is
    # unconditional), so the suite clause is always a conjunct. The old
    # "WHERE if there is no project filter" branch is gone rather than left
    # unreachable — a dead branch here would silently drop the active-project
    # clause the day someone made the project filter conditional again.
    suite_filter = row_or_run_label_sql(params, suite_name)
    # Canonical chronological order is the natural numeric chunks in the
    # free-form build number, then the raw value and persistence timestamp.
    # The ranking below reverses that order to retain the newest N; ``seq``
    # reverses ``rn`` again before LAG computes adjacent flips. Persistence
    # order alone is invalid because sharded ingestion can commit ui-10 before
    # ui-2.
    dialect_name = getattr(
        getattr(getattr(db, "bind", None), "dialect", None),
        "name",
        "postgresql",
    )
    if dialect_name == "sqlite":
        # The semantic regression harness runs the production query on SQLite,
        # whose fixture predates build_number and which has neither PostgreSQL
        # regex operators nor bigint arrays. Its timestamps are deliberately
        # chronological, so retain that harness's equivalent ordering there.
        natural_build_key = "tch.created_at"
        build_tiebreaker = ""
    else:
        natural_build_key = """
            CASE WHEN tr.build_number ~ '[0-9]'
                 THEN string_to_array(
                          trim(regexp_replace(tr.build_number, '[^0-9]+', ' ', 'g')),
                          ' '
                      )::bigint[]
                 ELSE NULL END
        """
        build_tiebreaker = "tr.build_number DESC,"
    # Rank each fingerprint's history newest-first, keep only the last N, then
    # apply the flaky ratio over that bounded window. Without the window the
    # HAVING scanned all history, so a fingerprint's flaky flag could only ever
    # accumulate — a test never "recovered" once flaky.
    # `seq` re-reads the bounded window in ASCENDING run order (rn DESC undoes
    # the newest-first ranking) so LAG() compares each execution with the one
    # that actually preceded it, and a flip is a genuine adjacent change. A
    # skipped run is no result, so it is compared with other skipped runs only
    # and never flips (``flaky_signals.count_flips``).
    query = scoped_text(f"""
        SELECT COUNT(DISTINCT fingerprint) FROM (
            SELECT fingerprint
            FROM (
                SELECT
                    fingerprint,
                    is_failed,
                    LAG(is_failed) OVER (
                        PARTITION BY fingerprint, has_result ORDER BY rn DESC
                    ) AS prev_failed
                FROM (
                    SELECT
                        tch.test_fingerprint AS fingerprint,
                        CASE WHEN tch.status IN ('FAILED', 'BROKEN') THEN 1 ELSE 0 END AS is_failed,
                        CASE WHEN tch.status IN ('PASSED', 'FAILED', 'BROKEN') THEN 1 ELSE 0 END AS has_result,
                        ROW_NUMBER() OVER (
                            PARTITION BY tch.test_fingerprint
                            ORDER BY {natural_build_key} DESC NULLS FIRST,
                                     {build_tiebreaker}
                                     tch.created_at DESC,
                                     tch.id DESC
                        ) AS rn
                    FROM test_case_history tch
                    JOIN test_runs tr ON tr.id = tch.test_run_id
                    {suite_join}
                    {project_filter}
                    {suite_filter}
                ) ranked
                WHERE rn <= {_FLAKY_WINDOW_RUNS}
            ) seq
            GROUP BY fingerprint
            HAVING COUNT(*) >= {_FLAKY_MIN_RUNS}
               AND COUNT(*) FILTER (WHERE is_failed = 1) * 1.0 / COUNT(*)
                   BETWEEN {_FLAKY_MIN_FAILURE_RATIO} AND {_FLAKY_MAX_FAILURE_RATIO}
               AND COUNT(*) FILTER (
                       WHERE prev_failed IS NOT NULL AND prev_failed <> is_failed
                   ) >= {_FLAKY_MIN_FLIPS}
        ) flaky
    """, params)
    if project_id:
        params["project_id"] = str(project_id)
    result = await db.execute(query, params)
    return result.scalar() or 0


def _compute_readiness(
    total_runs: int,
    pass_rate: float,
    active_defects: int,
    flaky_count: int,
) -> str | None:
    """Hardcoded fallback verdict — used when no project policy is resolved.

    Returns GREEN / AMBER / RED, or None when there's no evidence to grade
    (no runs in the window). Without any data the previous rule chain fell
    through to RED, which is misleading — "no data" is a neutral state.
    """
    if total_runs <= 0:
        return None
    if pass_rate >= 95 and active_defects == 0 and flaky_count <= 5:
        return "GREEN"
    if pass_rate >= 85 and active_defects <= 5:
        return "AMBER"
    return "RED"


# Ordered worst → best so a downgrade is a leftward step.
_BAND_ORDER: list[str] = ["red", "orange", "yellow", "green"]


def classify_with_policy(
    pass_rate: float,
    active_defects_p0: int,
    flaky_count: int,
    new_failures_24h: int,
    bands: dict,
    hard_caps: dict,
) -> dict:
    """Resolve the 4-band colour + GO/CONDITIONAL/NO_GO verdict using a
    project policy. Pure function — no DB access — so it's trivially
    unit-testable and can be reused by ``/release-gate`` and the dashboard.

    Args:
      pass_rate: weighted pass-rate for the period (0-100).
      active_defects_p0: count of OPEN P0 defects in the project.
      flaky_count: live flaky-test count from ``_count_flaky_tests``.
      new_failures_24h: new-failure count from the last 24h.
      bands: ``{"orange_min", "yellow_min", "green_min"}`` from the policy.
      hard_caps: ``{"max_p0_defects", "max_flaky_count", "max_new_failures_24h"}``.

    Returns:
      ``{band, verdict, downgrades}`` — ``band`` is one of red/orange/yellow/green;
      ``verdict`` is GO/CONDITIONAL/NO_GO; ``downgrades`` lists which hard caps
      fired so the UI can show "downgraded from green → orange (P0 defect, flaky)".
    """
    green_min = float(bands.get("green_min", 99.0))
    yellow_min = float(bands.get("yellow_min", 95.0))
    orange_min = float(bands.get("orange_min", 90.0))

    if pass_rate >= green_min:
        idx = 3  # green
    elif pass_rate >= yellow_min:
        idx = 2  # yellow
    elif pass_rate >= orange_min:
        idx = 1  # orange
    else:
        idx = 0  # red

    downgrades: list[str] = []
    max_p0 = int(hard_caps.get("max_p0_defects", 0) or 0)
    max_flaky = int(hard_caps.get("max_flaky_count", 0) or 0)
    max_new_fail = int(hard_caps.get("max_new_failures_24h", 0) or 0)
    if active_defects_p0 > max_p0:
        downgrades.append(f"p0_defects:{active_defects_p0}>{max_p0}")
    if max_flaky > 0 and flaky_count > max_flaky:
        downgrades.append(f"flaky:{flaky_count}>{max_flaky}")
    if max_new_fail > 0 and new_failures_24h > max_new_fail:
        downgrades.append(f"new_failures_24h:{new_failures_24h}>{max_new_fail}")

    # A hard cap is a HARD blocker: any breach forces NO_GO regardless of the
    # pass-rate band. Previously each breach only stepped the band one notch,
    # and yellow still mapped to GO — so an otherwise-green run with open P0
    # defects (or flaky / new-failure breaches) still shipped GO, which made
    # the "hard cap" advisory at best. The band is pinned to red to match the
    # blocking verdict; ``downgrades`` records exactly which caps fired.
    if downgrades:
        return {"band": "red", "verdict": "NO_GO", "downgrades": downgrades}

    band = _BAND_ORDER[idx]
    verdict = (
        "GO" if band == "green"
        else "GO" if band == "yellow"
        else "CONDITIONAL" if band == "orange"
        else "NO_GO"
    )
    return {"band": band, "verdict": verdict, "downgrades": downgrades}


async def _resolve_active_policy_for_project(
    db: AsyncSession, project_id: str | None
) -> tuple[dict, str, int, str] | None:
    """Return ``(rules, policy_id, version, level)`` for the policy in force.

    Standard precedence: project-active → system-default (``project_id IS
    NULL``, ``is_active=True``). ``level`` is ``"project"`` or ``"system"``
    accordingly. ``None`` when no policy row matches, which is how callers know
    to fall back to the hardcoded thresholds.

    The identity is returned alongside the document because a caller that lets
    a policy change a verdict has to be able to say WHICH policy did it —
    ``/release-gate`` reported a band-driven ``CONDITIONAL_GO`` while its
    provenance fields still said ``policy_level: "hardcoded", policy_id: null``
    (TL-2026-09-19-01-008). Resolving both here keeps one implementation of the
    precedence rule; a second lookup beside this one would be free to drift
    from it.
    """
    from app.models.postgres import ReleaseGatePolicy

    columns = (
        ReleaseGatePolicy.rules,
        ReleaseGatePolicy.id,
        ReleaseGatePolicy.version,
    )

    if project_id:
        result = await db.execute(
            select(*columns)
            .where(
                ReleaseGatePolicy.project_id == project_id,
                ReleaseGatePolicy.is_active.is_(True),
            )
            .order_by(ReleaseGatePolicy.version.desc())
            .limit(1)
        )
        row = result.first()
        if row and row[0]:
            return row[0], str(row[1]), int(row[2]), "project"

    result = await db.execute(
        select(*columns)
        .where(
            ReleaseGatePolicy.project_id.is_(None),
            ReleaseGatePolicy.is_active.is_(True),
        )
        .order_by(ReleaseGatePolicy.version.desc())
        .limit(1)
    )
    row = result.first()
    if row and row[0]:
        return row[0], str(row[1]), int(row[2]), "system"
    return None


async def _resolve_policy_for_project(db: AsyncSession, project_id: str | None) -> dict | None:
    """The active policy document (JSON) for a project, or ``None``.

    Thin wrapper over :func:`_resolve_active_policy_for_project` so the
    precedence rule has exactly one implementation.
    """
    resolved = await _resolve_active_policy_for_project(db, project_id)
    return resolved[0] if resolved else None


# W11 GATE-04: the levels a resolved readiness policy reports (the summary's
# ``readiness_policy.level``); "default" is the pages' word for "none resolved".
READINESS_POLICY_LEVELS = ("project", "system")

_BAND_KEYS = ("orange_min", "yellow_min", "green_min")


@dataclass(frozen=True, slots=True)
class ReadinessPolicyResolved:
    """The policy the summary's verdict was decided by, with its name.

    ``rules`` is the document :func:`classify_with_policy` reads; ``public()``
    is the ``ReadinessPolicy`` shape the summary carries (and caches), so the
    pages can draw the policy's GO line and name it.
    """

    rules: dict
    id: str
    version: int
    level: str
    name: str

    def public(self) -> dict:
        from app.models.schemas import PolicyPassRateBands

        defaults = PolicyPassRateBands()
        raw = self.rules.get("pass_rate_bands") if isinstance(self.rules, dict) else None
        configured = raw if isinstance(raw, dict) else {}
        bands: dict[str, float] = {}
        for key in _BAND_KEYS:
            # Per key: a policy that states only yellow_min keeps the default
            # orange / green lines -- exactly what classify_with_policy reads.
            value = configured.get(key)
            try:
                bands[key] = float(value) if value is not None else float(getattr(defaults, key))
            except (TypeError, ValueError):
                bands[key] = float(getattr(defaults, key))
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "level": self.level,
            "bands": bands,
        }


async def resolve_readiness_policy(
    db: AsyncSession, project_id: str | None
) -> ReadinessPolicyResolved | None:
    """The policy in force for ``project_id`` (project, else system), named.

    :func:`_resolve_active_policy_for_project` stays the ONE precedence
    implementation (and its three-column SELECT is not widened: the council's
    tests fake that row); the name is ONE more statement keyed on the resolved
    id, run only when a policy resolved.
    """
    from app.models.postgres import ReleaseGatePolicy

    resolved = await _resolve_active_policy_for_project(db, project_id)
    if not resolved:
        return None
    rules, policy_id, version, level = resolved
    try:
        key: uuid.UUID | str = uuid.UUID(str(policy_id))
    except (TypeError, ValueError):
        key = policy_id
    result = await db.execute(
        select(ReleaseGatePolicy.name).where(ReleaseGatePolicy.id == key)
    )
    name = result.scalar()
    if not isinstance(name, str) or not name.strip():
        # A test double (or a row gone between the two reads) still names the
        # version, never an empty label.
        name = f"Policy v{version}"
    return ReadinessPolicyResolved(
        rules=rules, id=str(policy_id), version=int(version), level=level, name=name
    )
