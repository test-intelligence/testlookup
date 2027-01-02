"""Which run a delivery lands on, and what it brings along."""

import json
from datetime import UTC, datetime, timedelta

from api_client import day_before, expect
from reports_support import (
    accept,
    case,
    details,
    finish,
    junit,
    listed_tests,
    mark,
    post_batch,
    post_file,
    read,
    run_of,
    run_rows,
    same_moment,
    store_batch,
    store_file,
    until,
)

DAY = day_before(7)
CONTEXT = {
    "ci_provider": "jenkins",
    "ci_repo": "acme/größe.shop",
    "pr_number": 421,
    "ci_actor": "zoë-ci",
    "ci_run_url": "https://ci.example.test/job/7/run?attempt=2&x=é",
    "jenkins_job": "folder one/nightly é",
}
PLACE = {
    "branch": "feature/größe-1",
    "commit_hash": "0123456789abcdef0123456789abcdef01234567",
    "environment": "staging é 2",
}


def result(name, status="PASSED", **more):
    return {"test_name": name, "status": status, "suite_name": "suite", "class_name": "Checks", **more}


def outcomes(caller, run):
    return sorted((row["test_name"], row["status"]) for row in listed_tests(caller, run)[0])


def test_what_an_upload_says_about_itself_lands_on_its_run(lead, project):
    day = (datetime.now(UTC) - timedelta(days=4)).strftime("%Y-%m-%d")
    fields = {**CONTEXT, **PLACE}
    sent = {"all": {**fields, "executed_at": f"{day}T08:30:00+03:00"}, "none": {}}
    # Two complementary halves: a field that is guessed from another shows up.
    sent["odd half"] = {name: value for number, (name, value) in enumerate(fields.items()) if number % 2}
    sent["even half"] = {name: value for name, value in fields.items() if name not in sent["odd half"]}
    routes = {
        "file": lambda build, extra: post_file(
            lead, project, build, junit([case("a " + build), case("b", "failed", message="m")]), **extra
        ),
        "batch": lambda build, extra: post_batch(
            lead, project, build, [result("a " + build), result("b", "FAILED")], **extra
        ),
    }
    before = datetime.now(UTC) - timedelta(minutes=2)
    receipts = {
        (route, name): accept(send(f"{route} {name}", extra))
        for route, send in routes.items()
        for name, extra in sent.items()
    }
    for (route, name), receipt in receipts.items():
        run = finish(lead, receipt)
        shown = run_of(lead, run)
        for field in fields:
            wanted = sent[name].get(field)
            if wanted is None:
                assert shown[field] is None, f"A {route} upload without {field} shows one"
            else:
                assert shown[field] == wanted, f"The {field} sent with a {route} upload reads back changed"
        assert shown["build_number"] == f"{route} {name}", f"The build number of a {route} upload is changed"
        if name == "all":
            assert same_moment(shown["start_time"], f"{day}T05:30:00"), (
                f"A {route} upload is not placed at its executed_at"
            )
            assert outcomes(lead, run) == [(f"a {route} {name}", "PASSED"), ("b", "FAILED")], (
                f"A {route} upload without AI lost results"
            )
        if name == "none":
            begun = datetime.fromisoformat(shown["start_time"])
            assert before < begun < datetime.now(UTC) + timedelta(minutes=2), (
                f"A {route} upload is not placed at its arrival"
            )


def test_a_release_name_attaches_the_run(lead, project):
    names = [f"R{number} é {mark()}" for number in range(2)]
    made = [
        expect(lead.http.post("releases", json={"name": name, "project_id": project}), 201).json()["id"]
        for name in names
    ]
    wanted = {release: set() for release in made}
    for release, name in zip(made, names, strict=True):
        wanted[release].add(store_file(lead, project, f"file {name}", junit([case("a")]), release_name=name))
        wanted[release].add(store_batch(lead, project, f"batch {name}", [result("a")], release_name=name))
    for release, runs in wanted.items():
        linked = {run["id"] for run in read(lead, f"releases/{release}", "The release")["linked_runs"]}
        assert linked == runs, "The release does not hold exactly the runs sent with its name"
        listed = {row["id"] for row in run_rows(lead, project, release_id=release)}
        assert listed == runs, "The run list by release differs from the runs sent with its name"
        for run in runs:
            assert run_of(lead, run)["release_id"] == release, "The run's page names another release"


def test_a_repeated_build_of_files_is_a_run_of_its_own(lead, new_project):
    project, other = new_project(), new_project()
    build = "ci-" + mark()
    first = store_file(lead, project, build, junit([case("a"), case("b", "failed", message="m")]), branch="main")
    kept = run_of(lead, first), outcomes(lead, first)
    second = store_file(lead, project, build, junit([case("a", "failed", message="m"), case("c")]), branch="main")
    rows = {row["build_number"]: row["id"] for row in run_rows(lead, project)}
    assert rows == {build: first, build + "-2": second}, "The second upload of a build is not a second run ending in -2"
    assert outcomes(lead, first) == kept[1], "A second upload of the build changed the first run's results"
    after = run_of(lead, first)
    for field in ("status", "total_tests", "passed_tests", "failed_tests", "build_number", "branch", "start_time"):
        assert after[field] == kept[0][field], f"A second upload of the build changed the first run's {field}"
    assert outcomes(lead, second) == [("a", "FAILED"), ("c", "PASSED")], "The second run does not hold its own results"
    away = store_file(lead, other, build, junit([case("d")]))
    assert [(row["id"], row["build_number"]) for row in run_rows(lead, other)] == [(away, build)], (
        "Another project's build number is affected by this one's"
    )
    assert outcomes(lead, away) == [("d", "PASSED")], "Another project's run holds this project's tests"
    assert len(run_rows(lead, project)) == 2, "An upload to another project added a run here"


def test_batches_join_only_with_the_same_ci_identity(lead, new_project):
    project, other = new_project(), new_project()
    build = "shared-" + mark()
    base = {"ci_provider": "github", "ci_repo": "acme/shop"}
    sent = {
        "plain": {},
        "base": base,
        "provider": {**base, "ci_provider": "gitlab"},
        "repository": {**base, "ci_repo": "acme/shop2"},
        "job": {**base, "jenkins_job": "job-1"},
        "another job": {**base, "jenkins_job": "job-2"},
        "run URL": {**base, "ci_run_url": "https://ci.example.test/1"},
        "another run URL": {**base, "ci_run_url": "https://ci.example.test/2"},
    }
    opened = {
        name: accept(post_batch(lead, project, build, [result("first " + name)], **extra))
        for name, extra in sent.items()
    }
    first = {name: finish(lead, receipt) for name, receipt in opened.items()}
    for name, run in first.items():
        clash = [each for each, its in first.items() if its == run and each != name]
        assert not clash, f"Batches of different CI identities share a run: {name} and {clash[0]}"
    more = {
        name: accept(
            post_batch(lead, project, build, [result("second " + name, "FAILED"), result("third " + name)], **extra)
        )
        for name, extra in sent.items()
    }
    for name, receipt in more.items():
        assert finish(lead, receipt) == first[name], f"A second batch with the same {name} identity got another run"
    assert {row["id"] for row in run_rows(lead, project)} == set(first.values()), (
        "The project lists other runs than the identities sent"
    )
    for name, run in first.items():
        assert outcomes(lead, run) == sorted(
            [("first " + name, "PASSED"), ("second " + name, "FAILED"), ("third " + name, "PASSED")]
        ), f"The run of the {name} identity does not hold exactly its batches' tests"
        shown = run_of(lead, run)
        assert (shown["total_tests"], shown["failed_tests"], shown["status"]) == (3, 1, "FAILED"), (
            "A joined run miscounts its tests"
        )
    away = store_batch(lead, other, build, [result("away")])
    assert away not in first.values(), "Two projects share the run of one build number"
    assert outcomes(lead, away) == [("away", "PASSED")], "Another project's run holds this project's tests"
    assert outcomes(lead, first["plain"])[0][0] == "first plain", "A batch for another project changed this run"


def test_a_batch_reads_back_as_sent(lead, project):
    words = ("one two ñ " * 100)[:1000]
    full = result(
        "carries everything",
        "FAILED",
        duration_ms=812,
        error_message="wanted 1\n  got 2 é\n",
        stack_trace="top\n\tinner ü\nlast",
        tags=["smoke", "größe", "p1"],
        started_at=f"{DAY}T10:00:00.250+02:00",
        finished_at=f"{DAY}T10:00:01.500+02:00",
        setup_ms=5,
        call_ms=800,
        teardown_ms=7,
        worker_id="gw3",
    )
    sent = [
        full,
        result(words),
        result("only a name"),
        result("zeroes", duration_ms=0, setup_ms=0, call_ms=0, teardown_ms=0),
        result("broken", "BROKEN", error_message="boom"),
        result("skipped", "SKIPPED"),
    ]
    sent[2] = {"test_name": "only a name", "status": "PASSED"}
    commits = [
        {"sha": "b" * 40, "author": "Zoë", "message": "fix the größe", "files": ["src/a.py", "docs/ü.md"]},
        {"sha": "c" * 40, "message": "two"},
    ]
    supplied = {"base": "a" * 40, "head": "b" * 40, "commits": commits}
    receipt = accept(post_batch(lead, project, "sent", sent, commit_range=supplied))
    assert receipt["total_results"] == len(sent), f"The answer counts {receipt['total_results']} of {len(sent)} results"
    run = finish(lead, receipt)
    stored = details(lead, run)
    assert set(stored) == {one["test_name"] for one in sent}, "The stored names are not those sent"
    for one in sent:
        body = stored[one["test_name"]]
        assert body["status"] == one["status"], f"A {one['status']} result is stored as {body['status']}"
        for field in ("class_name", "duration_ms", "error_message", "setup_ms", "call_ms", "teardown_ms", "worker_id"):
            assert body[field] == one.get(field), f"The {field} of a result reads back changed"
        if "suite_name" in one:
            assert body["suite_name"] == one["suite_name"], "The suite of a result reads back changed"
        assert body["execution"]["stack_trace"] == one.get("stack_trace"), (
            "The stack trace of a result reads back changed"
        )
        assert set(one.get("tags", ())) <= set(body["tags"] or ()), "A tag of a result is lost"
    assert same_moment(stored[full["test_name"]]["started_at"], f"{DAY}T08:00:00.250"), (
        "The start of a result reads back changed"
    )
    assert same_moment(stored[full["test_name"]]["finished_at"], f"{DAY}T08:00:01.500"), (
        "The finish of a result reads back changed"
    )
    assert stored["only a name"]["started_at"] is None, "A result without a start shows one"
    filed = store_file(lead, project, "filed", junit([case("a")]), commit_range=json.dumps(supplied))
    for route, each in (("batch", run), ("file", filed)):
        shown = read(lead, f"runs/{each}/commit-range", "The commit range")
        assert shown["source"] == "supplied", f"The commit range of a {route} is not marked supplied"
        assert (shown["base_commit"], shown["head_commit"]) == (supplied["base"], supplied["head"]), (
            f"The base or head of a {route} changed"
        )
        assert [(one["sha"], one["message"], one["author"], one["files"]) for one in shown["commits"]] == [
            (one["sha"], one["message"], one.get("author"), one.get("files", [])) for one in commits
        ], f"The commits of a {route} changed"


def test_a_deleted_run_takes_no_more_batches(admin, lead, project):
    build = "gone-" + mark()
    run = store_batch(lead, project, build, [result("a")])
    keep = store_batch(lead, project, "kept", [result("a")])
    # The run joined the project's default release, which guards it from deletion.
    release = run_of(lead, run)["release_id"]
    if release:
        expect(admin.http.delete(f"releases/{release}/test-runs/{run}"), 204)
    job = expect(admin.http.request("DELETE", "runs/" + run, json={"confirm": True, "reason": "test"}), 202).json()[
        "job_id"
    ]
    until(
        lambda: expect(admin.get(f"projects/{project}/deletion/jobs/{job}"), 200).json(),
        lambda body: body["finished_at"],
        "The deletion",
    )
    assert [row["id"] for row in run_rows(lead, project)] == [keep], "The deleted run is still listed"
    answer = post_batch(lead, project, build, [result("b")]).status_code
    assert answer == 409, f"A batch for a deleted run answered {answer}"
    assert [row["id"] for row in run_rows(lead, project)] == [keep], "The refused batch left a run"
    fresh = store_batch(lead, project, build + "-new", [result("b")])
    assert outcomes(lead, fresh) == [("b", "PASSED")], "A new build number after a deletion does not store its results"
