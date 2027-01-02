"""Persistence and orchestration for AI run comparison reports."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.run_compare_agent import (
    PROMPT_VERSION,
    RunCompareAgent,
    build_validated_fallback_report,
)
from app.models.postgres import RunComparisonReport
from app.services.run_compare_service import normalize_suite_name


def _jsonable(data: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(data, default=str))


def _has_verified_detail(row: RunComparisonReport) -> bool:
    # Older saved comparisons lack a completeness determination. Their counts
    # can describe partial inputs, even when their legacy data_gap was false.
    inputs = row.compare_payload
    states = inputs.get("detail_availability") or {}
    return inputs.get("data_gap") is False and all(states.get(side) in {"complete", "empty"} for side in ("left", "right"))


def _pending_report() -> dict[str, Any]:
    return {
        "status": "queued",
        "message": "AI comparison report is still being generated. It will be saved here when ready.",
        "executive_summary": "",
        "markdown_report": "",
        "risk_level": "LOW",
        "key_differences": [],
        "new_risks": [],
        "resolved_risks": [],
        "duration_concerns": [],
        "recommended_actions": [],
        "confidence": 0,
        "confidence_reason": "",
        "fallback_used": False,
    }


def _report_key(project_id: uuid.UUID, left: uuid.UUID, right: uuid.UUID, suite: str | None) -> str:
    return f"run-compare:{PROMPT_VERSION}:{project_id}:{left}:{right}:{normalize_suite_name(suite)}"


# A one-bigint advisory lock is exposed as two 32-bit halves with objsubid 1.
# Read without acquiring a lock: polling must never exclude a generation request.
_GENERATING = text("""
    SELECT EXISTS (
        SELECT 1 FROM pg_locks
        WHERE locktype = 'advisory' AND granted AND objsubid = 1
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND pid <> pg_backend_pid()
          AND ((classid::bigint << 32) | objid::bigint) = hashtextextended(:key, 0)
    )
""")


async def get_cached_report(
    db: AsyncSession,
    *,
    project_id: uuid.UUID,
    left_run_id: uuid.UUID,
    right_run_id: uuid.UUID,
    suite_name: Optional[str],
) -> Optional[dict[str, Any]]:
    # The UI polls only while GET says queued. Check the live claim first:
    # a simultaneous commit will then be visible to the row read below.
    if db.get_bind().dialect.name == "postgresql":
        key = _report_key(project_id, left_run_id, right_run_id, suite_name)
        if await db.scalar(_GENERATING, {"key": key}):
            return _pending_report()
    row = await _get_row(
        db,
        project_id=project_id,
        left_run_id=left_run_id,
        right_run_id=right_run_id,
        suite_name=suite_name,
    )
    return _cached_payload(row)


def _cached_payload(row: RunComparisonReport | None) -> dict[str, Any] | None:
    if not row or not _has_verified_detail(row):
        return None
    if row.status == "ready" and row.ai_report:
        return dict(row.ai_report)
    if row.status == "queued":
        return _pending_report()
    if row.status == "failed":
        report = dict(row.ai_report or {})
        report.setdefault("status", "failed")
        report.setdefault("message", row.error_message or "AI comparison report generation failed.")
        return report
    return None


async def is_report_ready(
    db: AsyncSession,
    *,
    project_id: uuid.UUID,
    left_run_id: uuid.UUID,
    right_run_id: uuid.UUID,
    suite_name: Optional[str],
) -> bool:
    """Return whether the exact persisted comparison is complete."""
    row = await _get_row(
        db,
        project_id=project_id,
        left_run_id=left_run_id,
        right_run_id=right_run_id,
        suite_name=suite_name,
    )
    return bool(row and row.status == "ready" and row.ai_report and _has_verified_detail(row))


async def mark_queued(
    db: AsyncSession,
    *,
    project_id: uuid.UUID,
    left_run_id: uuid.UUID,
    right_run_id: uuid.UUID,
    suite_name: Optional[str],
    compare_payload: dict[str, Any],
    created_by_user_id: Optional[uuid.UUID] = None,
    resume_queued: bool = False,
) -> dict[str, Any] | None:
    """Claim generation, returning an existing answer if another transaction won.

    The unique index arbitrates concurrent first requests. On a conflict,
    read the committed row under a lock so retries of stale reports and
    workers resuming a queued report cannot both start a model call.
    """
    if db.get_bind().dialect.name == "postgresql":
        key = _report_key(project_id, left_run_id, right_run_id, suite_name)
        # Waiting HTTP requests would tie up the connections the owner
        # needs for its audit and budget checks. Workers can wait for the
        # timeout handoff to commit. A lost connection releases the claim.
        if resume_queued:
            await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})
        elif not await db.scalar(text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}):
            return _pending_report()
    payload = _jsonable(compare_payload)
    claim = (
        insert(RunComparisonReport)
        .values(
            project_id=project_id,
            left_run_id=left_run_id,
            right_run_id=right_run_id,
            suite_name=suite_name,
            suite_name_normalized=normalize_suite_name(suite_name),
            compare_payload=payload,
            status="queued",
            prompt_version=PROMPT_VERSION,
            created_by_user_id=created_by_user_id,
        )
        .on_conflict_do_nothing(index_elements=[
            "project_id", "left_run_id", "right_run_id", "suite_name_normalized", "prompt_version",
        ])
        .returning(RunComparisonReport.id)
    )
    if (await db.execute(claim)).scalar_one_or_none() is not None:
        return None

    row = await _get_row(
        db,
        project_id=project_id,
        left_run_id=left_run_id,
        right_run_id=right_run_id,
        suite_name=suite_name,
        for_update=True,
    )
    if row is None:
        raise LookupError("Comparison report was removed during generation")
    if row.status == "ready" or (row.status == "queued" and not resume_queued):
        cached = _cached_payload(row)
        if cached is not None:
            return cached
    row.status = "queued"
    row.ai_report = None
    row.fallback_used = False
    row.compare_payload = payload
    row.error_message = None
    row.updated_at = datetime.now(timezone.utc)
    await db.flush()
    return None


async def generate_and_save_report(
    db: AsyncSession,
    *,
    project_id: uuid.UUID,
    left_run_id: uuid.UUID,
    right_run_id: uuid.UUID,
    suite_name: Optional[str],
    compare_payload: dict[str, Any],
    created_by_user_id: Optional[uuid.UUID] = None,
    deterministic_only: bool = False,
    cost_budget_prechecked: bool = False,
    already_claimed: bool = False,
) -> dict[str, Any]:
    if compare_payload.get("data_gap"):
        raise ValueError("Comparison report requires complete test detail on both runs")
    if not already_claimed:
        # Background workers can resume a pending request. A competing
        # worker that already finished it wins even if the cache read raced.
        cached = await mark_queued(
            db,
            project_id=project_id,
            left_run_id=left_run_id,
            right_run_id=right_run_id,
            suite_name=suite_name,
            compare_payload=compare_payload,
            created_by_user_id=created_by_user_id,
            resume_queued=True,
        )
        if cached is not None:
            return cached
    if not cost_budget_prechecked:
        from app.services.llm_cost_budget import check_and_apply_cap

        budget_decision = await check_and_apply_cap(project_id)
        deterministic_only = deterministic_only or budget_decision.is_capped()

    if deterministic_only:
        report = build_validated_fallback_report(compare_payload)
    else:
        from app.services.llm_cost_reservation import cost_budget_scope

        agent = RunCompareAgent()
        # Re-audit M13: the report's LLM calls reserve against the cap.
        with cost_budget_scope(project_id):
            report = await agent.generate(compare_payload)
    row = await _get_row(
        db,
        project_id=project_id,
        left_run_id=left_run_id,
        right_run_id=right_run_id,
        suite_name=suite_name,
    )
    if row:
        row.status = "ready"
        row.ai_report = _jsonable(report)
        row.fallback_used = bool(report.get("fallback_used"))
        row.compare_payload = _jsonable(compare_payload)
        row.error_message = None
        row.updated_at = datetime.now(timezone.utc)
        await db.flush()
    return report


async def close_incomplete_request(
    db: AsyncSession,
    *,
    project_id: uuid.UUID,
    left_run_id: uuid.UUID,
    right_run_id: uuid.UUID,
    suite_name: Optional[str],
    compare_payload: dict[str, Any],
) -> None:
    """Close only an outstanding request whose inputs became incomplete."""
    await db.execute(
        update(RunComparisonReport)
        .where(
            RunComparisonReport.project_id == project_id,
            RunComparisonReport.left_run_id == left_run_id,
            RunComparisonReport.right_run_id == right_run_id,
            RunComparisonReport.suite_name_normalized == normalize_suite_name(suite_name),
            RunComparisonReport.prompt_version == PROMPT_VERSION,
            RunComparisonReport.status == "queued",
        )
        .values(
            status="failed",
            compare_payload=_jsonable(compare_payload),
            error_message="Comparison report requires complete test detail on both runs",
            updated_at=datetime.now(timezone.utc),
        )
    )


async def mark_failed(
    db: AsyncSession,
    *,
    project_id: uuid.UUID,
    left_run_id: uuid.UUID,
    right_run_id: uuid.UUID,
    suite_name: Optional[str],
    compare_payload: dict[str, Any],
    error_message: str,
) -> None:
    cached = await mark_queued(
        db,
        project_id=project_id,
        left_run_id=left_run_id,
        right_run_id=right_run_id,
        suite_name=suite_name,
        compare_payload=compare_payload,
        resume_queued=True,
    )
    if cached is not None:
        # A late worker failure must not overwrite another worker's success.
        return
    row = await _get_row(
        db,
        project_id=project_id,
        left_run_id=left_run_id,
        right_run_id=right_run_id,
        suite_name=suite_name,
    )
    if row:
        row.status = "failed"
        row.error_message = error_message[:1000]
        row.updated_at = datetime.now(timezone.utc)
        await db.flush()


async def _get_row(
    db: AsyncSession,
    *,
    project_id: uuid.UUID,
    left_run_id: uuid.UUID,
    right_run_id: uuid.UUID,
    suite_name: Optional[str],
    for_update: bool = False,
) -> Optional[RunComparisonReport]:
    stmt = select(RunComparisonReport).where(
        RunComparisonReport.project_id == project_id,
        RunComparisonReport.left_run_id == left_run_id,
        RunComparisonReport.right_run_id == right_run_id,
        RunComparisonReport.suite_name_normalized == normalize_suite_name(suite_name),
        RunComparisonReport.prompt_version == PROMPT_VERSION,
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one_or_none()
