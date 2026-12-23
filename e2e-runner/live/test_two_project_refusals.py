"""Two projects holding the same names: each pilot workflow answers a member in their own project only."""

from datetime import datetime, timedelta, timezone

import pytest
from test_cli_uploads import (  # noqa: F401 - run_upload is a fixture
    CHAIN_CASES,
    CHAIN_COMMIT,
    CHAIN_SUITE,
    produce,
    run_upload,
)
from test_integrated_journeys import account, data, fixture_label, upload
from test_release_decisions import create_release, evaluate, response

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]

CASES = "test-management/cases"


def test_a_member_of_one_project_is_answered_there_and_refused_in_its_namesake(
    project, second_project, role_client, run_upload, tmp_path,  # noqa: F811
):
    """One QA engineer, a member of the first project only; every name below exists in both.

    For each of the three workflows: the member's own project answers (the
    positive case), the same name in the other project is refused, and what
    the other project stores is what it was (read by its lead before and after).
    """
    lead, first_id, name = project
    _, second_id, _ = second_project
    engineer, person = account(project, role_client, "QA_ENGINEER")
    label = fixture_label(project)
    admin, _ = role_client("ADMIN")
    members = {row["user_id"] for row in data(admin.get(f"projects/{second_id}/members"))}
    assert person["id"] not in members, "the engineer must be outside the second project"

    # Workflow one, failure triage: a failed test of the same name in each project.
    first_run, first_rows = upload(project, label)
    second_run, second_rows = upload(second_project, label)
    failed = label + "_failure_a"
    assert first_run != second_run and first_rows[failed]["id"] != second_rows[failed]["id"]
    own_evidence = data(engineer.get(f"analyze/{first_rows[failed]['id']}/triage-evidence"))
    assert (own_evidence["run_id"], own_evidence["test_case_id"]) == (first_run, first_rows[failed]["id"])
    refusal = data(engineer.get(f"analyze/{second_rows[failed]['id']}/triage-evidence"), 403)
    assert "sources" not in refusal and "run_id" not in refusal
    # A run of a project the reader is outside of is not said to exist.
    data(engineer.get(f"runs/{second_run}"), 404)
    assert data(engineer.get(f"runs/{first_run}"))["project_id"] == first_id

    # Workflow two, requirement to reviewed test: a case of the same title,
    # linked to the same requirement key, waiting for review in each project.
    requirement = ("two-" + label[-12:]).upper()
    waiting = {}
    for owned in (first_id, second_id):
        data(lead.put("projects/" + owned, json={"require_case_review": True}))
        case = data(lead.post(CASES, json={"project_id": owned, "title": label}), 201)
        path = f"{CASES}/{case['id']}"
        data(lead.post(path + "/requirements", json={"requirement_key": requirement, "link_type": "verifies"}), 201)
        asked = data(lead.post(path + "/transition", json={"action": "request_review", "expected_version": 1}))
        assert (asked["status"], asked["version"]) == ("review_requested", 2)
        waiting[owned] = path
    other_case = data(lead.get(waiting[second_id]))
    other_history = data(lead.get(waiting[second_id] + "/history"))

    # The member reviews the case of their own project.
    listed = data(engineer.get(CASES, params={"project_id": first_id, "search": label}))
    assert [row["id"] for row in listed["items"]] == [waiting[first_id].rsplit("/", 1)[1]]
    claimed = data(engineer.post(waiting[first_id] + "/transition", json={"action": "claim_review", "expected_version": 2}))
    assert (claimed["status"], claimed["reviewer_id"]) == ("under_review", person["id"])
    approved = data(engineer.post(waiting[first_id] + "/transition", json={"action": "approve", "expected_version": 3}))
    assert approved["status"] == "approved"
    # Its namesake is refused whole: the reads, the list, the link and the review.
    for answer in (
        engineer.get(waiting[second_id]),
        engineer.get(waiting[second_id] + "/history"),
        engineer.get(waiting[second_id] + "/allowed-transitions"),
        engineer.get(waiting[second_id] + "/requirements"),
        engineer.get(CASES, params={"project_id": second_id, "search": label}),
        engineer.post(waiting[second_id] + "/requirements", json={"requirement_key": requirement + "-X", "link_type": "verifies"}),
        engineer.post(waiting[second_id] + "/transition", json={"action": "claim_review", "expected_version": 2}),
    ):
        refusal = data(answer, 403)
        assert "title" not in refusal and "items" not in refusal
    assert data(lead.get(waiting[second_id])) == other_case
    assert data(lead.get(waiting[second_id] + "/history")) == other_history
    assert (other_case["status"], other_case["version"], other_case["reviewer_id"]) == ("review_requested", 2, None)

    # Workflow three, Jenkins upload to advisory release evidence: a release of
    # the same name in each project, and one report from the first project's job.
    releases = {owned: create_release(lead, owned, label) for owned in (first_id, second_id)}
    report, producer_exit, counted = produce(tmp_path, "namesake", failing=CHAIN_CASES[-1])
    assert (producer_exit, counted) == (1, (len(CHAIN_CASES), len(CHAIN_CASES) - 1, 1))
    jenkins = {
        "JENKINS_URL": "https://jenkins.example.test/",
        "BUILD_URL": f"https://jenkins.example.test/job/pilot/{name}/",
        "GIT_URL": "https://git.example.test/pilot/checkout.git",
    }

    def arguments(owned):
        return [
            str(report), "--project", owned, "--build", label, "--release", label,
            "--commit", CHAIN_COMMIT, "--environment", "ci",
            "--executed-at", (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
            "--format", "junit", "--no-ai", "--no-commit-range", "--no-run-context",
            "--wait", "--wait-timeout", "90", "--profile", name, "--output", "json",
        ]

    def evidence(client, owned, code=200):
        return response(
            client, "GET", f"releases/{releases[owned]['id']}/gate/evidence", code,
            params={
                "project_id": owned, "commit": CHAIN_COMMIT, "environment": "ci",
                "suite": [CHAIN_SUITE], "max_age_hours": 24,
            },
        )

    def runs(owned):
        return [row["id"] for row in data(lead.get("runs", params={"project_id": owned}))["items"]]

    assert (runs(first_id), runs(second_id)) == ([first_run], [second_run])
    # The job's key belongs to the first project. The same command aimed at the
    # namesake is refused, and stores nothing there.
    run_upload(arguments(second_id), ci_environment=jenkins, exit_code=4, refusal="Permission denied")
    assert (runs(first_id), runs(second_id)) == ([first_run], [second_run])
    receipt = run_upload(arguments(first_id), ci_environment=jenkins)
    assert receipt["state"] == "succeeded"
    assert (sorted(runs(first_id)), runs(second_id)) == (sorted([first_run, receipt["run_id"]]), [second_run])
    stored = data(lead.get(f"runs/{receipt['run_id']}"))
    assert (stored["project_id"], stored["total_tests"], stored["passed_tests"], stored["failed_tests"]) == (
        first_id, *counted,
    )

    # The lead decides the first project's release. Its namesake was never
    # evaluated, and holds no build of that commit.
    decision = evaluate(lead, releases[first_id], "NO_GO")
    own = evidence(engineer, first_id)
    assert (own["status"], own["matching_run_ids"]) == ("observed_match", [receipt["run_id"]])
    assert (own["decision"]["id"], own["decision"]["verdict"]) == (decision["decision_id"], "NO_GO")
    assert own == evidence(lead, first_id)
    other = evidence(lead, second_id)
    assert (other["status"], other["decision"], other["matching_run_ids"]) == ("never_evaluated", None, [])
    # The member is refused the namesake's evidence and its standing verdict.
    refusal = evidence(engineer, second_id, 403)
    assert "matching_run_ids" not in refusal and "decision" not in refusal
    response(engineer, "GET", f"releases/{releases[second_id]['id']}/gate", 403)
    assert evidence(lead, second_id) == other
    assert evidence(engineer, first_id) == own
