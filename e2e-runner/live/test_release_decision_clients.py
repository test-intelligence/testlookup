"""One stored release decision, read through the API, the CLI and the MCP server."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os

import pytest
from mcp import ClientSession
from mcp.client.sse import sse_client
from test_release_decisions import NAMES, SUITE, create_release, evaluate, response, upload
from typer.testing import CliRunner
from testlookup_cli import config
from testlookup_cli.app import app

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]

COMMIT = "c11e" * 10
# The CLI's documented exit codes for `release gate`: a passing verdict, no verdict to act on,
# and a read that failed.
EXIT_GO, EXIT_NO_VERDICT, EXIT_INFRA = 0, 3, 2
# What identifies a stored decision in every client's structured answer.
DECISION_FIELDS = ("release_id", "decision_id", "policy_id", "verdict", "decided_at", "blocking_total")
SCORECARD_FIELDS = ("pass_rate", "evidence_count", "run_count", "measured")


async def call_mcp(auth, release_id, project_id):
    """What the MCP server's two release-decision tools answer one signed-in principal.

    Returns ``get_release_gate``'s JSON answer and the one entry of
    ``check_release_readiness``'s structured ``release_decisions``.
    """
    async with sse_client(os.environ["TL_MCP"] + "/sse", headers={"Authorization": auth}) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            gate = await session.call_tool("get_release_gate", {"release": release_id, "project": project_id})
            assert not gate.is_error, "MCP get_release_gate reported a tool error"
            readiness = await session.call_tool(
                "check_release_readiness", {"project_id": project_id, "release_id": release_id},
            )
            assert not readiness.is_error, "MCP check_release_readiness reported a tool error"
            [decision] = readiness.structured_content["release_decisions"]
            return json.loads(gate.content[0].text), decision


def test_one_stored_decision_reads_the_same_through_api_cli_and_mcp(
    project, role_client, tmp_path, monkeypatch,
):
    lead, project_id, name = project
    outsider, _ = role_client("VIEWER")
    release = create_release(lead, project_id, name)
    gate_route = f"releases/{release['id']}/gate"
    scope = {
        "project_id": project_id, "commit": COMMIT, "environment": "ci",
        "suite": [SUITE], "max_age_hours": 24,
    }

    # The CLI runs in this process, signed in as the same two people as the API and MCP calls.
    profiles = tmp_path / "profiles"
    monkeypatch.setattr(config, "CONFIG_DIR", profiles)
    monkeypatch.setattr(config, "PROFILES_FILE", profiles / "profiles.json")
    for profile, client in (("lead", lead), ("outsider", outsider)):
        config.save_profile(profile, {
            "url": os.environ["TL_API"], "auth_type": "jwt",
            "access_token": client.headers["Authorization"].split(" ", 1)[1],
        })

    def cli(profile, *arguments):
        return CliRunner().invoke(app, ["release", *arguments, "--profile", profile])

    def cli_gate(profile, exit_code):
        result = cli(profile, "gate", release["id"], "--json")
        assert result.exit_code == exit_code, f"CLI release gate exited {result.exit_code}"
        return result

    def cli_evidence(profile):
        return cli(
            profile, "evidence", release["id"], "--project", project_id, "--commit", COMMIT,
            "--environment", "ci", "--suite", SUITE, "--max-age-hours", "24",
        )

    def mcp(client):
        return asyncio.run(asyncio.wait_for(
            call_mcp(client.headers["Authorization"], release["id"], project_id), timeout=60,
        ))

    def evidence_everywhere():
        """The build's evidence over REST, which the CLI must print unchanged."""
        over_rest = response(lead, "GET", gate_route + "/evidence", params=scope)
        printed = cli_evidence("lead")
        assert printed.exit_code == 0, "CLI release evidence failed for the lead"
        assert json.loads(printed.stdout) == over_rest, "The CLI and the API differ on the evidence"
        return over_rest

    def decision_everywhere(verdict, decision_id, exit_code):
        """One stored decision, compared field by field across the three clients."""
        over_rest = response(lead, "GET", gate_route)
        assert (over_rest["decision_id"], over_rest["verdict"]) == (decision_id, verdict)
        printed = json.loads(cli_gate("lead", exit_code).stdout)
        assert printed == {"release_id": release["id"], "gate": over_rest}, (
            "The CLI and the API differ on the stored decision"
        )
        tool, readiness = mcp(lead)
        card = over_rest["scorecard"]
        reasons = over_rest.get("blocking_reasons_display") or over_rest["blocking_reasons"]
        assert tool["ok"] is True and tool["evaluated"] is True
        assert {key: tool[key] for key in DECISION_FIELDS} == {
            key: over_rest[key] for key in DECISION_FIELDS
        }, "MCP get_release_gate and the API differ on the stored decision"
        assert {key: tool[key] for key in SCORECARD_FIELDS} == {key: card[key] for key in SCORECARD_FIELDS}
        assert tool["blockers"] == reasons
        assert readiness["state"] == "evaluated"
        assert {key: readiness[key] for key in DECISION_FIELDS} == {
            key: over_rest[key] for key in DECISION_FIELDS
        }, "MCP check_release_readiness and the API differ on the stored decision"
        assert readiness["reasons"] == reasons
        evidence = evidence_everywhere()
        assert evidence["decision"]["id"] == decision_id
        assert (evidence["decision"]["verdict"], evidence["decision"]["decided_at"]) == (
            verdict, over_rest["decided_at"],
        )
        return over_rest, evidence

    try:
        # Never evaluated: every client says there is no decision, and none calls it a verdict.
        missing = response(lead, "GET", gate_route, 404)
        assert "not been evaluated" in missing["detail"]
        never = evidence_everywhere()
        assert (never["status"], never["decision"]) == ("never_evaluated", None)
        assert json.loads(cli_gate("lead", EXIT_NO_VERDICT).stdout) == {
            "release_id": release["id"], "gate": None,
        }
        unevaluated, unread = mcp(lead)
        assert (unevaluated["ok"], unevaluated["release_id"], unevaluated["evaluated"]) == (
            True, release["id"], False,
        )
        assert "verdict" not in unevaluated and "decision_id" not in unevaluated
        assert (unread["release_id"], unread["state"]) == (release["id"], "unevaluated")
        assert (unread["verdict"], unread["decision_id"], unread["decided_at"]) == (None, None, None)

        # A stored NOT_EVALUATED is a decision with an id and a time, in every client.
        empty = evaluate(lead, release, "NOT_EVALUATED")
        unmeasured, unmeasured_evidence = decision_everywhere(
            "NOT_EVALUATED", empty["decision_id"], EXIT_NO_VERDICT,
        )
        assert unmeasured_evidence["status"] == "insufficient"
        assert unmeasured["blocking_total"] >= 1 and unmeasured["scorecard"]["measured"] is False

        # A stored GO over one uploaded build.
        run_id, _ = upload(
            lead, project_id, name + "-clients", ["PASSED"] * len(NAMES),
            release_name=name, commit_hash=COMMIT, environment="ci",
            executed_at=(datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
        )
        decision = evaluate(lead, release, "GO")
        standing, observed = decision_everywhere("GO", decision["decision_id"], EXIT_GO)
        assert standing["decided_at"] != unmeasured["decided_at"]
        assert (observed["status"], observed["matching_run_ids"]) == ("observed_match", [run_id])
        assert standing["scorecard"]["evidence_count"] == len(NAMES)

        # Someone outside the project gets no decision from any client.
        response(outsider, "GET", gate_route, 403)
        response(outsider, "GET", gate_route + "/evidence", 403, params=scope)
        refused_gate = cli_gate("outsider", EXIT_INFRA)
        assert "Permission denied" in refused_gate.output and '"gate"' not in refused_gate.stdout
        refused_evidence = cli_evidence("outsider")
        assert refused_evidence.exit_code != 0, "CLI release evidence answered someone outside the project"
        assert "Permission denied" in refused_evidence.output
        assert '"decision"' not in refused_evidence.stdout
        refused_tool, refused_readiness = mcp(outsider)
        assert (refused_tool["ok"], refused_tool["status_code"]) == (False, 403)
        assert not {"verdict", "decision_id", "blockers", "evaluated"} & set(refused_tool)
        assert refused_readiness["state"] == "unavailable"
        assert (refused_readiness["verdict"], refused_readiness["decision_id"]) == (None, None)
        assert (refused_readiness["decided_at"], refused_readiness["reasons"]) == (None, [])

        # Every read above left the lead's decision as it was recorded.
        after, after_evidence = decision_everywhere("GO", decision["decision_id"], EXIT_GO)
        assert after == standing and after_evidence == observed
    finally:
        for profile in ("lead", "outsider"):
            config.delete_profile(profile)
