"""Shared MCP handoff for sensitive writes.

The first call creates a backend proposal and returns a browser locator.  A
later call with the same arguments and ``approval_id`` obtains the short-lived
receipt, atomically consumes it, and only then dispatches the original REST
mutation with the caller's credential.  Client elicitation and tool booleans
never participate in authorization.
"""
from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Optional

import client as api  # type: ignore[import]


@dataclass(frozen=True)
class ApprovalPermit:
    approval_id: str


Dispatch = Callable[[dict[str, str]], Awaitable[Any]]
EXECUTION_HEADER = "X-MCP-Write-Approval"


def is_handoff(value: object) -> bool:
    return isinstance(value, dict) and value.get("mcp_human_approval") is True


def _handoff(data: object) -> dict[str, Any]:
    body = data if isinstance(data, dict) else {}
    status = str(body.get("status") or "pending")
    messages = {
        "pending": (
            "Open the review URL in a different TestLookup browser session and use a fresh "
            "MFA code to approve this exact action, or reject it."
        ),
        "rejected": "A signed-in reviewer rejected this action; nothing was changed.",
        "expired": "The approval expired; call the tool without approval_id to create a new review.",
        "consumed": "The approval was already consumed; inspect the target before creating a new review.",
        "executed": "The backend recorded this mutation as executed; do not repeat it.",
        "failed": "The approved dispatch failed; inspect the target before creating a new review.",
    }
    return {
        "ok": False,
        "mcp_human_approval": True,
        "status": status,
        "approval_id": body.get("approval_id"),
        "review_url": body.get("review_url"),
        "expires_at": body.get("expires_at"),
        "action": body.get("action"),
        "argument_digest": body.get("argument_digest"),
        "note": messages.get(status, "This action has not produced a mutation."),
    }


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
            "mcp_human_approval": True,
            "status": "invalid",
            "approval_id": approval_id,
            "note": "approval_id must be the UUID returned by this tool's review handoff.",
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
