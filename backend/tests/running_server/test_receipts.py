"""An accepted upload has one receipt and one run, however often it is sent."""

import time
from concurrent.futures import ThreadPoolExecutor

from api_client import day_before
from keys_support import until
from receipts_support import (
    accepted,
    batch,
    finished,
    outcomes,
    receipt,
    runs,
    send_batch,
    send_file,
    snapshot,
    steady,
    stored,
    stored_all,
    summary,
    totals,
    unchanged,
)
from reports import report


def test_a_receipt_leads_to_the_stored_results(lead, project):
    """Both kinds of upload, one of them longer than a page of results."""
    raw, in_file = report(passed=61, failure=33, error=21, skipped=12)
    results, in_batch = batch(PASSED=40, FAILED=43, BROKEN=29, SKIPPED=3)
    small, few = batch(FAILED=1)
    sent = []
    for kind, answer, expected in (
        ("file", send_file(lead, project, raw), in_file),
        ("batch", send_batch(lead, project, results, build_number="long"), in_batch),
        ("short batch", send_batch(lead, project, small, build_number="short"), few),
    ):
        upload = accepted(answer)
        done = finished(lead, upload)
        # Read at once: a receipt that succeeded promises that all is readable.
        found = outcomes(lead, upload["run_id"])
        run = summary(lead, upload["run_id"])
        assert done["state"] == "succeeded", f"A valid {kind} ended {done['state']}"
        assert found == expected, f"The results of a {kind} differ from what was sent"
        counts = totals(expected)
        assert {k: run[k] for k in counts} == counts, f"The totals of a {kind} are wrong"
        assert done["error"] is None, f"The receipt of a stored {kind} names an error"
        times = [done[k] for k in ("accepted_at", "payload_ready_at", "completed_at")]
        assert all(times), f"The receipt of a finished {kind} lacks a time"
        assert times == sorted(times), f"The times of a {kind} are out of order"
        sent.append((upload, done))
    assert len({u["task_id"] for u, _ in sent}) == 3, "Two uploads share a task"
    assert runs(lead, project) == sorted(u["run_id"] for u, _ in sent), "The run list is wrong"
    for upload, done in sent:
        assert steady(receipt(lead, upload["task_id"])) == steady(done), "A finished receipt changed"


def test_an_unreadable_upload_fails_and_leaves_no_run(lead, project):
    good, expected = report(passed=2, failure=1)
    kept = stored(lead, send_file(lead, project, good, build_number="good"))
    failed = []
    for kind, raw in (
        ("cut XML", good[:-40]),
        ("cut head", good[25:]),
        ("plain text", "keine Prüfung, 測試".encode()),
        ("JSON", b'{"tests": [{"name": "a", "status": "passed"}]}'),
        ("binary", bytes(range(256))),
    ):
        upload = accepted(send_file(lead, project, raw, build_number=kind))
        done = finished(lead, upload)
        assert done["state"] == "failed", f"An upload of {kind} ended {done['state']}"
        assert done["error"], f"The failed receipt for {kind} gives no error"
        assert done["completed_at"], f"The failed receipt for {kind} has no completion time"
        seen = lead.get("runs/" + upload["run_id"])
        assert seen.status_code == 404 or (seen.status_code == 200 and seen.json()["status"] != "PASSED"), (
            f"An upload of {kind} reads as a passed run"
        )
        failed.append(upload["run_id"])
    listed = lead.get("runs", project_id=project, size=100).json()["items"]
    passed = {row["id"] for row in listed if row["status"] == "PASSED"}
    assert not passed & set(failed), "A failed upload is listed as a passed run"
    assert outcomes(lead, kept["run_id"]) == expected, "Failed uploads changed another run"

    def told():
        rows = lead.get(f"projects/{project}/activity", limit=200).json()["items"]
        named = [row["entity"]["id"] for row in rows if row["event_type"] == "run.ingest_failed" and row["entity"]]
        return named if set(failed) <= set(named) else None

    named = until(told)
    assert named, "A failed upload is missing from the project's activity"
    assert kept["run_id"] not in named, "A stored upload is listed as failed"


def test_repeating_an_upload_returns_the_first_receipt(lead, project):
    raw, in_file = report(passed=3, failure=2, error=1)
    results, in_batch = batch(PASSED=2, FAILED=2, SKIPPED=1)
    before = {}
    for kind, send, expected in (
        ("file", lambda: send_file(lead, project, raw, "same:file", branch="main"), in_file),
        ("batch", lambda: send_batch(lead, project, results, "same:batch", branch="main"), in_batch),
    ):
        first = accepted(send())
        # Again while it may still be under way, then after it has finished.
        answers = [accepted(send()) for _ in range(2)]
        assert finished(lead, first)["state"] == "succeeded", f"A valid {kind} was not stored"
        before[kind] = (first, snapshot(lead, project, first["task_id"], first["run_id"]))
        answers += [accepted(send()) for _ in range(3)]
        for again in answers:
            for name in ("task_id", "run_id", "total_results"):
                assert again[name] == first[name], f"A repeated {kind} got another {name}"
        assert before[kind][1]["tests"] == expected, f"The results of a {kind} are wrong"
    time.sleep(1)
    everything = sorted(first["run_id"] for first, _ in before.values())
    assert runs(lead, project) == everything, "Repeated uploads made another run"
    for kind, (first, old) in before.items():
        new = snapshot(lead, project, first["task_id"], first["run_id"])
        unchanged({**old, "runs": everything}, new, f"Repeating a {kind}")


def test_simultaneous_identical_uploads_make_one_run(lead, project):
    raw, in_file = report(passed=2, failure=3)
    results, in_batch = batch(PASSED=1, BROKEN=2)
    with ThreadPoolExecutor(8) as pool:
        files = [pool.submit(send_file, lead, project, raw, "race-file") for _ in range(8)]
        batches = [pool.submit(send_batch, lead, project, results, "race-batch") for _ in range(8)]
        answers = {"file": [f.result() for f in files], "batch": [f.result() for f in batches]}
    made = []
    for kind, expected in (("file", in_file), ("batch", in_batch)):
        sent = [accepted(answer) for answer in answers[kind]]
        assert len({s["run_id"] for s in sent}) == 1, f"Simultaneous {kind} uploads got two runs"
        assert len({s["task_id"] for s in sent}) == 1, f"Simultaneous {kind} uploads got two tasks"
        stored(lead, answers[kind][0])
        made.append(sent[0]["run_id"])
        assert outcomes(lead, made[-1]) == expected, f"A {kind} sent eight times is stored wrong"
        run, counts = summary(lead, made[-1]), totals(expected)
        assert {k: run[k] for k in counts} == counts, f"The totals count a {kind} more than once"
    assert runs(lead, project) == sorted(made), "Simultaneous uploads made extra runs"


DAY = day_before(30)
FIRST = {
    "branch": "main",
    "commit_hash": "a1b2c3d4",
    "environment": "staging",
    "release_name": "R 1",
    "ci_provider": "jenkins",
    "ci_repo": "team/app",
    "pr_number": 41,
    "ci_actor": "robin",
    "ci_run_url": "https://ci.example.com/job/1",
    "jenkins_job": "nightly/app",
    "executed_at": f"{DAY}T03:04:05Z",
    "commit_range": [{"sha": "a1", "message": "one"}],
    "run_context": {"v": 1, "runtime": {"python": "3.12.1"}},
}
OTHER = {
    "branch": "main2",
    "commit_hash": "a1b2c3d5",
    "environment": "stagin",
    "release_name": "R 2",
    "ci_provider": "gitlab",
    "ci_repo": "team/app2",
    "pr_number": 42,
    "ci_actor": "robyn",
    "ci_run_url": "https://ci.example.com/job/2",
    "jenkins_job": "nightly/apps",
    "executed_at": f"{DAY}T03:04:06Z",
    "commit_range": [{"sha": "a2", "message": "one"}],
    "run_context": {"v": 1, "runtime": {"python": "3.12.2"}},
}


def test_a_used_delivery_key_refuses_every_change(lead, new_project):
    """Content and each field in turn: changed, left out, or added to a bare upload."""
    raw, _ = report(passed=2, failure=1)
    results, _ = batch(PASSED=2, FAILED=1)
    better = [{**row, "status": "PASSED"} for row in results]
    flipped = raw.replace(b"_failure_0", b"_failure_1")
    for kind, send, content, changed, on in (
        ("file", send_file, raw, flipped, "true"),
        ("batch", send_batch, results, better, True),
    ):
        project = new_project()
        full, bare = stored_all(
            lead,
            (
                send(lead, project, content, "full", build_number="full", **FIRST),
                send(lead, project, content, "bare", build_number="bare"),
            ),
        )
        old = {s["run_id"]: snapshot(lead, project, s["task_id"], s["run_id"]) for s in (full, bare)}
        again = accepted(send(lead, project, content, "full", build_number="full", **FIRST))
        assert again["run_id"] == full["run_id"], f"An identical {kind} got another run"
        attempts = {
            "content": (changed, "full", {**FIRST, "build_number": "full"}),
            "build_number": (content, "full", {**FIRST, "build_number": "full2"}),
            "run_ai": (content, "full", {**FIRST, "build_number": "full", "run_ai": on}),
        }
        for name, value in OTHER.items():
            attempts[name] = (content, "full", {**FIRST, "build_number": "full", name: value})
            if kind == "file":
                attempts[name + " left out"] = (content, "full", {**FIRST, "build_number": "full", name: None})
            else:
                attempts[name + " added"] = (content, "bare", {"build_number": "bare", name: FIRST[name]})
        for what, (body, delivery, fields) in attempts.items():
            answer = send(lead, project, body, delivery, **fields).status_code
            assert answer == 409, f"A {kind} with another {what} under a used key: {answer}"
        for sent in (full, bare):
            unchanged(
                old[sent["run_id"]], snapshot(lead, project, sent["task_id"], sent["run_id"]), f"A refused {kind}"
            )


def test_a_delivery_key_belongs_to_one_project_and_account(lead, new_project, new_person):
    own, other = new_project(), new_project()
    colleague = new_person("QA_ENGINEER", [own])
    raw, expected = report(passed=1, failure=2)
    first, foreign, second, *plain = stored_all(
        lead,
        (
            send_file(lead, own, raw, "shared"),
            send_file(lead, other, raw, "shared"),
            send_file(colleague, own, raw, "shared"),
            send_file(lead, own, raw),
            send_file(lead, own, raw),
        ),
    )
    for name in ("run_id", "task_id"):
        assert foreign[name] != first[name], f"Another project was given the first {name}"
        assert second[name] != first[name], f"Another account was given the first {name}"
        assert plain[0][name] != plain[1][name], f"Uploads without a key share a {name}"
    for sent in (first, foreign, second, *plain):
        assert outcomes(lead, sent["run_id"]) == expected, "A separate upload is incomplete"
    assert runs(lead, other) == [foreign["run_id"]], "The other project has the wrong runs"
    assert runs(lead, own) == sorted(s["run_id"] for s in (first, second, *plain)), "The project has the wrong runs"
    for who, sent in ((lead, first), (colleague, second)):
        again = accepted(send_file(who, own, raw, "shared"))
        assert again["run_id"] == sent["run_id"], "A repeat returned another account's run"


def test_a_replacement_key_finds_the_first_upload(admin, lead, project, new_person, issue):
    robot = new_person("QA_ENGINEER", [project])
    raw, in_file = report(passed=2, failure=1)
    results, _ = batch(PASSED=1, FAILED=2)
    old = issue(robot, project, ["project:write"])
    first = {
        "file": accepted(send_file(old, project, raw, "ci-7", commit_hash="c0ffee")),
        "batch": accepted(send_batch(old, project, results, "ci-8", commit_hash="c0ffee")),
    }
    answer = admin.http.delete("keys/" + old.key_id)
    assert answer.status_code == 204, "Revoking a key failed"
    new = issue(robot, project, ["project:write"])
    for kind, send, content, changed, delivery in (
        ("file", send_file, raw, raw.replace(b"_passed_1", b"_passed_9"), "ci-7"),
        ("batch", send_batch, results, results[:-1], "ci-8"),
    ):
        stored(lead, send(new, project, content, delivery, commit_hash="c0ffee"))
        again = accepted(send(new, project, content, delivery, commit_hash="c0ffee"))
        for name in ("run_id", "task_id"):
            assert again[name] == first[kind][name], f"A new key got another {name} for a {kind}"
        for what, body, commit in (("content", changed, "c0ffee"), ("commit", content, "c0ffed")):
            answer = send(new, project, body, delivery, commit_hash=commit).status_code
            assert answer == 409, f"A {kind} with changed {what} through a new key: {answer}"
    assert runs(lead, project) == sorted(s["run_id"] for s in first.values()), "A replacement key made another run"
    assert outcomes(lead, first["file"]["run_id"]) == in_file, "The first run was changed"


def test_only_well_formed_delivery_keys_are_accepted(lead, project):
    raw, _ = report(passed=1)
    results, _ = batch(PASSED=1)
    made = [
        sent["run_id"]
        for sent in stored_all(
            lead,
            (
                *(send_file(lead, project, raw, good) for good in ("7", "Z" * 128, "aZ9_.:-" * 18 + "9.")),
                send_batch(lead, project, results, "b"),
            ),
        )
    ]
    for bad in ("Z" * 129, "-a", ".a", "_a", ":a", "a b", "a/b", "a,b", "a+b", "é"):
        for kind, send, content in (("file", send_file, raw), ("batch", send_batch, results)):
            answer = send(lead, project, content, bad.encode()).status_code
            assert answer == 422, f"A {kind} with a malformed delivery key answered {answer}"
    time.sleep(1)
    assert runs(lead, project) == sorted(made), "A refused delivery key left a run"
