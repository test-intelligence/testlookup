"""Release evidence counts, followed from the report file to the stored rows and the decision."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import time
import xml.etree.ElementTree as ET

import pytest
from test_release_decisions import create_release, evaluate, response

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]

COMMIT = "5e14" * 10
OTHER_COMMIT = "0b5e" * 10
COUNTS = ("observations", "skipped", "repeated_observations")
# One build's report: a suite that ran, one that ran in part and one that was only skipped.
BUILD = {
    "checkout": {f"checkout_{index}": "PASSED" for index in range(5)},
    "payment": {"payment_0": "PASSED", "payment_1": "PASSED", "payment_2": "SKIPPED"},
    "refund": {"refund_0": "SKIPPED", "refund_1": "SKIPPED"},
}
NAMED = [*BUILD, "returns"]


def junit(suites):
    """A JUnit report of ``suites`` ({suite: {test: state}}), and its own per-suite counts.

    The counts are read back from the report's bytes, not from the mapping that built it.
    """
    root = ET.Element("testsuites")
    for suite, tests in suites.items():
        element = ET.SubElement(root, "testsuite", name=suite, tests=str(len(tests)))
        for name, state in tests.items():
            # The class is the suite's own, so no two suites share a test identity.
            case = ET.SubElement(
                element, "testcase", name=name, classname=f"Evidence.{suite}", time="0.01",
            )
            if state == "SKIPPED":
                ET.SubElement(case, "skipped", message="not run in this build")
    report = ET.tostring(root)
    counted = {
        element.get("name"): {
            "observations": len(element.findall("testcase")),
            "skipped": sum(case.find("skipped") is not None for case in element.findall("testcase")),
        }
        for element in ET.fromstring(report).findall("testsuite")
    }
    return report, counted


def send(client, project_id, build, suites, **fields):
    """Upload one report, wait for its ingestion and return (run id, the report's own counts)."""
    report, counted = junit(suites)
    receipt = response(
        client, "POST", "ingest/file", 202,
        data={"project_id": project_id, "build_number": build, "format": "junit", "run_ai": "false", **fields},
        files={"file": ("evidence.xml", report, "application/xml")},
    )
    deadline = time.monotonic() + 90
    while True:
        task = response(client, "GET", "ingest/uploads/" + receipt["task_id"])
        if task["state"] == "succeeded":
            break
        assert task["state"] != "failed" and time.monotonic() < deadline, f"Ingestion {task['state']}"
        time.sleep(0.4)
    return receipt["run_id"], counted


def stored(client, run_ids):
    """Per suite, the persisted results of ``run_ids``, counted from the runs' own test lists."""
    observations, skipped, tests = Counter(), Counter(), {}
    for run_id in run_ids:
        for row in response(client, "GET", f"runs/{run_id}/tests")["items"]:
            suite = row["suite_name"]
            observations[suite] += 1
            skipped[suite] += row["status"] == "SKIPPED"
            tests.setdefault(suite, set()).add(row["test_name"])
    return {
        suite: {
            "observations": observations[suite], "skipped": skipped[suite],
            "repeated_observations": observations[suite] - len(tests[suite]),
        }
        for suite in observations
    }


def counted(evidence):
    """The evidence read's counts for every suite it found results for."""
    return {
        suite["suite"]: {key: suite[key] for key in COUNTS}
        for suite in evidence["suites"]
        if suite["observations"] is not None
    }


def test_release_evidence_counts_follow_the_report_the_rows_and_the_decision(project):
    lead, project_id, name = project
    release = create_release(lead, project_id, name)
    route = f"releases/{release['id']}/gate/evidence"
    scope = {
        "project_id": project_id, "commit": COMMIT, "environment": "ci",
        "suite": NAMED, "max_age_hours": 24,
    }
    build = {
        "release_name": name, "commit_hash": COMMIT, "environment": "ci",
        "executed_at": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
    }

    # One build: the read's counts are the report's, the stored rows' and the decision's.
    first, reported = send(lead, project_id, name + "-build", BUILD, **build)
    assert reported == {
        "checkout": {"observations": 5, "skipped": 0},
        "payment": {"observations": 3, "skipped": 1},
        "refund": {"observations": 2, "skipped": 2},
    }
    run = response(lead, "GET", f"runs/{first}")
    assert run["total_tests"] == sum(suite["observations"] for suite in reported.values()) == 10
    decision = evaluate(lead, release, "GO")
    card = decision["scorecard"]
    evidence = response(lead, "GET", route, params=scope)
    assert evidence["matching_run_ids"] == [first]
    assert evidence["decision"]["id"] == decision["decision_id"]
    assert [(suite["suite"], suite["status"]) for suite in evidence["suites"]] == [
        ("checkout", "observed"),
        ("payment", "observed"),
        ("refund", "skipped_or_quarantined"),
        ("returns", "missing"),
    ]
    # A suite nobody uploaded has no counts. It is not reported as zero results.
    assert evidence["suites"][3]["observations"] is None
    assert (evidence["status"], evidence["issues"]) == ("review_required", ["required_suites_unproven"])
    assert counted(evidence) == {
        suite: {**counts, "repeated_observations": 0} for suite, counts in reported.items()
    }
    assert counted(evidence) == stored(lead, [first])
    totals = {key: sum(suite[key] for suite in counted(evidence).values()) for key in COUNTS}
    assert (card["run_count"], card["denominator"]) == (1, totals["observations"])
    assert card["status_counts"]["SKIPPED"] == totals["skipped"] == 3
    assert card["evidence_count"] == totals["observations"] - totals["skipped"] == 7
    assert evidence["decision"]["evidence_count"] == card["evidence_count"]

    # The same build is uploaded again. Every result is counted and the repeat is said.
    second, _ = send(lead, project_id, name + "-rerun", BUILD, **{
        **build, "executed_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
    })
    assert second != first
    again = evaluate(lead, release, "GO")
    repeated = response(lead, "GET", route, params=scope)
    assert sorted(repeated["matching_run_ids"]) == sorted([first, second])
    assert repeated["decision"]["id"] == again["decision_id"] != decision["decision_id"]
    assert "repeated_suite_observations" in repeated["issues"]
    assert counted(repeated) == stored(lead, [first, second]) == {
        "checkout": {"observations": 10, "skipped": 0, "repeated_observations": 5},
        "payment": {"observations": 6, "skipped": 2, "repeated_observations": 3},
        "refund": {"observations": 4, "skipped": 4, "repeated_observations": 2},
    }
    # The decision counts each test once: the read's results, less the repeats.
    assert again["scorecard"]["run_count"] == 2
    assert again["scorecard"]["denominator"] == sum(
        suite["observations"] - suite["repeated_observations"] for suite in counted(repeated).values()
    ) == 10

    # Another commit's run joins the release. It adds nothing to this build's counts.
    other, other_reported = send(
        lead, project_id, name + "-other",
        {"checkout": {f"checkout_{index}": "PASSED" for index in range(4)}},
        **{**build, "commit_hash": OTHER_COMMIT},
    )
    mixed_decision = evaluate(lead, release, "GO")
    assert mixed_decision["scorecard"]["run_count"] == 3
    mixed = response(lead, "GET", route, params=scope)
    assert sorted(mixed["matching_run_ids"]) == sorted([first, second])
    assert {"commit_mismatch", "mixed_scope"} <= set(mixed["issues"])
    assert counted(mixed) == counted(repeated)
    theirs = response(lead, "GET", route, params={**scope, "commit": OTHER_COMMIT})
    assert theirs["matching_run_ids"] == [other]
    assert counted(theirs) == stored(lead, [other]) == {
        "checkout": {**other_reported["checkout"], "repeated_observations": 0},
    }
    assert counted(theirs)["checkout"]["observations"] == 4

    # Reading decided nothing: the release stands on the lead's last decision.
    standing = response(lead, "GET", f"releases/{release['id']}/gate")
    assert (standing["decision_id"], standing["verdict"]) == (mixed_decision["decision_id"], "GO")
    assert response(lead, "GET", route, params=scope) == mixed
