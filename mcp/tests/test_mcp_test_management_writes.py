"""TM-8 W2: the tools that write in Test Management, and the two that read what they need.

Pinned: a first call asks for a review and sends no write; an approved call
sends exactly the values that were reviewed, with the approval; an argument
that was left out is not sent; an HTTP refusal reaches the assistant with the
server's reason; an unresolved project never reaches the API.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx
import pytest

MCP_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(MCP_DIR))

import client  # noqa: E402
from tools import test_management_writes, test_plan_runs  # noqa: E402

P1 = "11111111-1111-4111-8111-111111111111"
C1 = "1a2b3c4d-0000-4000-8000-000000000001"
PLAN = "22222222-2222-4222-8222-222222222222"
RUN = "33333333-3333-4333-8333-333333333333"
ITEM = "44444444-4444-4444-8444-444444444444"
APPROVAL = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TM = "/api/v1/test-management"
APPROVALS = "/api/v1/mcp/write-approvals"


class _FakeMCP:
    def __init__(self):
        self.tools = {}

    def tool(self):
        def _register(fn):
            self.tools[fn.__name__] = fn
            return fn
        return _register


def refusal(status, detail):
    request = httpx.Request("POST", "http://x")
    return httpx.HTTPStatusError("e", request=request, response=httpx.Response(status, request=request, json={"detail": detail}))


@pytest.fixture
def api(monkeypatch):
    """The API, with every changing request in ``sent`` and the reads in ``read``."""
    sent, read, refuse = [], [], {}
    answers = {
        "/api/v1/projects": [{"id": P1, "name": "Payment Service"}],
        f"{APPROVALS}/{APPROVAL}": {"approval_id": APPROVAL, "status": "approved", "receipt": "r" * 64},
        f"{TM}/plans": {"items": [{"id": PLAN, "name": "Sprint | 42", "status": "in_progress", "total_cases": 2}],
                        "total": 30, "pages": 2},
        f"{TM}/plans/{PLAN}/runs": {"items": [{"id": RUN}]},
        f"{TM}/plan-runs/{RUN}": {"id": RUN, "name": "Run 3", "state": "open", "plan_name": "Sprint 42",
                                  "counts": {"total": 2, "passed": 1, "failed": 0, "blocked": 0, "skipped": 0, "not_run": 1}},
        f"{TM}/plan-runs/{RUN}/items": {
            "items": [{"id": ITEM, "test_case_id": C1, "case_title": "Pay by card", "case_version": 3, "status": "not_run",
                       "result_count": 0, "plan_item_id": "left out"}], "total": 1, "pages": 1},
    }

    async def _get(path, params=None):
        read.append((path, params))
        if path in refuse:
            raise refuse[path]
        return answers[path]

    async def _write(method, path, json_body, extra_headers):
        sent.append((method, path, json_body, extra_headers))
        if path in refuse:
            raise refuse[path]
        if path == APPROVALS:
            return {"approval_id": APPROVAL, "status": "pending", "review_url": "https://app/review"}
        if path.endswith("/consume"):
            return {"status": "consumed", "dispatch_authorized": True}
        if path.endswith("/execution"):
            return {"status": "executed"}
        if path.endswith("/results"):
            return {"case_title": "Pay by card", "status": "failed", "result_count": 1, "results": ["long"]}
        return {"id": C1, "title": "Refund", "status": "draft", "version": 2, "steps": ["long"]}

    async def _post(path, json_body=None, params=None, extra_headers=None):
        return await _write("POST", path, json_body, extra_headers)

    async def _patch(path, json_body=None, extra_headers=None):
        return await _write("PATCH", path, json_body, extra_headers)

    monkeypatch.setattr(client, "get", _get)
    monkeypatch.setattr(client, "post", _post)
    monkeypatch.setattr(client, "patch", _patch)
    mcp = _FakeMCP()
    test_management_writes.register(mcp)
    test_plan_runs.register(mcp)

    def run(tool, **arguments):
        return asyncio.run(mcp.tools[tool](**arguments))

    run.sent, run.read, run.refuse, run.answers = sent, read, refuse, answers
    return run


STEPS = [{"action": "Open the order", "expected_result": "It opens"}, {"action": "Refund"}]
NUMBERED = [{"step_number": 1, "action": "Open the order", "expected_result": "It opens"},
            {"step_number": 2, "action": "Refund"}]
CALLS = [
    ("create_draft_test_case", {"project_id": "Payment Service", "title": "Refund", "steps": STEPS, "priority": "high"},
     "case.create", {"project_id": P1, "title": "Refund", "steps": NUMBERED, "priority": "high"},
     "POST", f"{TM}/cases", {"project_id": P1, "title": "Refund", "steps": NUMBERED, "priority": "high"}),
    ("propose_test_case_edit", {"case_id": C1, "expected_version": 1, "title": "Refund", "tags": []},
     "case.update", {"case_id": C1, "expected_version": 1, "title": "Refund", "tags": []},
     "PATCH", f"{TM}/cases/{C1}", {"expected_version": 1, "title": "Refund", "tags": []}),
    ("record_test_result", {"plan_run_id": RUN, "run_item_id": ITEM, "status": "failed", "duration_minutes": 0,
                            "steps": [{"step_number": 2, "status": "failed"}]},
     "plan_run.record_result", {"plan_run_id": RUN, "run_item_id": ITEM, "status": "failed", "duration_minutes": 0,
                                "steps": [{"step_number": 2, "status": "failed"}]},
     "POST", f"{TM}/plan-runs/{RUN}/items/{ITEM}/results",
     {"status": "failed", "duration_minutes": 0, "steps": [{"step_number": 2, "status": "failed"}]}),
]


@pytest.mark.parametrize(("tool", "arguments", "action", "reviewed", "method", "path", "body"), CALLS)
def test_a_first_call_only_asks(api, tool, arguments, action, reviewed, method, path, body):
    out = api(tool, **arguments)
    assert (out["ok"], out["status"], out["review_url"], out["approval_id"]) == (
        False, "pending", "https://app/review", APPROVAL,
    )
    assert api.sent == [("POST", APPROVALS, {"action": action, "arguments": reviewed}, None)]


@pytest.mark.parametrize(("tool", "arguments", "action", "reviewed", "method", "path", "body"), CALLS)
def test_an_approved_call_sends_what_was_reviewed(api, tool, arguments, action, reviewed, method, path, body):
    out = api(tool, **arguments, approval_id=APPROVAL)
    assert api.sent == [
        ("POST", f"{APPROVALS}/{APPROVAL}/consume",
         {"action": action, "arguments": reviewed, "receipt": "r" * 64}, None),
        (method, path, body, {"X-MCP-Write-Approval": APPROVAL}),
        ("POST", f"{APPROVALS}/{APPROVAL}/execution", {"succeeded": True}, None),
    ]
    assert out["ok"] is True and "steps" not in str(out) and "long" not in str(out)


def test_the_answers_name_what_was_saved(api):
    created = api("create_draft_test_case", project_id=P1, title="Refund", approval_id=APPROVAL)
    assert (created["action"], created["short_id"], created["case"]["status"]) == ("created", "TC-1A2B3C", "draft")
    edited = api("propose_test_case_edit", case_id=C1, expected_version=1, title="Refund", approval_id=APPROVAL)
    assert (edited["action"], edited["case"]["version"]) == ("edited", 2)
    recorded = api("record_test_result", plan_run_id=RUN, run_item_id=ITEM, status="failed", approval_id=APPROVAL)
    assert (recorded["action"], recorded["case_title"], recorded["status"]) == ("recorded", "Pay by card", "failed")


def test_a_refusal_reaches_the_assistant(api):
    detail = {"code": "target_changed", "message": "The test case is at version 2, not 1."}
    api.refuse[APPROVALS] = refusal(409, detail)
    out = api("propose_test_case_edit", case_id=C1, expected_version=1, title="Refund")
    assert (out["ok"], out["status_code"], out["detail"]) == (False, 409, detail)
    del api.refuse[APPROVALS]
    api.refuse[f"{TM}/cases"] = refusal(403, "Not a member")
    out = api("create_draft_test_case", project_id=P1, title="Refund", approval_id=APPROVAL)
    assert (out["ok"], out["status_code"], out["detail"]) == (False, 403, "Not a member")
    assert api.sent[-1][2] == {"succeeded": False}


def test_an_unknown_project_and_a_short_id_send_nothing(api):
    out = api("create_draft_test_case", project_id="Paymnt", title="Refund")
    assert out["ok"] is False and "Payment Service" in str(out)
    out = api("propose_test_case_edit", case_id="TC-1A2B3C", expected_version=1, title="Refund", approval_id=APPROVAL)
    assert out["ok"] is False
    assert not [one for one in api.sent if one[1].startswith(TM)]


def test_plans_are_listed_with_the_id_a_run_is_read_by(api):
    out = api("list_test_plans", project_id="Payment Service", status="in_progress", size=500)
    assert api.read[-1] == (f"{TM}/plans", {"project_id": P1, "status": "in_progress", "page": 1, "size": 100})
    assert (out["ok"], out["total"], out["more"], out["items"][0]["id"]) == (True, 30, True, PLAN)
    assert PLAN in out["summary"] and "Sprint \\| 42" in out["summary"]
    assert api("list_test_plans", project_id="Paymnt")["ok"] is False


def test_a_run_is_read_with_the_ids_a_result_needs(api):
    out = api("get_test_plan_run", plan_id=PLAN, status="not_run", search="card")
    assert [path for path, _params in api.read] == [
        f"{TM}/plans/{PLAN}/runs", f"{TM}/plan-runs/{RUN}", f"{TM}/plan-runs/{RUN}/items",
    ]
    assert api.read[-1][1] == {"status": "not_run", "search": "card", "page": 1, "size": 50}
    assert out["run"]["id"] == RUN and out["items"][0]["id"] == ITEM and "plan_item_id" not in out["items"][0]
    assert ITEM in out["summary"] and "1 passed" in out["summary"] and "TC-1A2B3C" in out["summary"]
    api.read.clear()
    api("get_test_plan_run", plan_run_id=RUN)
    assert [path for path, _params in api.read] == [f"{TM}/plan-runs/{RUN}", f"{TM}/plan-runs/{RUN}/items"]


def test_a_plan_without_a_run_and_a_call_without_an_id_say_so(api):
    assert api("get_test_plan_run")["code"] == "nothing_named"
    assert api.read == []
    api.answers[f"{TM}/plans/{PLAN}/runs"] = {"items": []}
    assert api("get_test_plan_run", plan_id=PLAN)["code"] == "no_run"
    api.refuse[f"{TM}/plan-runs/{RUN}"] = refusal(404, "Test plan run not found")
    out = api("get_test_plan_run", plan_run_id=RUN)
    assert (out["ok"], out["status_code"]) == (False, 404)


def test_patch_carries_the_approval_and_never_replaces_the_credentials(monkeypatch):
    seen = []

    class _Http:
        async def patch(self, path, json=None, headers=None):
            seen.append(headers)
            return httpx.Response(200, json={"ok": 1}, request=httpx.Request("PATCH", "http://x"))

    async def _auth():
        return {"Authorization": "Bearer mine"}, True

    monkeypatch.setattr(client, "_get_client", lambda: _Http())
    monkeypatch.setattr(client, "_checked_path", lambda _client, path: path)
    monkeypatch.setattr(client, "_auth_context", _auth)
    asyncio.run(client.patch(
        client.path("/api/v1/projects"), {}, extra_headers={"X-MCP-Write-Approval": APPROVAL, "authorization": "Bearer theirs"},
    ))
    assert seen == [{"X-MCP-Write-Approval": APPROVAL, "Authorization": "Bearer mine"}]
