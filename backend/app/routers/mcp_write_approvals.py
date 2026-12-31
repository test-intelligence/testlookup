"""Backend handoff between sensitive MCP writes and explicit web approval."""
from __future__ import annotations

import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.permissions import Permission
from app.core.deps import human_case_decision, get_current_active_user, require_role
from app.db.postgres import get_db
from app.models.postgres import User, UserRole
from app.services import mcp_write_approval_review as review_words
from app.services import mcp_write_approval_service as approvals

router = APIRouter(prefix="/api/v1/mcp/write-approvals", tags=["MCP write approvals"])
# The service still checks the selected action's role and project after it resolves the target.
_require_approval_write_role = require_role(UserRole.QA_ENGINEER)
_require_proposer = require_role(UserRole.QA_ENGINEER, permission=Permission.PR_DRAFT_REQUEST)


class ProposalIn(BaseModel):
    action: str = Field(min_length=1, max_length=80)
    arguments: dict[str, Any]


class ConsumeIn(ProposalIn):
    receipt: str = Field(min_length=64, max_length=64)


class DecisionIn(BaseModel):
    decision: Literal["approved", "rejected"]
    code: Optional[str] = Field(default=None, max_length=12)
    recovery_code: Optional[str] = Field(default=None, max_length=64)


class ExecutionIn(BaseModel):
    succeeded: bool
    backend_request_id: Optional[str] = Field(default=None, max_length=128)


def _refused(exc: approvals.ApprovalRefused) -> HTTPException:
    messages = {
        "action_not_supported": "This MCP action is not eligible for approval.",
        "action_not_authorized": "The caller is not authorized for this action in the target project.",
        "approval_expired": "This approval expired; create and review a new proposal.",
        "approval_replayed": "This approval was already consumed and cannot be replayed.",
        "approval_target_drifted": "The target changed after review; create and review a new proposal.",
        "independent_browser_session_required": "Review this action in a different signed-in browser session.",
        "browser_session_required": "A signed-in browser session is required; API keys cannot decide MCP approvals.",
        "approval_mfa_required": "Enable MFA before approving sensitive MCP actions.",
        "approval_factor_required": "Enter one fresh authenticator or recovery code to approve.",
        "approval_factor_invalid": "The authenticator or recovery code is invalid or was already used.",
        "approval_factor_locked": "The account is temporarily locked after repeated failed verification attempts.",
        "approval_factor_unavailable": "The enrolled MFA secret cannot be verified; contact an administrator.",
        "approval_arguments_mismatch": "The dispatched action differs from the approved arguments.",
        "approval_action_mismatch": "This approval belongs to a different action.",
        "approval_not_consumed": "The approval must be consumed before dispatch.",
        "approval_execution_unconfirmed": "Only the guarded mutation transaction can record successful execution.",
        "arguments_unknown": "The proposal has a value that this action does not take.",
    }
    return HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message or messages.get(exc.code, "The MCP approval was refused.")},
    )


def _review_url(approval_id: uuid.UUID) -> str:
    return f"{settings.public_base_url}/mcp-approvals/{approval_id}"


async def enforce_execution_approval(
    db: AsyncSession,
    *,
    approval_id: Optional[uuid.UUID],
    action: str,
    arguments: dict[str, Any],
    user: User,
) -> bool:
    """Translate the shared execution guard's stable refusals for API routes.

    True when the request carries an approval: an assistant proposed it and a person approved it.
    """
    try:
        enforced = await approvals.enforce_execution(
            db,
            approval_id=approval_id,
            action=action,
            arguments=arguments,
            user=user,
        )
    except approvals.ApprovalRefused as exc:
        raise _refused(exc) from None
    return enforced is not None


# activity: none - stages a private review request in the approval audit without changing the target.
@router.post("")
async def propose_write(
    body: ProposalIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(_require_proposer),
) -> dict[str, Any]:
    try:
        row = await approvals.propose(
            db, action=body.action, arguments=body.arguments, user=current_user
        )
        await db.commit()
        await db.refresh(row)
    except approvals.ApprovalRefused as exc:
        raise _refused(exc) from None
    return {
        **approvals.public_status(row),
        # Locator only: no proposal arguments, credential or approval proof.
        "review_url": _review_url(row.id),
    }


@router.get("/{approval_id}")
async def approval_status(
    approval_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    try:
        row = await approvals.load_for_proposer(db, approval_id, current_user)
    except approvals.ApprovalRefused as exc:
        raise _refused(exc) from None
    approvals.audit_replay_poll(db, row, current_user)
    return {
        **approvals.public_status(row, include_receipt=True),
        "review_url": _review_url(row.id),
    }


@router.get("/{approval_id}/review")
async def review_write(
    approval_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    try:
        row = await approvals.load_for_review(db, approval_id, current_user)
    except approvals.ApprovalRefused as exc:
        raise _refused(exc) from None
    answer = {**approvals.public_status(row), **approvals.review_timing(row), "arguments": row.arguments}
    # TM-8 W2: what an edit replaces, as stored, for the actions that name their target by its id only.
    described = await approvals.describe_target(db, row)
    if described:
        answer["current"] = described.get("current")
    # Issue 984: the request in words. Names are read here, for a reader ``load_for_review`` let in; a name
    # the assistant sent is never shown as the name of something.
    return {
        **answer,
        **await review_words.describe(db, row, answer["action_title"]),
        "requested_by": await review_words.requested_by(db, row),
        "requested_at": row.created_at.isoformat() if row.created_at else None,
    }


# activity: none - records a private review decision in the approval audit before any target write.
@router.post("/{approval_id}/decision")
@human_case_decision("mcp_decision")
async def decide_write(
    approval_id: uuid.UUID,
    body: DecisionIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(_require_approval_write_role),
) -> dict[str, Any]:
    try:
        row = await approvals.decide(
            db,
            approval_id=approval_id,
            decision=body.decision,
            user=current_user,
            code=body.code,
            recovery_code=body.recovery_code,
            ip_address=request.client.host if request.client else None,
        )
        await db.commit()
        await db.refresh(row)
    except approvals.ApprovalRefused as exc:
        if exc.code == "approval_factor_invalid":
            # Persist the shared account-lockout counter staged by the MFA service.
            await db.commit()
            # Not 401: to the web app that means an expired session. It would refresh the session and send the
            # same wrong code again, so one typing mistake would count twice towards the lock-out.
            exc.status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
        raise _refused(exc) from None
    # After an approval ``expires_at`` is the assistant's deadline for carrying the change out.
    return {**approvals.public_status(row), **approvals.review_timing(row)}


# activity: none - reserves the single-use approval and audits that transition; the target is unchanged.
@router.post("/{approval_id}/consume")
async def consume_write(
    approval_id: uuid.UUID,
    body: ConsumeIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(_require_proposer),
) -> dict[str, Any]:
    try:
        row = await approvals.consume(
            db,
            approval_id=approval_id,
            action=body.action,
            arguments=body.arguments,
            receipt=body.receipt,
            user=current_user,
        )
        # The row lock and one-way status transition commit before the MCP
        # server receives permission to dispatch the original mutation.
        await db.commit()
    except approvals.ApprovalRefused as exc:
        if exc.code == "approval_replayed":
            # Preserve replay evidence staged while the approval row was locked.
            await db.commit()
        raise _refused(exc) from None
    return {**approvals.public_status(row), "dispatch_authorized": True}


# activity: none - records delivery status for the private approval; the guarded mutation owns its activity.
@router.post("/{approval_id}/execution")
async def record_execution(
    approval_id: uuid.UUID,
    body: ExecutionIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(_require_proposer),
) -> dict[str, Any]:
    try:
        row = await approvals.record_execution(
            db,
            approval_id=approval_id,
            succeeded=body.succeeded,
            backend_request_id=body.backend_request_id,
            user=current_user,
        )
        await db.commit()
    except approvals.ApprovalRefused as exc:
        raise _refused(exc) from None
    return approvals.public_status(row)
