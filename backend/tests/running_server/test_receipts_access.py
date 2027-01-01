"""Who may follow an upload, what stays after its key is gone, and the upload budget."""

import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from keys_support import JOBS, RANKS, event
from receipts_support import (
    accepted,
    batch,
    finished,
    outcomes,
    receipt,
    resume,
    runs,
    send_batch,
    send_file,
    snapshot,
    steady,
    stored_all,
    unchanged,
)
from reports import report


def test_a_receipt_is_for_its_project_only(lead, new_project, new_person, someone, issue):
    own, other = new_project(), new_project()
    raw, _ = report(passed=1, failure=1)
    results, _ = batch(PASSED=1)
    sent = dict(
        zip(
            ("file", "batch"),
            stored_all(lead, (send_file(lead, own, raw), send_batch(lead, own, results))),
            strict=True,
        )
    )
    people = {role: (new_person if role in RANKS[2:] else someone)(role, [own]) for role in (*RANKS, *JOBS)}
    outsiders = {role: new_person(role, [other]) for role in ("VIEWER", "QA_LEAD")}
    member = people["QA_ENGINEER"]
    foreign = new_person("QA_LEAD", [own, other])
    streamer = issue(member, own, ["stream:write"])
    readers = {
        **people,
        "read key": issue(member, own, ["project:read"]),
        "write key": issue(member, own, ["project:write"]),
        "stream key": streamer,
    }
    strangers = {
        **{f"{role} outside": who for role, who in outsiders.items()},
        "key of another project": issue(foreign, other),
        "read key of another project": issue(foreign, other, ["project:read"]),
    }
    for kind, upload in sent.items():
        path = "ingest/uploads/" + upload["task_id"]
        whole = steady(receipt(lead, upload["task_id"]))
        for name, who in readers.items():
            seen = who.get(path)
            assert seen.status_code == 200, f"{name}: receipt of a {kind} {seen.status_code}"
            assert steady(seen.json()) == whole, f"{name} reads another receipt of a {kind}"
        for name, who in strangers.items():
            seen = who.get(path)
            assert seen.status_code == 403, f"{name}: receipt of a {kind} {seen.status_code}"
            assert upload["run_id"] not in seen.text, f"{name} was given the run ID"
        for name, who in {"VIEWER": people["VIEWER"], **strangers}.items():
            answer = who.http.post(path + "/retry")
            assert answer.status_code == 403, f"{name}: resume {answer.status_code}"
            assert upload["run_id"] not in answer.text, f"{name} was given the run ID"
        assert steady(receipt(lead, upload["task_id"])) == whole, "A refused resume did something"
    for name, who in {"lead": lead, "VIEWER outside": outsiders["VIEWER"]}.items():
        answer = who.get(f"ingest/uploads/{uuid.uuid4()}").status_code
        assert answer == 404, f"{name}: an unknown task answered {answer}"
    for path, params in (("runs", {"project_id": own}), ("runs/" + sent["file"]["run_id"], {})):
        answer = streamer.get(path, **params).status_code
        assert answer == 403, f"A key that may only stream read runs: {answer}"


def test_a_revoked_key_leaves_its_uploads_to_the_project(admin, lead, project, new_person, issue):
    robot, viewer = new_person("QA_ENGINEER", [project]), new_person("VIEWER", [project])
    raw, in_file = report(passed=40, failure=25, skipped=5)
    results, in_batch = batch(PASSED=30, FAILED=20)
    key = issue(robot, project)
    sent = [accepted(send_file(key, project, raw)), accepted(send_batch(key, project, results))]
    assert key.get("ingest/uploads/" + sent[0]["task_id"]).status_code == 200, (
        "A key cannot read the receipt of its own upload"
    )
    answer = admin.http.delete("keys/" + key.key_id)
    assert answer.status_code == 204, "Revoking a key failed"
    for upload in sent:
        path = "ingest/uploads/" + upload["task_id"]
        for what, answer in {
            "read the receipt": key.get(path),
            "resumed the upload": key.http.post(path + "/retry"),
        }.items():
            assert answer.status_code == 401, f"A revoked key {what}: {answer.status_code}"
    for what, answer in {
        "file": send_file(key, project, raw, build_number="after"),
        "batch": send_batch(key, project, results, build_number="after"),
    }.items():
        assert answer.status_code == 401, f"A revoked key sent a {what}: {answer.status_code}"
    for upload, expected in zip(sent, (in_file, in_batch), strict=True):
        assert finished(viewer, upload)["state"] == "succeeded", "An accepted upload was lost"
        seen = [steady(receipt(who, upload["task_id"])) for who in (viewer, lead, robot)]
        assert seen[0] == seen[1] == seen[2], "Members read different receipts"
        assert outcomes(viewer, upload["run_id"]) == expected, "An accepted upload is incomplete"
    assert runs(lead, project) == sorted(u["run_id"] for u in sent), "The run list is wrong"


def test_resuming_or_cleaning_a_finished_upload_changes_no_result(lead, project, new_person):
    engineer = new_person("QA_ENGINEER", [project])
    raw, _ = report(passed=2, failure=2, error=1)
    results, _ = batch(PASSED=1, FAILED=1)
    done = stored_all(lead, (send_file(lead, project, raw), send_batch(lead, project, results)))
    old = [snapshot(lead, project, s["task_id"], s["run_id"]) for s in done]
    for sent in done:
        for who in (engineer, lead):
            answer = accepted(resume(who, sent["task_id"]))
            for name in ("task_id", "run_id"):
                assert answer[name] == sent[name], f"A resume answered another {name}"
    time.sleep(1.5)
    for sent, before in zip(done, old, strict=True):
        unchanged(before, snapshot(lead, project, sent["task_id"], sent["run_id"]), "A resume")
    for sent in done:
        answer = lead.http.post(f"ingest/uploads/{sent['task_id']}/cleanup").status_code
        assert answer == 200, f"Cleaning a finished upload answered {answer}"
        state = receipt(lead, sent["task_id"])["payload_state"]
        assert state == "deleted", "A cleaned upload does not read as deleted"
    for sent, before in zip(done, old, strict=True):
        unchanged(before, snapshot(lead, project, sent["task_id"], sent["run_id"]), "A clean-up")


def commits(amount):
    return [{"sha": f"{number:040x}", "message": f"Änderung {number}"} for number in range(amount)]


def test_a_receipt_says_what_became_of_the_commits(lead, project):
    raw, expected = report(passed=1, failure=1)
    cases = (
        ("1 commit", commits(1), "stored"),
        ("100 commits", commits(100), "stored"),
        ("a range of 2", {"base": "b" * 40, "head": f"{1:040x}", "commits": commits(2)}, "stored"),
        ("101 commits", commits(101), "truncated"),
        ("no usable commit", [1, "junk", None, {"nothing": 2}], "ignored_malformed"),
    )
    plain, *uploads = stored_all(
        lead,
        (
            send_file(lead, project, raw),
            *(send_file(lead, project, raw, commit_range=json.dumps(sent)) for _, sent, _ in cases),
        ),
    )
    for (what, sent, verdict), upload in zip(cases, uploads, strict=True):
        said = (receipt(lead, upload["task_id"])["result"] or {}).get("commit_range")
        assert said == verdict, f"The receipt for {what} says {said}"
        assert outcomes(lead, upload["run_id"]) == expected, f"Results sent with {what} are wrong"
        if verdict != "ignored_malformed":
            kept = lead.get(f"runs/{upload['run_id']}/commit-range")
            assert kept.status_code == 200, f"A commit range answered {kept.status_code}"
            shas = {commit["sha"] for commit in kept.json().get("commits") or []}
            whole = sent["commits"] if isinstance(sent, dict) else sent
            assert shas == {c["sha"] for c in whole[:100]}, f"Wrong commits kept of {what}"
    assert "commit_range" not in (receipt(lead, plain["task_id"])["result"] or {}), (
        "A receipt speaks of commits that were never sent"
    )
    before = runs(lead, project)
    for bad in ("abc", "5", '"text"', "true", "[1,"):
        answer = send_file(lead, project, raw, commit_range=bad).status_code
        assert answer == 422, f"A commit range that is no list or object answered {answer}"
    assert runs(lead, project) == before, "A refused commit range left a run"


def spend(caller, project, uploads):
    """Repeat stored uploads, each in its own thread, and return the first refusal or None."""

    def repeat(number):
        for _ in range(100):
            answer = send_batch(caller, project, uploads[number], f"budget-{number}", build_number=f"budget-{number}")
            if answer.status_code == 429:
                return answer
            accepted(answer)
        return None

    with ThreadPoolExecutor(len(uploads)) as pool:
        ends = list(pool.map(repeat, range(len(uploads))))
    return next((end for end in ends if end is not None), None)


def test_a_spent_upload_budget_stops_one_project_only(lead, new_project, issue):
    """The budget is counted by the minute, so spending may start again in the next one."""
    own, other = new_project(), new_project()
    who = type("Person", (), {"id": lead.get("auth/me").json()["id"]})
    streamer = issue(who, own, ["stream:write"])
    uploads = [batch(PASSED=1)[0] for _ in range(4)]
    admitted = []  # An answer of 503 has drawn on the budget too.
    lead.http.event_hooks = {
        "response": [
            lambda answer: admitted.append(1) if answer.request.method == "POST" and answer.status_code != 429 else None
        ]
    }
    kept = sorted(
        sent["run_id"]
        for sent in stored_all(
            lead,
            [
                send_batch(lead, own, results, f"budget-{number}", build_number=f"budget-{number}")
                for number, results in enumerate(uploads)
            ],
        )
    )
    start = time.monotonic()
    refused = spend(lead, own, uploads)
    spent = len(admitted)
    if refused is None and time.monotonic() - start > 55:
        raise RuntimeError("Too slow to spend the budget within a minute")
    assert refused is not None, "A project may send more than 200 batches in a minute"
    assert spent >= 200, f"The budget of 200 batches was spent after {spent}"
    if int(refused.headers.get("retry-after", 60)) < 5:
        time.sleep(6)
        refused = spend(lead, own, uploads)
    raw, _ = report(passed=1)
    for what, answer in {
        "repeated batch": refused,
        "new batch": send_batch(lead, own, batch(PASSED=1)[0], "next", build_number="next"),
        "file": send_file(lead, own, raw),
        "live event": streamer.http.post("stream/ingest", json=event()),
    }.items():
        assert answer.status_code == 429, f"Over the budget, a {what}: {answer.status_code}"
        wait = answer.headers.get("retry-after", "")
        assert wait.isdigit() and 1 <= int(wait) <= 60, f"A refused {what} gives no fair wait"
    fine = stored_all(lead, (send_batch(lead, other, uploads[0]), send_file(lead, other, raw)))
    assert runs(lead, other) == sorted(s["run_id"] for s in fine), "The other project lost a run"
    assert runs(lead, own) == kept, "An upload over the budget left a run"
