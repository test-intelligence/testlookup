"""TM-8 W1: ``testlookup plans run create`` and ``testlookup results record``.

Pinned: the exact request each command sends; names resolve to ids and are never guessed; the case is found in
the run by its id or its short id; a refusal exits non-zero with the server's own words and records nothing.
"""
from __future__ import annotations

import json
import re

import pytest
from typer.testing import CliRunner

from testlookup_cli import client
from testlookup_cli.app import app
from testlookup_cli.errors import map_http_error

P1 = "11111111-1111-4111-8111-111111111111"
PLAN = "22222222-2222-4222-8222-222222222222"
RUN = "33333333-3333-4333-8333-333333333333"
RUN2 = "33333333-3333-4333-8333-333333333334"
REL = "55555555-5555-4555-8555-555555555555"
CHROME, SAFARI = "66666666-6666-4666-8666-666666666661", "66666666-6666-4666-8666-666666666662"
C1, C2, C3 = "1a2b3c4d-0000-4000-8000-000000000001", "1a2b3c99-0000-4000-8000-000000000002", "9f8e7d6c-0000-4000-8000-000000000003"
TM = "/api/v1/test-management"


def _item(place, case, title):
    return {"id": f"44444444-4444-4444-8444-44444444444{place}", "test_case_id": case, "case_title": title}


@pytest.fixture
def api(monkeypatch):
    state = {"calls": [], "refuse": None, "runs": [{"id": RUN}], "page": 200,
             "items": [_item(1, C1, "Pay by card"), _item(2, C2, "Pay by transfer"), _item(3, C3, "Refund")]}

    async def _request(method, path, *, profile_name=None, params=None, json_body=None, **_kw):
        state["calls"].append((method, path, dict(params or {}), json_body))
        if method == "POST":
            if state["refuse"]:
                raise map_http_error(*state["refuse"])
            if path == f"{TM}/plans/{PLAN}/runs":
                started = [RUN, RUN2] if len(json_body.get("environment_ids") or []) > 1 else [RUN]
                return {"id": started[-1], "name": "Run 3", "plan_name": "Sprint 42", "counts": {"total": 3}, "started": started}
            return {"id": path.split("/")[-2], "status": json_body.get("status", "failed"), "result_count": 1}
        if path == "/api/v1/projects":
            return [{"id": P1, "name": "Payment Service"}]
        if path == "/api/v1/releases":
            return [{"id": REL, "name": "4.2"}]
        if path == f"{TM}/plans":
            return {"items": [{"id": PLAN, "name": "Sprint 42"}], "total": 1, "pages": 1}
        if path == f"{TM}/plans/{PLAN}":
            return {"id": PLAN, "project_id": P1}
        if path == f"{TM}/plans/{PLAN}/runs":
            return {"items": state["runs"]}
        if path == f"{TM}/environments":
            assert params == {"project_id": P1}
            return {"items": [{"id": CHROME, "name": "Chrome"}, {"id": SAFARI, "name": "Safari"}]}
        if path == f"{TM}/plan-runs/{RUN}/items":
            size, page = min(params["size"], state["page"]), params["page"]
            return {"items": state["items"][(page - 1) * size: page * size], "pages": -(-len(state["items"]) // size)}
        raise AssertionError(path)

    monkeypatch.setattr(client, "request", _request)
    return state


def _run(*args):
    result = CliRunner().invoke(app, list(args))
    # Typer forces Rich's terminal output when GITHUB_ACTIONS is set: compare plain text on one line.
    return result, " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())


def _posts(api):
    return [(path, body) for method, path, _params, body in api["calls"] if method == "POST"]


def test_create_starts_a_run_of_the_named_plan(api):
    result, said = _run("plans", "run", "create", "sprint 42", "-p", "Payment Service", "--build", "1.4.0", "--release", "4.2",
                        "--name", "Nightly", "-e", "chrome", "-e", SAFARI)
    assert result.exit_code == 0, said
    assert _posts(api) == [(f"{TM}/plans/{PLAN}/runs", {
        "name": "Nightly", "build": "1.4.0", "release_id": REL, "environment_ids": [CHROME, SAFARI],
    })]
    assert "Started 2 runs of Sprint 42, each with 3 test cases." in said and RUN in said and RUN2 in said


def test_create_by_id_needs_no_project(api):
    result, said = _run("plans", "run", "create", PLAN)
    assert result.exit_code == 0, said
    assert api["calls"] == [("POST", f"{TM}/plans/{PLAN}/runs", {}, {})]
    assert f"Started Run 3 of Sprint 42 with 3 test cases. Run id: {RUN}" in said
    result, said = _run("plans", "run", "create", PLAN, "-e", "Safari", "-o", "json")
    assert json.loads(result.stdout)["id"] == RUN
    assert _posts(api)[-1][1] == {"environment_ids": [SAFARI]}


def test_an_unknown_environment_or_plan_starts_nothing(api):
    result, said = _run("plans", "run", "create", PLAN, "-e", "Edge")
    assert result.exit_code == 2 and "No environment named 'Edge'" in said and "Chrome, Safari" in said
    assert _run("plans", "run", "create", "Sprint 43", "-p", P1)[0].exit_code == 2
    assert _posts(api) == []


@pytest.mark.parametrize("case", [C1, "TC-1A2B3C4D", "tc-1a2b3c4"])
def test_record_finds_the_case_in_the_run(api, case):
    result, said = _run("results", "record", "--run", RUN, "--case", case, "--status", "Failed", "--notes", "Card refused",
                        "--duration", "0", "--step", "1:passed", "--step", "2:failed:No receipt: page was empty")
    assert result.exit_code == 0, said
    assert _posts(api) == [(f"{TM}/plan-runs/{RUN}/items/{api['items'][0]['id']}/results", {
        "status": "failed", "notes": "Card refused", "duration_minutes": 0,
        "steps": [{"step_number": 1, "status": "passed"},
                  {"step_number": 2, "status": "failed", "note": "No receipt: page was empty"}],
    })]
    assert 'Recorded failed for TC-1A2B3C "Pay by card".' in said


def test_record_in_the_newest_run_of_a_plan(api):
    result, said = _run("results", "record", "--plan", "Sprint 42", "-p", P1, "--case", C3, "--status", "passed")
    assert result.exit_code == 0, said
    assert _posts(api) == [(f"{TM}/plan-runs/{RUN}/items/{api['items'][2]['id']}/results", {"status": "passed"})]
    api["runs"] = []
    result, said = _run("results", "record", "--plan", PLAN, "--case", C3, "--status", "passed")
    assert result.exit_code == 2 and "was never run" in said
    assert len(_posts(api)) == 1


def test_a_case_on_a_later_page_is_found(api):
    api["page"] = 1
    result, said = _run("results", "record", "--run", RUN, "--case", "TC-9F8E7D", "--status", "passed")
    assert result.exit_code == 0, said
    assert _posts(api)[0][0].endswith(f"/items/{api['items'][2]['id']}/results")


@pytest.mark.parametrize(("argv", "said_about"), [
    (("--run", RUN, "--case", "TC-1A2B3C"), "2 cases of this run start with TC-1A2B3C"),
    (("--run", RUN, "--case", "TC-FFFFFF"), "TC-FFFFFF is not in this run"),
    (("--run", RUN, "--case", "Pay by card"), "is not a case id"),
    (("--run", RUN, "--case", "TC-"), "is not a case id"),
    (("--run", "Run 3", "--case", C1), "is not a run id"),
    (("--case", C1), "Pass --run"),
    (("--run", RUN, "--plan", PLAN, "--case", C1), "Pass --run"),
    (("--run", RUN, "--case", C1, "--step", "failed"), "is not a step result"),
    (("--run", RUN, "--case", C1, "--step", "2:"), "is not a step result"),
])
def test_what_is_not_clear_records_nothing(api, argv, said_about):
    if argv[3:] == ("TC-1A2B3C",):
        api["items"][1]["test_case_id"] = "1a2b3c00-0000-4000-8000-000000000002"
    result, said = _run("results", "record", *argv, "--status", "passed")
    assert result.exit_code == 2 and said_about in said, said
    assert _posts(api) == []


@pytest.mark.parametrize(("status", "code"), [(401, 3), (403, 4), (404, 5), (422, 2), (409, 1), (500, 1)])
@pytest.mark.parametrize("argv", [("plans", "run", "create", PLAN), ("results", "record", "--run", RUN, "--case", C1, "-s", "passed")])
def test_a_refusal_exits_non_zero_with_the_servers_reason(api, argv, status, code):
    api["refuse"] = (status, "This run is closed. Reopen it to record results.")
    result, said = _run(*argv)
    assert result.exit_code == code and "This run is closed. Reopen it to record results." in said, said
    if status == 409:
        assert "Server error" not in said
