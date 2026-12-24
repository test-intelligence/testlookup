"""What the contract stage says about the responses the tests of a run really captured.

The real agent and the real tool on the real exchange store (an in-memory collection). The summary goes, as written, into the
run's Specialist evidence and to the deciding model, so "nothing was compared" must never read as "everything matches".
"""
# ruff: noqa: F811  (the collection fixture is imported)
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.agents import contract_agent
from app.agents.contract_agent import ContractAgent
from app.models.agent_contracts import ContractAgentOutput
from tests.test_contract_validation_on_exchanges import ENDPOINT, PROJECT, _run as captured, mongo  # noqa: F401

MATCH = "No API contract violations detected. Responses match the scoped historical schema."
FULL = {"id": 1, "price": 9.5, "name": "lamp", "stock": 4}


async def judge(*cases: str) -> dict:
    result = await ContractAgent().validate_cluster(list(cases or ["case-1"]), project_id=PROJECT, run_id="run-b", pipeline_run_id="pl-1")
    ContractAgentOutput.model_validate({"contract": {"agent_name": "contract_validation"}, **result})
    return result


@pytest.mark.parametrize(("body", "note"), [
    (FULL, f"{ENDPOINT}: no earlier run of this project captured it, so there is nothing to compare with yet."),
    ("plain text", f"GET {ENDPOINT}: the response was not JSON or not complete, so its fields were not compared."),
], ids=["first run", "not json"])
async def test_a_run_whose_responses_were_not_compared_does_not_read_as_a_match(body, note, mongo):
    if body != FULL:
        await captured("run-a", "41", [FULL], hours=1)
    await captured("run-b", "42", [body], hours=2)
    result = await judge()
    assert (result["status"], result["summary"], result["violation_count"], result["suggests_product_bug"]) == ("complete", note, 0, False)


async def test_responses_with_the_same_fields_as_before_match(mongo):
    await captured("run-a", "41", [FULL], hours=1)
    await captured("run-b", "42", [FULL], hours=2)
    result = await judge()
    assert (result["status"], result["summary"], result["endpoints_checked"]) == ("complete", MATCH, [ENDPOINT])


async def test_missing_fields_are_counted_and_the_first_two_are_named(mongo):
    await captured("run-a", "41", [FULL], hours=1)
    await captured("run-b", "42", [{"id": 1}], hours=2)
    await captured("run-b", "42", [FULL], hours=2, case="case-2")
    result = await judge("case-1", "case-2", "case-1")
    assert result["summary"] == (
        "CRITICAL CONTRACT VIOLATIONS: 3 required fields missing across 1 endpoint. "
        f"field `name` missing from GET {ENDPOINT}; drift since build 41 field `price` missing from GET {ENDPOINT}; drift since build 41")
    assert [(v["test_case_id"], v["field_path"]) for v in result["violations"]] == [("case-1", f) for f in ("name", "price", "stock")]
    assert (result["critical_count"], result["drift_count"], result["suggests_product_bug"]) == (3, 3, True)


async def test_a_test_whose_exchanges_cannot_be_read_spoils_the_verdict_but_not_what_was_found(mongo, monkeypatch):
    await captured("run-a", "41", [FULL], hours=1)
    await captured("run-b", "42", [{**FULL, "price": "9.50"}], hours=2)
    real = contract_agent.validate_api_contract

    async def answer(question: dict) -> str:
        return "<html>502</html>" if '"case-2"' in question["params_json"] else await real.ainvoke(question)

    monkeypatch.setattr(contract_agent, "validate_api_contract", SimpleNamespace(ainvoke=answer))
    result = await judge("case-2", "case-1")
    assert result["status"] == "failed" and "incomplete for one or more" in result["summary"]
    assert [(v["test_case_id"], v["violation_type"], v["expected"], v["actual"]) for v in result["violations"]] == [
        ("case-1", "type_drift", "number", "string")]


@pytest.mark.parametrize(("violations", "count", "summary"), [
    ([{"violation_type": "type_mismatch", "field_path": "price"}], 1, "1 contract warning found."),
    (7, 0, MATCH), ([{"violation_type": "type_mismatch", "field_path": f"f{n}"} for n in range(150)], 200, "200 contract warnings found."),
], ids=["a warning", "not a list", "more than the limit"])
async def test_the_answer_of_the_tool_is_taken_within_limits(violations, count, summary, monkeypatch):
    async def answer(_question: dict) -> str:
        return json.dumps({"endpoint": ENDPOINT, "evidence_available": True, "exchanges_checked": 1, "violations": violations})

    monkeypatch.setattr(contract_agent, "validate_api_contract", SimpleNamespace(ainvoke=answer))
    result = await judge(*(["case-1", "case-2"] if count == 200 else ["case-1"]))
    assert (result["status"], result["summary"]) == ("complete", summary)
    assert result["violation_count"] == len(result["violations"]) == len(result["evidence_refs"]) == count
