"""RAG batch review service — accept/reject generated cases (RAG-10)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

import structlog
from fastapi import HTTPException
from sqlalchemy import case as sql_case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agent_principals import is_draft_author
from app.core.deps import get_accessible_project_ids
from app.models.postgres import (
    GenerationBatch,
    GenerationCaseSource,
    GenerationChangeEvidence,
    ManagedTestCase,
    TestCaseAuditLog,
    TestCaseLifecycleState,
    User,
)
from app.models.schemas import ManagedTestCaseUpdate, RagCaseAcceptEdits
from app.services import pr_draft_decisions as pr
from app.services import pr_draft_comment_queue
from app.routers.test_management_shared import apply_model_updates
from app.services.partial_updates import refuse_empty_values
from app.services.test_management_audit_service import audit_event
from app.services.test_signature_service import Signing
from app.services.test_case_lifecycle_service import (
    LifecycleAction,
    requirement_links_of,
    stage_test_case_snapshot,
    transition,
    version_source,
)

logger = structlog.get_logger(__name__)

GENERATION_ACCEPTED_ACTION = "generation_accepted"
GENERATION_REJECTED_ACTION = "generation_rejected"
_GENERATION_DISPOSITIONS = {
    GENERATION_ACCEPTED_ACTION: "accepted",
    GENERATION_REJECTED_ACTION: "rejected",
}
_INITIAL_DRAFT_EXIT_ACTIONS = tuple(action.value for action in LifecycleAction)


async def _get_batch_or_404(
    db: AsyncSession,
    batch_id: uuid.UUID,
    user: User,
    *,
    for_update: bool = False,
) -> GenerationBatch:
    if is_draft_author(user):
        raise HTTPException(403, "The draft author cannot review generated cases.")
    stmt = select(GenerationBatch).where(GenerationBatch.id == batch_id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    result = await db.execute(stmt)
    batch = result.scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail="Generation batch not found")

    accessible = await get_accessible_project_ids(db, user)
    if accessible is not None and batch.project_id not in accessible:
        raise HTTPException(status_code=403, detail="You do not have access to this project")
    if for_update and getattr(batch, "generation_mode", None) == "pull_request":
        if not await pr.can_decide(db, user, batch.project_id):
            raise HTTPException(403, "Only human QA reviewers can decide on pull request drafts.")
        if batch.status != "complete":
            raise HTTPException(409, "This attempt has not completed.")
    return batch


async def _ensure_initial_undisposed_draft(
    db: AsyncSession,
    case: ManagedTestCase,
    *,
    requested_action: str,
    expected_version: int | None = None,
) -> None:
    """Reject repeat/conflicting dispositions under the managed-case lock."""
    # A disposition is authoritative even when its audit row shares a database
    # timestamp with lifecycle rows written in the same transaction.  Rank the
    # semantic disposition first instead of relying on UUID order to break a
    # timestamp tie.
    prior_action = (
        await db.execute(
            select(TestCaseAuditLog.action)
            .where(
                TestCaseAuditLog.entity_type == "test_case",
                TestCaseAuditLog.entity_id == case.id,
                TestCaseAuditLog.project_id == case.project_id,
                TestCaseAuditLog.action.in_(
                    (*_GENERATION_DISPOSITIONS, *_INITIAL_DRAFT_EXIT_ACTIONS)
                ),
            )
            .order_by(
                sql_case(
                    (TestCaseAuditLog.action.in_(tuple(_GENERATION_DISPOSITIONS)), 0),
                    else_=1,
                ),
                TestCaseAuditLog.created_at.desc(),
                TestCaseAuditLog.id.desc(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()

    disposition = _GENERATION_DISPOSITIONS.get(prior_action) if prior_action else None
    if getattr(case, "pr_draft_decision", None) in ("accepted", "rejected"):
        disposition = case.pr_draft_decision
    if disposition:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "generation_case_already_disposed",
                "message": f"A reviewer already {disposition} this draft. Your decision was not saved.",
                "requested_action": requested_action,
                "disposition": disposition,
            },
        )
    if expected_version is not None and case.version != expected_version:
        raise HTTPException(409, "The draft changed. Review the latest version before deciding.")
    if (case.status != TestCaseLifecycleState.DRAFT.value or prior_action is not None
            or getattr(case, "lifecycle_state_changed_at", None)):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "generation_case_not_initial_draft",
                "message": "This case has left draft review. Your decision was not saved.",
                "requested_action": requested_action,
                "current_state": case.status,
                "prior_action": prior_action,
            },
        )


async def get_batch_preview(
    db: AsyncSession,
    batch_id: uuid.UUID,
    user: User,
    *,
    change_project_id: uuid.UUID | None = None,
) -> dict:
    """Read persisted cases. Check PR scope before loading any generated text."""
    from app.core.agent_principals import is_agent

    batch = await _get_batch_or_404(db, batch_id, user)
    if batch.generation_mode == "pull_request" and is_agent(user):
        raise HTTPException(403, "Project agents may read draft counts and state only.")
    if change_project_id is not None and (
        batch.project_id != change_project_id
        or batch.generation_mode != "pull_request"
        or batch.status != "complete"
        or not batch.change_snapshot_id
        or not batch.change_attempt
    ):
        raise HTTPException(404, "Pull request batch not found.")

    cases_result = await db.execute(
        select(ManagedTestCase).where(
            ManagedTestCase.generation_batch_id == batch_id,
            ManagedTestCase.project_id == batch.project_id,
        ).order_by(ManagedTestCase.created_at, ManagedTestCase.id)
    )
    cases = cases_result.scalars().all()
    if change_project_id is not None:
        # PR evidence is selected separately, including retained accepted excerpts.
        return {"batch": batch, "cases": cases, "citations": []}

    citations_result = await db.execute(
        select(GenerationCaseSource).where(
            GenerationCaseSource.batch_id == batch_id,
        )
    )
    citations = citations_result.scalars().all()

    return {
        "batch": batch,
        "cases": cases,
        "citations": citations,
    }


async def accept_case(
    db: AsyncSession,
    batch_id: uuid.UUID,
    case_id: uuid.UUID,
    edits: Optional[RagCaseAcceptEdits | dict],
    user: User,
    *,
    case_edit: ManagedTestCaseUpdate | None = None,
    expected_version: int | None = None,
) -> ManagedTestCase:
    """Stage accept of a generated case. Handler commits.

    Applies optional edits and increments the batch accept counter atomically.
    A repeat or conflicting disposition returns 409 without further mutation.
    """
    batch = await _get_batch_or_404(db, batch_id, user, for_update=True)
    is_pr = getattr(batch, "generation_mode", None) == "pull_request"
    if case_edit is not None and (edits is not None or not is_pr):
        raise HTTPException(422, "Send one edit for a pull request draft.")

    result = await db.execute(
        select(ManagedTestCase).where(
            ManagedTestCase.id == case_id,
            ManagedTestCase.generation_batch_id == batch_id,
            ManagedTestCase.project_id == batch.project_id,
        ).with_for_update().execution_options(populate_existing=True)
    )
    case = result.scalar_one_or_none()
    if not case:
        raise HTTPException(status_code=404, detail="Generated case not found in this batch")
    await _ensure_initial_undisposed_draft(
        db,
        case,
        requested_action="accept",
        expected_version=expected_version,
    )
    evidence = []
    if is_pr:
        evidence = list(await db.scalars(
            select(GenerationChangeEvidence)
            .where(GenerationChangeEvidence.case_id == case.id,
                   GenerationChangeEvidence.snapshot_id == batch.change_snapshot_id,
                   GenerationChangeEvidence.snapshot_id.is_not(None))
            .with_for_update().execution_options(populate_existing=True)
        ))
        if not any(row.scope == "case" for row in evidence) or not all(map(pr.verified, evidence)):
            raise HTTPException(409, "The pull request evidence has expired or was erased.")

    # Faithfulness gate (Tier 2 item 9). Checked BEFORE edits are applied and
    # before the status flips, so a blocked case is left exactly as it was with
    # a reason attached rather than half-accepted.
    #
    # `check_accept` returns allow=True when the `rag_faithfulness_gate` flag is
    # off (the default), when the case predates the evaluator, or when it meets
    # the threshold — so this is a no-op for deployments that have not opted in.
    from app.services.rag_faithfulness_service import check_accept  # noqa: PLC0415

    decision = await check_accept(case, db=db, user=user)
    if not decision.get("allow"):
        logger.info(
            "case_accept_blocked_by_faithfulness",
            case_id=str(case_id),
            batch_id=str(batch_id),
            score=decision.get("score"),
            threshold=decision.get("threshold"),
        )
        # 409, not 403: the caller is permitted to do this, the case is not
        # ready. The reason is staged on the row and returned so the UI can
        # show why without a second request.
        raise HTTPException(
            status_code=409,
            detail={
                "error": "faithfulness_below_threshold",
                "message": decision.get("reason"),
                "score": decision.get("score"),
                "threshold": decision.get("threshold"),
            },
        )

    # Generated cases now enter the authored lifecycle as draft. Acceptance
    # is therefore a review-workflow decision, not a lifecycle status write.
    changed_fields: list[str] = []
    if is_pr:
        if edits:
            if expected_version is None:
                raise HTTPException(422, "Include the version of the draft you edited.")
            values = RagCaseAcceptEdits.model_validate(edits).model_dump(exclude_unset=True)
            case_edit = ManagedTestCaseUpdate(expected_version=expected_version, **values)
        if case_edit is not None:
            from app.services.test_management_service import update_managed_test_case

            case = await update_managed_test_case(db, case.id, case_edit, user)
        case.pr_draft_decision = "accepted"
        case.pr_decided_at = datetime.now(timezone.utc)
    elif edits:
        validated_edits = (
            edits
            if isinstance(edits, RagCaseAcceptEdits)
            else RagCaseAcceptEdits.model_validate(edits)
        )
        edit_values = validated_edits.model_dump(exclude_unset=True)
        refuse_empty_values(ManagedTestCase, edit_values)
        apply_model_updates(case, edit_values)
        changed_fields.extend(edit_values)
    if changed_fields:
        case.version += 1
        stage_test_case_snapshot(
            db,
            case,
            actor_id=user.id,
            change_type="updated",
            change_summary="Edited while accepting generated case",
            changed_fields=sorted(changed_fields),
            source=version_source(user),
            requirement_links=await requirement_links_of(db, case.id),
        )
    await audit_event(
        db, "test_case", case.id, case.project_id, GENERATION_ACCEPTED_ACTION, user
    )
    # Retain accepted evidence through snapshot expiry. Keep the case FK,
    # so erasure and case deletion continue to apply.
    for row in evidence:
        row.snapshot_id = None
    batch.cases_accepted = (batch.cases_accepted or 0) + 1
    if is_pr:
        await pr_draft_comment_queue.reviewed(db, batch)
    await db.flush()

    logger.info("case_accepted_batch", case_id=case_id, batch_id=batch_id)
    return case


async def reject_case(
    db: AsyncSession,
    batch_id: uuid.UUID,
    case_id: uuid.UUID,
    reason: Optional[str],
    user: User,
    *,
    comment: str | None = None,
    expected_version: int | None = None,
    signing: Signing | None = None,
) -> None:
    """Stage reject of a generated case. Handler commits."""
    batch = await _get_batch_or_404(db, batch_id, user, for_update=True)

    result = await db.execute(
        select(ManagedTestCase).where(
            ManagedTestCase.id == case_id,
            ManagedTestCase.generation_batch_id == batch_id,
            ManagedTestCase.project_id == batch.project_id,
        ).with_for_update().execution_options(populate_existing=True)
    )
    case = result.scalar_one_or_none()
    if not case:
        raise HTTPException(status_code=404, detail="Generated case not found in this batch")
    await _ensure_initial_undisposed_draft(
        db,
        case,
        requested_action="reject",
        expected_version=expected_version,
    )

    normalized_reason = (reason or "").strip() or None
    if normalized_reason is not None and len(normalized_reason) > 500:
        raise HTTPException(
            status_code=422,
            detail="reason must be at most 500 characters",
        )
    is_pr = getattr(batch, "generation_mode", None) == "pull_request"
    if is_pr:
        normalized_reason = pr.rejection_reason(reason)
        comment = (comment or "").strip() or None
        if comment and len(comment) > 500:
            raise HTTPException(422, "Use at most 500 characters for the comment.")
    elif normalized_reason:
        case.description = f"[Rejected: {normalized_reason}]\n\n{case.description or ''}"
        # The lifecycle lock refreshes the row even in a non-autoflush session.
        await db.flush()
    # The RAG endpoint is QA_ENGINEER-gated. Model its rejection as an atomic
    # human review sequence so this workflow cannot bypass the lifecycle owner.
    await transition(
        db,
        case.id,
        LifecycleAction.REQUEST_REVIEW,
        user,
        changed_fields=["description"] if normalized_reason and not is_pr else None,
        _rejecting_pr_draft=is_pr,
    )
    await transition(db, case.id, LifecycleAction.CLAIM_REVIEW, user)
    await transition(
        db,
        case.id,
        LifecycleAction.REJECT,
        user,
        reason=normalized_reason,
        notes=comment if is_pr else normalized_reason,
        signing=signing,
    )
    if is_pr:
        case.pr_draft_decision = "rejected"
        case.pr_decided_at = datetime.now(timezone.utc)
        case.pr_rejection_reason = normalized_reason
    await audit_event(
        db,
        "test_case",
        case.id,
        case.project_id,
        GENERATION_REJECTED_ACTION,
        user,
        reason=normalized_reason,
    )
    batch.cases_rejected = (batch.cases_rejected or 0) + 1
    if is_pr:
        await pr_draft_comment_queue.reviewed(db, batch)
    await db.flush()

    logger.info(
        "case_rejected_batch_reason",
        case_id=case_id,
        batch_id=batch_id,
        reason=normalized_reason,
    )


async def bulk_accept(
    db: AsyncSession,
    batch_id: uuid.UUID,
    case_ids: list[uuid.UUID],
    user: User,
    edits_by_case: Optional[dict[uuid.UUID, RagCaseAcceptEdits]] = None,
    expected_versions: dict[uuid.UUID, int] | None = None,
) -> list[ManagedTestCase]:
    """Stage acceptance of multiple cases. Handler commits once for the
    whole batch, so bulk-accept costs one transaction instead of N.
    """
    # Check the caller even for an empty selection or one with only observations.
    batch = await _get_batch_or_404(db, batch_id, user, for_update=True)
    accepted = []
    seen: set[uuid.UUID] = set()
    for cid in case_ids:
        if cid in seen:
            continue
        seen.add(cid)
        if getattr(batch, "generation_mode", None) == "pull_request" and not pr.bulk_eligible(batch, cid):
            continue
        if expected_versions is not None and cid not in expected_versions:
            raise HTTPException(422, "Include a version for every selected draft.")
        case = await accept_case(
            db,
            batch_id,
            cid,
            edits=(edits_by_case or {}).get(cid),
            user=user,
            expected_version=(expected_versions or {}).get(cid),
        )
        accepted.append(case)
    return accepted
