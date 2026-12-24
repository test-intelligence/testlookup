"""``validate_api_contract`` with ``expected_fields``: the shape a caller states, checked without a baseline."""
from __future__ import annotations

import json

import pytest

from app.services import http_exchange_store as store
from app.tools import validate_api_contract as contract_tool


@pytest.fixture
def respond(monkeypatch):
    """Runs the tool on one captured response with this body."""
    async def run(body, expected, **fields):
        async def docs(**_scope):
            return [{"method": "GET", "endpoint": "/pay", "response_schema_state": "parsed",
                     "response": {"body": body if isinstance(body, str) or body is None else json.dumps(body)},
                     **fields}]

        monkeypatch.setattr(store, "docs_for_case", docs)
        return json.loads(await contract_tool.validate_api_contract.ainvoke({"params_json": json.dumps({
            "project_id": "p", "test_run_id": "r", "test_case_id": "c", "check_drift": False,
            "expected_fields": expected})}))

    return run


def found(result):
    return {v["field_path"]: (v["violation_type"], v["actual"], v["severity"]) for v in result["violations"]}


async def test_missing_and_mistyped_fields_are_named(respond):
    result = await respond({"id": "7", "ok": 1, "name": None, "total": True},
                           {"id": "number", "ok": "boolean", "name": "string", "total": "number", "gone": "string"})
    assert found(result) == {
        "id": ("type_mismatch", "str", "warning"), "ok": ("type_mismatch", "int", "warning"),
        "name": ("type_mismatch", "NoneType", "warning"), "total": ("type_mismatch", "bool", "warning"),
        "gone": ("missing_field", "absent", "critical")}
    assert result["has_violations"] is True


async def test_a_response_of_the_stated_shape_has_no_violations(respond):
    result = await respond({"id": 7, "rate": 0.5, "ok": False, "name": "", "extra": 1},
                           {"id": "number", "rate": "number", "ok": "boolean", "name": "string"})
    assert (result["violations"], result["has_violations"]) == ([], False)


@pytest.mark.parametrize("body", ["<html>", "[1, 2]", None])
async def test_a_body_that_is_not_an_object_is_not_checked(respond, body):
    assert (await respond(body, {"id": "number"}))["violations"] == []


@pytest.mark.xfail(strict=True, reason=(
    "product bug: an empty JSON object is treated like an unreadable body, so a response that lost every field passes"
))
async def test_an_empty_object_is_missing_every_field(respond):
    assert found(await respond({}, {"id": "number"})) == {"id": ("missing_field", "absent", "critical")}


@pytest.mark.parametrize("params, error", [("{", "invalid_json"), ("[1]", "invalid_parameters")])
async def test_unreadable_parameters_are_refused(params, error):
    result = json.loads(await contract_tool.validate_api_contract.ainvoke({"params_json": params}))
    assert result == {"error": error, "evidence_available": False}
