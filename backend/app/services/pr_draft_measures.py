"""Project review decisions, remaining work and metered PR generation for a rolling period."""

from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    AgentRun,
    ChangeRequest as Request,
    ChangeRequestSettings,
    ChangeSnapshot as Snapshot,
    GenerationBatch as Batch,
    ManagedTestCase as Case,
    ProjectActivityEvent as Activity,
)
from app.services import pr_draft_trust, pytest_bug_reports as bugs
from app.services.pr_draft_author import MODE
from app.services.pr_draft_decisions import REASONS


class Measures(BaseModel):
    trust: list[pr_draft_trust.Trust]
    days: int
    authorship_counts: dict[str, int]
    accepted: int
    rejected: int
    confirmed_bugs: int
    dismissed_bugs: int
    acceptance_percent: float | None
    acceptance_limit: int
    below_limit: bool
    rejection_reasons: dict[str, int]
    median_review_seconds: float | None
    unreviewed_prs: int | None
    cost_usd: float | None
    cost_basis: Literal["reported", "estimated", "unknown"] | None


async def measure(
    db: AsyncSession,
    project_id: UUID,
    days: int,
    *,
    now: datetime | None = None,
) -> Measures:
    end = now or datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    settings = await db.get(ChangeRequestSettings, project_id)
    limit = settings.acceptance_limit if settings else 50
    scope = (
        Batch.project_id == project_id,
        Batch.generation_mode == MODE,
        Batch.status == "complete",
        Case.generation_batch_id == Batch.id,
        Case.project_id == project_id,
    )
    # A decision belongs to the period in which the reviewer made it, even
    # when the original PR snapshot has since passed its retention deadline.
    decisions = (
        *scope,
        Case.pr_draft_decision.in_(("accepted", "rejected")),
        Case.pr_decided_at >= start,
        Case.pr_decided_at <= end,
    )
    seconds = extract("epoch", Case.pr_decided_at - Batch.completed_at)
    accepted, rejected, median = (
        await db.execute(
            select(
                func.count(Case.id).filter(Case.pr_draft_decision == "accepted"),
                func.count(Case.id).filter(Case.pr_draft_decision == "rejected"),
                func.percentile_cont(0.5).within_group(seconds).filter(seconds >= 0),
            ).where(*decisions)
        )
    ).one()
    reasons = await db.execute(
        select(Case.pr_rejection_reason, func.count(Case.id))
        .where(*decisions, Case.pr_draft_decision == "rejected")
        .group_by(Case.pr_rejection_reason)
    )
    by_reason: dict[str, int] = {}
    for value, count in reasons:
        reason = value if value in REASONS else "other"
        by_reason[reason] = by_reason.get(reason, 0) + count

    # Count a PR once, even if it has pending drafts in several attempts.
    created, waiting = (
        await db.execute(
            select(
                func.count(Case.id),
                func.count(Request.id.distinct()).filter(
                    Case.pr_draft_decision == "pending",
                    Case.status == "draft",
                ),
            ).where(
                *scope,
                Batch.completed_at >= start,
                Batch.completed_at <= end,
                Snapshot.id == Batch.change_snapshot_id,
                Snapshot.change_request_id == Request.id,
                Request.project_id == project_id,
            )
        )
    ).one()
    # All attempts count, including failures. Never report a partial bill
    # as the total when a response was lost or an older entry lacks metering.
    rows = (
        await db.execute(
            select(AgentRun.usage_status, func.sum(AgentRun.cost_usd))
            .where(
                AgentRun.project_id == project_id,
                AgentRun.agent_id.in_(("pr_test_drafts", "pr_pytest_author")),
                AgentRun.created_at >= start,
                AgentRun.created_at <= end,
            )
            .group_by(AgentRun.usage_status)
        )
    ).all()
    cost, basis = usage_total({status: cost for status, cost in rows})
    decided = accepted + rejected
    confirmed, dismissed = (
        await db.execute(
            bugs.counts(project_id).where(
                Activity.occurred_at >= start, Activity.occurred_at <= end
            )
        )
    ).one()
    counts = await db.execute(
        select(Request.authorship, func.count())
        .where(Request.project_id == project_id, Request.created_at.between(start, end))
        .group_by(Request.authorship)
    )
    return Measures(
        trust=await pr_draft_trust.report(db, project_id, start, end),
        authorship_counts={label: total for label, total in counts},
        confirmed_bugs=confirmed,
        dismissed_bugs=dismissed,
        days=days,
        accepted=accepted,
        rejected=rejected,
        acceptance_percent=100 * accepted / decided if decided else None,
        acceptance_limit=limit,
        below_limit=bool(decided and 100 * accepted < decided * limit),
        rejection_reasons=dict(
            sorted(by_reason.items(), key=lambda item: (-item[1], item[0]))
        ),
        median_review_seconds=median,
        unreviewed_prs=waiting if created else None,
        cost_usd=cost,
        cost_basis=basis,
    )


def usage_total(
    costs: dict[str | None, float],
) -> tuple[float | None, Literal["reported", "estimated", "unknown"] | None]:
    if costs.keys() - {"reported", "estimated", "no_calls"}:
        return None, "unknown"
    if "estimated" in costs:
        return costs["estimated"] + costs.get("reported", 0.0), "estimated"
    if "reported" in costs:
        return costs["reported"], "reported"
    return None, None
