"""The run report an email carries, so a reader need not open the dashboard.

Owner request 2026-10-10: run emails said one line ("2 failures detected in
E2E Lab (build #42)") plus four numbers. A reader had to open the app for
everything they act on: which suite, which tests, what the errors were, whether
the failures are new, what the AI concluded, and what the run does to the
release. This module gathers all of that once per run, and renders it as an
email section (HTML and plain text).

Built by the delivery relay once per run, BEFORE its concurrent fan-out, on
the relay's own session: the senders never touch the database. It is never
persisted on the notification row -- it is a projection of the run at send
time.

AI content (per-test root causes and the run's AI summary) goes through the
same review gate as every other channel (``decide_run_distribution``):
included when reviewed or not AI, marked as a draft where the project allows
drafts, withheld with a notice when the gate refuses. Everything else -- the
counts, the failing tests and their error text, the suites, the release gate --
is deterministic. A recipient's selected sections are projected before
rendering the message.
"""
from __future__ import annotations

import uuid
from collections.abc import Collection
from datetime import datetime, timezone
from html import escape
from itertools import batched, islice
from typing import Any, Optional
from urllib.parse import urlsplit

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from app.core.pass_rate import canonical_pass_rate, executed_count
from app.models.email_report_content import SECTIONS
from app.models.postgres import AIAnalysis, Project, Release, TestCase, TestRun, User
from app.services import release_gate_reasons
from app.services.failure_category_sync import SOURCE_HUMAN
from app.services.notification.report_project import project_detail_rows, project_email_facts
from app.services.redaction_service import redact_log_message

logger = structlog.get_logger(__name__)

#: Bounds that keep an email readable and well under provider size limits.
MAX_FAILURES = 25
MAX_SUITES = 15
ERROR_CHARS = 400
ROOT_CAUSE_CHARS = 400
MAX_BLOCKING_REASONS = 8
#: A live gate preview reads every run of the release; above this many runs
#: the email uses the stored verdict instead of holding up delivery. (Sized,
#: not timed: cancelling an in-flight query can leave the connection unusable.)
GATE_PREVIEW_MAX_RUNS = 200

_FAILING = ("FAILED", "BROKEN")
AI_WITHHELD_NOTICE = (
    "AI analysis for this run is awaiting human review, so its conclusions are "
    "not included here."
)


def _status_value(value: Any) -> str:
    raw = getattr(value, "value", value)
    return str(raw or "").upper()


def _clip(text: Any, limit: int) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if isinstance(value, datetime) else None


def _safe_url(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    try:
        parsed = urlsplit(text)
        if parsed.scheme in {"http", "https"} and parsed.hostname and parsed.username is None:
            return text
    except ValueError:
        return None
    return None


async def build_run_report(
    db: Any,
    run_id: Any,
    *,
    base_url: str,
    channel: str = "email_run_report",
    sections: Collection[str] = SECTIONS,
) -> tuple[Optional[dict[str, Any]], Any]:
    """Gather the report for one run. Returns ``(report, distribution_decision)``.

    ``None`` when the run no longer exists. Never raises for a missing optional
    part (AI summary, release, previous run): those sections are left out.
    The decision is returned so the caller can record its audit row after
    closing its own session (``record_distribution_detached``).
    """
    try:
        run_uuid = run_id if isinstance(run_id, uuid.UUID) else uuid.UUID(str(run_id))
    except (TypeError, ValueError):
        return None, None
    run = await db.get(TestRun, run_uuid)
    if run is None:
        return None, None
    project = await db.get(Project, run.project_id) if "project" in sections else None
    base = base_url.rstrip("/")

    report: dict[str, Any] = {
        "project": project_email_facts(project) if project else {"id": str(run.project_id)},
        "run": _run_facts(run),
        "counts": _counts(run),
        "links": {
            "run": f"{base}/runs/{run.id}",
            "failures": f"{base}/runs/{run.id}?status=FAILED",
            "broken": f"{base}/runs/{run.id}?status=BROKEN",
            "analysis": f"{base}/runs/{run.id}?tab=analysis",
            "release_gate": f"{base}/release-gate/{run.id}",
        },
    }

    previous = await _previous_run(db, run) if "trends" in sections else None
    if previous is not None:
        previous_counts = _counts(previous)
        report["previous"] = {
            "build_number": previous.build_number,
            "pass_rate": previous_counts["pass_rate"],
            "failed": (previous_counts["failed"] + previous_counts["broken"]
                       if {"failed", "broken"} <= previous_counts.keys() else None),
            "link": f"{base}/runs/{previous.id}",
        }
    if "suites" in sections:
        report["suites"], report["suite_total"] = await _suites(db, run.id)
    if "failures" in sections:
        failures, failing_total, new_count = await _failures(db, run.id, base, previous.id if previous else None)
        report["failures"] = failures
        report["failing_total"] = failing_total
        report["categories"], report["human_categories"] = await _categories(db, run.id)
        report["new_failures"] = new_count
    decision = await _add_ai_content(db, run, report, channel) if "ai" in sections else None
    if report.get("failures") and not report.get("ai_allowed"):
        report["categories"] = report["human_categories"]
        report["failures"] = [_failure_without_ai(f) for f in report["failures"]]
    if "release" in sections and run.primary_release_id is not None:
        report["release"] = await _release_impact(
            db, run.primary_release_id, base, project_id=run.project_id,
            run_id=run.id, show_blockers="suites" in sections and "failures" in sections,
        )
    return report, decision


async def _add_ai_content(db: Any, run: TestRun, report: dict, channel: str) -> Any:
    decision = None
    try:
        from app.services.report_distribution_policy import ai_provenance_notice, decide_run_distribution

        decision = await decide_run_distribution(
            db, run_id=run.id, project_id=run.project_id, channel=channel
        )
        ai_allowed = decision.allowed
        report["ai_watermark"] = decision.watermark
        if ai_allowed:
            report["ai_notice"] = ai_provenance_notice(decision)
        if not ai_allowed and decision.envelope.state in {"rejected", "superseded"}:
            report["ai_withheld"] = f"The run report was {decision.envelope.state}. Its AI conclusions were withheld."
    except Exception as exc:  # noqa: BLE001 -- keep deterministic results when review status is unavailable
        ai_allowed = False
        report["ai_withheld"] = "The review status could not be verified. AI conclusions were withheld."
        logger.warning("run_report_gate_unavailable", run_id=str(run.id), error_type=type(exc).__name__)
    report["ai_allowed"] = ai_allowed
    if ai_allowed:
        await _attach_root_causes(db, report.get("failures") or [])
        report["ai_summary"] = await _ai_summary(run.id)
    else:
        report.setdefault("ai_withheld", AI_WITHHELD_NOTICE)

    return decision


def _run_facts(run: TestRun) -> dict[str, Any]:
    started = run.start_time or run.created_at
    return {
        "id": str(run.id),
        "build_number": run.build_number,
        "status": _status_value(run.status),
        "suite": run.primary_suite_name,
        "branch": run.branch,
        "commit": (run.commit_hash or "")[:12] or None,
        "environment": run.environment,
        "framework": getattr(run, "framework", None),
        "trigger": run.trigger_source,
        "source": run.ingestion_source,
        "ci_provider": run.ci_provider,
        "ci_repo": run.ci_repo,
        "pr_number": run.pr_number,
        "ci_actor": run.ci_actor,
        "ci_run_url": _safe_url(run.ci_run_url),
        "jenkins_job": run.jenkins_job,
        "started_at": _iso(started),
        "finished_at": _iso(run.end_time),
        "duration_ms": run.duration_ms,
        "ingestion_complete": run.ingestion_complete,
        "rejected_results": int(run.ingestion_rejected_tests or 0),
    }


def _counts(run: TestRun) -> dict[str, Any]:
    counts: dict[str, Any] = {}
    for key in ("total", "passed", "failed", "broken", "skipped"):
        count = getattr(run, key + "_tests", None)
        if count is not None:
            counts[key] = int(count)
    rate = run.pass_rate
    if {"passed", "failed", "broken"} <= counts.keys():
        # Some historical rates included skips in the denominator. Both the
        # comparison and the current result must agree with the displayed counts.
        passed, failed, broken = counts["passed"], counts["failed"], counts["broken"]
        rate = canonical_pass_rate(passed, failed, broken) if executed_count(passed, failed, broken) else None
    return {**counts, "pass_rate": rate}


async def _previous_run(db: Any, run: TestRun) -> Optional[TestRun]:
    """The run before this one: same project, created earlier, same branch when
    the branch is known (else any branch)."""
    stmt = (
        select(TestRun)
        .where(
            TestRun.project_id == run.project_id,
            TestRun.id != run.id,
            TestRun.created_at < run.created_at,
        )
        .order_by(TestRun.created_at.desc())
        .limit(1)
    )
    if run.branch:
        same_branch: Optional[TestRun] = (
            await db.execute(stmt.where(TestRun.branch == run.branch))
        ).scalars().first()
        if same_branch is not None:
            return same_branch
    any_branch: Optional[TestRun] = (await db.execute(stmt)).scalars().first()
    return any_branch


async def _blocking_fingerprints(db: Any, run_id: uuid.UUID, reasons: list[str]) -> set[str]:
    candidates = {fp for reason in reasons if (fp := _reason_key(reason)[1])}
    matched: set[str] = set()
    for batch in batched(candidates, 500):
        rows = await db.execute(
            select(TestCase.test_fingerprint).where(
                TestCase.test_run_id == run_id, TestCase.status.in_(_FAILING),
                TestCase.test_fingerprint.in_(batch),
            )
        )
        matched.update(rows.scalars())
    return matched


async def _suites(db: Any, run_id: uuid.UUID) -> tuple[list[dict[str, Any]], int]:
    status = TestCase.status
    rows = await db.execute(
        select(
            TestCase.suite_name,
            func.count(),
            func.count().filter(status == "PASSED"),
            func.count().filter(status == "FAILED"),
            func.count().filter(status == "BROKEN"),
            func.count().filter(status == "SKIPPED"),
            func.count().over(),
        )
        .where(TestCase.test_run_id == run_id)
        .group_by(TestCase.suite_name)
        .order_by(func.count().filter(status.in_(_FAILING)).desc(), func.count().desc(),
                  TestCase.suite_name.asc().nulls_last())
        .limit(MAX_SUITES)
    )
    records = rows.all()
    suites = [
        {"name": name or "(no suite)", "total": t, "passed": p, "failed": f, "broken": b, "skipped": s}
        for name, t, p, f, b, s, _ in records
    ]
    return suites, int(records[0][-1]) if records else 0


async def _failures(
    db: Any,
    run_id: uuid.UUID,
    base: str,
    previous_id: Optional[uuid.UUID],
) -> tuple[list[dict[str, Any]], int, int]:
    previous = aliased(TestCase)
    is_new = ~select(previous.id).where(
        previous.test_run_id == previous_id, previous.status.in_(_FAILING),
        previous.test_fingerprint == TestCase.test_fingerprint,
    ).exists()
    total, new_count = (
        await db.execute(
            select(func.count(), func.count().filter(is_new)).where(
                TestCase.test_run_id == run_id, TestCase.status.in_(_FAILING)
            )
        )
    ).one()
    rows = await db.execute(
        select(
            TestCase.id, TestCase.test_name, TestCase.suite_name, TestCase.class_name,
            TestCase.status, TestCase.duration_ms, TestCase.error_message,
            TestCase.failure_category, TestCase.failure_category_source, TestCase.tags, User.username, is_new,
        )
        .outerjoin(User, User.id == TestCase.assigned_to_user_id)
        .where(TestCase.test_run_id == run_id, TestCase.status.in_(_FAILING))
        .order_by(TestCase.status.desc(), TestCase.suite_name, TestCase.test_name, TestCase.id)
        .limit(MAX_FAILURES)
    )
    failures = []
    for tc_id, name, suite, cls, status, duration, error, category, source, tags, assignee, new in rows.all():
        tag_list = tags if isinstance(tags, list) else []
        failures.append({
            "id": str(tc_id),
            "name": name,
            "suite": suite,
            "class_name": cls,
            "status": _status_value(status),
            "duration_ms": duration,
            # Error text leaves the system by email: credentials and email
            # addresses are redacted. (Not the shape heuristics of redact_text,
            # which turn an assertion's expected number into [REDACTED_PHONE].)
            "error": _clip(redact_log_message(str(error or "")), ERROR_CHARS) or None,
            "category": _status_value(category) or None,
            # Legacy unmarked labels can also be mirrored from an analysis.
            "ai_category": bool(category and source != SOURCE_HUMAN),
            "is_new": new if previous_id else None,
            "quarantined": "quarantined" in tag_list,
            "flaky": "flaky" in tag_list,
            "assignee": assignee,
            "link": f"{base}/runs/{run_id}/tests/{tc_id}",
        })
    return failures, int(total), int(new_count) if previous_id else 0


async def _categories(db: Any, run_id: uuid.UUID) -> tuple[dict[str, int], dict[str, int]]:
    rows = await db.execute(
        select(TestCase.failure_category, TestCase.failure_category_source, func.count())
        .where(TestCase.test_run_id == run_id, TestCase.status.in_(_FAILING))
        .group_by(TestCase.failure_category, TestCase.failure_category_source)
    )
    out: dict[str, int] = {}
    human: dict[str, int] = {}
    for cat, source, n in rows.all():
        key = _status_value(cat) or "UNKNOWN"
        out[key] = out.get(key, 0) + int(n)
        visible = key if source == SOURCE_HUMAN else "UNKNOWN"
        human[visible] = human.get(visible, 0) + int(n)
    return out, human


async def _attach_root_causes(db: Any, failures: list[dict[str, Any]]) -> None:
    """The AI's root cause per failing test, when there is a usable one."""
    ids = [uuid.UUID(f["id"]) for f in failures]
    if not ids:
        return
    rows = await db.execute(
        select(AIAnalysis.test_case_id, AIAnalysis.root_cause_summary, AIAnalysis.confidence_score,
               AIAnalysis.failure_category)
        .where(AIAnalysis.test_case_id.in_(ids))
    )
    by_case = {str(tc): (cause, conf, cat) for tc, cause, conf, cat in rows.all()}
    for failure in failures:
        cause, conf, cat = by_case.get(failure["id"], (None, None, None))
        text = str(cause or "").strip()
        # A failed explanation step is not a root cause (summary agent, same rule).
        if text and not text.startswith("AI analysis could not complete."):
            failure["ai_root_cause"] = _clip(text, ROOT_CAUSE_CHARS)
            failure["ai_confidence"] = conf
        if not failure.get("category") and cat:
            failure["category"] = _status_value(cat)
            failure["ai_category"] = True


async def _ai_summary(run_id: uuid.UUID) -> Optional[dict[str, Any]]:
    try:
        from app.db.mongo import Collections, get_mongo_db  # noqa: PLC0415

        doc = await get_mongo_db()[Collections.RUN_SUMMARIES].find_one({"test_run_id": str(run_id)})
    except Exception as exc:  # noqa: BLE001 -- an email without the summary still goes
        logger.warning("run_report_summary_unavailable", run_id=str(run_id), error_type=type(exc).__name__)
        return None
    if not doc:
        return None
    panel = doc.get("executive_panel") if isinstance(doc.get("executive_panel"), dict) else {}
    summary = doc.get("executive_summary") or doc.get("layer1_executive_summary")
    if not summary and not panel:
        return None
    def _texts(value: Any) -> list[str]:
        items = value if isinstance(value, list) else []
        return [_clip(t.get("text") if isinstance(t, dict) else t, 300) for t in items[:6] if t]

    dominant = panel.get("dominant_failure")
    return {
        "headline": _clip(panel.get("headline"), 300) if panel.get("headline") else None,
        "summary": _clip(summary, 2000) if summary else None,
        "takeaways": _texts(panel.get("key_takeaways")),
        "actions": _texts(panel.get("next_actions")),
        "signal": panel.get("status_signal"),
        "risk_score": panel.get("risk_score"),
        "dominant_failure": _clip(dominant.get("summary") or dominant.get("label") or "", 300)
        if isinstance(dominant, dict) else (_clip(dominant, 300) if dominant else None),
        "generated_at": _iso(doc.get("generated_at")) if isinstance(doc.get("generated_at"), datetime) else doc.get("generated_at"),
    }


# Promoted to ``services/release_gate_reasons.py`` (W05 REL-01) so the release
# list, the release detail and this email print the same words; the private
# names stay as aliases for this module's callers and its tests.
_reason_key = release_gate_reasons.reason_key
_readable_reasons = release_gate_reasons.readable_reasons


async def _release_impact(
    db: Any,
    release_id: uuid.UUID,
    base: str,
    *,
    project_id: Any,
    run_id: uuid.UUID,
    show_blockers: bool,
) -> Optional[dict[str, Any]]:
    release = await db.get(Release, release_id)
    if release is None or release.project_id != project_id:
        return None
    from app.services import release_gate_service  # noqa: PLC0415

    gate: Optional[dict[str, Any]] = None
    live = False
    run_count = (
        await db.execute(select(func.count()).where(TestRun.primary_release_id == release_id))
    ).scalar_one()
    if int(run_count or 0) <= GATE_PREVIEW_MAX_RUNS:
        gate = await release_gate_service.evaluate_release(db, release_id, record=False)
        live = True
    else:
        gate = await release_gate_service.current_gate(db, release_id)
    impact: dict[str, Any] = {
        "name": release.name,
        "version": getattr(release, "version", None),
        "status": release.status,
        "link": f"{base}/releases/{release.id}",
    }
    if gate:
        card = gate.get("scorecard") or {}
        reasons = [str(r) for r in (gate.get("blocking_reasons") or [])]
        # Failures of THIS run first: that is what the reader is being told about.
        run_failing = await _blocking_fingerprints(db, run_id, reasons)
        from_this_run = [r for r in reasons if _reason_key(r)[1] in run_failing]
        blocking_reasons = []
        if show_blockers:
            first = from_this_run[:MAX_BLOCKING_REASONS]
            if len(first) < MAX_BLOCKING_REASONS:
                others = (r for r in reasons if _reason_key(r)[1] not in run_failing)
                first.extend(islice(others, MAX_BLOCKING_REASONS - len(first)))
            labels = await _readable_reasons(db, project_id, first)
            blocking_reasons = [_clip(label, 200) for label in labels]
        impact.update({
            "verdict": gate.get("verdict"),
            "live": live,
            "decided_at": gate.get("decided_at"),
            "blocking_count": len(reasons),
            "blocking_from_this_run": len(from_this_run),
            "blocking_reasons": blocking_reasons,
            "pass_rate": card.get("pass_rate"),
            "distinct_tests": card.get("denominator"),
            "evidence_count": card.get("evidence_count"),
            "run_count": card.get("run_count"),
            "measured": card.get("measured"),
            "quarantined_failures": len(card.get("quarantined_failures") or []),
            "insufficient_reason": card.get("insufficient_reason"),
        })
        defects = gate.get("defects")
        if isinstance(defects, dict):
            impact["open_defects"] = defects.get("open_total")
            impact["blocking_defects"] = defects.get("blocking_count")
    return impact


# ── Rendering ────────────────────────────────────────────────────────────────

def _failure_without_ai(failure: dict[str, Any]) -> dict[str, Any]:
    item = dict(failure)
    item.pop("ai_root_cause", None)
    item.pop("ai_confidence", None)
    if item.pop("ai_category", False):
        item.pop("category", None)
    return item


def project_run_report(report: dict[str, Any], sections: Collection[str]) -> dict[str, Any]:
    """Select named sections for one recipient without mutating the shared snapshot.

    Failure annotations and links also belong to sections. New top-level keys
    in the builder remain private until a section explicitly includes them.
    """
    keys_by_section = {
        "project": ("project",),
        "run": ("run",),
        "results": ("counts",),
        "suites": ("suites", "suite_total"),
        "failures": ("failing_total",),
        "ai": ("ai_withheld",),
    }
    selected = {key: report[key] for section, keys in keys_by_section.items() if section in sections
                for key in keys if key in report}
    if "run" in selected and "suites" not in sections:
        selected["run"] = {k: v for k, v in selected["run"].items() if k != "suite"}
    include_ai = "ai" in sections and report.get("ai_allowed") is True
    if include_ai:
        for key in ("ai_summary", "ai_watermark", "ai_notice"):
            if report.get(key):
                selected[key] = report[key]
    if "trends" in sections and report.get("previous"):
        previous = dict(report["previous"])
        if "run" not in sections:
            previous.pop("build_number", None)
            previous.pop("link", None)
        selected["previous"] = previous
        selected["comparison_rate"] = (report.get("counts") or {}).get("pass_rate")
    elif "trends" in sections:
        selected["comparison_note"] = "There is no earlier build to compare with this run."
    if "failures" in sections:
        failures = []
        selected["categories"] = report.get("categories" if include_ai else "human_categories") or {}
        if "trends" in sections and "new_failures" in report:
            selected["new_failures"] = report["new_failures"]
        for failure in report.get("failures") or []:
            item = dict(failure) if include_ai else _failure_without_ai(failure)
            if "suites" not in sections:
                item.pop("suite", None)
            if "trends" not in sections:
                item.pop("is_new", None)
            failures.append(item)
        selected["failures"] = failures
    if "release" in sections and report.get("release"):
        release = dict(report["release"])
        if "failures" not in sections or "suites" not in sections:
            release.pop("blocking_reasons", None)
        selected["release"] = release
    link_sections = {"run": "run", "failures": "failures", "broken": "failures", "analysis": "ai", "release_gate": "release"}
    links = {key: url for key, url in (report.get("links") or {}).items() if link_sections.get(key) in sections}
    if links:
        selected["links"] = links
    return selected


_INK = "#182b40"
_MUTED = "#475c6b"
_ACCENT = "#09685f"
_RULE = "#d6e2e2"
_SOFT = "#f1f7f6"
_FAILED = "#9d3434"
_BROKEN = "#89510f"
_OUTCOMES = (
    ("passed", "Passed", "Met the test expectations", _ACCENT),
    ("failed", "Failed", "Actual and expected results differed", _FAILED),
    ("broken", "Broken", "Encountered an execution error", _BROKEN),
    ("skipped", "Skipped", "Excluded from the pass rate", _MUTED),
)


def _fmt_duration(ms: Any) -> Optional[str]:
    if not isinstance(ms, (int, float)) or ms < 0:
        return None
    seconds = ms / 1000
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, sec = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m" if hours else f"{minutes}m {sec}s"


def _fmt_rate(rate: Any) -> str:
    return f"{rate:.1f}%" if isinstance(rate, (int, float)) else "—"


def _fmt_time(value: Any) -> Optional[str]:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value))
        return (moment.astimezone(timezone.utc) if moment.tzinfo else moment).strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        return str(value)


def _overview_rows(report: dict[str, Any]) -> list[tuple[str, str]]:
    run = report.get("run") or {}
    project = report.get("project") or {}
    release = report.get("release") or {}
    rows: list[tuple[str, Optional[str]]] = [
        ("Project", project.get("name")),
        *project_detail_rows(project),
        ("Build", f"#{run['build_number']}" if run.get("build_number") else None),
        ("Run status", run.get("status")),
        ("Test suite", run.get("suite")),
        ("Release", " ".join(str(v) for v in (release.get("name"), f"({release['status']})" if release.get("status") else None) if v) or None),
        ("Branch", run.get("branch")),
        ("Commit", run.get("commit")),
        ("Environment", run.get("environment")),
        ("Ingested via", run.get("source")),
        ("Framework", run.get("framework")),
        ("CI", " · ".join(str(v) for v in (run.get("ci_provider"), run.get("ci_repo"), f"PR #{run['pr_number']}" if run.get("pr_number") else None, run.get("jenkins_job")) if v) or None),
        ("Triggered by", " · ".join(str(v) for v in (run.get("trigger"), run.get("ci_actor")) if v) or None),
        ("Started", _fmt_time(run.get("started_at"))),
        ("Finished", _fmt_time(run.get("finished_at"))),
        ("Duration", _fmt_duration(run.get("duration_ms"))),
    ]
    return [(label, value) for label, value in rows if value]


def _delta_text(report: dict[str, Any]) -> Optional[str]:
    previous = report.get("previous")
    if report.get("comparison_note"):
        return str(report["comparison_note"])
    if not previous:
        return None
    rate = report.get("comparison_rate", (report.get("counts") or {}).get("pass_rate"))
    previous_rate = previous.get("pass_rate")
    if not isinstance(rate, (int, float)) or not isinstance(previous_rate, (int, float)):
        return "There are insufficient evaluated results to compare pass rates."
    # Compare the displayed rates, so two identical rounded values never imply a change.
    delta = round(round(rate, 1) - round(previous_rate, 1), 1)
    baseline = f"build #{previous['build_number']}" if previous.get("build_number") else "the previous build"
    if delta:
        unit = "percentage point" if abs(delta) == 1 else "percentage points"
        movement = f"{'rose' if delta > 0 else 'fell'} by {abs(delta):.1f} {unit} from"
    else:
        movement = "held at"
    finding = f"The pass rate {movement} {_fmt_rate(previous_rate)} in {baseline}."
    if previous.get("failed") is not None:
        number = previous["failed"]
        finding += f" That build had {number} failed or broken {_noun(number, 'test')}."
    return finding


def _noun(number: int, singular: str) -> str:
    return singular if number == 1 else singular + "s"


def _rate_basis(counts: dict) -> str:
    """Explain only measured counts. A missing result field does not mean zero."""
    sentences: list[str] = []
    if all(isinstance(counts.get(key), int) for key in ("passed", "failed", "broken")):
        evaluated = executed_count(counts["passed"], counts["failed"], counts["broken"])
        if evaluated:
            sentences.append(f"{counts['passed']} of {evaluated} evaluated {_noun(evaluated, 'test')} passed.")
        else:
            sentences.append("No tests were evaluated.")
        if isinstance(counts.get("total"), int) and isinstance(counts.get("skipped"), int):
            unknown = counts["total"] - evaluated - counts["skipped"]
            if unknown > 0:
                sentences.append(f"{unknown} {_noun(unknown, 'result')} had an unclassified outcome.")
    if counts.get("total") is not None:
        sentences.append(f"{counts['total']} {_noun(counts['total'], 'test')} in total.")
    return " ".join(sentences)


def _findings(report: dict) -> list[str]:
    """Interpret only the aggregate data surviving the recipient projection."""
    findings = []
    if delta := _delta_text(report):
        findings.append(delta)
    run = report.get("run") or {}
    if rejected := run.get("rejected_results"):
        findings.append(f"Ingestion rejected {rejected} {_noun(rejected, 'result')}. This run is incomplete.")
    elif run.get("ingestion_complete") is False:
        findings.append("Ingestion is incomplete. The reported results may change.")
    total, new = report.get("failing_total"), report.get("new_failures")
    if report.get("previous") and isinstance(new, int) and isinstance(total, int) and 0 <= new <= total and total:
        noun = _noun(total, "test")
        findings.append(f"{new} of {total} failing {noun} {'is' if new == 1 else 'are'} new since the previous build.")
    suites = report.get("suites") or []
    if suites:
        # A truncated suite list still supports a fact about one named suite.
        suite = max(suites, key=lambda row: row["failed"] + row["broken"])
        affected = [f"{suite[k]} {k} {_noun(suite[k], 'test')}" for k in ("failed", "broken") if suite[k]]
        if affected:
            findings.append(f"{suite['name']} had {' and '.join(affected)}.")
    release = report.get("release") or {}
    verdict = release.get("verdict")
    name = release.get("name") or "this release"
    basis = "The live gate" if release.get("live") else "The last gate evaluation"
    if verdict == "NO_GO":
        count = release.get("blocking_count")
        blockers = f"{count} {_noun(count, 'blocker')}" if isinstance(count, int) and count > 0 else ""
        if release.get("live"):
            findings.append(f"{name} has {blockers} and does not pass its release gate." if blockers
                            else f"{name} does not meet its release gate criteria.")
        else:
            detail = f"had {blockers} and did not pass its release gate" if blockers else "did not pass its release gate"
            findings.append(f"At its last evaluation, {name} {detail}.")
    elif verdict == "GO":
        findings.append(f"{basis} for {name} found the release gate criteria were met.")
    elif verdict == "NOT_EVALUATED":
        findings.append(f"{name} has no release verdict yet.")
    return findings


def _release_lines(release: dict) -> list[str]:
    verdict = release.get("verdict")
    name = release.get("name") or "—"
    if not verdict:
        return [f"Release {name}: the gate has not been evaluated yet."]
    basis = "live preview including this run" if release.get("live") else "stored evaluation"
    if not release.get("live") and (when := _fmt_time(release.get("decided_at"))):
        basis = f"last evaluated {when}"
    lines = [f"Release {name} gate: {verdict.replace('_', ' ')} ({basis})"]
    scope = []
    if release.get("pass_rate") is not None:
        scope.append(f"Release pass rate {_fmt_rate(release['pass_rate'])}")
    distinct, evaluated, runs = release.get("distinct_tests"), release.get("evidence_count"), release.get("run_count")
    if distinct is not None:
        tests = f"{distinct} distinct {_noun(distinct, 'test')}"
        if evaluated is not None:
            tests = f"{evaluated} of {tests} evaluated"
        if runs is not None:
            tests += f" across {runs} {_noun(runs, 'run')}"
        scope.append(tests)
    if scope:
        lines.append(" · ".join(scope))
    if verdict == "NO_GO" and release.get("blocking_count") is not None:
        line = f"{release['blocking_count']} blocking"
        if release.get("blocking_from_this_run"):
            line += f" ({release['blocking_from_this_run']} failing in this run)"
        lines.append(line)
    if release.get("quarantined_failures"):
        n = release["quarantined_failures"]
        lines.append(f"{n} quarantined {_noun(n, 'failure')} set aside by the gate.")
    if release.get("open_defects") is not None:
        n = release["open_defects"]
        line = f"{n} open {_noun(n, 'defect')}"
        if release.get("blocking_defects") is not None:
            line += f", {release['blocking_defects']} blocking"
        lines.append(line + ".")
    if release.get("measured") is False and release.get("insufficient_reason"):
        lines.append(str(release["insufficient_reason"]))
    return lines


def _report_links(report: dict) -> list[tuple[str, str]]:
    links = report.get("links") or {}
    labels = (("Open the run", "run"), ("Failed tests", "failures"), ("Broken tests", "broken"),
              ("AI analysis", "analysis"), ("Release gate", "release_gate"))
    anchors = [(label, links.get(key)) for label, key in labels]
    anchors.append(("Release", (report.get("release") or {}).get("link")))
    previous = report.get("previous") or {}
    label = f"Previous build #{previous['build_number']}" if previous.get("build_number") else "Previous build"
    anchors.append((label, previous.get("link")))
    return [(label, url) for label, candidate in anchors if (url := _safe_url(candidate))]


def _context_title(report: dict) -> str:
    return "Run details" if report.get("run") else "Project details" if report.get("project") else "Report context"


def _failure_labels(failure: dict) -> tuple[list[str], str]:
    tags = [failure["status"]]
    if failure.get("is_new") is True:
        tags.append("NEW")
    elif failure.get("is_new") is False:
        tags.append("still failing")
    tags.extend(t for t in ("quarantined", "flaky") if failure.get(t))
    if failure.get("category"):
        tags.append(failure["category"].lower())
    detail = (failure.get("suite"), failure.get("class_name"), _fmt_duration(failure.get("duration_ms")),
              f"owner {failure['assignee']}" if failure.get("assignee") else None)
    return tags, " · ".join(str(v) for v in detail if v)


def _category_text(categories: dict) -> str:
    counts = sorted(categories.items(), key=lambda item: -item[1])
    return ", ".join(f"{key.replace('_', ' ').lower()} {n}" for key, n in counts)


def _signal(ai: dict) -> str:
    score = f"risk {ai['risk_score']}/100" if ai.get("risk_score") is not None else None
    return " · ".join(str(v) for v in (ai.get("signal"), score) if v)


def _suite_note(report: dict) -> str:
    shown = len(report.get("suites") or [])
    total = report.get("suite_total") or 0
    return f"Showing {shown} of {total} suites, ordered by failing tests." if total > shown else ""


def _html(value: Any) -> str:
    return escape(str(value), quote=True)


def _heading(title: str) -> str:
    return (f'<h2 style="margin:26px 0 10px;border-top:1px solid {_RULE};padding-top:16px;'
            f'font-size:19px;line-height:1.25;color:{_INK};">{_html(title)}</h2>')


def _paragraph(value: str, *, colour: str = _MUTED) -> str:
    return f'<p style="margin:4px 0 8px;font-size:14px;line-height:1.5;color:{colour};">{_html(value)}</p>'


def _list_html(items: list[str]) -> str:
    rows = "".join(f'<li style="margin:0 0 5px;">{_html(item)}</li>' for item in items)
    return f'<ul style="margin:5px 0 12px;padding-left:20px;color:{_INK};font-size:14px;line-height:1.5;">{rows}</ul>'


def _anchor(label: str, url: str) -> str:
    return f'<a style="color:{_ACCENT};text-decoration:underline;" href="{_html(url)}">{_html(label)}</a>'


def _results_html(counts: dict) -> str:
    rate = _fmt_rate(counts.get("pass_rate"))
    cells = []
    for key, label, definition, colour in _OUTCOMES:
        value = counts.get(key)
        cells.append(
            f'<td width="50%" valign="top" style="padding:10px 12px;border:1px solid {_RULE};">'
            f'<strong style="font-size:19px;color:{colour};">{_html(value if value is not None else "—")}</strong> '
            f'<span style="font-size:14px;color:{_INK};">{label}</span>'
            f'<div style="margin-top:2px;color:{_MUTED};font-size:13px;line-height:1.4;">{definition}</div></td>'
        )
    rows = "".join(f"<tr>{cells[i]}{cells[i+1]}</tr>" for i in (0, 2))
    return (
        f'<h2 style="margin:0 0 8px;font-size:19px;line-height:1.25;color:{_INK};">Results</h2>'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;table-layout:fixed;">'
        f'<tr><td colspan="2" bgcolor="{_SOFT}" style="padding:16px;border:1px solid {_RULE};background:{_SOFT};">'
        f'<div style="font-size:14px;font-weight:600;color:{_INK};">Pass rate</div>'
        f'<div style="font-size:38px;font-weight:bold;line-height:1.2;color:{_INK};">{_html(rate)}</div>'
        f'<div style="margin-top:4px;font-size:14px;line-height:1.5;color:{_MUTED};">{_html(_rate_basis(counts))}</div>'
        f'</td></tr>{rows}</table>'
    )


def render_run_report_html(report: dict[str, Any], *, include_ai_summary: bool = True) -> str:
    """Email-safe HTML for one recipient's projected report."""
    if not report:
        return ""
    parts: list[str] = []
    if counts := report.get("counts"):
        parts.append(_results_html(counts))
    if findings := _findings(report):
        parts.extend((_heading("Report findings"), _list_html(findings)))

    if release := report.get("release"):
        parts.append(_heading("Release impact"))
        for i, line in enumerate(_release_lines(release)):
            parts.append(_paragraph(line, colour=_INK if i == 0 else _MUTED))
        if reasons := release.get("blocking_reasons"):
            parts.append(_list_html(reasons))
            more = (release.get("blocking_count") or 0) - len(reasons)
            if more > 0:
                parts.append(_paragraph(f"…and {more} more"))

    ai = report.get("ai_summary") if include_ai_summary else None
    provenance = report.get("ai_watermark") or report.get("ai_notice")
    if ai or provenance or report.get("ai_withheld"):
        parts.append(_heading("AI summary" if ai and not report.get("ai_withheld") else "AI analysis"))
        if provenance:
            parts.append(_paragraph(str(provenance)))
        if report.get("ai_withheld"):
            parts.append(_paragraph(str(report["ai_withheld"])))
        elif ai:
            if ai.get("headline"):
                parts.append(f'<h3 style="margin:6px 0;font-size:16px;color:{_INK};">{_html(ai["headline"])}</h3>')
            if signal := _signal(ai):
                parts.append(_paragraph(f"Signal: {signal}"))
            if ai.get("summary"):
                parts.append(_paragraph(ai["summary"], colour=_INK))
            if ai.get("dominant_failure"):
                parts.append(_paragraph(f"Dominant failure: {ai['dominant_failure']}"))
            for label, key in (("Key takeaways", "takeaways"), ("Recommended actions", "actions")):
                if ai.get(key):
                    parts.extend((_paragraph(label, colour=_INK), _list_html(ai[key])))
            if not provenance:
                parts.append(_paragraph("AI-generated. Verify before acting."))

    if failures := report.get("failures"):
        total = report.get("failing_total") or len(failures)
        parts.append(_heading(f"Failing tests ({total})"))
        if categories := report.get("categories"):
            parts.append(_paragraph(f"By category: {_category_text(categories)}"))
        for failure in failures:
            tags, detail = _failure_labels(failure)
            colour = _FAILED if failure["status"] == "FAILED" else _BROKEN
            url = _safe_url(failure.get("link"))
            name = _anchor(failure["name"], url) if url else _html(failure["name"])
            parts.append(f'<div style="margin:0 0 10px;padding:12px 14px;background:#f8fafb;border-left:3px solid {colour};'
                         f'overflow-wrap:anywhere;word-break:break-word;">'
                         f'<h3 style="margin:0 0 4px;font-size:15px;line-height:1.4;color:{_INK};">{name}</h3>')
            parts.append(_paragraph(" · ".join(tags).replace("_", " "), colour=colour))
            if detail:
                parts.append(_paragraph(detail))
            if error := failure.get("error"):
                parts.append(f'<div style="font:13px/1.5 Consolas,Menlo,monospace;color:{_INK};white-space:pre-wrap;">'
                             f'{_html(error)}</div>')
            if cause := failure.get("ai_root_cause"):
                confidence = f" ({failure['ai_confidence']}% confidence)" if failure.get("ai_confidence") is not None else ""
                parts.append(_paragraph(f"AI root cause{confidence}: {cause}"))
            parts.append("</div>")
        if total > len(failures):
            parts.append(_paragraph(f"…and {total - len(failures)} more failing test(s) in the run."))

    if suites := report.get("suites"):
        parts.append(_heading("By test suite"))
        if note := _suite_note(report):
            parts.append(_paragraph(note))
        # Two columns stay legible at phone widths even without a media query.
        parts.append('<table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;table-layout:fixed;">'
                     f'<tr><th scope="col" width="36%" align="left" style="padding:7px;color:{_MUTED};font-size:13px;">Suite</th>'
                     f'<th scope="col" align="left" style="padding:7px;color:{_MUTED};font-size:13px;">Test results</th></tr>')
        for suite in suites:
            parts.append(f'<tr><th scope="row" align="left" valign="top" style="padding:8px;border-top:1px solid {_RULE};'
                         f'font-size:14px;overflow-wrap:anywhere;word-break:break-word;color:{_INK};">{_html(suite["name"])}'
                         f'<br><span style="font-size:13px;color:{_MUTED};font-weight:normal;">{_html(suite["total"])} total</span></th>'
                         f'<td valign="top" style="border-top:1px solid {_RULE};padding:8px;color:{_INK};font-size:13px;line-height:1.6;">'
                         + " · ".join(f'{_html(suite[key])} {key}' for key, *_ in _OUTCOMES) + '</td></tr>')
        parts.append("</table>")

    if detail_rows := _overview_rows(report):
        parts.append(_heading(_context_title(report)))
        rows = "".join(
            f'<tr><th width="35%" scope="row" align="left" valign="top" style="padding:5px 9px 5px 0;'
            f'font-size:13px;color:{_MUTED};font-weight:normal;">{_html(label)}</th>'
            f'<td style="padding:5px 0;font-size:14px;color:{_INK};overflow-wrap:anywhere;word-break:break-word;">{_html(value)}</td></tr>'
            for label, value in detail_rows
        )
        parts.append(f'<table width="100%" cellpadding="0" cellspacing="0" style="table-layout:fixed;border-collapse:collapse;">{rows}</table>')
    if ci_url := _safe_url((report.get("run") or {}).get("ci_run_url")):
        parts.append(f'<p style="font-size:14px;margin:8px 0;">{_anchor("CI job", ci_url)}</p>')
    if links := _report_links(report):
        parts.append(_heading("Report links"))
        parts.append('<p style="margin:0;font-size:14px;line-height:1.9;">'
                     + " &nbsp;·&nbsp; ".join(_anchor(label, url) for label, url in links) + "</p>")
    return "".join(parts)


def render_run_report_text(report: dict[str, Any], *, include_ai_summary: bool = True) -> str:
    """Plain-text alternative with the same findings, evidence and destinations."""
    if not report:
        return ""
    lines: list[str] = []
    if counts := report.get("counts"):
        lines.extend(("", "RESULTS", f"Pass rate: {_fmt_rate(counts.get('pass_rate'))}", _rate_basis(counts)))
        for key, label, definition, _ in _OUTCOMES:
            value = counts.get(key)
            lines.append(f"{label}: {value if value is not None else '—'} — {definition}")
    if findings := _findings(report):
        lines.extend(("", "REPORT FINDINGS", *(f"- {item}" for item in findings)))

    if release := report.get("release"):
        lines.extend(("", "RELEASE IMPACT", *_release_lines(release)))
        if reasons := release.get("blocking_reasons"):
            lines.extend(f"  - {item}" for item in reasons)
            more = (release.get("blocking_count") or 0) - len(reasons)
            if more > 0:
                lines.append(f"…and {more} more")

    ai = report.get("ai_summary") if include_ai_summary else None
    provenance = report.get("ai_watermark") or report.get("ai_notice")
    if ai or provenance or report.get("ai_withheld"):
        lines.extend(("", "AI SUMMARY" if ai and not report.get("ai_withheld") else "AI ANALYSIS"))
        if provenance:
            lines.append(str(provenance))
        if report.get("ai_withheld"):
            lines.append(str(report["ai_withheld"]))
        elif ai:
            if ai.get("headline"):
                lines.append(str(ai["headline"]))
            if signal := _signal(ai):
                lines.append(f"Signal: {signal}")
            if ai.get("summary"):
                lines.append(str(ai["summary"]))
            if ai.get("dominant_failure"):
                lines.append(f"Dominant failure: {ai['dominant_failure']}")
            for label, key in (("Key takeaways", "takeaways"), ("Recommended actions", "actions")):
                if ai.get(key):
                    lines.extend((label, *(f"  - {item}" for item in ai[key])))
            if not provenance:
                lines.append("AI-generated. Verify before acting.")

    if failures := report.get("failures"):
        total = report.get("failing_total") or len(failures)
        lines.extend(("", f"FAILING TESTS ({total})"))
        if categories := report.get("categories"):
            lines.append(f"By category: {_category_text(categories)}")
        for failure in failures:
            tags, detail = _failure_labels(failure)
            lines.append(f"- {failure['name']} [{', '.join(tags)}]" + (f" — {detail}" if detail else ""))
            if failure.get("error"):
                lines.append(f"    {failure['error']}")
            if cause := failure.get("ai_root_cause"):
                confidence = f" ({failure['ai_confidence']}% confidence)" if failure.get("ai_confidence") is not None else ""
                lines.append(f"    AI root cause{confidence}: {cause}")
            if url := _safe_url(failure.get("link")):
                lines.append(f"    {url}")
        if total > len(failures):
            lines.append(f"…and {total - len(failures)} more failing test(s).")

    if suites := report.get("suites"):
        lines.extend(("", "BY TEST SUITE"))
        if note := _suite_note(report):
            lines.append(note)
        for suite in suites:
            outcomes = ", ".join(f"{suite[key]} {key}" for key, *_ in _OUTCOMES)
            lines.append(f"- {suite['name']}: {suite['total']} total, {outcomes}")

    if detail_rows := _overview_rows(report):
        lines.extend(("", _context_title(report).upper(), *(f"{k}: {v}" for k, v in detail_rows)))
    if ci_url := _safe_url((report.get("run") or {}).get("ci_run_url")):
        lines.append(f"CI job: {ci_url}")
    if links := _report_links(report):
        lines.extend(("", "REPORT LINKS", *(f"{label}: {url}" for label, url in links)))
    return "\n".join(lines)
