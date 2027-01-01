"""One run, asked for by four callers through the API, the CLI and the MCP server.

The callers are a QA engineer of the project on a session, a person outside
the project on a session, that engineer's pipeline key and an AI agent the
engineer sponsors. The key and the agent's key are bound to the project and
hold the same two scopes, so where their answers differ the agent's own rules
decide. Agents are off on a new deployment; the journey switches them on for
its own steps and puts the switch back.
"""

import asyncio
import json
import os
import uuid

import httpx
import pytest
from conftest import API_KEY_INACTIVE, connecting_transport
from mcp import ClientSession
from mcp.client.sse import sse_client
from test_integrated_journeys import account
from test_release_decisions import NAMES, response, upload
from typer.testing import CliRunner
from testlookup_cli import config
from testlookup_cli.app import app

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]

FLAG = "feature-flags/agent_principals"
SCOPES = ["project:read", "stream:write"]
STATES = ["FAILED", "PASSED", "PASSED", "PASSED", "PASSED"]
# The CLI's documented exit codes: done, not signed in, and nothing there for this caller.
EXIT_OK, EXIT_AUTH, EXIT_NOT_FOUND = 0, 3, 5
# The streaming service refuses this run name in its first line, after the key was accepted.
NOT_A_RUN = {
    "run_id": "nightly\t42",
    "events": [{"event_type": "test_result", "test_name": "total", "status": "PASSED"}],
}
ACCEPTED_THEN_INVALID = (422, "invalid run_id")
UPLOAD_ROLE = "This needs the QA Engineer role or higher to submit test results. Ask an administrator to change your role."
NO_INGEST_GRANT = (
    "This needs the 'run.ingest' permission in this project (ingest, upload or stream test results), "
    "which your role does not include. Roles that include it: QA Engineer, QA Lead, Admin, Developer."
)
SCOPE_NEEDS_GRANT = "The stream:write scope requires run.ingest in this project"
AGENTS_OFF = "Agent credential is not valid"


def answer(client, method, path, **kwargs):
    """The status of one request, and the reason it gave when it refused."""
    result = client.request(method, path, **kwargs)
    body = result.json() if result.content else None
    return result.status_code, body.get("detail") if isinstance(body, dict) else None


async def mcp_tests(authorization, run_id):
    """What the MCP server's test list answers one signed-in person: whether it failed, and its text."""
    async with sse_client(os.environ["TL_MCP"] + "/sse", headers={"Authorization": authorization}) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            listed = await session.call_tool("list_test_cases", {"run_id": run_id})
            return listed.is_error, "\n".join(item.text for item in listed.content if item.type == "text")


def mcp_door(headers):
    """The status the MCP server's network door gives a caller, before any tool is reached."""
    with httpx.stream("GET", os.environ["TL_MCP"] + "/sse", headers=headers, timeout=30) as opened:
        return opened.status_code


def test_a_pipeline_key_and_an_agent_key_are_admitted_where_their_rules_say(
    project, role_client, tmp_path, monkeypatch,
):
    lead, project_id, name = project
    admin, administrator = role_client("ADMIN")
    outsider, _ = role_client("VIEWER")
    engineer, person = account(project, role_client, "QA_ENGINEER")
    run_id, cases = upload(lead, project_id, "callers-" + uuid.uuid4().hex[:8], STATES)
    tests = f"runs/{run_id}/tests"
    evidence = f"analyze/{cases[NAMES[0]]['id']}/triage-evidence"
    empty_upload = {
        "data": {"project_id": project_id, "build_number": "callers-empty", "format": "junit"},
        "files": {"file": ("results.xml", b"", "application/xml")},
    }

    def runs_stored():
        return [row["id"] for row in response(lead, "GET", "runs", params={"project_id": project_id})["items"]]

    def with_key(raw):
        return httpx.Client(
            base_url=os.environ["TL_API"] + "/api/v1/", timeout=30, transport=connecting_transport(),
            headers={"X-API-Key": raw},
        )

    profiles = tmp_path / "profiles"
    monkeypatch.setattr(config, "CONFIG_DIR", profiles)
    monkeypatch.setattr(config, "PROFILES_FILE", profiles / "profiles.json")

    def cli(profile):
        """The CLI's exit code for the run's tests, and the names it printed."""
        result = CliRunner().invoke(app, ["tests", "list", run_id, "--profile", profile, "--output", "json"])
        printed = json.loads(result.stdout) if result.exit_code == EXIT_OK else []
        return result.exit_code, sorted(row["test_name"] for row in printed)

    def mcp(client):
        return asyncio.run(asyncio.wait_for(mcp_tests(client.headers["Authorization"], run_id), timeout=60))

    for profile, client in (("engineer", engineer), ("outsider", outsider)):
        config.save_profile(profile, {
            "url": os.environ["TL_API"], "auth_type": "jwt",
            "access_token": client.headers["Authorization"].split(" ", 1)[1],
        })

    # ── two people on a session: a member reads through all three, an outsider through none ──
    assert answer(engineer, "GET", tests)[0] == 200
    assert cli("engineer") == (EXIT_OK, sorted(NAMES))
    failed, text = mcp(engineer)
    assert not failed and all(case in text for case in NAMES), "MCP did not list the run for its engineer"
    assert answer(engineer, "GET", evidence)[0] == 200

    assert answer(outsider, "GET", tests) == (404, "Test run not found")
    assert cli("outsider") == (EXIT_NOT_FOUND, [])
    failed, text = mcp(outsider)
    assert failed and "HTTP 404" in text and not any(case in text for case in NAMES)
    assert answer(outsider, "GET", evidence)[0] == 403
    # A session is not a pipeline credential: streaming takes a key and nothing else.
    assert answer(engineer, "POST", "stream/ingest", json=NOT_A_RUN) == (
        401, "Streaming requires an X-API-Key header",
    )

    flag_before = admin.get(FLAG)
    assert flag_before.status_code in (200, 404), f"Read the agent switch: HTTP {flag_before.status_code}"
    was_there = flag_before.status_code == 200
    restore = {
        key: flag_before.json()[key]
        for key in ("enabled_global", "enabled_projects", "enabled_roles", "rollout_percent")
    } if was_there else None

    def switch_agents(enabled):
        settings = {"enabled_global": enabled, "enabled_projects": None, "enabled_roles": None, "rollout_percent": 100}
        if admin.get(FLAG).status_code == 404:
            response(admin, "POST", "feature-flags", 201, json={
                "key": "agent_principals", "description": "AI agents as governed principals", **settings,
                "reason": "Release journey: callers of the pilot routes",
            })
        else:
            response(admin, "PATCH", FLAG, json={**settings, "reason": "Release journey: callers of the pilot routes"})

    key = response(admin, "POST", "keys", 201, json={
        "name": name + "-pipeline", "project_id": project_id, "target_user_id": person["id"],
        "expires_days": 1, "scopes": SCOPES,
    })
    agent_id = None
    try:
        with with_key(key["raw_key"]) as pipeline:
            config.save_profile("pipeline", {
                "url": os.environ["TL_API"], "auth_type": "api_key", "api_key": key["raw_key"],
            })

            # ── the engineer's pipeline key: the API and the CLI take it, the MCP server does not ──
            assert answer(pipeline, "GET", tests)[0] == 200
            assert cli("pipeline") == (EXIT_OK, sorted(NAMES))
            assert answer(pipeline, "GET", evidence)[0] == 200
            assert answer(pipeline, "POST", "stream/ingest", json=NOT_A_RUN) == ACCEPTED_THEN_INVALID
            assert answer(pipeline, "POST", "ingest/file", **empty_upload) == (400, "Uploaded file is empty")
            assert mcp_door({"X-API-Key": key["raw_key"]}) == 401
            assert mcp_door({"Authorization": "Bearer " + key["raw_key"]}) == 401

            # ── an AI agent with the same binding and scopes ──
            switch_agents(True)
            agent = response(admin, "POST", "agent-principals", 201, json={
                "name": name[:60] + "-agent", "purpose": "Release journey: callers of the pilot routes",
                "sponsor_user_id": person["id"], "project_ids": [project_id], "permissions": [],
            })
            agent_id = agent["id"]
            agent_route = f"agent-principals/{agent_id}"
            assert (agent["sponsor_user_id"], agent["is_active"]) == (person["id"], True)

            def grants(record):
                return [(row["project_id"], row["permissions"]) for row in record["projects"]]

            assert grants(agent) == [(project_id, [])]
            # An agent that only reads cannot be handed a streaming key.
            no_key = response(admin, "POST", agent_route + "/keys", 422, json={"project_id": project_id, "scopes": SCOPES})
            assert no_key["detail"] == SCOPE_NEEDS_GRANT
            assert grants(response(admin, "PATCH", agent_route, json={"permissions": ["run.ingest"]})) == [
                (project_id, ["run.ingest"]),
            ]
            minted = response(admin, "POST", agent_route + "/keys", 201, json={
                "project_id": project_id, "scopes": SCOPES,
            })
            config.save_profile("agent", {
                "url": os.environ["TL_API"], "auth_type": "api_key", "api_key": minted["raw_key"],
            })
            with with_key(minted["raw_key"]) as agent_key:
                # It reads what a viewer of the project reads, through the API and the CLI.
                assert answer(agent_key, "GET", tests)[0] == 200
                assert cli("agent") == (EXIT_OK, sorted(NAMES))
                # Triage evidence needs a QA engineer, and the agent's sponsor being one does not count.
                assert answer(agent_key, "GET", evidence) == (403, "This needs the QA Engineer role or higher. Ask an administrator to change your role.")
                # The grant opens streaming and not the upload next to it.
                assert answer(agent_key, "POST", "stream/ingest", json=NOT_A_RUN) == ACCEPTED_THEN_INVALID
                assert answer(agent_key, "POST", "ingest/file", **empty_upload) == (403, UPLOAD_ROLE)
                # The grant is asked on every request: taken away, the same key reads on and streams no more.
                assert grants(response(admin, "PATCH", agent_route, json={"permissions": []})) == [(project_id, [])]
                assert answer(agent_key, "POST", "stream/ingest", json=NOT_A_RUN) == (403, NO_INGEST_GRANT)
                assert answer(agent_key, "GET", tests)[0] == 200
                response(admin, "PATCH", agent_route, json={"permissions": ["run.ingest"]})
                assert answer(agent_key, "POST", "stream/ingest", json=NOT_A_RUN) == ACCEPTED_THEN_INVALID
                assert mcp_door({"X-API-Key": minted["raw_key"]}) == 401
                assert mcp_door({"Authorization": "Bearer " + minted["raw_key"]}) == 401
                used = response(admin, "GET", agent_route)
                assert (used["active_key_count"], used["last_used_at"] is not None) == (1, True)

                # ── agents switched off: the agent's key stops everywhere, the person's key does not ──
                switch_agents(False)
                assert answer(agent_key, "GET", tests) == (401, AGENTS_OFF)
                assert answer(agent_key, "POST", "stream/ingest", json=NOT_A_RUN) == (401, AGENTS_OFF)
                assert cli("agent") == (EXIT_AUTH, [])
                assert answer(pipeline, "GET", tests)[0] == 200
                assert cli("pipeline") == (EXIT_OK, sorted(NAMES))

                # ── switched on again and revoked: the record says so, and the key is dead ──
                switch_agents(True)
                assert answer(agent_key, "GET", tests)[0] == 200
                response(admin, "POST", agent_route + "/revoke", json={"reason": "Release journey finished"})
                revoked = response(admin, "GET", agent_route)
                assert (revoked["is_active"], revoked["active_key_count"]) == (False, 0)
                assert answer(agent_key, "GET", tests) == (401, API_KEY_INACTIVE)
                assert answer(agent_key, "POST", "stream/ingest", json=NOT_A_RUN) == (401, API_KEY_INACTIVE)
                assert cli("agent") == (EXIT_AUTH, [])

            # The project's own ledger holds what was done to the agent, each step by the administrator.
            export = lead.get(f"projects/{project_id}/activity/export", params={"format": "ndjson"})
            assert export.status_code == 200, f"Read the project's activity: HTTP {export.status_code}"
            ledger = [json.loads(line) for line in export.text.splitlines() if line.strip()]
            about_agent = [row for row in ledger if row["entity_id"] == agent_id]
            assert sorted(row["event_type"] for row in about_agent) == [
                "agent.grants_changed", "agent.grants_changed", "agent.grants_changed",
                "agent.key_created", "agent.registered", "agent.revoked",
            ]
            assert {row["actor_type"] for row in about_agent} == {"user"}
            [actor] = {row["actor_name"] for row in about_agent}
            assert actor in (administrator.get("full_name"), administrator["username"]), (
                "The agent's ledger rows do not name the administrator who made them"
            )

            # No refusal and no accepted call above stored a run: the project holds the one upload.
            assert runs_stored() == [run_id]
    finally:
        if agent_id is not None and admin.get(FLAG).status_code == 200:
            # A step that failed above must not leave a working agent behind.
            switch_agents(True)
            admin.post(f"agent-principals/{agent_id}/revoke", json={"reason": "Release journey cleanup"})
        if was_there:
            response(admin, "PATCH", FLAG, json={**restore, "reason": "Restore the agent switch"})
        elif admin.get(FLAG).status_code == 200:
            response(admin, "DELETE", FLAG, 204)
        # The request is made first: an assert must not be the only thing that sends it.
        deletion = admin.delete("keys/" + key["id"])
        assert deletion.status_code == 204

    assert admin.get(FLAG).status_code == (200 if was_there else 404)
    # The deleted key is refused like any unknown one.
    with with_key(key["raw_key"]) as gone:
        assert answer(gone, "GET", tests)[0] == 401
