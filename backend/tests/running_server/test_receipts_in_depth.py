"""Uploads and their receipts: every part that counts, every state, every sender, and senders who are gone before the end."""

import time
import uuid

import pytest
from api_client import SetupFailed, expect
from keys_in_depth_support import (
    FINE,
    Questions,
    batch_of,
    conclude,
    ended,
    file_of,
    many,
    post,
    raw_report,
    stored,
)
from receipts_in_depth_support import (
    OTHER,
    RICH,
    backwards,
    changed,
    ids,
    ill_formed,
    indented,
    received,
    rewritten,
    run_ids,
    send_all,
    with_file,
    zipped,
)
from receipts_support import persistent
from reports import report
from roles_support import mark, soon

COMMITS = [{"sha": "a" * 40, "message": "add the cart"}, {"sha": "b" * 40, "message": "fix the till"}]
CONTEXT = {"v": 1, "runtime": {"python": "3.12.1"}}


@pytest.fixture(scope="module")
def team(crew):
    """A lead who owns every project of this file, an engineer, a viewer, and a lead who is in none."""
    return crew.people("QA_LEAD", "QA_ENGINEER", "VIEWER", "QA_LEAD")


def test_receipts_every_part_of_an_upload_counts(crew, team):
    """Under a used delivery key each single field of a result, each part of a file and each odd sender field is a change."""
    lead, *_ = team
    in_batch, in_file = many([lambda: crew.project(lead)] * 2)
    batch = batch_of(
        in_batch,
        [RICH, {"test_name": "second", "status": "PASSED"}],
        commit_range=COMMITS,
        framework="pytest",
        trigger_source="ci",
        run_context=CONTEXT,
    )
    raw = (
        b'<testsuite name="shop" tests="2"><testcase classname="Cart" name="one" time="1.5"/>'
        b'<testcase classname="Cart" name="two" time="2.5"><failure message="no stock">at cart.py:7</failure></testcase></testsuite>'
    )
    file = with_file(file_of(in_file, None), raw)
    first = [ids(answer) for answer in send_all([(lead, batch), (lead, file)])]
    if None in first:
        raise SetupFailed("a first upload was refused")
    rich, second = batch["json"]["results"]
    changes = {f"a result's {name}": changed(batch, results=[{**rich, name: OTHER[name]}, second]) for name in RICH}
    changes |= {
        f"a result without its {name}": changed(
            batch, results=[{key: value for key, value in rich.items() if key != name}, second]
        )
        for name in ("error_message", "tags", "http_exchanges")
    }
    changes |= {
        "one result more": changed(batch, results=[rich, second, {"test_name": "third", "status": "PASSED"}]),
        "one result less": changed(batch, results=[rich]),
        "a number of dropped exchanges": changed(batch, results=[{**rich, "http_exchanges_dropped": 7}, second]),
        "a commit less in the range": changed(batch, commit_range=COMMITS[:1]),
        "a commit's message": changed(batch, commit_range=[COMMITS[0], {**COMMITS[1], "message": "fix the cart"}]),
        "a runtime more in the context": changed(
            batch, run_context={"v": 1, "runtime": {**CONTEXT["runtime"], "java": "21"}}
        ),
        "no context": changed(batch, run_context=None),
        "no commits": changed(batch, commit_range=None),
    }
    in_files = {
        "a test's time": raw.replace(b"1.5", b"1.6"),
        "a failure's message": raw.replace(b"no stock", b"no money"),
        "a failure's text": raw.replace(b"py:7", b"py:8"),
        "a class name": raw.replace(b'Cart" name="one', b'Till" name="one'),
        "the suite's name": raw.replace(b'"shop"', b'"shoe"'),
        "one test less": raw.replace(b'<testcase classname="Cart" name="one" time="1.5"/>', b""),
    }
    changes |= {f"in the file, {name}": with_file(file, content) for name, content in in_files.items()}
    changes["the file's build number padded"] = changed(file, build_number=file["data"]["build_number"] + "x")
    same = {
        "the same batch indented": rewritten(batch, indented),
        "the same batch in another order": rewritten(batch, backwards),
        "the same file under another name": with_file(file, raw, "other.xml"),
        "the same file with a line more": with_file(file, raw + b"\n"),
        "the same file, format detected": changed(file, format="auto"),
        "the same file": file,
        "the same batch": batch,
    }
    asked = Questions()
    for name, request in changes.items():
        asked.add("a used delivery key", {name: lambda request=request: post(lead, request)}, (409,))
    asked.ask(3)
    for (name, request), answer in zip(
        same.items(), send_all([(lead, request) for request in same.values()], 3), strict=True
    ):
        kept = first["file" in name]
        right = (202,) if name in ("the same file", "the same batch") else (202, 409)
        asked.expect(answer.status_code in right, f"{name}: {answer.status_code}")
        asked.expect(ids(answer) in (None, kept), f"{name}: becomes another upload")
    conclude(asked.problems, "Changes under a used delivery key")
    done = stored(lead, [post(lead, batch), post(lead, file)])
    asked.expect(
        (done[0]["result"] or {}).get("commit_range") == "stored",
        "the receipt of a batch with two commits does not say that they are stored",
    )
    for project, (_, run), name in zip((in_batch, in_file), first, ("batch", "file"), strict=True):
        asked.expect(run_ids(lead, project) == {run}, f"after refused changes of a {name}: not its one run")
        asked.expect(received(lead, project) == [run], f"after repeats of a {name}: the activity does not name it once")
    row = [
        one
        for one in expect(lead.get(f"runs/{first[0][1]}/tests", size=10), 200).json()["items"]
        if one["test_name"] == RICH["test_name"]
    ]
    asked.expect(
        len(row) == 1 and (row[0]["status"], row[0]["duration_ms"]) == (RICH["status"], RICH["duration_ms"]),
        "a refused change reached the first upload's result",
    )
    conclude(asked.problems, "Changes under a used delivery key")


def there(reader, runs):
    """Wait until runs can be read; an accepted upload that never becomes one is another test's."""
    for run in runs:
        soon(lambda run=run: reader.get("runs/" + run).status_code, lambda code: code == 200)


def test_receipts_one_account_whatever_it_sends_with(crew, team):
    """A sign-in, a second one, and keys of four kinds are one account; another account, project or delivery key is not."""
    lead, engineer, *_ = team
    project, second = many([lambda: crew.project(lead)] * 2)
    many([lambda place=place: crew.join(place, engineer) for place in (project, second)])
    keys = many(
        [
            lambda: crew.key(lead),
            lambda: crew.key(lead, project),
            lambda: crew.key(lead, project, ["project:write"]),
            lambda: crew.key(engineer),
        ]
    )
    senders = {
        "a sign-in": lead,
        "another sign-in": crew.session_of(lead),
        "a personal key": keys[0],
        "a project key": keys[1],
        "a writing project key": keys[2],
        "a key made by a key": crew.key(None, by=keys[0]),
    }
    asked = Questions()
    results = [{"test_name": "one", "status": "PASSED"}, {"test_name": "two", "status": "FAILED"}]
    delivery = "K" + mark() + "a" * (126 - len(mark())) + "z"
    batch, file = batch_of(project, results, delivery), file_of(project, raw_report(), "f:" + delivery[:100])
    differing = [
        batch_of(
            project, [{"test_name": f"kind {number}", "status": "PASSED"}], "race-" + delivery[:90], build_number="race"
        )
        for number in range(4)
    ]
    at_once = send_all(
        [(sender, batch) for sender in list(senders.values())[:4]] + [(keys[3], batch), (engineer, batch)]
    )
    file_first = send_all(
        [
            (senders["a project key"], file),
            (keys[3], file),
            (lead, {**batch, "json": {**batch["json"], "project_id": second}}),
            *((senders[name], request) for name, request in zip(senders, differing, strict=False)),
        ],
        6,
    )
    ours, theirs = {ids(one) for one in at_once[:4]}, {ids(one) for one in at_once[4:]}
    asked.expect(None not in ours | theirs and len(ours) == 1, "one account at the same moment: not one upload")
    asked.expect(len(theirs) == 1 and not ours & theirs, "two accounts at the same moment: not one upload each")
    raced = [one.status_code for one in file_first[3:]]
    asked.expect(
        sorted(raced) == [202, 409, 409, 409],
        "different content at the same moment under one delivery key: not one accepted and three refused",
    )
    own, foreign, elsewhere = (ids(one) for one in file_first[:3])
    asked.expect(
        None not in (own, foreign, elsewhere) and len({own, foreign, elsewhere, *ours, *theirs}) == 5,
        "another account or project: not an upload of its own",
    )
    asked.expect(
        None in (own, foreign, elsewhere)
        or own[1] != foreign[1]
        and elsewhere[1] not in {one[1] for one in ours if one},
        "another account or project: given the first run",
    )
    kinds = dict(zip(senders, ("file", "batch") * 3, strict=True))
    again = send_all([(sender, file if kinds[name] == "file" else batch) for name, sender in senders.items()])
    for (name, kind), answer in zip(kinds.items(), again, strict=True):
        wanted = own if kind == "file" else next(iter(ours))
        asked.expect(ids(answer) == wanted, f"{name} repeats a {kind}: not the first upload")
    others = dict(list(senders.items())[1::2])
    for name, answer in zip(
        others, send_all([(sender, changed(batch, branch="other")) for sender in others.values()]), strict=True
    ):
        asked.expect(
            answer.status_code == 409, f"{name} sends other fields under a used delivery key: {answer.status_code}"
        )
    near = {
        "the last of 128 characters": delivery[:-1] + "y",
        "capitals": delivery.lower()[:-1] + "z",
        "its length": delivery[:-1],
    }
    near = {
        name: request
        for name, request in ((name, {**batch, "headers": {"Idempotency-Key": key}}) for name, key in near.items())
    }
    apart = [ids(one) for one in send_all([(lead, request) for request in near.values()])]
    for name, one in zip(near, apart, strict=True):
        asked.expect(
            one is not None and one not in ours and apart.count(one) == 1,
            f"a delivery key that differs only in {name}: not an upload of its own",
        )
    conclude(asked.problems, "Whose upload it is")
    stored(lead, [at_once[0], at_once[4], *file_first[:2], *(one for one in file_first[3:] if one.status_code == 202)])
    wanted = {
        one[1]
        for one in (
            *ours,
            *theirs,
            own,
            foreign,
            *apart,
            *(ids(one) for one in file_first[3:] if one.status_code == 202),
        )
        if one
    }
    there(lead, wanted)
    asked.expect(run_ids(lead, project) == wanted, "the project does not hold exactly one run for each upload")
    conclude(asked.problems, "Whose upload it is")


def test_receipts_uploads_outlive_their_senders(crew, team):
    """Uploads whose sender ends at once are still stored; on the way every receipt is well formed, open to members and closed to others."""
    lead, revoked, viewer, outsider = team
    off, removed, lowered = crew.people(*["QA_ENGINEER"] * 3)
    project = crew.project(lead)
    many([lambda who=who: crew.join(project, who) for who in (revoked, off, removed, lowered, viewer)])
    keys = many([lambda who=who: crew.key(who) for who in (revoked, removed, lowered)])
    many([lambda who=who: who.get("auth/me") for who in (revoked, off, viewer, outsider)])
    results = [
        {"test_name": f"case {number}", "status": state}
        for number, state in enumerate(["PASSED"] * 12 + ["FAILED"] * 7 + ["SKIPPED"] * 2)
    ]
    raw, _ = report(passed=13, failure=8, error=3)
    file, batch = lambda: file_of(project, raw), lambda: batch_of(project, results)
    sendings = {
        "the file of a revoked key": (keys[0], file()),
        "the batch of a revoked key": (keys[0], batch()),
        "the file of a deactivated account": (off, file()),
        "the batch of a member who was removed": (keys[1], batch()),
        "the file of a member with a lower role": (keys[2], file()),
    }
    sent = dict(zip(sendings, map(ids, send_all(list(sendings.values()), 3)), strict=True))
    send = crew.admin.http
    ended_by = many(
        [
            lambda: revoked.http.delete("keys/" + keys[0].key_id),
            lambda: send.patch(f"users/{off.id}/status", json={"is_active": False}),
            lambda: send.delete(f"projects/{project}/members/{removed.id}"),
            lambda: send.patch(f"users/{lowered.id}/role", json={"role": "VIEWER"}),
        ]
    )
    if any(answer.status_code not in FINE for answer in ended_by) or None in sent.values():
        raise SetupFailed("an upload or the end of a sender was refused")
    amounts, asked = {name: 24 if "file" in name else 21 for name in sent}, Questions()
    path = {name: "ingest/uploads/" + task for name, (task, _) in sent.items()}
    final, said, end = {}, set(), time.monotonic() + 60
    while len(final) < len(sent) and time.monotonic() < end:
        waiting = [name for name in sent if name not in final]
        for name, answer in zip(
            waiting, many([lambda name=name: viewer.get(path[name]) for name in waiting]), strict=True
        ):
            if answer.status_code != 200:
                final[name] = f"answered {answer.status_code} to a viewer"
                continue
            now = answer.json()
            said |= {f"{name}: {wrong}" for wrong in ill_formed(now, amounts[name])}
            if now["run_id"] != sent[name][1]:
                said.add(f"{name}: its receipt names another run")
            if now["state"] in ("succeeded", "failed"):
                final[name] = now["state"]
            elif name == waiting[-1]:
                asked.add(
                    f"{name}, while it waits",
                    {
                        "an outsider reads": lambda name=name: outsider.get(path[name]),
                        "a viewer resumes": lambda name=name: viewer.http.post(path[name] + "/retry"),
                        "a viewer cleans up": lambda name=name: viewer.http.post(path[name] + "/cleanup"),
                    },
                    (403,),
                    (now["run_id"],),
                )
        asked.ask()
        time.sleep(0.3)
    asked.problems += sorted(said)
    for name in sent:
        asked.expect(final.get(name) == "succeeded", f"{name}: accepted, but {final.get(name, 'never ended')}")
    asked.expect(run_ids(lead, project) == {run for _, run in sent.values()}, "not one run for each accepted upload")
    good = [name for name in sent if final.get(name) == "succeeded"]
    for name, answer in zip(
        good, many([lambda name=name: viewer.get("runs/" + sent[name][1]) for name in good]), strict=True
    ):
        asked.expect(
            answer.status_code == 200 and answer.json()["total_tests"] == amounts[name],
            f"{name}: its run does not hold all that was sent",
        )
    asked.add(
        "the end of the sender",
        {f"{name}, read by an outsider": lambda name=name: outsider.get(path[name]) for name in good[:2]},
        (403,),
    )
    asked.ask()
    conclude(asked.problems, "Uploads whose sender is gone")


CUT_XML, CUT_JSON = b"<testsuites><testsuite name='x'><testcase name='a'", b'{"suites": [{"title": "a", "specs": ['
BROKEN = {name: (name, CUT_XML) for name in ("junit", "testng", "robot", "nunit", "trx", "xunit")}
BROKEN |= {name: (name, CUT_JSON) for name in ("allure", "cypress", "playwright", "pytest", "cucumber")}
BROKEN |= {
    "detected, cut XML": ("auto", CUT_XML),
    "detected, cut JSON": ("auto", CUT_JSON),
    "detected, plain text": ("auto", b"all tests passed"),
    "an archive without a report": ("auto", zipped({"notes.txt": b"nothing"})),
    "a cut archive": ("junit", zipped({"a.xml": raw_report()})[:-25]),
}


def test_receipts_a_broken_report_fails_in_every_format(crew, team):
    """Then the failed receipt: who reads it, a repeat, a resume, the corrected report under the old and under a new delivery key."""
    lead, engineer, viewer, outsider = team
    places = many([lambda: crew.project(lead)] * 3)
    many([lambda who=who, place=place: crew.join(place, who) for who in (viewer, engineer) for place in places])
    foreign, stream = crew.key(lead, places[2]), crew.key(lead, places[0], ["stream:write"])
    where = [places[number % 3] for number in range(len(BROKEN))]
    requests = [
        with_file(file_of(place, None, format=kind), body)
        for place, (kind, body) in zip(where, BROKEN.values(), strict=True)
    ]
    answers = send_all([(engineer, request) for request in requests])
    if sum(answer.status_code == 202 for answer in answers) < 14:
        raise SetupFailed("too few broken reports were taken in")
    taken = [
        (name, request, ids(answer), place)
        for name, request, answer, place in zip(BROKEN, requests, answers, where, strict=True)
        if ids(answer)
    ]
    receipts = ended(lead, [answer for answer in answers if answer.status_code == 202])
    asked = Questions()
    for (name, _, _, _), receipt in zip(taken, receipts, strict=True):
        asked.expect(receipt["state"] == "failed", f"{name}: a broken report reads {receipt['state']}")
        for wrong in ill_formed(receipt):
            asked.expect(False, f"{name}: {wrong}")
    asked.ask()
    name, first, (task, run), place = taken[0]
    path = "ingest/uploads/" + task
    asked.add(
        "a failed upload",
        {
            "a viewer reads": lambda: viewer.get(path),
            "the engineer reads": lambda: engineer.get(path),
            "an administrator reads": lambda: crew.admin.get(path),
            "a key for live events reads": lambda: stream.get(path),
        },
        (200,),
    )
    asked.add(
        "a failed upload",
        {
            "an outsider reads": lambda: outsider.get(path),
            "a key of another project reads": lambda: foreign.get(path),
            "an outsider resumes": lambda: outsider.http.post(path + "/retry"),
            "a key of another project resumes": lambda: foreign.http.post(path + "/retry"),
            "a viewer resumes": lambda: viewer.http.post(path + "/retry"),
            "a viewer cleans up": lambda: viewer.http.post(path + "/cleanup"),
            "an outsider cleans up": lambda: outsider.http.post(path + "/cleanup"),
        },
        (403,),
        (run,),
    )
    asked.add(
        "a failed upload",
        {"the corrected report under its delivery key": lambda: post(engineer, with_file(first, raw_report()))},
        (409,),
    )
    asked.ask()
    cleaned = engineer.http.post(path + "/cleanup").status_code
    asked.expect(cleaned == 200, f"cleaning a failed upload up: {cleaned}")
    again = [ids(post(engineer, first)), ids(persistent(lambda: engineer.http.post(path + "/retry")))]
    asked.expect(set(again) == {(task, run)}, "a failed upload repeated or resumed: another upload")
    conclude(asked.problems, "Broken reports")
    corrected = with_file(first, raw_report())
    corrected["headers"] = {"Idempotency-Key": mark()}
    good = stored(lead, [post(engineer, corrected)])[0]
    asked.expect(good["run_id"] != run, "a corrected report under a new delivery key: the run of the failed one")
    after = expect(lead.get(path), 200).json()
    asked.expect(
        (after["state"], after["completed_at"]) == ("failed", receipts[0]["completed_at"]),
        "a failed receipt has changed",
    )
    for number, spot in enumerate(places):
        left = run_ids(lead, spot) - {good["run_id"]}
        asked.expect(not left, "a broken report left a run")
        failed = received(lead, spot, "run.ingest_failed")
        mine = {kept[1] for _, _, kept, at in taken if at == spot}
        asked.expect(
            mine <= set(failed) and len(failed) == len(mine),
            f"project {number}: the activity does not name each failed upload once",
        )
    conclude(asked.problems, "Broken reports")


def test_receipts_repeats_at_every_stage(crew, team):
    """Repeated and resumed while it waits, when it is done, when its copy is cleaned up and when its run is deleted: no second run, ever."""
    lead, engineer, viewer, _ = team
    project = crew.project(lead)
    many([lambda who=who: crew.join(project, who) for who in (engineer, viewer)])
    results = [
        {"test_name": f"case {number}", "status": state} for number, state in enumerate(["PASSED"] * 9 + ["FAILED"] * 4)
    ]
    requests = {
        "waiting": batch_of(project, results),
        "cleaned up": file_of(project, raw_report()),
        "deleted": file_of(project, raw_report()),
    }
    sent, asked = {}, Questions()

    def repeat(name, title, right=(202,)):
        """The same request and a resume; both may only ever lead to the first upload."""
        path = "ingest/uploads/" + sent[name][0]
        for what, answer in {
            "repeated": post(engineer, requests[name]),
            "resumed": persistent(lambda: engineer.http.post(path + "/retry")),
        }.items():
            asked.expect(answer.status_code in right, f"{title}, {what}: {answer.status_code}")
            asked.expect(ids(answer) in (None, sent[name]), f"{title}, {what}: another upload")

    for name, answer in zip(requests, send_all([(engineer, request) for request in requests.values()], 3), strict=True):
        sent[name] = ids(answer)
        if sent[name] is None:
            raise SetupFailed("a valid upload was refused")
        repeat(name, "just accepted")
    path = {name: "ingest/uploads/" + task for name, (task, _) in sent.items()}
    before = dict(zip(sent, ended(lead, [post(engineer, request) for request in requests.values()]), strict=True))
    for name, receipt in before.items():
        asked.expect(
            receipt["state"] == "succeeded" and receipt["task_id"] == sent[name][0],
            "a repeated upload does not succeed as the first one",
        )
        for wrong in ill_formed(receipt, 13 if name == "waiting" else 2):
            asked.expect(False, f"finished: {wrong}")
    conclude(asked.problems, "Repeated and resumed uploads")
    repeat("waiting", "finished")
    gone = sent["deleted"][1]
    expect(engineer.http.post(path["cleaned up"] + "/cleanup"), 200)
    conclude(asked.problems, "Repeated and resumed uploads")
    linked = expect(lead.get("runs/" + gone), 200).json().get("release_id")
    if linked:
        expect(crew.admin.http.delete(f"releases/{linked}/test-runs/{gone}"), 204)
    job = expect(
        crew.admin.http.request("DELETE", "runs/" + gone, json={"confirm": True, "reason": "Synthetic check"}), 202
    ).json()["job_id"]
    done = soon(
        lambda: expect(crew.admin.get(f"projects/{project}/deletion/jobs/{job}"), 200).json(),
        lambda now: now["finished_at"],
    )
    if not done["finished_at"] or lead.get("runs/" + gone).status_code != 404:
        raise SetupFailed("a run could not be deleted")
    repeat("cleaned up", "cleaned up")
    repeat("deleted", "its run deleted", (202, 404, 409, 410))
    asked.add(
        "its run deleted",
        {"other content under the delivery key": lambda: post(engineer, with_file(requests["deleted"], raw_report()))},
        (409,),
    )
    for title, name in (("cleaned up", "cleaned up"), ("its run deleted", "deleted")):
        asked.add(title, {"a viewer reads the receipt": lambda name=name: viewer.get(path[name])}, (200,))
    for method, end in (("GET", ""), ("POST", "/retry"), ("POST", "/cleanup")):
        for what, unknown in (("an upload that never was", str(uuid.uuid4())), ("a word for a task", "latest")):
            asked.add(
                what,
                {
                    f"{method} {end}": lambda method=method, end=end, unknown=unknown: engineer.http.request(
                        method, f"ingest/uploads/{unknown}{end}"
                    )
                },
                (404,),
            )
    answers = asked.ask()
    for (name, receipt), answer in zip(list(before.items())[1:], answers[1:3], strict=True):
        now = answer.json() if answer.status_code == 200 else {}
        for fact in ("state", "run_id", "result", "error", "accepted_at", "completed_at"):
            asked.expect(now.get(fact) == receipt[fact], f"{name}: {fact} of its receipt has changed")
        asked.expect(
            now.get("payload_state") == "deleted" or name == "deleted", "cleaned up: the receipt does not say so"
        )
    kept = {sent["waiting"][1]: 13, sent["cleaned up"][1]: 2}
    asked.expect(
        run_ids(lead, project) == set(kept), "after every repeat: not exactly the runs that were sent and not deleted"
    )
    for run, amount in kept.items():
        rows = expect(viewer.get(f"runs/{run}/tests", size=50), 200).json()
        asked.expect(rows["total"] == len(rows["items"]) == amount, "after every repeat: a run has other results")
    asked.expect(
        sorted(received(lead, project)) == sorted(run for _, run in sent.values()),
        "the activity does not name each upload once",
    )
    conclude(asked.problems, "Repeated and resumed uploads")
