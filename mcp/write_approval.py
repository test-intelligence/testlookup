"""Shared MCP handoff for sensitive writes.

The first call creates a backend proposal and returns a browser locator.  A
later call with the same arguments and ``approval_id`` obtains the short-lived
receipt, atomically consumes it, and only then dispatches the original REST
mutation with the caller's credential.  Client elicitation and tool booleans
never participate in authorization.

The first result is not a failure, and says so (issue 984): ``outcome`` is
``needs_approval``, ``next_step`` tells the assistant to repeat the call with
the approval id once the person has approved, and ``time_limit`` /
``expires_at`` / ``seconds_left`` give the deadline.
"""
from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

import client as api  # type: ignore[import]


@dataclass(frozen=True)
class ApprovalPermit:
    approval_id: str


Dispatch = Callable[[dict[str, str]], Awaitable[Any]]
EXECUTION_HEADER = "X-MCP-Write-Approval"


def is_handoff(value: object) -> bool:
    return isinstance(value, dict) and value.get("mcp_human_approval") is True


#: How long a review lasts, from the first call: ``APPROVAL_TTL`` in the API's
#: ``mcp_write_approval_service``. The person must approve AND the tool must be
#: called again inside it; the API refuses an older approval as expired.
APPROVAL_MINUTES = 5
TIME_LIMIT = f"about {APPROVAL_MINUTES} minutes"
#: ``outcome`` of a first call that changed nothing because a person has to approve it first.
NEEDS_APPROVAL = "needs_approval"

_WHO_APPROVES = (
    "Nothing has been changed yet: a person has to approve this exact action first. Give them the review URL. "
    "They open it in a browser where they are signed in to TestLookup; their usual sign-in works. What does not "
    "count is the sign-in or key this MCP connection itself uses (a request cannot approve itself), and an API "
    "key cannot approve. They check the action and every value shown, then approve with a fresh code from "
    "their authenticator app (their account needs multi-factor authentication switched on), or reject."
)


def _seconds_left(expires_at: object) -> Optional[int]:
    """Whole seconds until ``expires_at`` (the API's ISO time), never negative; ``None`` when it cannot be read."""
    if not isinstance(expires_at, str):
        return None
    try:
        when = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0, int((when - datetime.now(timezone.utc)).total_seconds()))


def _approval_id_text(approval_id: object) -> str:
    """The id as the next step may repeat it: only a real UUID, otherwise a description of where it is."""
    try:
        return str(uuid.UUID(str(approval_id)))
    except (TypeError, ValueError, AttributeError):
        return "<the approval_id in this result>"


def _next_step(status: str, approval_id: object, expires_at: object) -> str:
    """What the assistant does now, for each state a review can be in."""
    again = f"call this tool again without approval_id to start a new review (it lasts {TIME_LIMIT})"
    if status == "pending":
        by = f" before {expires_at}" if isinstance(expires_at, str) and _seconds_left(expires_at) is not None else ""
        return (
            "Give the person the review_url and wait for them to say they approved. After the person approves, "
            f"call this tool again with exactly the same arguments plus approval_id={_approval_id_text(approval_id)}"
            f"{by}. The whole hand-off has {TIME_LIMIT} from this first call: the approval and the repeated call "
            f"must both happen inside it. If it runs out, {again}."
        )
    if status == "approved":
        return f"Call this tool again with exactly the same arguments plus approval_id={_approval_id_text(approval_id)}."
    if status == "rejected":
        return "Do not repeat the call. Tell the person that it was rejected and that nothing was changed."
    if status == "expired":
        return f"Nothing was changed. If the person still wants it, {again}."
    if status == "executed":
        return "Do not repeat the call. Read the target back if you need its new state."
    if status in ("consumed", "failed"):
        return f"Read the target back to see whether the change was made. Only if it was not, {again}."
    if status == "invalid":
        return f"Pass the approval_id exactly as the first call returned it, or {again}."
    return "Nothing was changed. Read the target back before trying again."


def _handoff(data: object) -> dict[str, Any]:
    """The result of a call that did not (or not yet) make its change.

    ``ok`` stays false and ``status`` stays the API's word (``pending`` on the
    first call), as callers already read them. ``outcome`` says the same thing
    in the assistant's terms: ``needs_approval`` is not a failure. ``next_step``
    and ``time_limit`` say what to do and by when.
    """
    body = data if isinstance(data, dict) else {}
    status = str(body.get("status") or "pending")
    messages = {
        "pending": _WHO_APPROVES,
        "rejected": "A signed-in reviewer rejected this action; nothing was changed.",
        "expired": "The approval expired; call the tool without approval_id to create a new review.",
        "consumed": "The approval was already consumed; inspect the target before creating a new review.",
        "executed": "The backend recorded this mutation as executed; do not repeat it.",
        "failed": "The approved dispatch failed; inspect the target before creating a new review.",
    }
    answer: dict[str, Any] = {
        "ok": False,
        "outcome": NEEDS_APPROVAL if status == "pending" else status,
        "mcp_human_approval": True,
        "status": status,
        "approval_id": body.get("approval_id"),
        "review_url": body.get("review_url"),
        "expires_at": body.get("expires_at"),
        "action": body.get("action"),
        "argument_digest": body.get("argument_digest"),
        "note": messages.get(status, "This action has not produced a mutation."),
        "next_step": _next_step(status, body.get("approval_id"), body.get("expires_at")),
    }
    if status in ("pending", "approved"):
        answer["time_limit"] = f"{TIME_LIMIT} from the first call"
        left = _seconds_left(body.get("expires_at"))
        if left is not None:
            answer["seconds_left"] = left
    return answer


async def authorize(
    action: str,
    arguments: dict[str, Any],
    approval_id: Optional[str],
) -> ApprovalPermit | dict[str, Any]:
    if not approval_id:
        proposed = await api.post(
            api.path("/api/v1/mcp/write-approvals"),
            json_body={"action": action, "arguments": arguments},
        )
        return _handoff(proposed)

    # Validate before any request so path confusion cannot move this call to a
    # different endpoint.  api.uuid_id repeats the check when building paths.
    try:
        uuid.UUID(str(approval_id))
    except (TypeError, ValueError, AttributeError):
        return {
            "ok": False,
            "outcome": "invalid",
            "mcp_human_approval": True,
            "status": "invalid",
            "approval_id": approval_id,
            "note": "approval_id must be the UUID returned by this tool's review handoff.",
            "next_step": _next_step("invalid", None, None),
        }
    checked = api.uuid_id(approval_id)
    status = await api.get(
        api.path("/api/v1/mcp/write-approvals/{approval_id}", approval_id=checked)
    )
    status = status if isinstance(status, dict) else {}
    if status.get("status") != "approved" or not isinstance(status.get("receipt"), str):
        return _handoff(status)
    consumed = await api.post(
        api.path(
            "/api/v1/mcp/write-approvals/{approval_id}/consume",
            approval_id=checked,
        ),
        json_body={
            "action": action,
            "arguments": arguments,
            "receipt": status["receipt"],
        },
    )
    if not isinstance(consumed, dict) or consumed.get("dispatch_authorized") is not True:
        return _handoff(consumed)
    return ApprovalPermit(approval_id=str(approval_id))


async def complete(permit: ApprovalPermit, *, succeeded: bool) -> None:
    await api.post(
        api.path(
            "/api/v1/mcp/write-approvals/{approval_id}/execution",
            approval_id=api.uuid_id(permit.approval_id),
        ),
        json_body={"succeeded": succeeded},
    )


async def _complete_safely(permit: ApprovalPermit, *, succeeded: bool) -> None:
    """Best-effort telemetry must never replace the mutation's real result."""
    try:
        await complete(permit, succeeded=succeeded)
    except Exception:
        pass


async def approved(
    *,
    action: str,
    arguments: dict[str, Any],
    approval_id: Optional[str],
    dispatch: Dispatch,
) -> Any:
    """Authorize once, then invoke the caller's literal-path backend request."""
    permit = await authorize(action, arguments, approval_id)
    if not isinstance(permit, ApprovalPermit):
        return permit
    try:
        result = await dispatch({EXECUTION_HEADER: permit.approval_id})
    except Exception:
        await _complete_safely(permit, succeeded=False)
        raise
    await _complete_safely(permit, succeeded=True)
    return result
