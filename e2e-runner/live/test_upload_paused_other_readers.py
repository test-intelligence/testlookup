"""Disposable proof that a paused upload belongs to its project, not to the key that sent it.

A project key sends one report while the run's ingestion worker is held, so
the receipt is genuinely pending. The key is then revoked. The journey reads
that receipt as two project members who did not send it, resumes it as one
of them, and replays the original request with a key issued afterwards. It
ends on one stored run for the build.
"""

from pathlib import Path
import sys
import time
import uuid

import httpx
import pytest

from conftest import API_KEY_INACTIVE, connecting_transport
from test_integrated_journeys import account, data

pytestmark = [pytest.mark.live, pytest.mark.ephemeral]
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SCOPES = ["project:write"]
UNCONFIRMED = "queue confirmation is unavailable"
CHANGED = "Idempotency-Key already identifies different upload content or metadata"
MOVING = {"pending", "parsing", "ingesting"}


def test_paused_upload_is_read_resumed_and_replayed_by_others(project, role_client):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from worker_barrier import WorkerBarrier

    barrier = WorkerBarrier.from_environment()
    if barrier is None:
        pytest.fail("BLOCKED: the orchestrator's worker barrier is unavailable", pytrace=False)
    owner, project_id, build = project
    admin, _ = role_client("ADMIN")
    engineer, _ = account(project, role_client, "QA_ENGINEER")
    viewer, _ = account(project, role_client, "VIEWER")
    # A signed-in tester who was never added to this project.
    stranger, _ = role_client("TESTER")
    sender = data(owner.get("auth/me"))["id"]
    live_keys = set()

    def issue(suffix):
        key = data(
            admin.post(
                "keys",
                json={
                    "name": f"{build}-{suffix}",
                    "project_id": project_id,
                    "target_user_id": sender,
                    "expires_days": 1,
                    "scopes": SCOPES,
                },
            ),
            201,
        )
        live_keys.add(key["id"])
        return key

    def revoke(key):
        # The request is made first: an assert must not be the only thing that sends it.
        answer = admin.delete("keys/" + key["id"])
        assert answer.status_code == 204
        live_keys.discard(key["id"])

    def as_key(key):
        client = httpx.Client(base_url=owner.base_url, timeout=30, transport=connecting_transport())
        client.headers["X-API-Key"] = key["raw_key"]
        return client

    def confirmed(send, what):
        """Repeat one request while the API cannot confirm its queue write.

        The private network's name service can be slow for a while after a
        container joins or leaves it. The API then answers 503 and names the
        task it reserved; the supported recovery is the same request again.
        """
        reserved = set()
        deadline = time.monotonic() + 30
        while True:
            answer = send()
            if answer.status_code == 202:
                return answer.json(), reserved
            assert answer.status_code == 503, (what, answer.status_code)
            assert UNCONFIRMED in answer.json()["detail"], what
            reserved.add(answer.headers["X-Upload-Task-ID"])
            assert time.monotonic() < deadline, f"{what} was never confirmed"
            time.sleep(1)

    def runs():
        listed = data(owner.get("runs", params={"project_id": project_id}))["items"]
        return [(run["id"], run["total_tests"]) for run in listed]

    report = ("pytest-junit.xml", (FIXTURES / "pytest-junit.xml").read_bytes())
    form = {
        "project_id": project_id, "build_number": build,
        "format": "junit", "run_ai": "false", "ci_provider": "jenkins",
    }
    keyed = {"Idempotency-Key": uuid.uuid4().hex}
    first = issue("first")

    barrier.hold()
    try:
        with as_key(first) as writer:
            task, reserved = confirmed(
                lambda: writer.post("ingest/file", data=form, files={"file": report}, headers=keyed),
                "The held upload",
            )
            assert reserved <= {task["task_id"]}
            receipt = "ingest/uploads/" + task["task_id"]
            resume = receipt + "/retry"

            # The receipt is pending, and every member of the project reads the
            # same one: the lead the key belongs to, an engineer and a viewer.
            pending = data(owner.get(receipt))
            assert (pending["state"], pending["payload_state"]) == ("pending", "ready")
            assert (pending["task_id"], pending["run_id"]) == (task["task_id"], task["run_id"])
            assert data(engineer.get(receipt)) == pending
            assert data(viewer.get(receipt)) == pending
            # Someone outside the project learns nothing about it, and a task
            # that does not exist is told apart from one that is not theirs.
            assert set(data(stranger.get(receipt), 403)) == {"detail"}
            unknown = data(engineer.get("ingest/uploads/" + str(uuid.uuid4())), 404)
            assert unknown["detail"] == "Upload task not found or expired"

            # The pause: only the sending key is revoked.
            revoke(first)
            refused = writer.post(
                "ingest/file", data={**form, "build_number": build + "-paused"}, files={"file": report}
            )
            assert (refused.status_code, refused.json()["detail"]) == (401, API_KEY_INACTIVE)
            assert writer.get(receipt).status_code == 401
            refused_resume = writer.post(resume)
            assert refused_resume.status_code == 401
            # The accepted work is still pending, and still readable by the others.
            assert data(engineer.get(receipt)) == pending
            assert data(viewer.get(receipt)) == pending
            # Nothing but the accepted upload's own run can exist yet.
            assert {run for run, _ in runs()} <= {task["run_id"]}

            # Resuming needs the role that may upload, in this project.
            data(viewer.post(resume), 403)
            data(stranger.post(resume), 403)
            # An engineer who did not send it resumes it while it is held. The
            # answer names the original task and run, and nothing new is reserved.
            resumed, reserved = confirmed(lambda: engineer.post(resume), "The resumed upload")
            assert reserved <= {task["task_id"]}
            assert (resumed["task_id"], resumed["run_id"]) == (task["task_id"], task["run_id"])
            assert data(engineer.get(receipt)) == pending
    finally:
        barrier.release()
        for key_id in sorted(live_keys):
            answer = admin.delete("keys/" + key_id)
            assert answer.status_code == 204
        live_keys.clear()

    deadline = time.monotonic() + 90
    while True:
        settled = data(engineer.get(receipt))
        if settled["state"] == "succeeded":
            break
        assert settled["state"] in MOVING, settled["state"]
        assert time.monotonic() < deadline, "The resumed upload did not settle within 90 seconds"
        time.sleep(1)
    assert (settled["task_id"], settled["run_id"]) == (task["task_id"], task["run_id"])
    assert settled["accepted_at"] == pending["accepted_at"]
    assert data(viewer.get(receipt))["state"] == "succeeded"
    # The resume queued the same task a second time; it stored the run once.
    assert runs() == [(task["run_id"], 3)]

    # Resuming a settled upload starts nothing: same task, same run, still settled.
    again = data(engineer.post(resume), 202)
    assert (again["task_id"], again["run_id"]) == (task["task_id"], task["run_id"])
    assert data(engineer.get(receipt))["state"] == "succeeded"

    # The pipeline is given a new key and sends the original request again.
    # It is answered with the first receipt; a changed request under the same
    # key is refused; the project still holds one run for the build.
    second = issue("second")
    try:
        with as_key(second) as writer:
            replay = data(
                writer.post("ingest/file", data=form, files={"file": report}, headers=keyed), 202
            )
            assert (replay["task_id"], replay["run_id"]) == (task["task_id"], task["run_id"])
            reread = data(writer.get(receipt))
            assert (reread["state"], reread["run_id"]) == ("succeeded", task["run_id"])
            changed = writer.post(
                "ingest/file", data={**form, "build_number": build + "-changed"},
                files={"file": report}, headers=keyed,
            )
            assert (changed.status_code, changed.json()["detail"]) == (409, CHANGED)
    finally:
        revoke(second)
    assert data(engineer.get(receipt))["state"] == "succeeded"
    assert runs() == [(task["run_id"], 3)]
