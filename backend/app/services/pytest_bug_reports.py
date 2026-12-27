"""Verified intent for a repeatable failure. Never retain duplicate source text."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    ChangeSnapshot,
    GeneratedTestFile as File,
    GenerationChangeEvidence as Citation,
    ManagedTestCase as Case,
    ProjectActivityEvent as Activity,
)
from app.services import pr_draft_comment_queue, pr_draft_decisions
from app.services.pr_draft_context import INTENT


class Report(BaseModel):
    model_config = ConfigDict(extra="forbid")
    citation: UUID
    base_result: Literal["passed", "failed", "not_checked"]
    decision: Literal["confirmed", "dismissed"] | None = None
    defect_id: UUID | None = None


class Intent(BaseModel):
    source: str
    kind: str
    excerpt: str = Field(repr=False)
    first_line: int
    last_line: int


async def intent(
    db: AsyncSession,
    case_id: UUID,
    head: str,
    key: UUID | None = None,
    *,
    lock: bool = False,
) -> Citation | None:
    stmt = (
        select(Citation)
        .where(
            Citation.case_id == case_id,
            Citation.scope == "case",
            Citation.snapshot_id.is_(None),
            Citation.kind.in_(INTENT),
            Citation.commit_sha == head,
        )
        .order_by(Citation.evidence_id, Citation.first_line, Citation.id)
    )
    if key:
        stmt = stmt.where(Citation.id == key)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    for row in await db.scalars(stmt):
        if pr_draft_decisions.verified(row) and row.last_observed_hash in (
            None,
            row.excerpt_hash,
        ):
            return row
    return None


async def decide(
    db: AsyncSession, case: Case, row: File, report: Report, action: str
) -> dict[str, str]:
    if report.decision or row.checked_digest != row.digest or not row.snapshot_id:
        raise HTTPException(409, "This report already changed.")
    source = await intent(db, case.id, row.head_sha, report.citation, lock=True)
    snapshot = await db.get(ChangeSnapshot, row.snapshot_id)
    if not source or not snapshot:
        raise HTTPException(409, "The original intent is no longer available.")
    report.decision = "dismissed" if action == "dismiss_bug" else "confirmed"
    if action == "confirm_with_defect":
        from app.services.analytics_service import create_manual_defect

        # The defect outlives the snapshot. Keep source, excerpts and user text out.
        defect = await create_manual_defect(
            db,
            case.project_id,
            {
                "title": f"Confirmed assertion failure for case {case.id}",
                "description": f"Repeated assertion failure on {row.head_sha}. Base {row.base_sha} result: {report.base_result}. Review the case in TestLookup.",
                "severity": "P2",
            },
        )
        report.defect_id = defect.id
    if report.decision == "confirmed":
        await pr_draft_comment_queue.schedule(db, snapshot, case.project_id)
    return {
        "decision": "bug " + report.decision,
        "change_request_id": str(snapshot.change_request_id),
    }


def counts(project: UUID):
    """Decision totals use the audit clock even after snapshot expiry."""
    decision = Activity.context["decision"].as_string()
    return select(
        func.count().filter(decision == "bug confirmed"),
        func.count().filter(decision == "bug dismissed"),
    ).where(
        Activity.project_id == project,
        Activity.event_type == "test_case.generated_file_reviewed",
        Activity.source_table == "generated_test_files",
    )
