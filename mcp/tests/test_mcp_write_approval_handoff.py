"""Sensitive MCP mutations dispatch only after atomic approval consumption."""
from __future__ import annotations

import asyncio
import inspect
import sys
from pathlib import Path

MCP_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(MCP_DIR))

APPROVAL_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def test_every_sensitive_tool_uses_the_shared_handoff():
    from tools import (
        agents, assignments, compliance_pack, feedback, notifications, pr_drafts, quarantine, release, reports,
        test_management_writes,
    )

    sources = "\n".join(inspect.getsource(module) for module in (
        agents, assignments, compliance_pack, feedback, notifications, pr_drafts, quarantine, release, reports,
        test_management_writes,
    ))
    for action in (
        "quarantine.approve", "quarantine.reject", "quarantine.release", "quarantine.promote",
        "classification.correct", "classification.outcome", "failure.assign",
        "notifications.transition_policy", "compliance.generate", "agent.invoke",
        "release.evaluate", "report.share", "pr_drafts.request",
        "case.create", "case.update", "plan_run.record_result",
    ):
        assert sources.count(f'"{action}"') == 1
    assert sources.count("write_approval.approved(") == 16
    assert "dispatch=lambda approval_headers: api.post" in sources
    assert "dispatch=lambda approval_headers: api.put" in sources
    assert "dispatch=lambda approval_headers: api.patch" in sources


def test_pending_proposal_never_dispatches(monkeypatch):
    import client
    import write_approval

    calls: list[tuple[str, str]] = []

    async def post(path, json_body=None, params=None, extra_headers=None):
        calls.append(("POST", str(path)))
        assert str(path) == "/api/v1/mcp/write-approvals"
        return {"approval_id": APPROVAL_ID, "status": "pending", "review_url": "https://app/review"}

    monkeypatch.setattr(client, "post", post)
    dispatched = False

    async def dispatch(_headers):
        nonlocal dispatched
        dispatched = True

    result = asyncio.run(write_approval.approved(
        action="report.share",
        arguments={"run_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "expiry_days": 7, "layout": "executive"},
        approval_id=None,
        dispatch=dispatch,
    ))

    assert result["status"] == "pending"
    assert dispatched is False
    assert calls == [("POST", "/api/v1/mcp/write-approvals")]


def test_approved_receipt_consumes_before_dispatch(monkeypatch):
    import client
    import write_approval

    calls: list[str] = []

    async def get(path, params=None):
        calls.append(f"GET {path}")
        return {"approval_id": APPROVAL_ID, "status": "approved", "receipt": "r" * 64}

    async def post(path, json_body=None, params=None, extra_headers=None):
        calls.append(f"POST {path}")
        if str(path).endswith("/consume"):
            assert json_body["receipt"] == "r" * 64
            return {"status": "consumed", "dispatch_authorized": True}
        if str(path).endswith("/execution"):
            assert json_body == {"succeeded": True}
            return {"status": "executed"}
        raise AssertionError(path)

    monkeypatch.setattr(client, "get", get)
    monkeypatch.setattr(client, "post", post)
    async def dispatch(headers):
        assert headers == {"X-MCP-Write-Approval": APPROVAL_ID}
        calls.append("POST /api/v1/reports/runs/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb/share")
        return {"token": "public-token"}

    result = asyncio.run(write_approval.approved(
        action="report.share",
        arguments={"run_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "expiry_days": 7, "layout": "executive"},
        approval_id=APPROVAL_ID,
        dispatch=dispatch,
    ))

    assert result == {"token": "public-token"}
    assert calls == [
        f"GET /api/v1/mcp/write-approvals/{APPROVAL_ID}",
        f"POST /api/v1/mcp/write-approvals/{APPROVAL_ID}/consume",
        "POST /api/v1/reports/runs/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb/share",
        f"POST /api/v1/mcp/write-approvals/{APPROVAL_ID}/execution",
    ]


def test_completion_audit_failure_preserves_success(monkeypatch):
    import client
    import write_approval

    async def get(path, params=None):
        return {"status": "approved", "receipt": "r" * 64}

    async def post(path, json_body=None, params=None, extra_headers=None):
        if str(path).endswith("/consume"):
            return {"status": "consumed", "dispatch_authorized": True}
        if str(path).endswith("/execution"):
            raise RuntimeError("audit unavailable")
        raise AssertionError(path)

    async def dispatch(_headers):
        return {"token": "public-token"}

    monkeypatch.setattr(client, "get", get)
    monkeypatch.setattr(client, "post", post)
    result = asyncio.run(write_approval.approved(
        action="report.share",
        arguments={"run_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "expiry_days": 7, "layout": "executive"},
        approval_id=APPROVAL_ID,
        dispatch=dispatch,
    ))

    assert result == {"token": "public-token"}
