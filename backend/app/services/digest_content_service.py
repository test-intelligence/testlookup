"""
Digest Content Service — generates actionable quality digest from recent run data.

Produces summaries of regressions, blockers, top clusters, trend deltas, and
flaky tests for a given project and time period.

PMF US-7.4 (delta digests): when the caller passes ``since`` (the previous
successful send for the subscription — ``DigestSubscription.last_delivered_at``
is the watermark), the digest is structured around WHAT CHANGED in the window
[since, now]: new failures (count + top 3), newly flaky, fixed/recovered,
quarantine debt, and gate-verdict changes. Absolute totals stay as a
secondary line. A window with no changes renders as a one-liner (or is
skipped entirely, per the subscription's ``send_when_unchanged``).

Proactive narratives: the delta additionally carries
``investigations`` — completed Investigator verdicts in the window (count +
top ≤2 by confidence) — rendered as ONE clearly AI-labeled line; windows
with zero completed investigations add nothing (not even an empty line),
and the zero-change predicate ignores investigations entirely (they are
informational, never a "change"). Weekly project digests also fold in the
flaky-debt review drafts for teams WITHOUT a US-7.3 channel (teams WITH a
channel get theirs directly via ``flaky_debt_review``). All narrative text
is quoted from stored investigation verdicts — generating a digest makes
NO LLM calls (guarded by ``tests/test_proactive_narratives.py``).

Saved views (W09 NTF-04): ``generate_digest(..., scope=...)`` takes the
``DigestScope`` that ``digest_scope_service.resolve_digest_scope`` built for a
subscription's report view. ``scope=None`` and ``PROJECT_SCOPE`` emit exactly
the statements and the dict they always did. A FILTERED scope adds the view's
predicates to every statement -- runs by ``TestRun.primary_release_id`` (one
row per run, never a join through release links) and by
``analytics_scope.run_in_suite_scope_clause``; test-case rows by
``effective_suite_clause`` (a ``COALESCE``: no OR across tables); quarantine
rows by ``suite_label_clause`` (a quarantine is a standing decision about a
test, so no release predicate) -- shortens the period to the view's window
when that is shorter, and leaves out the two project-wide sections (flaky debt
by team, hours saved), which it says.

Release verdict (W11 GATE-08b, D15): ``generate_digest(...,
with_release_verdict=True)`` adds the RELEASE-level verdict of the digest's
release -- the one release a saved view names, else the project's active
release -- read in ONE statement after every other (``digest_release_verdict``).
The default (False) emits exactly the statements and the dict it always did.
A release never evaluated reads "not evaluated yet", never GO; the run-level
``ReleaseDecision`` lines keep their own label and vocabulary.

Archived projects (W32 F-W30-7): an all-projects digest (``project_id=None``)
reads active projects only; whether a project-scoped digest of an archived
project is sent at all is not this function's decision (F-W32-2).
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from sqlalchemy import Float, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.models.postgres import (
    AgentInvestigation,
    FailureCluster,
    FlakyQuarantineRequest,
    FlakyQuarantineStatus,
    Project,
    Release,
    ReleaseDecision,
    ReleaseGateDecision,
    TestCase,
    TestRun,
    TestStatus,
)
from app.services.analytics_scope import (
    effective_suite_clause,
    run_in_suite_scope_clause,
    suite_label_clause,
)
from app.services.cluster_snapshot import is_current_snapshot
from app.services.digest_scope_service import DigestScope, scope_info, slack_text

logger = logging.getLogger("services.digest_content")

_FAILED_STATUSES = (TestStatus.FAILED.value, TestStatus.BROKEN.value)

# Quarantine states that count as "debt" — actively enforced entries.
_ACTIVE_QUARANTINE_STATUSES = (
    FlakyQuarantineStatus.QUARANTINED.value,
    FlakyQuarantineStatus.RECHECK_SCHEDULED.value,
    FlakyQuarantineStatus.RE_QUARANTINED.value,
)

# Human display names for the Investigator's fixed hypothesis ids (AI-7 —
# shared with the attached analysis report's investigations section).
CAUSE_DISPLAY: dict[str, str] = {
    "infra": "infrastructure",
    "commit": "code change",
    "environment": "environment drift",
    "known_flaky": "known-flaky",
    "regression": "regression",
    "unknown": "unknown",
}

# How many top verdicts the delta carries (AI-7 spec: ≤2).
_INVESTIGATION_TOP_N = 2


def is_zero_change(delta: dict) -> bool:
    """A delta window with no new failures, no newly flaky, no recoveries
    and no gate change is a zero-change window (quarantine debt is a
    standing stock, not a change — it does not block the one-liner).
    Completed investigations are informational and deliberately ignored."""
    return (
        int(delta.get("new_failures") or 0) == 0
        and int(delta.get("newly_flaky") or 0) == 0
        and int(delta.get("recovered") or 0) == 0
        and delta.get("gate_change") is None
    )


def _filtered(scope: DigestScope | None) -> bool:
    return scope is not None and scope.is_filtered


def _release_predicate(scope: DigestScope) -> list[Any]:
    """The view's releases, by the run's denormalised primary release."""
    if not scope.release_ids:
        return []
    return [TestRun.primary_release_id.in_([uuid.UUID(rid) for rid in scope.release_ids])]


def _run_predicates(scope: DigestScope | None) -> list[Any]:
    """A filtered view's predicates on a statement over ``TestRun``; ``[]``
    otherwise, so an unfiltered statement is the one it always was."""
    if scope is None or not scope.is_filtered:
        return []
    suite = run_in_suite_scope_clause(scope.suites)
    return _release_predicate(scope) + ([suite] if suite is not None else [])


def _case_predicates(scope: DigestScope | None) -> list[Any]:
    """The same on a ``TestCase`` statement that joins ``TestRun``: the row's
    EFFECTIVE suite (a live-stream run's rows carry no suite of their own)."""
    if scope is None or not scope.is_filtered:
        return []
    suite = effective_suite_clause(scope.suites)
    return _release_predicate(scope) + ([suite] if suite is not None else [])


def _quarantine_predicates(scope: DigestScope | None) -> list[Any]:
    """Quarantine rows by their suite only: a quarantine is a standing
    decision about a test, not about a release."""
    if scope is None or not scope.is_filtered:
        return []
    suite = suite_label_clause(FlakyQuarantineRequest.suite_name, scope.suites)
    return [suite] if suite is not None else []


def _active_projects_clause() -> ColumnElement[bool]:
    """F-W30-7 (W32): an all-projects digest reads ACTIVE projects only.

    An archived project (``projects.is_active = false``, W17 ADM-04) keeps its
    runs, but its runs, pass rate, clusters and blockers must not count in an
    all-projects digest. An uncorrelated IN-subquery, so ONE form serves both
    statements that skip the project filter (the runs read and the previous
    period's aggregate, which has no FROM entity to join onto); every later
    statement is keyed on the runs' ids and narrows with them. Applied ONLY on
    the ``project_id is None`` branch: the project path's statements stay
    byte-identical (the compiled-SQL pins in ``tests/test_digest_scope.py``).
    """
    return TestRun.project_id.in_(select(Project.id).where(Project.is_active.is_(True)))


async def compute_digest_deltas(
    db: AsyncSession,
    project_id: uuid.UUID,
    since: datetime,
    now: datetime | None = None,
    *,
    scope: DigestScope | None = None,
) -> dict:
    """Changes in the window [since, now] for one project.

    * new failures — fingerprints that FAILED/BROKEN in the window but not
      in the equal-length pre-window (i.e. they were not already failing at
      the watermark); count + top 3 by in-window failure count.
    * newly flaky — flaky-quarantine candidates detected in the window.
    * recovered — fingerprints that failed in the pre-window and have >= 1
      pass and zero fails in the window.
    * quarantine debt — standing stock: active entries, of which stale
      (past ``stale_at``) and ready-to-promote (US-5.4/5.5 lifecycle fields).
    * gate change — latest ReleaseDecision recommendation before the window
      vs. the latest inside it, when both exist and differ.

    A filtered ``scope`` (W09 NTF-04) narrows every statement to the view's
    releases and suites; ``None`` / ``PROJECT_SCOPE`` change nothing.
    """
    now = now or datetime.now(timezone.utc)
    window = now - since if now > since else timedelta(days=1)
    pre_start = since - window
    case_scope = _case_predicates(scope)
    run_scope = _run_predicates(scope)
    quarantine_scope = _quarantine_predicates(scope)

    # ── Failed fingerprints in window (with names + counts) ─────────────
    window_failed_rows = (
        await db.execute(
            select(
                TestCase.test_fingerprint,
                func.max(TestCase.test_name).label("test_name"),
                func.count(TestCase.id).label("fail_count"),
            )
            .join(TestRun, TestRun.id == TestCase.test_run_id)
            .where(
                TestRun.project_id == project_id,
                TestCase.created_at >= since,
                TestCase.created_at < now,
                TestCase.status.in_(_FAILED_STATUSES),
                TestCase.test_fingerprint.isnot(None),
                *case_scope,
            )
            .group_by(TestCase.test_fingerprint)
        )
    ).all()
    window_failed = {
        row.test_fingerprint: (row.test_name, int(row.fail_count))
        for row in window_failed_rows
    }

    # ── Pre-window failed fingerprints (were already failing) ───────────
    pre_failed_rows = (
        await db.execute(
            select(TestCase.test_fingerprint)
            .join(TestRun, TestRun.id == TestCase.test_run_id)
            .where(
                TestRun.project_id == project_id,
                TestCase.created_at >= pre_start,
                TestCase.created_at < since,
                TestCase.status.in_(_FAILED_STATUSES),
                TestCase.test_fingerprint.isnot(None),
                *case_scope,
            )
            .distinct()
        )
    ).all()
    pre_failed = {row[0] for row in pre_failed_rows}

    new_failure_fps = [fp for fp in window_failed if fp not in pre_failed]
    new_failure_fps.sort(key=lambda fp: -window_failed[fp][1])
    new_failures_top = [window_failed[fp][0] for fp in new_failure_fps[:3]]

    # ── Recovered: failed pre-window, passing (and never failing) now ───
    recovered = 0
    if pre_failed:
        window_passed_rows = (
            await db.execute(
                select(TestCase.test_fingerprint)
                .join(TestRun, TestRun.id == TestCase.test_run_id)
                .where(
                    TestRun.project_id == project_id,
                    TestCase.created_at >= since,
                    TestCase.created_at < now,
                    TestCase.status == TestStatus.PASSED.value,
                    TestCase.test_fingerprint.in_(pre_failed),
                    *case_scope,
                )
                .distinct()
            )
        ).all()
        recovered = sum(
            1 for row in window_passed_rows if row[0] not in window_failed
        )

    # ── Newly flaky: quarantine candidates detected in the window ───────
    newly_flaky = int(
        (
            await db.execute(
                select(func.count(FlakyQuarantineRequest.id)).where(
                    FlakyQuarantineRequest.project_id == project_id,
                    FlakyQuarantineRequest.detected_at >= since,
                    FlakyQuarantineRequest.detected_at < now,
                    *quarantine_scope,
                )
            )
        ).scalar()
        or 0
    )

    # ── Quarantine debt (US-5.4/US-5.5 lifecycle fields) ────────────────
    debt_row = (
        await db.execute(
            select(
                func.count(FlakyQuarantineRequest.id).label("active"),
                func.count(FlakyQuarantineRequest.id)
                .filter(FlakyQuarantineRequest.stale_at <= now)
                .label("stale"),
                func.count(FlakyQuarantineRequest.id)
                .filter(FlakyQuarantineRequest.ready_to_promote == True)  # noqa: E712
                .label("ready"),
            ).where(
                FlakyQuarantineRequest.project_id == project_id,
                FlakyQuarantineRequest.status.in_(_ACTIVE_QUARANTINE_STATUSES),
                *quarantine_scope,
            )
        )
    ).one()
    quarantine_debt = {
        "active": int(debt_row.active or 0),
        "stale": int(debt_row.stale or 0),
        "ready_to_promote": int(debt_row.ready or 0),
    }

    # ── Gate verdict change (cheap: latest before vs latest inside) ─────
    async def _latest_recommendation(start, end) -> str | None:
        query = (
            select(ReleaseDecision.recommendation)
            .join(TestRun, TestRun.id == ReleaseDecision.test_run_id)
            .where(TestRun.project_id == project_id, *run_scope)
            .order_by(ReleaseDecision.created_at.desc())
            .limit(1)
        )
        if start is not None:
            query = query.where(ReleaseDecision.created_at >= start)
        if end is not None:
            query = query.where(ReleaseDecision.created_at < end)
        return (await db.execute(query)).scalar_one_or_none()

    gate_change = None
    gate_now = await _latest_recommendation(since, now)
    if gate_now is not None:
        gate_before = await _latest_recommendation(None, since)
        if gate_before is not None and gate_before != gate_now:
            gate_change = {"from": gate_before, "to": gate_now}

    # ── AI-7: completed Investigator verdicts in the window ─────────────
    # Read-only over the persisted agent_investigations rows (#383) — the
    # digest QUOTES stored verdicts, it never re-runs anything.
    inv_rows = (
        await db.execute(
            select(AgentInvestigation.verdict, TestRun.build_number)
            .join(TestRun, TestRun.id == AgentInvestigation.run_id)
            .where(
                AgentInvestigation.project_id == project_id,
                AgentInvestigation.status == "completed",
                AgentInvestigation.completed_at >= since,
                AgentInvestigation.completed_at < now,
                *run_scope,
            )
            .order_by(AgentInvestigation.completed_at.desc())
        )
    ).all()
    inv_top = sorted(
        (
            {
                "run_build": row.build_number,
                "primary_cause": (row.verdict or {}).get("primary_cause") or "unknown",
                "confidence": int((row.verdict or {}).get("confidence") or 0),
            }
            for row in inv_rows
        ),
        key=lambda item: -item["confidence"],
    )[:_INVESTIGATION_TOP_N]
    investigations = {"completed": len(inv_rows), "top": inv_top}

    return {
        "window_start": since.isoformat(),
        "window_end": now.isoformat(),
        "new_failures": len(new_failure_fps),
        "new_failures_top": new_failures_top,
        "newly_flaky": newly_flaky,
        "recovered": recovered,
        "quarantine_debt": quarantine_debt,
        "gate_change": gate_change,
        "investigations": investigations,
    }


async def generate_digest(
    db: AsyncSession,
    project_id: uuid.UUID | None,
    period: str = "weekly",
    since: datetime | None = None,
    *,
    scope: DigestScope | None = None,
    with_release_verdict: bool = False,
) -> dict:
    """
    Generate actionable digest content for a project over a time period.

    Returns a dict matching DigestContentResponse fields. When ``since``
    is provided (the previous digest send for the subscription), the
    window starts there and the result additionally carries ``delta`` /
    ``is_zero_change`` / ``changes_since`` (PMF US-7.4).

    ``scope`` (W09 NTF-04): ``None`` or ``PROJECT_SCOPE`` is the whole
    project, exactly as before (no ``scope`` key). Any other scope adds
    ``scope`` (``digest_scope_service.scope_info``); a FILTERED one narrows
    every statement to the view and shortens the period to its window.

    ``with_release_verdict`` (W11 GATE-08b): with a ``project_id``, ONE more
    statement AFTER all the others sets ``release_verdict`` (the release a
    saved view names when it names exactly one, else the project's active
    release; ``None`` when there is none). False (the default) reads and adds
    nothing.
    """
    filtered = _filtered(scope)
    days = 7 if period == "weekly" else 1
    view_days = scope.window_days if filtered and scope is not None else None
    if view_days:
        # The view's window applies only where it is SHORTER than the period
        # (or than the span since the last send, which a skipped send widens).
        days = min(days, view_days)
    now = datetime.now(timezone.utc)
    cutoff = since if since is not None else now - timedelta(days=days)
    if view_days and since is not None:
        cutoff = max(cutoff, now - timedelta(days=view_days))
    window = now - cutoff
    if window.total_seconds() <= 0:  # clock skew / same-instant watermark
        window = timedelta(days=days)
        cutoff = now - window
    prev_cutoff = cutoff - window
    run_scope = _run_predicates(scope)

    project_name = None
    if project_id:
        proj_result = await db.execute(select(Project.name).where(Project.id == project_id))
        project_name = proj_result.scalar_one_or_none()

    # ── Runs in period ──────────────────────────────────────────────────
    runs_query = select(TestRun).where(TestRun.created_at >= cutoff)
    if project_id:
        runs_query = runs_query.where(TestRun.project_id == project_id)
    else:
        runs_query = runs_query.where(_active_projects_clause())
    for clause in run_scope:
        runs_query = runs_query.where(clause)
    runs_result = await db.execute(runs_query.order_by(TestRun.created_at.desc()))
    runs = runs_result.scalars().all()
    total_runs = len(runs)

    # Average pass rate
    avg_pass_rate = None
    if runs:
        rates = [r.pass_rate for r in runs if r.pass_rate is not None]
        avg_pass_rate = round(sum(rates) / len(rates), 1) if rates else None

    # Pass rate trend (compare with previous period)
    pass_rate_trend = None
    if avg_pass_rate is not None:
        prev_query = select(func.avg(cast(TestRun.pass_rate, Float))).where(
            TestRun.created_at >= prev_cutoff,
            TestRun.created_at < cutoff,
        )
        if project_id:
            prev_query = prev_query.where(TestRun.project_id == project_id)
        else:
            prev_query = prev_query.where(_active_projects_clause())
        for clause in run_scope:
            prev_query = prev_query.where(clause)
        prev_avg = (await db.execute(prev_query)).scalar()
        if prev_avg is not None:
            pass_rate_trend = round(avg_pass_rate - float(prev_avg), 1)

    # ── New regressions (failed runs that were passing before) ──────────
    new_regressions = sum(
        1 for r in runs
        if r.status and r.status.upper() == "FAILED"
    )

    # ── Top clusters (from runs in period) ──────────────────────────────
    run_ids = [r.id for r in runs]
    top_clusters: list[dict] = []
    if run_ids:
        cluster_result = await db.execute(
            select(FailureCluster)
            .where(FailureCluster.test_run_id.in_(run_ids), is_current_snapshot())
            .order_by(FailureCluster.size.desc())
            .limit(5)
        )
        for cl in cluster_result.scalars().all():
            top_clusters.append({
                "label": cl.label,
                "size": cl.size,
                "criticality": cl.regression_classification or "unclassified",
            })

    # ── Top blockers (from release decisions) ───────────────────────────
    top_blockers: list[str] = []
    if run_ids:
        decision_result = await db.execute(
            select(ReleaseDecision)
            .where(ReleaseDecision.test_run_id.in_(run_ids))
            .where(ReleaseDecision.recommendation == "NO_GO")
        )
        for dec in decision_result.scalars().all():
            for issue in (dec.blocking_issues or [])[:3]:
                if issue not in top_blockers:
                    top_blockers.append(issue)
            if len(top_blockers) >= 5:
                break

    # ── Flaky test count ────────────────────────────────────────────────
    flaky_count = 0
    if run_ids:
        flaky_query = (
            select(func.count(TestCase.id))
            .where(TestCase.test_run_id.in_(run_ids))
            .where(TestCase.failure_category == "FLAKY")
        )
        # The runs are already the view's; a suite filter also narrows their
        # rows, by the effective suite (which needs the run joined).
        suite_rows = effective_suite_clause(scope.suites) if filtered and scope is not None else None
        if suite_rows is not None:
            flaky_query = flaky_query.join(TestRun, TestRun.id == TestCase.test_run_id).where(suite_rows)
        flaky_result = await db.execute(flaky_query)
        flaky_count = flaky_result.scalar() or 0

    # ── Release decisions summary ───────────────────────────────────────
    release_decisions: list[dict] = []
    if run_ids:
        dec_result = await db.execute(
            select(ReleaseDecision)
            .where(ReleaseDecision.test_run_id.in_(run_ids))
            .order_by(ReleaseDecision.created_at.desc())
            .limit(5)
        )
        for dec in dec_result.scalars().all():
            release_decisions.append({
                "run_id": str(dec.test_run_id),
                "recommendation": dec.recommendation,
                "risk_score": dec.risk_score,
            })

    # ── Action items ────────────────────────────────────────────────────
    action_items: list[str] = []
    if new_regressions > 0:
        action_items.append(f"Investigate {new_regressions} new regression(s) from this period")
    if flaky_count > 5:
        action_items.append(f"Address {flaky_count} flaky test failures — consider quarantine")
    if top_blockers:
        action_items.append(f"Resolve {len(top_blockers)} blocking issue(s) for release readiness")
    if pass_rate_trend is not None and pass_rate_trend < -5:
        action_items.append(f"Pass rate declined by {abs(pass_rate_trend):.1f}% — review recent changes")
    if not action_items:
        action_items.append("Quality metrics are stable — no urgent action items")

    digest: dict[str, Any] = {
        "project_name": project_name,
        "period": period,
        "generated_at": now.isoformat(),
        "total_runs": total_runs,
        "avg_pass_rate": avg_pass_rate,
        "pass_rate_trend": pass_rate_trend,
        "new_regressions": new_regressions,
        "top_blockers": top_blockers[:5],
        "top_clusters": top_clusters[:5],
        "flaky_test_count": flaky_count,
        "release_decisions": release_decisions,
        "action_items": action_items,
        "latest_run_total_tests": runs[0].total_tests if runs else None,
    }

    # ── Delta structure (US-7.4) — only for watermark-driven digests ────
    if since is not None and project_id is not None:
        try:
            if filtered:
                delta = await compute_digest_deltas(db, project_id, cutoff, now, scope=scope)
            else:
                delta = await compute_digest_deltas(db, project_id, cutoff, now)
        except Exception as exc:  # noqa: BLE001 — a delta fault must not kill the digest
            logger.warning("Digest delta computation failed for %s: %s", project_id, exc)
            delta = None
        digest["changes_since"] = cutoff.isoformat()
        digest["delta"] = delta
        digest["is_zero_change"] = is_zero_change(delta) if delta is not None else False

    # ── AI-7: weekly flaky-debt review fold-in ──────────────────────────
    # Teams WITHOUT a US-7.3 channel get their draft as a digest section
    # (teams WITH a channel receive theirs directly via the Monday
    # ``dispatch_weekly_flaky_debt_reviews`` beat). Unconditional-when-
    # data-exists: an opt-in subscription flag would need a migration
    # (see the 0106/0107 precedents) and this slice ships without one.
    # A review fault must never kill the digest. A digest filtered by a saved
    # view leaves it out: it is project-wide, by team (the scope note says so).
    if period == "weekly" and project_id is not None and not filtered:
        try:
            from app.services.flaky_debt_review import build_flaky_debt_reviews
            from app.services.notification_routing import load_team_channels

            reviews = await build_flaky_debt_reviews(
                db, project_id, since=cutoff, now=now,
            )
            channels = await load_team_channels(db, project_id)
            folded = [
                team for team in reviews["teams"] if team["team"] not in channels
            ]
            if folded:
                digest["flaky_debt_review"] = {
                    "teams": folded,
                    "routed_team_count": len(reviews["teams"]) - len(folded),
                }
        except Exception as exc:  # noqa: BLE001 — review fault must not kill the digest
            logger.warning(
                "Flaky-debt review fold-in failed for %s: %s", project_id, exc
            )

    # ── US-12.2: engineer-hours-saved headline ──────────────────────────
    # Only set when the availability gate passes (enough history + a
    # nonzero leg in the last 30 days) — the renderers stay silent when
    # the key is absent, and the zero-change short-circuits return before
    # ever reaching it. A headline fault must never kill the digest. Left out
    # of a view-filtered digest: hours saved are the project's, not the view's.
    if project_id is not None and not filtered:
        try:
            from app.services.value_metrics_service import compute_headline

            headline = await compute_headline(db, project_id)
            if headline.get("available"):
                digest["value_headline_hours_30d"] = round(
                    float(headline.get("hours_saved_30d") or 0.0), 1
                )
        except Exception as exc:  # noqa: BLE001 — headline fault must not kill the digest
            logger.warning(
                "Value headline computation failed for %s: %s", project_id, exc
            )

    # W09 NTF-04: what the digest was filtered by -- or that its view is gone.
    # Absent for a whole-project digest, so that dict is unchanged.
    if scope is not None and scope.source != "project":
        digest["scope"] = scope_info(scope)

    # W11 GATE-08b: the release-level verdict, only for a caller that asks.
    if with_release_verdict and project_id is not None:
        view_releases = scope.release_ids if scope is not None and scope.source == "saved_view" else ()
        digest["release_verdict"] = await digest_release_verdict(
            db,
            project_id=project_id,
            release_id=view_releases[0] if len(view_releases) == 1 else None,
        )

    return digest


#: Where a digest's release came from (``DigestReleaseVerdict.source``).
DIGEST_RELEASE_SOURCES = ("subscription", "active")
#: The release-level verdict words (the release card's vocabulary, never the
#: run-level ``ReleaseDecision``'s).
RELEASE_VERDICT_TEXT = {
    "GO": "Go",
    "CONDITIONAL_GO": "Conditional Go",
    "NO_GO": "No-Go",
    "NOT_EVALUATED": "Not evaluated (too little evidence)",
}
#: A release with no recorded release-level verdict: absence is not GO.
NEVER_EVALUATED_TEXT = "not evaluated yet"
_RELEASE_SOURCE_TEXT = {
    "subscription": "this digest's release",
    "active": "the project's active release",
}


async def digest_release_verdict(
    db: AsyncSession,
    *,
    project_id: uuid.UUID | str,
    release_id: uuid.UUID | str | None,
) -> dict | None:
    """The CURRENT release-level verdict of the digest's release, in ONE statement.

    ``release_id`` given: that release, only when it belongs to ``project_id``
    (``source`` "subscription"); otherwise the project's active release
    (``source`` "active"). ``None`` when the project has no such release, when
    an id is not a uuid (no statement), or on a fault (one warning: a digest
    never fails for its verdict line). Never recomputed: the stored
    ``release_gate_decisions`` row with ``is_current`` and no phase.
    """
    try:
        project_key = project_id if isinstance(project_id, uuid.UUID) else uuid.UUID(str(project_id))
        release_key: uuid.UUID | None = None
        if release_id is not None:
            release_key = release_id if isinstance(release_id, uuid.UUID) else uuid.UUID(str(release_id))
    except (TypeError, ValueError):
        return None
    which = Release.id == release_key if release_key is not None else Release.is_active.is_(True)
    try:
        row = (
            await db.execute(
                select(
                    Release.id,
                    Release.name,
                    ReleaseGateDecision.verdict,
                    ReleaseGateDecision.created_at,
                    ReleaseGateDecision.blocking_reasons,
                )
                .outerjoin(
                    ReleaseGateDecision,
                    (ReleaseGateDecision.release_id == Release.id)
                    & ReleaseGateDecision.is_current.is_(True)
                    & ReleaseGateDecision.phase_id.is_(None),
                )
                .where(Release.project_id == project_key, which)
                .limit(1)
            )
        ).first()
    except Exception as exc:  # noqa: BLE001 -- the verdict line must not kill the digest
        logger.warning(
            "Digest release verdict read failed for %s: %s", project_key, type(exc).__name__
        )
        return None
    if row is None:
        return None
    rel_id, name, verdict, decided, reasons = row
    decided_at = None
    if isinstance(verdict, str) and isinstance(decided, datetime):
        stamp = decided if decided.tzinfo is not None else decided.replace(tzinfo=timezone.utc)
        decided_at = stamp.astimezone(timezone.utc).isoformat()
    return {
        "release_id": str(rel_id),
        "release_name": str(name or ""),
        "source": "subscription" if release_key is not None else "active",
        "verdict": verdict if isinstance(verdict, str) else None,
        "decided_at": decided_at,
        "blocker_count": len(reasons) if isinstance(reasons, list) else 0,
    }


def release_verdict_line(rv: Mapping) -> str:
    """The digest's release line, as RAW text (each medium escapes it).

    ``Release 2026.11 — No-Go (2 blockers) · decided 2026-10-21 14:05 UTC ·
    the project's active release``; a release never evaluated reads
    ``Release 2026.11 — not evaluated yet · this digest's release``. The
    run-level line keeps its own label ("Latest run decision"); the two
    vocabularies are never merged.
    """
    name = _clip_name(rv.get("release_name")) or "(unnamed)"
    verdict = rv.get("verdict")
    if not isinstance(verdict, str) or not verdict:
        parts = [f"Release {name} — {NEVER_EVALUATED_TEXT}"]
    else:
        words = RELEASE_VERDICT_TEXT.get(verdict, verdict)
        try:
            blockers = int(rv.get("blocker_count") or 0)
        except (TypeError, ValueError):
            blockers = 0
        tail = f" ({blockers} blocker{'s' if blockers != 1 else ''})" if blockers > 0 else ""
        parts = [f"Release {name} — {words}{tail}"]
        decided = _decided_text(rv.get("decided_at"))
        if decided:
            parts.append(f"decided {decided}")
    source = _RELEASE_SOURCE_TEXT.get(str(rv.get("source")))
    if source:
        parts.append(source)
    return " · ".join(parts)


def _decided_text(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _release_verdict_lines(digest: dict) -> list[str]:
    """``[line]`` when the digest carries a release verdict, else ``[]``."""
    rv = digest.get("release_verdict")
    return [release_verdict_line(rv)] if isinstance(rv, Mapping) else []


#: A view, release or suite name in a scope line is clipped to this many characters.
SCOPE_NAME_MAX = 120
#: At most this many release / suite names are spelled out in a scope line.
_SCOPE_NAMES_SHOWN = 5
FILTERED_SECTIONS_NOTE = (
    "Project-wide sections (flaky debt by team, hours saved) are left out of a filtered digest."
)


def _clip_name(value: Any) -> str:
    text = str(value or "")
    return text if len(text) <= SCOPE_NAME_MAX else text[: SCOPE_NAME_MAX - 1] + "…"


def _name_list(names: list, singular: str, plural: str) -> str | None:
    shown = [_clip_name(name) for name in names[:_SCOPE_NAMES_SHOWN] if str(name or "")]
    if not shown:
        return None
    more = len(names) - _SCOPE_NAMES_SHOWN
    tail = f" +{more} more" if more > 0 else ""
    return f"{singular if len(names) == 1 else plural} {', '.join(shown)}{tail}"


def digest_scope_lines(digest: dict) -> list[str]:
    """What a digest was filtered by, as RAW text lines (W09 NTF-04).

    ``[]`` for a whole-project digest (no ``scope``, or ``source`` "project",
    or a malformed value). The renderers escape each line for their medium
    (``_e`` in HTML, ``slack_text`` in Slack / Teams text): names here are
    user text. The window is named only where it narrowed the period (a view's
    longer window does not shorten a daily or weekly digest).
    """
    scope = digest.get("scope")
    if not isinstance(scope, dict):
        return []
    source = scope.get("source")
    view_name = _clip_name(scope.get("view_name")) or "a saved view"
    if source == "saved_view_deleted":
        return [f"View deleted: {view_name} — this digest covers the whole project."]
    if source == "saved_view_unavailable":
        return [f"View no longer available to you: {view_name} — this digest covers the whole project."]
    if source != "saved_view":
        return []

    raw_releases, raw_suites = scope.get("release_names"), scope.get("suites")
    release_names: list = raw_releases if isinstance(raw_releases, list) else []
    suites: list = raw_suites if isinstance(raw_suites, list) else []
    window = scope.get("window_days")
    period_days = 7 if digest.get("period", "weekly") == "weekly" else 1
    parts = [
        part
        for part in (
            _name_list(release_names, "release", "releases"),
            _name_list(suites, "suite", "suites"),
            f"last {window} day{'s' if window != 1 else ''}"
            if isinstance(window, int) and not isinstance(window, bool) and 0 < window < period_days
            else None,
        )
        if part
    ]
    filtered = bool(scope.get("release_ids") or suites or (isinstance(window, int) and window))
    if parts:
        lines = [f"Filtered by view: {view_name} — {' · '.join(parts)}"]
    elif filtered:
        lines = [f"Filtered by view: {view_name}"]
    else:
        lines = [f"View: {view_name} — it sets no filter, so this digest covers the whole project."]
    try:
        dropped = int(scope.get("dropped_release_count") or 0)
    except (TypeError, ValueError):
        dropped = 0
    if dropped == 1:
        lines.append("1 release in this view no longer exists in this project and was left out.")
    elif dropped > 1:
        lines.append(f"{dropped} releases in this view no longer exist in this project and were left out.")
    if filtered:
        lines.append(FILTERED_SECTIONS_NOTE)
    return lines


def zero_change_line(digest: dict) -> str:
    """The one-line summary for a zero-change delta window (US-7.4)."""
    details = []
    tests = digest.get("latest_run_total_tests")
    if tests is not None:
        details.append(f"{int(tests)} tests")
    avg = digest.get("avg_pass_rate")
    if avg is not None:
        details.append(f"pass rate {avg:.1f}%")
    line = "No changes since the last digest"
    return f"{line} — {', '.join(details)}." if details else f"{line}."


def investigator_delta_line(delta: dict, *, include_builds: bool = True) -> str | None:
    """The ONE AI-labeled Investigator line for a delta window (AI-7).

    ``None`` when the window has no completed investigations — zero-
    investigation windows add nothing, not even an empty line. The text is
    assembled from the persisted verdicts only (no LLM calls here).
    """
    investigations = delta.get("investigations") or {}
    completed = int(investigations.get("completed") or 0)
    if completed <= 0:
        return None
    parts = []
    for item in (investigations.get("top") or [])[:_INVESTIGATION_TOP_N]:
        cause = CAUSE_DISPLAY.get(
            str(item.get("primary_cause")), str(item.get("primary_cause") or "unknown")
        )
        build = item.get("run_build")
        build_str = f"#{build}" if build else "a run"
        label = f"{build_str} → {cause}" if include_builds else cause
        parts.append(f"{label} ({int(item.get('confidence') or 0)}%)")
    tops = f" — {', '.join(parts)}" if parts else ""
    plural = "s" if completed != 1 else ""
    return (
        f"AI Investigator (shadow — informational): {completed} "
        f"investigation{plural} completed{tops} — evidence in the report"
    )


def _delta_lines(delta: dict) -> list[str]:
    """The delta dict as compact plain-text lines (shared by the Slack
    rendering and tests)."""
    lines: list[str] = []
    new_failures = int(delta.get("new_failures") or 0)
    top = delta.get("new_failures_top") or []
    top_str = f" (top: {', '.join(str(t) for t in top)})" if top else ""
    lines.append(
        f"New failures: {new_failures}{top_str} · "
        f"Newly flaky: {int(delta.get('newly_flaky') or 0)} · "
        f"Fixed: {int(delta.get('recovered') or 0)}"
    )
    debt = delta.get("quarantine_debt") or {}
    lines.append(
        f"Quarantine debt: {int(debt.get('active') or 0)} active "
        f"({int(debt.get('stale') or 0)} stale, "
        f"{int(debt.get('ready_to_promote') or 0)} ready to promote)"
    )
    gate = delta.get("gate_change")
    if gate:
        lines.append(f"Gate verdict changed: {gate.get('from')} → {gate.get('to')}")
    investigator_line = investigator_delta_line(delta)
    if investigator_line:
        lines.append(investigator_line)
    return lines


def render_digest_text(digest: dict) -> str:
    """Compact plain-text rendering for Slack/Teams digest delivery.

    Delta-first when a delta window is present; absolute totals stay as
    the secondary line. Zero-change windows collapse to the one-liner.
    A saved view's scope lines (W09 NTF-04) come first -- after the one-liner
    of a zero-change window.

    This text is Slack / Teams markup, and its lines carry names from users
    and CI (views, releases, suites, the new-failure tests, action items, the
    teams' flaky-debt drafts), so EVERY line is escaped once with
    ``slack_text`` at the join: a test named ``<!channel>`` reads as text and
    pings nobody. Nothing here is meant as markup (the drafts carry plain
    URLs, which Slack still links).
    """
    scope_lines = digest_scope_lines(digest)
    # W11 GATE-08b: the release verdict is the first line after the scope.
    verdict_lines = _release_verdict_lines(digest)
    if digest.get("is_zero_change"):
        return _slack_lines([zero_change_line(digest), *scope_lines, *verdict_lines])

    lines: list[str] = [*scope_lines, *verdict_lines, *_retro_lines(digest)]
    delta = digest.get("delta")
    if delta:
        lines.append("Since last digest:")
        lines.extend(_delta_lines(delta))
    totals = (
        f"Totals: {digest.get('total_runs', 0)} runs"
    )
    avg = digest.get("avg_pass_rate")
    if avg is not None:
        trend = digest.get("pass_rate_trend")
        trend_str = f" ({'+' if trend >= 0 else ''}{trend:.1f}%)" if trend is not None else ""
        totals += f" · pass rate {avg:.1f}%{trend_str}"
    totals += f" · {digest.get('flaky_test_count', 0)} flaky"
    lines.append(totals)
    # US-12.2: headline only present when the availability gate passed.
    hours_saved = digest.get("value_headline_hours_30d")
    if hours_saved is not None:
        lines.append(
            f"≈ {hours_saved:g} engineer-hours saved in the last 30 days "
            "(see /value-metrics)"
        )
    for item in (digest.get("action_items") or [])[:3]:
        lines.append(f"• {item}")
    # AI-7: weekly flaky-debt review drafts for teams without their own
    # channel (each team text carries its own automation label).
    for team in (digest.get("flaky_debt_review") or {}).get("teams") or []:
        if team.get("text"):
            lines.append("")
            lines.append(str(team["text"]))
    return _slack_lines(lines)


def _retro_lines(digest: dict) -> list[str]:
    """The "Week in review" of a weekly retro, as in its e-mail; empty for any other digest."""
    if digest.get("schedule_type") != "WEEKLY_RETRO":
        return []
    narrative = str(digest.get("retro_narrative") or "").strip()[:2000]
    return [
        "Week in review:",
        *narrative.splitlines(),
        f"{int(digest.get('released_flaky') or 0)} flaky tests recovered · "
        f"{int(digest.get('new_regressions') or 0)} new regressions vs. last week",
        "",
    ]


def _slack_lines(lines: list[str]) -> str:
    """Join the Slack / Teams digest lines, each escaped once (``slack_text``)."""
    return "\n".join(slack_text(line) for line in lines)


# PMF US-7.5 — appended to Slack/Teams digest text when the subscription
# has the email report attachment enabled (content otherwise unchanged).
REPORT_ATTACHMENT_NOTE = "Full analysis report attached to the email digest"

# Apologetic note appended to the email digest body when the attachment
# build failed (the digest itself must still deliver — never-raises).
REPORT_BUILD_FAILED_NOTE = (
    "The attached analysis report could not be generated for this digest — "
    "sorry. The live report is available from the dashboard."
)


def digest_text_with_attachment_note(text: str, attachment_enabled: bool) -> str:
    """Append the one-line attachment pointer to a Slack/Teams digest
    rendering (US-7.5). Content is unchanged when the flag is off."""
    if not attachment_enabled:
        return text
    return f"{text}\n{REPORT_ATTACHMENT_NOTE}"


def append_digest_html_note(html: str, note: str) -> str:
    """Insert a small note just before ``</body>`` of a rendered digest
    email (used for the attachment-build-failure apology). Falls back to
    plain concatenation when the marker is missing."""
    import html as _html_mod

    snippet = (
        f'<p style="font-size:12px;color:#B45309;margin-top:12px">'
        f"{_html_mod.escape(note)}</p>"
    )
    if "</body>" in html:
        return html.replace("</body>", f"{snippet}</body>", 1)
    return html + snippet


def render_digest_html(digest: dict, *, sections: frozenset[str] | None = None) -> str:
    """Render a digest dict as a standalone HTML email body."""
    import html as _html

    from app.models.email_report_content import SECTIONS

    allowed = frozenset(SECTIONS) if sections is None else sections

    def _e(text: str, max_len: int = 300) -> str:
        s = _html.escape(str(text or ""))
        return s[:max_len] + "..." if len(s) > max_len else s

    project_name = digest.get("project_name") or "All Projects"
    project_line = f"{_e(project_name)} · " if "project" in allowed else ""
    period = _e(digest.get("period", "weekly").title())
    avg_pr = digest.get("avg_pass_rate")
    trend = digest.get("pass_rate_trend")
    is_retro = digest.get("schedule_type") == "WEEKLY_RETRO"

    # W09 NTF-04: what a saved view filtered (or that it is gone). Every line
    # is user text (view, release and suite names) and goes through _e().
    scope_lines = digest_scope_lines(digest)
    if not allowed:
        scope_lines = []
    elif scope_lines and not {"project", "suites", "release"}.issubset(allowed):
        scoped = (digest.get("scope") or {}).get("source") == "saved_view"
        scope_lines = ["This digest uses a saved view." if scoped else
                       "The saved view is unavailable. This digest covers the whole project."]
    scope_html = (
        "<div data-digest-scope style=\"background:#F5F3FF;border-left:4px solid #7C3AED;"
        "padding:8px 12px;margin-bottom:12px;border-radius:4px;font-size:12px;color:#374151\">"
        + f"<div style='font-weight:600'>{_e(scope_lines[0], 2000)}</div>"
        + "".join(f"<div style='margin-top:4px'>{_e(line, 2000)}</div>" for line in scope_lines[1:])
        + "</div>"
        if scope_lines
        else ""
    )
    # W11 GATE-08b: the release verdict, the first line after the scope (and
    # after the zero-change one-liner). The release name is user text: _e().
    verdict_lines = _release_verdict_lines(digest) if "release" in allowed else []
    verdict_html = (
        "<p data-digest-release-verdict style=\"font-size:13px;color:#1F2937;margin:0 0 12px\">"
        f"{_e(verdict_lines[0], 2000)}</p>"
        if verdict_lines
        else ""
    )

    # US-7.4: a zero-change window renders as a single line, nothing else.
    if not allowed or digest.get("is_zero_change"):
        summary = "Your scheduled quality digest is ready."
        if "results" in allowed:
            summary = zero_change_line(digest)
        elif "trends" in allowed:
            summary = "No changes since the last digest."
        return f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"></head>
<body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;max-width:600px;margin:0 auto;padding:16px;color:#1F2937">
    <h2 style="color:#1E40AF;margin-bottom:4px">TestLookup — {period} Digest</h2>
    <p style="color:#6B7280;font-size:13px;margin-top:0">{project_line}{_e(digest.get('generated_at', ''))}</p>
    {scope_html}<p style="font-size:14px;color:#1F2937">{_e(summary)}</p>{verdict_html}
    <div style="margin-top:20px;padding-top:10px;border-top:1px solid #E5E7EB;font-size:11px;color:#9CA3AF">
        You received this digest because you subscribed in TestLookup.
        Manage your subscriptions in Admin &rarr; Integrations &rarr; Digests &amp; views.
    </div>
</body></html>"""

    blocks = []

    # US-7.4: delta-first block — what changed since the previous digest.
    delta = digest.get("delta")
    if delta:
        new_failures = int(delta.get("new_failures") or 0)
        top = (delta.get("new_failures_top") or []) if "failures" in allowed else []
        top_html = ""
        if top:
            items = "".join(f"<li style='margin-bottom:2px'>{_e(t)}</li>" for t in top)
            top_html = f"<ul style='font-size:12px;margin:6px 0 0 0'>{items}</ul>"
        debt = delta.get("quarantine_debt") or {}
        gate = delta.get("gate_change") if {"ai", "release"}.issubset(allowed) else None
        gate_html = (
            f"<div style='font-size:12px;color:#B45309;margin-top:6px'>Gate verdict changed: "
            f"<strong>{_e(gate.get('from'))}</strong> → <strong>{_e(gate.get('to'))}</strong></div>"
            if gate else ""
        )
        # AI-7: one Investigator line, only when the window had completed
        # investigations (zero-investigation windows add nothing).
        investigator_line = investigator_delta_line(delta, include_builds="run" in allowed) if "ai" in allowed else None
        investigator_html = (
            f"<div style='font-size:12px;color:#6D28D9;margin-top:6px'>"
            f"{_e(investigator_line, 500)}</div>"
            if investigator_line else ""
        )
        delta_counts = f"""
            <div style="font-size:12px;color:#374151">
                <strong>{new_failures}</strong> new failure{'s' if new_failures != 1 else ''} ·
                <strong>{int(delta.get('newly_flaky') or 0)}</strong> newly flaky ·
                <strong>{int(delta.get('recovered') or 0)}</strong> fixed
            </div>""" if "results" in allowed else ""
        debt_html = f"""<div style="font-size:12px;color:#374151;margin-top:6px">
                Quarantine debt: <strong>{int(debt.get('active') or 0)}</strong> active
                ({int(debt.get('stale') or 0)} stale, {int(debt.get('ready_to_promote') or 0)} ready to promote)
            </div>""" if "failures" in allowed else ""
        if any((delta_counts, top_html, debt_html, gate_html, investigator_html)):
            blocks.append(f"""
        <div style="background:#F8FAFC;border-left:4px solid #0EA5E9;padding:12px 16px;margin-bottom:16px;border-radius:4px">
            <div style="font-size:11px;text-transform:uppercase;letter-spacing:0.5px;color:#0C4A6E;font-weight:600;margin-bottom:6px">Since last digest</div>
            {delta_counts}{top_html}{debt_html}
            {gate_html}
            {investigator_html}
        </div>""")

    # Tier 2 item 12 — retro header block prepends the AI-written
    # narrative + weekly recovery counters. Rendered only when the
    # digest was produced by ``retro_digest_service``.
    if is_retro and ({"ai", "results"} & allowed):
        narrative = _e(digest.get("retro_narrative") or "", max_len=2000)
        released_flaky = int(digest.get("released_flaky") or 0)
        new_regressions_retro = int(digest.get("new_regressions") or 0)
        counts_html = f"""<div style="display:flex;gap:16px;margin-top:10px;font-size:12px;color:#374151">
                <span><strong style="color:#059669">{released_flaky}</strong> flaky tests recovered</span>
                <span><strong style="color:#DC2626">{new_regressions_retro}</strong> new regressions vs. last week</span>
            </div>""" if "results" in allowed else ""
        narrative_html = f'<p style="font-size:13px;color:#1F2937;margin:0">{narrative}</p>' if "ai" in allowed else ""
        blocks.append(f"""
        <div style="background:#EFF6FF;border-left:4px solid #2563EB;padding:12px 16px;margin-bottom:16px;border-radius:4px">
            <div style="font-size:11px;text-transform:uppercase;letter-spacing:0.5px;color:#1E3A8A;font-weight:600;margin-bottom:6px">Week in review</div>
            {narrative_html}
            {counts_html}
        </div>""")

    # Header metrics
    trend_str = ""
    if trend is not None and "trends" in allowed:
        sign = "+" if trend >= 0 else ""
        color = "#059669" if trend >= 0 else "#DC2626"
        trend_str = f' <span style="color:{color}">({sign}{trend:.1f}%)</span>'

    avg_pr_display = f"{avg_pr:.1f}%" if avg_pr is not None else "N/A"

    # US-12.2: hours-saved stat tile — only when the availability gate
    # passed (the key is absent otherwise).
    hours_saved = digest.get("value_headline_hours_30d")
    value_tile = (
        f"""
        <div style="background:#EEF2FF;border-radius:8px;padding:12px 16px;text-align:center;min-width:100px">
            <div style="font-size:20px;font-weight:bold;color:#4338CA">≈ {hours_saved:g} h</div>
            <div style="font-size:11px;color:#6B7280">Eng-hours saved (30d)</div>
        </div>"""
        if hours_saved is not None and "trends" in allowed else ""
    )

    if "results" in allowed:
        blocks.append(f"""
    <div style="display:flex;gap:12px;margin-bottom:16px;flex-wrap:wrap">
        <div style="background:#F0FDF4;border-radius:8px;padding:12px 16px;text-align:center;min-width:100px">
            <div style="font-size:24px;font-weight:bold;color:#059669">{avg_pr_display}{trend_str if avg_pr else ''}</div>
            <div style="font-size:11px;color:#6B7280">Avg Pass Rate</div>
        </div>
        <div style="background:#F8FAFC;border-radius:8px;padding:12px 16px;text-align:center;min-width:80px">
            <div style="font-size:20px;font-weight:bold">{int(digest.get('total_runs') or 0)}</div>
            <div style="font-size:11px;color:#6B7280">Runs</div>
        </div>
        <div style="background:#FEF2F2;border-radius:8px;padding:12px 16px;text-align:center;min-width:80px">
            <div style="font-size:20px;font-weight:bold;color:#DC2626">{int(digest.get('new_regressions') or 0)}</div>
            <div style="font-size:11px;color:#6B7280">Regressions</div>
        </div>
        <div style="background:#FFFBEB;border-radius:8px;padding:12px 16px;text-align:center;min-width:80px">
            <div style="font-size:20px;font-weight:bold;color:#D97706">{int(digest.get('flaky_test_count') or 0)}</div>
            <div style="font-size:11px;color:#6B7280">Flaky Tests</div>
        </div>{value_tile}
    </div>""")

    elif "trends" in allowed and trend is not None:
        blocks.append(f"<p>Pass rate change {trend_str}</p>{value_tile}")

    # Action items
    actions = digest.get("action_items", [])
    if actions and {"results", "release", "trends", "failures", "ai"}.issubset(allowed):
        items = "".join(f"<li style='margin-bottom:4px'>{_e(a)}</li>" for a in actions)
        blocks.append(f"<h3 style='color:#1E40AF;font-size:14px'>Action Items</h3><ul style='font-size:13px'>{items}</ul>")

    # Top blockers
    blockers = digest.get("top_blockers", [])
    if blockers and {"release", "failures", "ai"}.issubset(allowed):
        items = "".join(f"<li style='color:#DC2626;margin-bottom:4px'>{_e(b)}</li>" for b in blockers)
        blocks.append(f"<h3 style='color:#1E40AF;font-size:14px'>Top Blockers</h3><ul style='font-size:13px'>{items}</ul>")

    # Top clusters
    clusters = digest.get("top_clusters", [])
    if clusters and {"failures", "ai"}.issubset(allowed):
        rows = "".join(
            f"<tr><td style='padding:4px 8px;font-size:12px'>{_e(c.get('label', ''))}</td>"
            f"<td style='padding:4px 8px;text-align:center;font-size:12px'>{int(c.get('size') or 0)}</td>"
            f"<td style='padding:4px 8px;font-size:12px'>{_e(c.get('criticality', ''))}</td></tr>"
            for c in clusters
        )
        blocks.append(f"""
        <h3 style='color:#1E40AF;font-size:14px'>Top Failure Clusters</h3>
        <table style='border-collapse:collapse;width:100%'>
            <thead><tr style='background:#1E3A5F;color:white'>
                <th style='padding:6px 8px;text-align:left;font-size:12px'>Cluster</th>
                <th style='padding:6px 8px;font-size:12px'>Size</th>
                <th style='padding:6px 8px;text-align:left;font-size:12px'>Classification</th>
            </tr></thead>
            <tbody>{rows}</tbody>
        </table>""")

    # AI-7: weekly flaky-debt review — TEXT-ONLY per-team drafts for teams
    # without their own US-7.3 channel, rendered as escaped preformatted
    # blocks (each draft opens with its automation label).
    review_teams = (digest.get("flaky_debt_review") or {}).get("teams") or []
    review_blocks = "".join(
        "<pre style='font-size:11.5px;background:#F8FAFC;border:1px solid #E5E7EB;"
        "border-radius:6px;padding:10px;white-space:pre-wrap;margin:6px 0'>"
        f"{_e(t.get('text'), 4000)}</pre>"
        for t in review_teams if t.get("text")
    )
    if review_blocks and {"failures", "suites"}.issubset(allowed):
        blocks.append(
            "<h3 style='color:#1E40AF;font-size:14px'>Weekly flaky-debt review</h3>"
            + review_blocks
        )

    body = "\n".join(blocks)
    if not (body or project_line or scope_html or verdict_html):
        body = "<p>No selected sections have data for this period.</p>"
    return f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"></head>
<body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;max-width:600px;margin:0 auto;padding:16px;color:#1F2937">
    <h2 style="color:#1E40AF;margin-bottom:4px">TestLookup — {period} Digest</h2>
    <p style="color:#6B7280;font-size:13px;margin-top:0">{project_line}{_e(digest.get('generated_at', ''))}</p>
    {scope_html}{verdict_html}{body}
    <div style="margin-top:20px;padding-top:10px;border-top:1px solid #E5E7EB;font-size:11px;color:#9CA3AF">
        You received this digest because you subscribed in TestLookup.
        Manage your subscriptions in Admin &rarr; Integrations &rarr; Digests &amp; views.
    </div>
</body></html>"""
