"""AI-S15: the MCP release tools answer with the decision the API stored, in each state.

The answers replayed here are not written by hand. They are the file
``backend/tests/integration/golden/release_decision_client_bodies.json``, which
the backend checks against its real routes on a real database
(``test_release_decision_client_bodies_postgres.py``) and which the CLI's tests
replay too. One release, read as its project lead: never evaluated, a stored
``NOT_EVALUATED``, a stored ``GO``, a stored ``NO_GO``. Then read by someone
outside the project.

Both tools run as registered on the real server, through the real MCP HTTP
client, against a stand-in for the API.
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

GOLDEN = MCP_DIR.parent / "backend" / "tests" / "integration" / "golden" / "release_decision_client_bodies.json"
ANSWERS = json.loads(GOLDEN.read_text(encoding="utf-8"))
EVIDENCE = ANSWERS["go"]["evidence"]["body"]
PROJECT, RELEASE = EVIDENCE["project_id"], EVIDENCE["release_id"]
GATE_PATH = f"/api/v1/releases/{RELEASE}/gate"
#: What identifies a stored decision in both tools' structured answers.
DECISION_FIELDS = ("release_id", "decision_id", "policy_id", "verdict", "decided_at", "blocking_total")
SCORECARD_FIELDS = ("pass_rate", "evidence_count", "run_count", "measured")
STORED = ["not_evaluated", "go", "no_go"]
STATES = ["never_evaluated", *STORED, "refused"]


@pytest.fixture
def tools(monkeypatch):
    """Call both release-decision tools against one state of the stored answers.

    Returns ``(get_release_gate's JSON, check_release_readiness's one decision, the requests made)``.
    """
    monkeypatch.setattr(client, "_request_access_token", lambda: "qa-caller")

    def call(state):
        seen: list[httpx.Request] = []

        def backend(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            assert request.headers["Authorization"] == "Bearer qa-caller"
            assert request.url.path == GATE_PATH, f"the tool asked for {request.method} {request.url.path}"
            query = dict(request.url.params)
            assert query in ({}, {"project_id": PROJECT})
            answer = ANSWERS[state]["gate_in_project" if query else "gate"]
            return httpx.Response(answer["status"], json=answer["body"])

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(backend), base_url="http://backend") as http:
                monkeypatch.setattr(client, "_client", http)
                gate = await server.mcp.call_tool("get_release_gate", {"release": RELEASE})
                readiness = await server.mcp.call_tool(
                    "check_release_readiness", {"project_id": PROJECT, "release_id": RELEASE},
                )
            assert not gate.is_error and not readiness.is_error
            text = "\n".join(block.text for block in gate.content if block.type == "text")
            [decision] = readiness.structured_content["release_decisions"]
            return json.loads(text), decision, readiness

        return (*asyncio.run(run()), seen)

    return call


def test_the_stored_answers_hold_the_states_this_file_replays():
    assert sorted(ANSWERS) == sorted(STATES)
    assert ANSWERS["never_evaluated"]["gate"]["status"] == 404
    assert ANSWERS["not_evaluated"]["gate"]["body"]["verdict"] == "NOT_EVALUATED"
    assert ANSWERS["go"]["gate"]["body"]["verdict"] == "GO"
    assert ANSWERS["no_go"]["gate"]["body"]["verdict"] == "NO_GO"
    # The blocked release's reasons are shown by test name, which is not how they are stored.
    blocked = ANSWERS["no_go"]["gate"]["body"]
    assert blocked["blocking_reasons_display"] and blocked["blocking_reasons_display"] != blocked["blocking_reasons"]
    assert {read["status"] for read in ANSWERS["refused"].values()} == {403}


@pytest.mark.parametrize("state", STORED)
def test_both_tools_name_the_decision_the_api_stored(tools, state):
    gate, decision, _, _ = tools(state)

    stored = ANSWERS[state]["gate"]["body"]
    reasons = stored.get("blocking_reasons_display") or stored["blocking_reasons"]
    assert gate["ok"] is True and gate["evaluated"] is True
    assert {key: gate[key] for key in DECISION_FIELDS} == {key: stored[key] for key in DECISION_FIELDS}
    assert {key: gate[key] for key in SCORECARD_FIELDS} == {
        key: stored["scorecard"][key] for key in SCORECARD_FIELDS
    }
    assert gate["blockers"] == reasons
    assert decision["state"] == "evaluated"
    assert {key: decision[key] for key in DECISION_FIELDS} == {key: stored[key] for key in DECISION_FIELDS}
    assert decision["reasons"] == reasons
    assert stored["decision_id"] and stored["decided_at"]


def test_never_evaluated_is_no_decision_and_a_stored_not_evaluated_is_one(tools):
    """"Not looked at" must not read as "looked, cannot say" in either tool's structured answer."""
    never_gate, never, never_reply, _ = tools("never_evaluated")
    unmeasured_gate, unmeasured, unmeasured_reply, _ = tools("not_evaluated")

    assert (never_gate["ok"], never_gate["release_id"], never_gate["evaluated"]) == (True, RELEASE, False)
    assert not {"verdict", "decision_id", "decided_at", "blockers"} & set(never_gate)
    assert (never["release_id"], never["state"]) == (RELEASE, "unevaluated")
    assert (never["verdict"], never["decision_id"], never["decided_at"]) == (None, None, None)
    assert (never["reasons"], never["blocking_total"]) == ([], 0)

    stored = ANSWERS["not_evaluated"]["gate"]["body"]
    assert (unmeasured_gate["evaluated"], unmeasured_gate["verdict"]) == (True, "NOT_EVALUATED")
    assert unmeasured_gate["measured"] is False
    assert (unmeasured["state"], unmeasured["verdict"]) == ("evaluated", "NOT_EVALUATED")
    assert unmeasured["decision_id"] == unmeasured_gate["decision_id"] == stored["decision_id"]
    assert unmeasured["reason"] == stored["scorecard"]["insufficient_reason"]
    # The words a person reads keep the two apart as well.
    assert "never evaluated" in never_reply.structured_content["result"]
    assert "NOT_EVALUATED" in unmeasured_reply.structured_content["result"]
    assert "never evaluated" not in unmeasured_reply.structured_content["result"]
    for reply in (never_reply, unmeasured_reply):
        assert reply.structured_content["release_lookup"] == "available"


def test_someone_outside_the_project_gets_a_refusal_and_no_decision(tools):
    gate, decision, reply, _ = tools("refused")

    detail = ANSWERS["refused"]["gate"]["body"]["detail"]
    assert (gate["ok"], gate["status_code"], gate["detail"]) == (False, 403, detail)
    assert not {"verdict", "decision_id", "decided_at", "blockers", "evaluated"} & set(gate)
    assert (decision["state"], decision["reason"]) == ("unavailable", "HTTP 403")
    assert (decision["verdict"], decision["decision_id"], decision["decided_at"]) == (None, None, None)
    assert decision["reasons"] == []
    assert reply.structured_content["release_lookup"] == "unavailable"
    for known in (ANSWERS["no_go"]["gate"]["body"]["decision_id"], "NO_GO", "checkout_4"):
        assert known not in json.dumps(gate) and known not in json.dumps(reply.structured_content)


def test_reading_a_decision_only_ever_reads(tools):
    """Neither tool evaluates, records or changes a decision unless asked to evaluate."""
    for state in STATES:
        *_, seen = tools(state)
        assert [(request.method, request.url.path) for request in seen] == [("GET", GATE_PATH)] * 2
