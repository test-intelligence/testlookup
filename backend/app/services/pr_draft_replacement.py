"""Reconcile only this project's saved PR batches under the request lock."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    ChangeRequest,
    ChangeSnapshot,
    GenerationBatch as Batch,
    GenerationChangeEvidence as Evidence,
    ManagedTestCase as Case,
    User,
)
from app.services import change_snapshots, pr_draft_author
from app.services import test_case_lifecycle_service as lifecycle
from app.services.change_source import FetchedChange
from app.services.pr_draft_context import DraftContext, build_context
from app.services.pr_draft_evidence import FreshEvidence


async def _lock_cases(
    db: AsyncSession, request: ChangeRequest, decisions: tuple[str, ...]
) -> list[Case]:
    # Human decisions lock a batch before its cases, including bulk decisions.
    # Take the same locks in that order and reread any case preloaded by the job.
    eligible = (
        Case.project_id == request.project_id,
        Case.ai_generated,
        Case.pr_draft_decision.in_(decisions),
        Case.status.notin_(lifecycle.RETIRED_STATES),
    )
    batches = (
        await db.scalars(
            select(Batch.id)
            .join(ChangeSnapshot, Batch.change_snapshot_id == ChangeSnapshot.id)
            .where(
                ChangeSnapshot.change_request_id == request.id,
                Batch.project_id == request.project_id,
                Batch.generation_mode == pr_draft_author.MODE,
                Batch.status == "complete",
                select(Case.id)
                .where(Case.generation_batch_id == Batch.id, *eligible)
                .exists(),
            )
            .order_by(Batch.id)
            .with_for_update(of=Batch)
        )
    ).all()
    if not batches:
        return []
    return list(
        await db.scalars(
            select(Case)
            .where(Case.generation_batch_id.in_(batches), *eligible)
            .order_by(Case.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )


async def _untouched(
    db: AsyncSession, cases: list[Case], author: User
) -> tuple[UUID, ...]:
    return tuple(
        [
            case.id
            for case in cases
            if case.pr_draft_decision == "pending"
            and case.author_id == author.id
            and case.status == "draft"
            and case.version == 1
            and await pr_draft_author.lock_untouched(db, case.project_id, case.id)
        ]
    )


async def check_refreshed_lines(
    db: AsyncSession, project_id: UUID, snapshot: ChangeSnapshot, fetched: FetchedChange
) -> None:
    """Check available PR sources without contacting the model or creating an author."""
    try:
        _, author = await pr_draft_author.check_authority(db, project_id)
    except pr_draft_author.DraftAuthorBlocked:
        return
    if author:
        # FreshEvidence reads the verified files directly. This context is
        # only for the provider's scrubbed title and description.
        context = build_context(
            fetched.model_copy(update={"files": ()}), byte_budget=32_768
        )
        await reconcile(db, snapshot, author, context, fetched, replacing=False)


async def reconcile(
    db: AsyncSession,
    snapshot: ChangeSnapshot,
    author: User,
    context: DraftContext,
    fetched: FetchedChange | None,
    *,
    replacing: bool,
) -> tuple[UUID, ...]:
    """Check accepted cases even if the model subsequently fails.

    Check again at save for human decisions made while the model ran. Never
    reserve or remove pending drafts until the replacement transaction.
    """
    request = await db.get(ChangeRequest, snapshot.change_request_id)
    if not request or request.project_id != author.pr_draft_project_id:
        raise change_snapshots.StaleSnapshot
    if fetched:
        change_snapshots.verify_material(request, snapshot, fetched)
    cases = await _lock_cases(
        db, request, ("accepted", "pending") if replacing else ("accepted",)
    )
    accepted = {case.id: case for case in cases if case.pr_draft_decision == "accepted"}
    if accepted:
        rows = (
            await db.scalars(
                select(Evidence)
                .where(
                    Evidence.case_id.in_(accepted.keys()),
                    Evidence.scope == "case",
                    Evidence.snapshot_id.is_(None),
                )
                .order_by(Evidence.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).all()
        fresh = FreshEvidence(
            context, fetched, {row.source for row in rows if row.side}
        )
        changed = {row.case_id for row in rows if fresh.observe(row)}
        for case_id in sorted(changed):
            await lifecycle.flag_changed_pr_evidence(db, accepted[case_id], author)
    return await _untouched(db, cases, author) if replacing else ()


async def retire(
    db: AsyncSession,
    project_id: UUID,
    case_ids: tuple[UUID, ...],
    *,
    closed: bool,
) -> None:
    for case_id in case_ids:
        if not await lifecycle.retire_untouched_pr_draft(
            db, project_id, case_id, closed=closed
        ):
            # A duplicate exclusion is valid only if the same draft retires.
            raise change_snapshots.StaleSnapshot


async def retire_closed(db: AsyncSession, request: ChangeRequest) -> None:
    """A closure can update the PR even after the author loses authority."""
    if request.state != "closed":
        return
    try:
        _, author = await pr_draft_author.check_authority(db, request.project_id)
    except pr_draft_author.DraftAuthorBlocked:
        return
    if author:
        cases = await _lock_cases(db, request, ("pending",))
        ids = await _untouched(db, cases, author)
        await retire(db, request.project_id, ids, closed=True)
