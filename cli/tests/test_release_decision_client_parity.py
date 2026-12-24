"""AI-S15: the CLI prints the release decision the API stored, in each state a release can be in.

The answers replayed here are not written by hand. They are the file
``backend/tests/integration/golden/release_decision_client_bodies.json``, which
the backend checks against its real routes on a real database
(``test_release_decision_client_bodies_postgres.py``) and which the MCP server's
tests replay too. One release, read as its project lead: never evaluated, a
stored ``NOT_EVALUATED``, a stored ``GO``, a stored ``NO_GO``. Then read by
someone outside the project.

Every command goes through the real ``client.request`` to a stand-in for the
API, so the path, the query and the error mapping are the CLI's own.
"""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from testlookup_cli import client
from testlookup_cli.app import app

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "backend" / "tests" / "integration" / "golden" / "release_decision_client_bodies.json"
if not (REPO / "backend").is_dir():
    pytest.skip("backend source not present (CLI-only checkout)", allow_module_level=True)
ANSWERS = json.loads(GOLDEN.read_text(encoding="utf-8"))

EVIDENCE = ANSWERS["go"]["evidence"]["body"]
PROJECT, RELEASE = EVIDENCE["project_id"], EVIDENCE["release_id"]
GATE_PATH = f"/api/v1/releases/{RELEASE}/gate"
SCOPE = [
    ("project_id", PROJECT), ("commit", EVIDENCE["expected"]["commit"]),
    ("environment", EVIDENCE["expected"]["environment"]),
    *(("suite", suite["suite"]) for suite in EVIDENCE["suites"]),
    ("max_age_hours", str(EVIDENCE["expected"]["max_age_hours"])),
]
EVIDENCE_COMMAND = [
    "release", "evidence", RELEASE, "--project", PROJECT, "--commit", EVIDENCE["expected"]["commit"],
    "--environment", EVIDENCE["expected"]["environment"],
    *(part for suite in EVIDENCE["suites"] for part in ("--suite", suite["suite"])),
    "--max-age-hours", str(EVIDENCE["expected"]["max_age_hours"]),
]
# README, "Release gate exit codes": a pass, a failing verdict, no verdict to act on, a read that failed.
EXIT_PASS, EXIT_FAILING_VERDICT, EXIT_NO_VERDICT, EXIT_INFRA, EXIT_PERMISSION = 0, 1, 3, 2, 4
STORED = [("not_evaluated", EXIT_NO_VERDICT), ("go", EXIT_PASS), ("no_go", EXIT_FAILING_VERDICT)]
STATES = ["never_evaluated", "not_evaluated", "go", "no_go", "refused"]


@pytest.fixture
def api(monkeypatch):
    """Serve one state of the stored answers. Returns (choose the state, the requests made)."""
    serving = {"state": None}
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        answers = ANSWERS[serving["state"]]
        if request.url.path == GATE_PATH:
            assert not request.url.params, "release gate sends no query"
            answer = answers["gate"]
        elif request.url.path == GATE_PATH + "/evidence":
            assert sorted(request.url.params.multi_items()) == sorted(SCOPE)
            answer = answers["evidence"]
        else:
            raise AssertionError(f"the CLI asked for {request.method} {request.url.path}")
        return httpx.Response(answer["status"], json=answer["body"])

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        client.httpx, "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    monkeypatch.setattr(client, "get_profile", lambda _name=None: {
        "url": "http://testserver", "auth_type": "api_key", "api_key": "tl_test_key",
    })

    def serve(state):
        serving["state"] = state
        return seen

    return serve


def run(*arguments):
    return CliRunner().invoke(app, list(arguments))


def test_the_stored_answers_hold_the_states_this_file_replays():
    assert sorted(ANSWERS) == sorted(STATES)
    assert ANSWERS["never_evaluated"]["gate"]["status"] == 404
    assert ANSWERS["not_evaluated"]["gate"]["body"]["verdict"] == "NOT_EVALUATED"
    assert ANSWERS["go"]["gate"]["body"]["verdict"] == "GO"
    assert ANSWERS["no_go"]["gate"]["body"]["verdict"] == "NO_GO"
    assert ANSWERS["no_go"]["gate"]["body"]["blocking_reasons_display"]
    assert {read["status"] for read in ANSWERS["refused"].values()} == {403}


@pytest.mark.parametrize(("state", "exit_code"), STORED)
def test_release_gate_json_is_the_stored_decision_unchanged(api, state, exit_code):
    seen = api(state)
    result = run("release", "gate", RELEASE, "--json")

    assert result.exit_code == exit_code, result.output
    stored = ANSWERS[state]["gate"]["body"]
    assert json.loads(result.stdout) == {"release_id": RELEASE, "gate": stored}
    assert stored["decision_id"] and stored["decided_at"]
    assert [(request.method, request.url.path) for request in seen] == [("GET", GATE_PATH)]


def test_a_release_never_evaluated_prints_no_decision_and_a_stored_not_evaluated_prints_one(api):
    """Both exit 3. Only the structured output tells "not looked at" from "looked, cannot say"."""
    api("never_evaluated")
    never = run("release", "gate", RELEASE, "--json")
    api("not_evaluated")
    unmeasured = run("release", "gate", RELEASE, "--json")

    assert (never.exit_code, unmeasured.exit_code) == (EXIT_NO_VERDICT, EXIT_NO_VERDICT)
    assert json.loads(never.stdout) == {"release_id": RELEASE, "gate": None}
    gate = json.loads(unmeasured.stdout)["gate"]
    assert gate["verdict"] == "NOT_EVALUATED"
    assert gate["decision_id"] == ANSWERS["not_evaluated"]["gate"]["body"]["decision_id"]
    assert gate["blocking_reasons"] == ANSWERS["not_evaluated"]["gate"]["body"]["blocking_reasons"]


def test_a_blocked_release_shows_a_person_the_reasons_by_test_name(api):
    api("no_go")
    result = run("release", "gate", RELEASE)

    stored = ANSWERS["no_go"]["gate"]["body"]
    assert result.exit_code == EXIT_FAILING_VERDICT
    assert "Release gate: NO_GO" in result.output
    for shown in stored["blocking_reasons_display"]:
        assert shown in result.output
    for raw in stored["blocking_reasons"]:
        assert raw not in result.output


def test_the_two_states_read_differently_to_a_person_too(api):
    api("never_evaluated")
    never = run("release", "gate", RELEASE)
    api("not_evaluated")
    unmeasured = run("release", "gate", RELEASE)

    assert "has not been evaluated yet" in never.output
    assert "Release gate:" not in never.output
    assert "Release gate: NOT_EVALUATED" in unmeasured.output
    assert ANSWERS["not_evaluated"]["gate"]["body"]["decided_at"] in unmeasured.output
    assert "has not been evaluated yet" not in unmeasured.output


@pytest.mark.parametrize("state", STATES[:-1])
def test_release_evidence_prints_the_api_answer_unchanged(api, state):
    seen = api(state)
    result = run(*EVIDENCE_COMMAND)

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == ANSWERS[state]["evidence"]["body"]
    assert [(request.method, request.url.path) for request in seen] == [("GET", GATE_PATH + "/evidence")]


def test_the_evidence_names_the_decision_the_gate_prints(api):
    for state, _ in STORED:
        api(state)
        gate = json.loads(run("release", "gate", RELEASE, "--json").stdout)["gate"]
        decision = json.loads(run(*EVIDENCE_COMMAND).stdout)["decision"]
        assert (decision["id"], decision["verdict"], decision["decided_at"]) == (
            gate["decision_id"], gate["verdict"], gate["decided_at"],
        )
    api("never_evaluated")
    assert json.loads(run(*EVIDENCE_COMMAND).stdout)["decision"] is None


def test_someone_outside_the_project_gets_a_refusal_and_no_decision(api):
    seen = api("refused")
    gate = run("release", "gate", RELEASE, "--json")
    evidence = run(*EVIDENCE_COMMAND)

    detail = ANSWERS["refused"]["gate"]["body"]["detail"]
    # `release gate` is a CI step: a refused read fails closed as an infrastructure error.
    assert (gate.exit_code, evidence.exit_code) == (EXIT_INFRA, EXIT_PERMISSION)
    for result in (gate, evidence):
        assert "Permission denied" in result.output and detail in " ".join(result.output.split())
        assert result.stdout.strip() == "", "a refused read printed something on the output stream"
    assert [request.method for request in seen] == ["GET", "GET"]


def test_reading_a_decision_only_ever_reads(api):
    """Nothing in these commands evaluates, records or changes a decision."""
    for state in STATES:
        seen = api(state)
        run("release", "gate", RELEASE, "--json")
        run("release", "gate", RELEASE)
        run(*EVIDENCE_COMMAND)
    assert len(seen) == 3 * len(STATES)
    assert {request.method for request in seen} == {"GET"}
