"""Disposable proof that a pause stops new work and leaves what is stored as it was.

One synthetic project holds, before the pause: a stored analysis with a
person's correction, a release with a recorded decision and its advisory
evidence, a run comparison, and a grounded Draft with its citation. The
pause is the pilot's two switches: grounded generation is switched off for
the project and the pipeline's key is revoked. The journey then reads every
stored record again as a project member and checks that each reads as it
did, that reading created nothing, that a person outside the project reads
none of them, and that a manual case still goes through review.
"""

import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

import httpx
import pytest

from conftest import API_KEY_INACTIVE, connecting_transport

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes_config import APP_SETTINGS  # the runner folder is not a package
from test_grounded_draft_inflight import CASES, FIXTURE_EMBEDDER, FLAG, STATEMENT, call, use_embedder
from test_integrated_journeys import account, data, fixture_label, receiver, upload  # noqa: F401 - receiver is a fixture
from test_release_decisions import NAMES, SUITE, create_release, response
from test_release_decisions import upload as release_upload

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]

COMMIT = "0fedcba987654321" * 2 + "0fedcba9"
# The pipeline's key uploads one report and reads that upload's run back.
PIPELINE_KEY_SCOPES = ["project:write", "project:read"]
PAUSED = "Knowledge RAG feature is not enabled"
# These two lists are stored without an order of their own.
UNORDERED = ("the Draft's citations", "the batch's coverage")


def test_stored_records_read_the_same_after_a_pause(project, role_client, receiver, source_synced):  # noqa: F811
    lead, pid, name = project
    engineer, person = account(project, role_client, "QA_ENGINEER")
    viewer, _ = account(project, role_client, "VIEWER")
    admin, _ = role_client("ADMIN")
    # A signed-in tester who was never added to this project.
    stranger, _ = role_client("TESTER")
    lead_user = data(lead.get("auth/me"))
    label = fixture_label(project)
    leaf = label + "_failure_a"
    call(lead, "PUT", f"projects/{pid}", json={"require_case_review": True})

    # Failure triage: an analysis a project hint classified (no model is
    # called for it), and a person's correction of that analysis.
    first_run, first_rows = upload(project, label, "one")
    second_run, second_rows = upload(project, label, "two")
    case, later_case = first_rows[leaf]["id"], second_rows[leaf]["id"]
    data(
        lead.post(
            f"projects/{pid}/classification-hints",
            json={"match_field": "test_name", "pattern": leaf, "category": "INFRASTRUCTURE"},
        ),
        201,
    )
    analysis = data(engineer.post("analyze", json={"test_case_id": case}))
    assert analysis["provenance"]["mode_used"] == "hint"
    correction = data(
        engineer.post(
            f"feedback/{analysis['analysis_id']}",
            json={"rating": "incorrect", "corrected_category": "TEST_DATA"},
        ),
        201,
    )["feedback_id"]
    compare = {"left": first_run, "right": second_run}

    # Release evidence: one release, one build uploaded for it by the
    # pipeline's own key, and the decision the lead recorded.
    release = create_release(lead, pid, name)
    key = data(
        admin.post(
            "keys",
            json={
                "name": name, "project_id": pid, "target_user_id": lead_user["id"],
                "expires_days": 1, "scopes": PIPELINE_KEY_SCOPES,
            },
        ),
        201,
    )
    key_path = "keys/" + key["id"]
    revoked = False
    pipeline = httpx.Client(base_url=lead.base_url, timeout=30, transport=connecting_transport())
    pipeline.headers["X-API-Key"] = key["raw_key"]
    scope = {
        "project_id": pid, "commit": COMMIT, "environment": "ci",
        "suite": [SUITE], "max_age_hours": 24,
    }
    gate_route = f"releases/{release['id']}/gate"

    flag = call(admin, "GET", FLAG)
    flag_before = {
        key_name: flag[key_name]
        for key_name in ("enabled_global", "enabled_projects", "enabled_roles", "rollout_percent")
    }
    assert flag_before["enabled_global"] is False

    def flag_enabled():
        return call(engineer, "GET", FLAG + "/status", params={"project_id": pid})["enabled"]

    def pause():
        call(admin, "PATCH", FLAG, json={**flag_before, "reason": "Restore scoped generation pause"})

    try:
        release_run, _ = release_upload(
            pipeline, pid, name + "-jenkins", ["PASSED"] * len(NAMES),
            release_name=name, commit_hash=COMMIT, environment="ci",
            jenkins_job=name, ci_provider="jenkins",
            executed_at=(datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
        )
        # Whatever the verdict is, it is recorded once, here.
        decision = response(lead, "POST", gate_route + "/evaluate", params={"record": "true"})
        assert decision["recorded"] is True and decision["decision_id"]

        # Generated Drafts: one requirement, indexed, and one Draft generated from it.
        receiver.post("/_release/semantic-index").raise_for_status()
        use_embedder(admin, FIXTURE_EMBEDDER)
        credentials = f"{APP_SETTINGS['JIRA_EMAIL']}:{APP_SETTINGS['JIRA_API_TOKEN']}"
        issue = receiver.post(
            "/rest/api/3/issue",
            headers={"Authorization": "Basic " + base64.b64encode(credentials.encode()).decode()},
            json={"fields": {
                "project": {"key": APP_SETTINGS["JIRA_DEFAULT_PROJECT_KEY"]},
                "issuetype": {"name": "Story"},
                "summary": f"Checkout total {name}",
                "description": {"type": "doc", "version": 1, "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": STATEMENT}]},
                ]},
            }},
        )
        assert issue.status_code == 201, issue.status_code
        issue_key = issue.json()["key"]
        call(admin, "PATCH", FLAG, json={
            "enabled_global": True,
            "enabled_projects": [pid],
            "enabled_roles": ["QA_ENGINEER"],
            "rollout_percent": 100,
            "reason": "Admit one scoped grounded generation",
        })
        assert flag_enabled()
        source_id = call(
            engineer, "POST", "knowledge-sources", 201, params={"project_id": pid},
            json={
                "source_type": "jira_issue",
                "title": f"Checkout requirement {name}",
                "canonical_url": f"https://{APP_SETTINGS['JIRA_DOMAIN']}/browse/{issue_key}",
                "external_id": issue_key,
            },
        )["id"]
        call(engineer, "POST", f"knowledge-sources/{source_id}/sync")
        source_synced(
            lambda: call(engineer, "GET", f"knowledge-sources/{source_id}"), "the requirement source",
        )
        request = {
            "project_id": pid,
            "prompt_text": "Verify the checkout total requirement.",
            "source_ids": [source_id],
            "persist": True,
        }
        generated = call(engineer, "POST", CASES + "/rag-generate", json=request, timeout=120)
        (draft,) = generated["created_ids"]
        assert {row["source_id"] for row in generated["citations"]} == {source_id}
        batch = f"test-management/batches/{generated['batch_id']}"

        # Every stored record, with the member who reads it.
        reads = {
            "the stored analysis": (engineer, f"analyze/{case}", None),
            "the triage evidence": (engineer, f"analyze/{later_case}/triage-evidence", None),
            "the release decision": (lead, gate_route, None),
            "the advisory evidence": (lead, gate_route + "/evidence", scope),
            "the run comparison": (engineer, "runs/compare/advisory", compare),
            "the run's tests": (engineer, f"runs/{release_run}/tests", None),
            "the Draft": (engineer, f"{CASES}/{draft}", None),
            "the Draft's citations": (engineer, f"{CASES}/{draft}/citations", None),
            "the Draft's history": (engineer, f"{CASES}/{draft}/history", None),
            "the generation batch": (engineer, batch, None),
            "the batch's coverage": (engineer, batch + "/coverage", None),
        }

        def read(what, client=None):
            reader, path, params = reads[what]
            answer = (client or reader).get(path, params=params)
            assert answer.status_code == 200, (
                f"{what}: HTTP {answer.status_code}, request {answer.headers.get('x-request-id')}"
            )
            body = answer.json()
            if what in UNORDERED:
                body = sorted(body, key=lambda row: json.dumps(row, sort_keys=True))
            return body

        def refused(what, client):
            """Someone who may not read it is told so, and given no part of the record."""
            _, path, params = reads[what]
            answer = client.get(path, params=params)
            assert answer.status_code in (403, 404), (
                f"{what}: HTTP {answer.status_code}, request {answer.headers.get('x-request-id')}"
            )
            assert set(answer.json()) == {"detail"}, (what, sorted(answer.json()))

        def stored_ids():
            """What exists: runs, cases, the analysis, its corrections and the decision."""
            evidence = read("the triage evidence")
            # The later run's failure was never analysed, and reading its evidence must not do so.
            data(engineer.get(f"analyze/{later_case}"), 404)
            return {
                "runs": sorted(run["id"] for run in data(lead.get("runs", params={"project_id": pid}))["items"]),
                "cases": sorted(row["id"] for row in call(engineer, "GET", CASES, params={"project_id": pid})["items"]),
                "analysis": read("the stored analysis")["analysis_id"],
                "corrections": [item["source_id"] for item in evidence["sources"] if item["kind"] == "human_correction"],
                "decision": read("the advisory evidence")["decision"]["id"],
            }

        before = {what: read(what) for what in reads}
        existing = stored_ids()
        assert existing["runs"] == sorted([first_run, second_run, release_run])
        assert existing["cases"] == [draft]
        assert (existing["analysis"], existing["corrections"], existing["decision"]) == (
            analysis["analysis_id"], [correction], decision["decision_id"],
        )
        assert before["the release decision"]["verdict"] == decision["verdict"]
        assert before["the advisory evidence"]["matching_run_ids"] == [release_run]
        assert {row["source_id"] for row in before["the Draft's citations"]} == {source_id}
        assert (before["the Draft"]["status"], before["the Draft"]["version"]) == ("draft", 1)

        # The pause: generation off for the project, the pipeline's key revoked.
        pause()
        assert not flag_enabled()
        # Each request that changes something is made first and judged afterwards.
        revocation = admin.delete(key_path)
        assert revocation.status_code == 204
        revoked = True
    finally:
        pause()
        # The disposable stack keeps the fixture embedder: its built-in one has
        # no model file there, so switching back could not finish.
        receiver.delete("/_release/semantic-index")
        if not revoked:
            pipeline.close()
            cleanup = admin.delete(key_path)
            assert cleanup.status_code in (204, 404)

    try:
        # New work is refused on both paths.
        halted = call(engineer, "POST", CASES + "/rag-generate", 503, json=request)
        assert PAUSED in halted["detail"]
        blocked = pipeline.post(
            "ingest/file",
            data={"project_id": pid, "build_number": name + "-paused", "format": "junit", "run_ai": "false"},
            files={"file": ("checkout.xml", b"<testsuite name='paused' tests='0'/>", "application/xml")},
        )
        assert (blocked.status_code, blocked.json()["detail"]) == (401, API_KEY_INACTIVE)
        assert pipeline.get(f"runs/{release_run}/tests").status_code == 401
    finally:
        pipeline.close()

    # Every stored record reads as it did, twice over, for the member who read it before.
    for what in reads:
        assert read(what) == before[what], what
        assert read(what) == before[what], what
    # A viewer of the project still reads the release and the Draft.
    assert read("the release decision", viewer)["decided_at"] == before["the release decision"]["decided_at"]
    assert read("the advisory evidence", viewer)["decision"]["id"] == decision["decision_id"]
    assert read("the Draft", viewer)["id"] == draft
    assert read("the Draft's citations", viewer) == before["the Draft's citations"]
    # A person outside the project reads none of them.
    for what in reads:
        refused(what, stranger)
    # Neither refusal stored anything, and reading created nothing: the same
    # runs, cases, analysis, correction and decision.
    assert stored_ids() == existing

    # A manual case written during the pause goes through the review lifecycle.
    manual = call(engineer, "POST", CASES, 201, json={"project_id": pid, "title": name})
    assert (manual["author_id"], manual["status"], manual["version"]) == (person["id"], "draft", 1)
    path = f"{CASES}/{manual['id']}"
    for version, (actor, action, state) in enumerate(
        (
            (engineer, "request_review", "review_requested"),
            (lead, "claim_review", "under_review"),
            (lead, "approve", "approved"),
        ),
        1,
    ):
        moved = call(actor, "POST", path + "/transition",
                     json={"action": action, "expected_version": version, "notes": name})
        assert (moved["status"], moved["version"]) == (state, version + 1)
    change = call(engineer, "GET", path + "/history")[0]
    assert (change["change_type"], change["changed_by_id"]) == ("approve", lead_user["id"])
    # The generated Draft was not touched by any of it, and generation is still paused.
    assert read("the Draft") == before["the Draft"]
    assert read("the Draft's citations") == before["the Draft's citations"]
    still = call(engineer, "POST", CASES + "/rag-generate", 503, json=request)
    assert PAUSED in still["detail"]
    assert stored_ids() == {**existing, "cases": sorted([draft, manual["id"]])}

    # Access is checked on every read. The same engineer, removed from the
    # project, reads none of the records; back in it, reads them again.
    members = f"projects/{pid}/members"
    removal = admin.delete(f"{members}/{person['id']}")
    assert removal.status_code == 204
    try:
        for what in reads:
            refused(what, engineer)
        assert read("the release decision") == before["the release decision"]
    finally:
        data(admin.post(members, json={"user_id": person["id"], "role": "QA_ENGINEER"}), 201)
    assert read("the triage evidence") == before["the triage evidence"]
