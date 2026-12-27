"""Descriptive project metrics only. No recommendation or review-policy change."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import String, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    ChangeRequest as Change,
    ChangeSnapshot as Snapshot,
    Defect,
    GenerationBatch as Batch,
    ManagedTestCase as Case,
    ProjectActivityEvent as Activity,
    TestCase as Execution,
    TestCaseVersion as Version,
    TestRun as Run,
)
from app.services.pr_draft_author import MODE
from app.services.test_case_lifecycle_service import RETIRED_STATES

MIN_SAMPLE = 10
FAULT_EVENT = "test_case.pytest_faults_checked"


class Rate(BaseModel):
    count: int
    total: int
    samples: int
    minimum: int = MIN_SAMPLE
    percent: float | None = None


class Trust(BaseModel):
    authorship: Literal["agent", "person", "unknown"]
    accepted: Rate
    caught_faults: Rate
    confirmed: Rate
    removed: Rate
    rejected_later: Rate
    post_merge: Rate
    linked_defects: int


def rate(count: int, total: int, samples: int | None = None) -> Rate:
    n = total if samples is None else samples
    return Rate(
        count=count,
        total=total,
        samples=n,
        percent=round(100 * count / total, 1) if total and n >= MIN_SAMPLE else None,
    )


async def report(
    db: AsyncSession,
    project: UUID,
    start: datetime,
    end: datetime,
) -> list[Trust]:
    # A live correction should affect the breakdown immediately. Erased,
    # expired and unclassified authors stay unknown without retaining a login.
    cohort = (
        select(
            Case.id,
            Case.pr_draft_decision.label("decision"),
            Case.pr_decided_at.label("decided"),
            Change.id.label("change_id"),
            func.coalesce(Change.authorship, "unknown").label("author"),
        )
        .join_from(Case, Batch, Case.generation_batch_id == Batch.id)
        .outerjoin(Snapshot, Snapshot.id == Batch.change_snapshot_id)
        .outerjoin(
            Change,
            and_(Change.id == Snapshot.change_request_id, Change.project_id == project),
        )
        .where(
            Case.project_id == project,
            Batch.project_id == project,
            Batch.generation_mode == MODE,
            Batch.status == "complete",
            Case.pr_draft_decision.in_(("accepted", "rejected")),
            Case.pr_decided_at <= end,
        )
        .cte("decisions")
    )
    c = cohort.c
    accepted = c.decision == "accepted"

    # Preserve a rejection or retirement even after a reviewer restores the case.
    def later(states: tuple[str, ...]):
        return (
            select(Version.id)
            .where(
                Version.test_case_id == c.id,
                Version.status.in_(states),
                Version.created_at >= c.decided,
                Version.created_at <= end,
            )
            .correlate(cohort)
            .exists()
        )

    decisions = {
        row[0]: row[1:]
        for row in await db.execute(
            select(
                c.author,
                func.count().filter(accepted),
                func.count(),
                func.count().filter(accepted, later(RETIRED_STATES)),
                func.count().filter(accepted, later(("rejected",))),
            )
            .where(c.decided >= start)
            .group_by(c.author)
        )
    }

    # A check is recorded even when a proposal never reaches the reviewer.
    # Revisions are separate trials. Raw tool output never enters this report.
    decision = Activity.context["decision"].as_string()
    checks = Activity.event_type == FAULT_EVENT
    checked = Activity.context["tested"].as_integer()
    caught = Activity.context["caught"].as_integer()
    bug = (Activity.event_type == "test_case.generated_file_reviewed") & decision.in_(
        ("bug confirmed", "bug dismissed")
    )
    events = {
        row[0]: row[1:]
        for row in await db.execute(
            select(
                c.author,
                func.count().filter(checks),
                func.coalesce(func.sum(checked).filter(checks), 0),
                func.coalesce(func.sum(caught).filter(checks), 0),
                func.count().filter(bug),
                func.count().filter(bug, decision == "bug confirmed"),
            )
            .join_from(cohort, Activity, Activity.entity_id == c.id.cast(String))
            .where(
                accepted,
                Activity.project_id == project,
                Activity.source_table == "generated_test_files",
                Activity.occurred_at.between(start, end),
                or_(checks, bug),
            )
            .group_by(c.author)
        )
    }

    # Require an observed execution on the exact merge and a defect tied
    # to that execution. This is an association, never a causal claim.
    observed = (
        select(
            Change.authorship.label("author"),
            Change.id,
            func.count(Defect.id.distinct()).label("defects"),
        )
        .join_from(
            Change,
            Run,
            and_(
                Run.project_id == project,
                func.lower(Run.ci_repo) == func.lower(Change.repository),
                func.lower(Run.commit_hash) == Change.merge_sha,
                or_(Run.pr_number.is_(None), Run.pr_number == Change.number),
            ),
        )
        .join(Execution, Execution.test_run_id == Run.id)
        .outerjoin(
            Defect,
            and_(
                Defect.test_case_id == Execution.id,
                Defect.project_id == project,
                Defect.created_at > Change.closed_at,
                Defect.created_at <= end,
            ),
        )
        .where(
            Change.project_id == project,
            Change.state == "merged",
            Change.closed_at.between(start, end),
            func.length(Change.merge_sha).in_((40, 64)),
            Run.start_time.between(Change.closed_at, end),
            select(c.id)
            .where(c.change_id == Change.id, accepted, c.decided <= Change.closed_at)
            .exists(),
        )
        .group_by(Change.id, Change.authorship)
        .subquery()
        .c
    )
    linked = {
        row[0]: row[1:]
        for row in await db.execute(
            select(
                observed.author,
                func.count(),
                func.count().filter(observed.defects > 0),
                func.sum(observed.defects),
            ).group_by(observed.author)
        )
    }
    result: list[Trust] = []
    labels: tuple[Literal["agent", "person", "unknown"], ...] = (
        "agent",
        "person",
        "unknown",
    )
    for author in labels:
        kept, total, removed, rejected = decisions.get(author, (0, 0, 0, 0))
        files, tested, found, judged, confirmed = events.get(author, (0, 0, 0, 0, 0))
        merged, affected, defects = linked.get(author, (0, 0, 0))
        result.append(
            Trust(
                authorship=author,
                accepted=rate(kept, total),
                caught_faults=rate(found, tested, files),
                confirmed=rate(confirmed, judged),
                removed=rate(removed, kept),
                rejected_later=rate(rejected, kept),
                post_merge=rate(affected, merged),
                linked_defects=defects,
            )
        )
    return result
