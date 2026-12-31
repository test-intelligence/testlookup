"""MCP tools whose result path no test had run: classification feedback, feature flags,
digests, billing, compliance packs, trends and the transition policy.

The registered tool runs through the real MCP HTTP client against a synthetic REST
peer, as in ``test_mcp_open_findings.py``; an unlisted request fails the test.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

MCP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MCP_DIR))

import client  # noqa: E402
import server  # noqa: E402

PROJECT = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
ANALYSIS = "33333333-3333-4333-8333-333333333333"
RELEASE = "66666666-6666-4666-8666-666666666666"
APPROVAL = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
LOOKUP = ("GET", f"/api/v1/projects/{PROJECT}/analyses/lookup")
FEEDBACK = ("POST", f"/api/v1/feedback/{ANALYSIS}")
OUTCOMES = ("POST", f"/api/v1/projects/{PROJECT}/fix-outcomes")
PROPOSE = ("POST", "/api/v1/mcp/write-approvals")


class Peer:
    def __init__(self, table):
        self.table, self.seen = table, []

    def __call__(self, request):
        key = (request.method, request.url.path)
        body = json.loads(request.content) if request.content else None
        self.seen.append((key, body, dict(request.headers)))
        assert key in self.table, key
        answer = self.table[key]
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    def sent(self, key):
        return [(body, headers) for k, body, headers in self.seen if k == key]


@pytest.fixture
def call(monkeypatch):
    monkeypatch.setattr(client, "_request_access_token", lambda: "qa-caller")

    def _call(name, arguments, table):
        peer = Peer(table)

        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(peer), base_url="http://backend") as http:
                monkeypatch.setattr(client, "_client", http)
                return await server.mcp.call_tool(name, arguments)

        result = asyncio.run(go())
        text = "\n".join(b.text for b in result.content if b.type == "text")
        assert not result.is_error, text
        return (json.loads(text) if text.lstrip().startswith("{") else text), peer

    def _refused(name, arguments):
        """The refusal of arguments the input schema does not allow, and the peer, which must have seen nothing."""
        from mcp.server.mcpserver.exceptions import ToolError

        peer = Peer({})

        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(peer), base_url="http://backend") as http:
                monkeypatch.setattr(client, "_client", http)
                return await server.mcp.call_tool(name, arguments)

        with pytest.raises(ToolError) as refusal:
            asyncio.run(go())
        return str(refusal.value), peer

    _call.refused = _refused
    return _call


def approved(**extra):
    base = f"/api/v1/mcp/write-approvals/{APPROVAL}"
    return {
        ("GET", base): {"approval_id": APPROVAL, "status": "approved", "receipt": "r" * 64},
        ("POST", f"{base}/consume"): {"status": "consumed", "dispatch_authorized": True},
        ("POST", f"{base}/execution"): {"status": "executed"},
        **extra,
    }


# ── correct_classification ──────────────────────────────────────────────────

CORRECT = {"project_id": PROJECT, "fingerprint": "fp1", "corrected_category": " product_bug "}
FOUND = {"analysis_id": ANALYSIS, "failure_category": "INFRASTRUCTURE"}


def test_a_correction_waits_for_a_person_and_changes_nothing(call):
    result, peer = call("correct_classification", CORRECT, {
        LOOKUP: FOUND, PROPOSE: {"approval_id": APPROVAL, "status": "pending", "review_url": "https://app/r"},
    })
    assert (result["ok"], result["status"]) == (False, "pending")
    assert peer.sent(FEEDBACK) == []
    # The person approves this exact analysis and category.
    arguments = peer.sent(PROPOSE)[0][0]["arguments"]
    assert (arguments["analysis_id"], arguments["corrected_category"]) == (ANALYSIS, "PRODUCT_BUG")


def test_an_approved_correction_is_posted_once_with_its_receipt(call):
    result, peer = call(
        "correct_classification", {**CORRECT, "comment": "it is ours", "corrected_root_cause": "null cart", "approval_id": APPROVAL},
        approved(**{}) | {LOOKUP: FOUND, FEEDBACK: {"id": "f1"}},
    )
    assert result["ok"] is True
    assert (result["previous_category"], result["new_category"]) == ("INFRASTRUCTURE", "PRODUCT_BUG")
    [(body, headers)] = peer.sent(FEEDBACK)
    assert body == {"rating": "incorrect", "corrected_category": "PRODUCT_BUG", "comment": "it is ours",
                    "corrected_root_cause": "null cart"}
    assert headers["x-mcp-write-approval"] == APPROVAL


def test_an_unknown_category_is_refused_before_any_request(call):
    # Issue 989: the categories are a list in the input schema, so the refusal is the schema's and names them.
    refusal, peer = call.refused("correct_classification", {**CORRECT, "corrected_category": "GREMLINS"})
    assert "'PRODUCT_BUG'" in refusal and "'UNKNOWN'" in refusal
    assert peer.seen == []


def test_a_category_in_another_letter_case_is_the_same_category(call):
    result, peer = call("correct_classification", {**CORRECT, "corrected_category": "infrastructure"},
                        {LOOKUP: httpx.Response(200, json={})})
    assert "trigger_ai_analysis" in result["error"], "it got past the category check to the lookup"


@pytest.mark.parametrize("found", [{}, {"analysis_id": None}])
def test_a_test_never_analysed_cannot_be_corrected(call, found):
    result, peer = call("correct_classification", CORRECT, {LOOKUP: httpx.Response(200, json=found)})
    assert result["ok"] is False and "trigger_ai_analysis" in result["error"]
    assert len(peer.seen) == 1


@pytest.mark.parametrize("refused_at", [LOOKUP, PROPOSE])
def test_a_refused_correction_reports_the_status(call, refused_at):
    table = {LOOKUP: FOUND, PROPOSE: {}} | {refused_at: httpx.Response(403, json={"detail": "not a member"})}
    result, peer = call("correct_classification", CORRECT, table)
    assert (result["ok"], result["status_code"], result["detail"]) == (False, 403, "not a member")
    assert peer.sent(FEEDBACK) == []


# ── record_fix_outcome ──────────────────────────────────────────────────────

FIXED = {"project_id": PROJECT, "fingerprint": " fp1 ", "outcome": "Fixed", "reference": "org/repo#1"}


def test_an_approved_fix_outcome_is_recorded(call):
    result, peer = call("record_fix_outcome", {**FIXED, "approval_id": APPROVAL}, approved() | {
        OUTCOMES: {"feedback_id": "f1", "analysis_id": ANALYSIS, "rating": "correct", "message": "Noted."},
    })
    assert (result["ok"], result["outcome"], result["feedback_id"], result["note"]) == (True, "fixed", "f1", "Noted.")
    assert result["label_provenance"] == "human_indirect"
    assert peer.sent(OUTCOMES)[0][0] == {"fingerprint": "fp1", "outcome": "fixed", "reference": "org/repo#1"}


def test_a_fix_outcome_without_a_fingerprint_sends_nothing(call):
    result, peer = call("record_fix_outcome", {**FIXED, "fingerprint": "  "}, {})
    assert result["ok"] is False and peer.seen == []


def test_a_fix_outcome_outside_the_three_sends_nothing(call):
    # Issue 989: the outcomes are a list in the input schema, so the refusal is the schema's and names them.
    refusal, peer = call.refused("record_fix_outcome", {**FIXED, "outcome": "probably"})
    assert "'fixed'" in refusal and "'not_fixed'" in refusal and "'reverted'" in refusal
    assert peer.seen == []


def test_a_fix_outcome_waits_for_a_person_or_reports_the_refusal(call):
    pending, peer = call("record_fix_outcome", FIXED, {PROPOSE: {"approval_id": APPROVAL, "status": "pending"}})
    assert pending["status"] == "pending" and peer.sent(OUTCOMES) == []
    refused, _ = call("record_fix_outcome", FIXED, {PROPOSE: httpx.Response(404, json={"detail": "never analysed"})})
    assert (refused["ok"], refused["status_code"]) == (False, 404)


# ── feature flags ───────────────────────────────────────────────────────────

FLAGS = ("GET", "/api/v1/feature-flags")


def test_flags_show_state_rollout_and_scope(call):
    text, _ = call("list_feature_flags", {}, {FLAGS: [
        {"key": "rag", "enabled_global": True, "rollout_percent": 25, "enabled_projects": [PROJECT, OTHER],
         "enabled_roles": ["ADMIN"], "description": "Semantic search"},
        {"key": "off_one", "enabled_global": False, "rollout_percent": 80},
    ]})
    on, off = (next(line for line in text.splitlines() if f"`{key}`" in line) for key in ("rag", "off_one"))
    assert "ON · 25% · 2 project(s) · roles: ADMIN" in on
    assert "OFF" in off and "80%" not in off, "an off flag has no live rollout"
    assert "Semantic search" in text


def test_no_flags_and_no_permission_read_differently(call):
    assert "No feature flags" in call("list_feature_flags", {}, {FLAGS: httpx.Response(200, json=[])})[0]
    assert "Admin role required" in call("list_feature_flags", {}, {FLAGS: httpx.Response(403, json={"detail": "no"})})[0]


def test_a_failure_whose_request_id_holds_403_is_not_a_permission_problem(call):
    refused = httpx.Response(500, json={"detail": "database is down"}, headers={"X-Request-ID": "a403b"})
    text, _ = call("list_feature_flags", {}, {FLAGS: refused})
    assert "HTTP 500" in text and "Admin role" not in text


# ── digests, billing ────────────────────────────────────────────────────────


def test_digests_are_filtered_to_the_project_asked_for(call):
    rows = [
        {"project_id": PROJECT, "name": "mine", "is_active": True, "schedule": "daily", "channel": "email",
         "next_delivery_at": "2026-02-03T09:30:00Z"},
        {"project_id": OTHER, "name": "theirs", "is_active": True},
        {"project_id": PROJECT, "name": "held", "is_active": True, "is_paused": True},
        {"project_id": None, "name": "ended", "is_active": False},
    ]
    table = {("GET", "/api/v1/digests/subscriptions"): rows}
    text, _ = call("list_digest_subscriptions", {"project_id": PROJECT}, table)
    lines = {name: next((x for x in text.splitlines() if name in x), None) for name in ("mine", "theirs", "held", "ended")}
    assert lines["mine"].endswith("active") and lines["held"].endswith("paused")
    assert lines["theirs"] is None and lines["ended"] is None
    assert "2026-02-03 09:30" in text
    assert "inactive" in call("list_digest_subscriptions", {}, table)[0]
    assert "No digest" in call("list_digest_subscriptions", {"project_id": RELEASE}, table)[0]


def _spend(name, status, **over):
    return {"project_name": name, "status": status, "current_cost_usd": 1.0, "hard_cap_usd": 0, "utilization_pct": None, **over}


def test_billing_puts_capped_projects_first_and_counts_the_rest(call):
    projects = [_spend(f"p{i:02d}", "OK") for i in range(22)] + [
        _spend("warned", "SOFT_WARN", hard_cap_usd=10, utilization_pct=84.6),
        _spend("stopped", "CAPPED", hard_cap_usd=5, utilization_pct=100, cap_hits=3),
    ]
    text, _ = call("get_billing_overview", {}, {("GET", "/api/v1/billing/overview"): {
        "period_start": "2026-01-01T00:00:00Z", "total_cost_usd": 12.5, "total_llm_calls": 1234, "projects": projects}})
    assert text.index("stopped") < text.index("warned") < text.index("p00")
    assert "of $5.00 (100%) · cap hits: 3" in text and "(85%)" in text
    assert "p19" in text and "p20" not in text and "and 2 more" in text
    assert "(no cap)" in text and "1,234" in text and "$12.5000" in text


def test_billing_with_no_usage_says_so(call):
    text, _ = call("get_billing_overview", {}, {("GET", "/api/v1/billing/overview"): {"total_cost_usd": 0}})
    assert "No projects have LLM usage" in text


# ── compliance pack, transition policy, trends ──────────────────────────────


def test_a_compliance_pack_is_generated_only_after_approval(call):
    pack = ("POST", f"/api/v1/releases/{RELEASE}/compliance-pack")
    pending, peer = call("generate_compliance_pack", {"release_id": RELEASE}, {PROPOSE: {"approval_id": APPROVAL}})
    assert pending["status"] == "pending" and peer.sent(pack) == []
    text, peer = call("generate_compliance_pack", {"release_id": RELEASE, "retention_days": 0, "approval_id": APPROVAL},
                      approved() | {pack: {"id": "p1", "bytes": 2048, "file_count": 4, "manifest_sha256": "ab"}})
    assert "`p1`" in text and "2.0 KB · 4 files" in text
    assert peer.sent(pack)[0][0] == {"retention_days": 0}
    refused, _ = call("generate_compliance_pack", {"release_id": RELEASE}, {PROPOSE: httpx.Response(403, json={"detail": "QA lead only"})})
    assert "QA lead only" in refused and "✅" not in refused


def test_a_transition_policy_binds_its_defaults_and_refuses_unknown_events(call):
    from tools.notifications import TRANSITION_EVENTS

    policy = ("PUT", f"/api/v1/notifications/projects/{PROJECT}/transition-policy")
    args = {"project_id": PROJECT, "transitions_enabled": True}
    # Issue 989: the events are a list in the input schema, so the refusal is the schema's and names them.
    refusal, peer = call.refused("set_transition_policy", {**args, "enabled_events": ["test.exploded"]})
    assert "'test.newly_failing'" in refusal and "enabled_events" in refusal and peer.seen == []
    done, peer = call("set_transition_policy", {**args, "approval_id": APPROVAL}, approved() | {policy: {"id": "x"}})
    assert done["ok"] is True
    assert peer.sent(policy)[0][0]["enabled_events"] == list(TRANSITION_EVENTS)


@pytest.mark.parametrize(("rates", "says"), [((50.0, 62.5), "improving (+12.5pp"), ((62.5, 50.0), "declining (-12.5pp"),
                                             ((50.0, 50.0), "stable (+0.0pp"), ((50.0,), None)])
def test_a_trend_needs_two_points(call, rates, says):
    points = [{"date": f"2026-01-0{i + 1}", "total": 2, "pass_rate": r} for i, r in enumerate(rates)]

    class Any(dict):
        def __contains__(self, key):
            return key[0] == "GET"

        def __getitem__(self, key):
            return {"trends": points, "data": points, "items": points, "points": points}

    text, _ = call("get_test_trends", {"project_id": PROJECT}, Any())
    assert "2026-01-01" in text
    assert (says in text) if says else ("Overall trend" not in text)


@pytest.mark.parametrize(("answer", "ready"), [(200, True), (503, False), (None, False)])
def test_the_backend_is_ready_only_when_it_says_so(monkeypatch, answer, ready):
    def handler(request):
        assert request.url.path == "/health/ready"
        if answer is None:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(answer)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://backend") as http:
            monkeypatch.setattr(client, "_get_auth_client", lambda: http)
            return await client.backend_ready()

    assert asyncio.run(go()) is ready


def test_the_first_failed_step_is_the_first_in_reading_order():
    from tools.analysis import _first_failed_step_evidence as evidence

    tree = {"steps": [{"name": "open", "status": "PASSED", "steps": [
        {"name": "load\npage", "status": "broken", "assertion_message": "timed\nout"}]}, {"name": "pay", "status": "FAILED"}]}
    assert evidence(tree) == "step 2 failed: load page: timed out"
    assert evidence({"steps": [{"status": "FAILED", "expected_value": "200"}]}) == "step 1 failed: (unnamed): 200"
    assert evidence({"steps": [{"name": "x", "status": "PASSED"}]}) is None
    assert evidence({}) is None
