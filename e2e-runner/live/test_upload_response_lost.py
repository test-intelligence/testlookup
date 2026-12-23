"""An upload whose answer never reached the CI job is found again under the same key."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import time

import pytest

from conftest import connecting_transport
from test_cli_uploads import (  # noqa: F401 - run_upload is a fixture
    CHAIN_CASES,
    CHAIN_COMMIT,
    CHAIN_SUITE,
    UPLOAD_KEY_SCOPES,
    cli_with_project_key,
    produce,
    run_upload,
)
from test_release_decisions import create_release, evaluate, response

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lost_response import LostResponse  # noqa: E402 - the runner folder is not a package

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]

# What the CLI says when it cannot tell whether its upload was accepted, as its
# error stream reads without white space (the CLI wraps a long line).
UNCERTAIN = "Uploadoutcomemaybeuncertain"
RETRY_WITH = "--idempotency-key"
# The CLI's exit codes for "something went wrong" and "this key is not accepted".
EXIT_ERROR, EXIT_AUTH = 1, 3


def named(receipt):
    """What must not change about a receipt from its acceptance to its end, but its state."""
    return receipt["task_id"], receipt["run_id"], receipt["accepted_at"]


def test_a_lost_upload_response_is_found_again_under_the_same_key(
    project, role_client, run_upload, tmp_path,  # noqa: F811
):
    """The CI job never sees the answer to an accepted upload, and its key is then replaced.

    Kept apart, as five facts: what the producer exited with, what the job that
    lost the answer exited with, what the receipt said throughout, what the
    stored run counts, and what a person decided for the release.
    """
    from worker_barrier import WorkerBarrier

    barrier = WorkerBarrier.from_environment()
    if barrier is None:
        pytest.fail("BLOCKED: the orchestrator's worker barrier is unavailable", pytrace=False)
    owner, project_id, name = project
    api = os.environ["TL_API"]
    jenkins = {
        "JENKINS_URL": "https://jenkins.example.test/",
        "BUILD_URL": f"https://jenkins.example.test/job/pilot/{name}/",
        "GIT_URL": "https://git.example.test/pilot/checkout.git",
    }

    # Fact one, the producer: one of its five tests fails, and its exit code says so.
    report, producer_exit, counted = produce(tmp_path, "lost", failing=CHAIN_CASES[-1])
    assert (producer_exit, counted) == (1, (len(CHAIN_CASES), len(CHAIN_CASES) - 1, 1))

    release = create_release(owner, project_id, name)
    idempotency_key = f"jenkins:{project_id}:{name}"
    arguments = [
        str(report), "--project", project_id, "--build", name, "--release", name,
        "--commit", CHAIN_COMMIT, "--environment", "ci",
        "--executed-at", (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
        "--format", "junit", "--no-ai", "--no-commit-range", "--no-run-context",
        "--wait", "--wait-timeout", "90", "--profile", name, "--output", "json",
        "--idempotency-key", idempotency_key,
    ]

    # The acknowledged hold freezes this run's ingestion worker, so an accepted
    # upload cannot leave ``pending`` until the acknowledged release.
    barrier.hold()
    try:
        # The forwarder sends the upload on and loses the API's answer to it.
        with LostResponse(api, transport=connecting_transport()) as wire:
            lost_exit, printed, said = run_upload(
                arguments, url=wire.url, outcome=True,
                # The forwarder is on this machine: no proxy stands between it and the job.
                ci_environment={**jenkins, "NO_PROXY": "127.0.0.1"},
            )
            lost, failures = list(wire.lost), list(wire.failures)
        assert failures == [], failures
        assert [(answer.method, answer.path) for answer in lost] == [("POST", "/api/v1/ingest/file")], (
            [(answer.method, answer.path, answer.status) for answer in lost]
        )
        task_id, run_id = lost[0].receipt()
        assert lost[0].status in (202, 503) and task_id and run_id

        # Fact two, the job: it cannot tell, exits nonzero, prints no receipt
        # and names the key to come back with.
        assert lost_exit == EXIT_ERROR, f"the upload with a lost answer exited {lost_exit}"
        # Judged here and asserted as plain facts: what the CLI printed stays out of the run's report.
        uncertain, names_key, silent = (
            UNCERTAIN in said, RETRY_WITH + idempotency_key in said, printed.strip() == b"",
        )
        assert uncertain, "the CLI did not say the outcome may be uncertain"
        assert names_key, "the CLI did not name its key"
        assert silent, "the CLI printed a result for an upload it could not confirm"

        # Fact three, the receipt: it exists and is pending, though the job never saw it.
        receipt_path = f"ingest/uploads/{task_id}"
        pending = response(owner, "GET", receipt_path)
        assert (pending["task_id"], pending["run_id"], pending["state"]) == (task_id, run_id, "pending")

        # The job's key is revoked before anyone comes back. It can no longer
        # upload under the same key, and the receipt is what it was.
        run_upload.revoke()
        refused_exit, printed, said = run_upload(arguments, ci_environment=jenkins, outcome=True)
        assert refused_exit == EXIT_AUTH, f"the revoked key's upload exited {refused_exit}"
        refused_plainly = printed.strip() == b"" and UNCERTAIN not in said
        assert refused_plainly, "a refused key must not read as an upload whose outcome is unknown"
        still = response(owner, "GET", receipt_path)
        assert (named(still), still["state"]) == (named(pending), "pending")
    finally:
        barrier.release()

    # A replacement key of the same account runs the same command with the same
    # idempotency key, as the CLI said. A connection that cannot be opened sent
    # nothing, so the job may simply run it again.
    replacement = contextmanager(cli_with_project_key)(
        project, role_client, tmp_path, UPLOAD_KEY_SCOPES, "-replacement",
    )
    with replacement as rerun:
        deadline = time.monotonic() + 120
        while True:
            again_exit, printed, said = rerun(arguments, ci_environment=jenkins, outcome=True)
            if again_exit == 0:
                break
            unreached = again_exit == EXIT_ERROR and UNCERTAIN in said
            assert unreached, f"the repeated upload exited {again_exit}"
            assert time.monotonic() < deadline, "the repeated upload never reached the API"
            time.sleep(2)
        found = json.loads(printed)
        assert (found["task_id"], found["run_id"], found["state"]) == (task_id, run_id, "succeeded")

        # Different content under that key is refused, and stores nothing.
        other_report, _, _ = produce(tmp_path, "other")
        rerun([str(other_report), *arguments[1:]], ci_environment=jenkins, conflict=True)

    settled = response(owner, "GET", receipt_path)
    assert (settled["task_id"], settled["run_id"], settled["state"]) == (task_id, run_id, "succeeded")
    assert named(settled) == named(pending)

    # Fact four, the counts: one run, holding the report's own numbers and the job's context.
    runs = response(owner, "GET", "runs", params={"project_id": project_id})["items"]
    assert [row["id"] for row in runs] == [run_id]
    run = response(owner, "GET", f"runs/{run_id}")
    assert (run["total_tests"], run["passed_tests"], run["failed_tests"]) == counted
    assert (run["build_number"], run["commit_hash"], run["environment"], run["ci_provider"]) == (
        name, CHAIN_COMMIT, "ci", "jenkins",
    )
    assert run["ci_run_url"] == jenkins["BUILD_URL"]

    # Fact five, the release: a person records it, and it follows the stored run alone.
    decision = evaluate(owner, release, "NO_GO")
    evidence = response(
        owner, "GET", f"releases/{release['id']}/gate/evidence",
        params={
            "project_id": project_id, "commit": CHAIN_COMMIT, "environment": "ci",
            "suite": [CHAIN_SUITE], "max_age_hours": 24,
        },
    )
    assert (evidence["status"], evidence["matching_run_ids"]) == ("observed_match", [run_id])
    assert (evidence["decision"]["id"], evidence["decision"]["verdict"]) == (
        decision["decision_id"], "NO_GO",
    )
    assert evidence["suites"][0]["observations"] == counted[0]

    # Each fact stands on its own: a producer that failed, a job that could not
    # tell, an upload that succeeded once, and a release decided on what was stored.
    assert (producer_exit, lost_exit, again_exit, settled["state"], evidence["decision"]["verdict"]) == (
        1, 1, 0, "succeeded", "NO_GO",
    )
