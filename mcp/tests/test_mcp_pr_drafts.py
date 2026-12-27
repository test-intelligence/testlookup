"""Only state and counts may leave the PR draft tools."""

import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).parent.parent))

from tools import pr_drafts  # noqa: E402

PROJECT = "11111111-1111-4111-8111-111111111111"
CHANGE = "22222222-2222-4222-8222-222222222222"
SNAPSHOT = "33333333-3333-4333-8333-333333333333"
APPROVAL = "44444444-4444-4444-8444-444444444444"
BASE = f"/api/v1/projects/{PROJECT}/change-requests"


def tools():
    registered = {}
    server = SimpleNamespace(tool=lambda: lambda fn: registered.setdefault(fn.__name__, fn))
    pr_drafts.register(server)
    return SimpleNamespace(**registered)


def test_list_and_status_drop_all_text_and_extra_keys(monkeypatch):
    t = tools()
    card = dict(id=CHANGE, number=3, provider="github", state="open", snapshot_state="failed", draft_count=2)
    progress = dict(snapshot_id=SNAPSHOT, revision=7, attempt=2, state="failed", draft_count=2, hidden_passed=1, hidden_failed=0)
    extra = dict(title="private", cases=["private"], reason="private", notes="private")
    get = AsyncMock(side_effect=[{"items": [card | extra], "total": 1}, progress | extra])
    monkeypatch.setattr(pr_drafts.api, "get", get)
    assert asyncio.run(t.list_pull_requests(PROJECT, -5, 200)) == {"ok": True, "items": [card], "total": 1}
    assert asyncio.run(t.get_pr_draft_status(PROJECT, CHANGE)) == {"ok": True, **progress}
    assert get.await_args_list[0].args == (BASE,)
    assert get.await_args_list[0].kwargs == {"params": {"offset": 0, "limit": 100}}
    assert get.await_args_list[1].args == (f"{BASE}/{CHANGE}/status",)


def test_approval_handoff_then_dispatch_exact_snapshot(monkeypatch):
    t = tools()
    post = AsyncMock(side_effect=[
        {"approval_id": APPROVAL, "status": "pending", "review_url": "https://example.invalid/approve"},
        {"dispatch_authorized": True},
        {"attempt": 3, "state": "ready", "reason": "private", "cases": ["private"]},
        {},
    ])
    get = AsyncMock(return_value={"status": "approved", "receipt": "r" * 64})
    monkeypatch.setattr(pr_drafts.api, "post", post)
    monkeypatch.setattr(pr_drafts.api, "get", get)
    result = asyncio.run(t.request_pr_drafts(PROJECT, CHANGE, SNAPSHOT, 7))
    assert result["mcp_human_approval"] and post.await_count == 1
    payload = {"snapshot_id": SNAPSHOT, "revision": 7}
    assert post.await_args.kwargs["json_body"] == {
        "action": "pr_drafts.request",
        "arguments": {"project_id": PROJECT, "change_request_id": CHANGE, **payload},
    }
    result = asyncio.run(t.request_pr_drafts(PROJECT, CHANGE, SNAPSHOT, 7, APPROVAL))
    assert result == {"ok": True, "state": "ready", "attempt": 3}
    dispatch = post.await_args_list[2]
    assert dispatch.args == (f"{BASE}/{CHANGE}/generate",)
    assert dispatch.kwargs == {
        "json_body": payload, "extra_headers": {"X-MCP-Write-Approval": APPROVAL},
    }
