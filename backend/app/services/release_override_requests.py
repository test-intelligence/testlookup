"""Requests to override a release decision that other people must approve.

By default an override takes effect in the request that makes it. A deployment
(``RELEASE_OVERRIDE_REQUIRED_APPROVALS``) or a project's gate policy
(``override_rules.required_approvals``) can require that other people approve
it first. Then:

* someone who may override **requests** it: the decision does not change;
* each approver answers once, **approved** or **rejected**. An approver is not
  the requester;
* the request is **applied** when it has the required approvals, **rejected**
  on the first rejection, **withdrawn** by its requester, or **expired** when
  nobody finished it in time.

One request may be open per run. Everything here stages changes in the
caller's session; the route commits.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.postgres import ReleaseOverrideApproval, ReleaseOverrideRequest

PENDING, APPLIED, REJECTED, WITHDRAWN, EXPIRED = "pending", "applied", "rejected", "withdrawn", "expired"
APPROVED = "approved"
MAX_REQUIRED_APPROVALS = 5

ALREADY_OPEN = "An override of this run's release decision is already waiting for approval."
NOT_PENDING = "This override request is no longer waiting for approval."
OWN_REQUEST = "The person who asked for an override cannot approve or reject it."
ALREADY_ANSWERED = "You have already answered this override request."
NOT_THE_REQUESTER = "Only the person who asked for this override can withdraw it."


class OverrideRequestError(Exception):
    """A request that cannot be made or answered; ``status_code`` is the HTTP answer."""

    def __init__(self, detail: str, status_code: int = 409) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clamped(value: Any) -> Optional[int]:
    """``value`` as a count of approvals between 0 and the maximum, or None when it is not a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return max(0, min(MAX_REQUIRED_APPROVALS, number))


def required_approvals_for(policy: Any) -> int:
    """How many other people must approve an override under ``policy`` (0: none, apply at once).

    The gate policy's enabled ``override_rules`` rule may carry
    ``required_approvals``; that value wins, including an explicit 0. Otherwise
    the deployment's ``RELEASE_OVERRIDE_REQUIRED_APPROVALS`` applies.
    """
    rules = (getattr(policy, "rules", None) or {}).get("rules", []) if policy is not None else []
    for rule in rules if isinstance(rules, list) else []:
        if isinstance(rule, dict) and rule.get("type") == "override_rules" and rule.get("enabled", True):
            from_policy = _clamped((rule.get("params") or {}).get("required_approvals"))
            if from_policy is not None:
                return from_policy
    return _clamped(settings.RELEASE_OVERRIDE_REQUIRED_APPROVALS) or 0


async def expire_stale(db: AsyncSession, *, now: Optional[datetime] = None) -> int:
    """Mark every pending request past its time as expired. Returns how many."""
    moment = now or _now()
    result = await db.execute(
        update(ReleaseOverrideRequest)
        .where(ReleaseOverrideRequest.status == PENDING, ReleaseOverrideRequest.expires_at <= moment)
        .values(status=EXPIRED, resolved_at=moment)
    )
    return int(getattr(result, "rowcount", 0) or 0)


async def open_request(
    db: AsyncSession, *, run_id: uuid.UUID, project_id: uuid.UUID, from_recommendation: Optional[str],
    to_recommendation: str, reason: str, requester: Any, required: int, now: Optional[datetime] = None,
) -> ReleaseOverrideRequest:
    """Stage a new request. Refused while another is open for the run."""
    moment = now or _now()
    await expire_stale(db, now=moment)
    open_one = (await db.execute(
        select(ReleaseOverrideRequest.id)
        .where(ReleaseOverrideRequest.test_run_id == run_id, ReleaseOverrideRequest.status == PENDING)
        .limit(1)
    )).scalar_one_or_none()
    if open_one is not None:
        raise OverrideRequestError(ALREADY_OPEN)
    row = ReleaseOverrideRequest(
        id=uuid.uuid4(), project_id=project_id, test_run_id=run_id, from_recommendation=from_recommendation,
        to_recommendation=to_recommendation, reason=reason, requested_by_user_id=requester.id, status=PENDING,
        required_approvals=max(1, min(MAX_REQUIRED_APPROVALS, int(required))),
        expires_at=moment + timedelta(hours=settings.RELEASE_OVERRIDE_REQUEST_TTL_HOURS),
    )
    db.add(row)
    await db.flush()
    return row


async def load_for_answer(db: AsyncSession, request_id: uuid.UUID, *, now: Optional[datetime] = None
                          ) -> Optional[ReleaseOverrideRequest]:
    """The request, row-locked so two answers cannot both be the deciding one. Expired ones are marked first."""
    await expire_stale(db, now=now)
    return (await db.execute(
        select(ReleaseOverrideRequest).where(ReleaseOverrideRequest.id == request_id).with_for_update()
    )).scalar_one_or_none()


async def approvals_of(db: AsyncSession, request_id: uuid.UUID) -> list[ReleaseOverrideApproval]:
    return list((await db.execute(
        select(ReleaseOverrideApproval)
        .where(ReleaseOverrideApproval.request_id == request_id)
        .order_by(ReleaseOverrideApproval.created_at, ReleaseOverrideApproval.id)
    )).scalars().all())


async def answer(
    db: AsyncSession, request: ReleaseOverrideRequest, *, approver: Any, decision: str, note: Optional[str],
    now: Optional[datetime] = None,
) -> bool:
    """Record one person's answer. Returns True when this answer completes the approvals.

    A rejection settles the request at once. The caller applies the override
    when this returns True, in the same transaction, and then calls
    :func:`mark_applied`.
    """
    if decision not in (APPROVED, REJECTED):
        raise OverrideRequestError("decision must be 'approved' or 'rejected'.", 422)
    if request.status != PENDING:
        raise OverrideRequestError(NOT_PENDING)
    if request.requested_by_user_id is not None and request.requested_by_user_id == approver.id:
        raise OverrideRequestError(OWN_REQUEST, 403)
    already = (await db.execute(
        select(func.count()).select_from(ReleaseOverrideApproval).where(
            ReleaseOverrideApproval.request_id == request.id,
            ReleaseOverrideApproval.approver_user_id == approver.id,
        )
    )).scalar_one()
    if already:
        raise OverrideRequestError(ALREADY_ANSWERED)
    db.add(ReleaseOverrideApproval(
        id=uuid.uuid4(), request_id=request.id, approver_user_id=approver.id, decision=decision,
        note=(note or "").strip() or None,
    ))
    await db.flush()
    if decision == REJECTED:
        request.status, request.resolved_at = REJECTED, now or _now()
        await db.flush()
        return False
    approved = (await db.execute(
        select(func.count()).select_from(ReleaseOverrideApproval).where(
            ReleaseOverrideApproval.request_id == request.id, ReleaseOverrideApproval.decision == APPROVED,
        )
    )).scalar_one()
    return int(approved) >= int(request.required_approvals)


async def mark_applied(db: AsyncSession, request: ReleaseOverrideRequest, *, now: Optional[datetime] = None) -> None:
    request.status, request.resolved_at = APPLIED, now or _now()
    await db.flush()


async def withdraw(db: AsyncSession, request: ReleaseOverrideRequest, *, requester: Any,
                   now: Optional[datetime] = None) -> None:
    if request.status != PENDING:
        raise OverrideRequestError(NOT_PENDING)
    if request.requested_by_user_id != requester.id:
        raise OverrideRequestError(NOT_THE_REQUESTER, 403)
    request.status, request.resolved_at = WITHDRAWN, now or _now()
    await db.flush()


def public(request: ReleaseOverrideRequest, approvals: list[ReleaseOverrideApproval]) -> dict[str, Any]:
    """The request as the API returns it."""
    approved = [a for a in approvals if a.decision == APPROVED]
    return {
        "id": str(request.id),
        "run_id": str(request.test_run_id),
        "project_id": str(request.project_id),
        "status": request.status,
        "from_recommendation": request.from_recommendation,
        "to_recommendation": request.to_recommendation,
        "reason": request.reason,
        "requested_by_user_id": str(request.requested_by_user_id) if request.requested_by_user_id else None,
        "required_approvals": request.required_approvals,
        "approvals": len(approved),
        "answers": [
            {
                "approver_user_id": str(a.approver_user_id) if a.approver_user_id else None,
                "decision": a.decision,
                "note": a.note,
                "at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in approvals
        ],
        "expires_at": request.expires_at.isoformat() if request.expires_at else None,
        "resolved_at": request.resolved_at.isoformat() if request.resolved_at else None,
        "created_at": request.created_at.isoformat() if request.created_at else None,
    }
