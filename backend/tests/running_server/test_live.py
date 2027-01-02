"""Live runs: who may stream, what is counted meanwhile, and what the finished run holds."""

import functools
import json
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from api_client import SetupFailed, expect
from live_support import (
    active,
    check_finished,
    finished,
    listed,
    live_counts,
    now_ms,
    result,
    run_page,
    single,
    stored_ids,
    tally,
)
from roles_support import ROLES, allowed, each, mark, refused, soon

DRAIN_SECONDS = 33


@pytest.fixture(scope="module", autouse=True)
def long_run(cast):
    """A run that starts with the first test here, so that the wait of the last one is shared."""
    started = {"at": time.monotonic()}
    try:
        lead = cast.person("QA_LEAD")
        started["lead"], started["project"] = lead, cast.project(lead)
        started["session"] = expect(
            lead.send(
                "POST",
                "stream/sessions",
                {"project_id": started["project"], "client_name": "slow", "build_number": "long"},
            ),
            201,
        ).json()
        started["first"] = [result(f"early {n}", ("PASSED", "FAILED")[n % 2]) for n in range(6)]
        started["http"] = cast.client()
        send_long(started, started["first"])
    except Exception as problem:  # only the test that needs it may fail over it
        started["problem"] = type(problem).__name__
    yield started
    if "session" in started:
        started["lead"].send("DELETE", "stream/sessions/" + started["session"]["session_id"])


def send_long(started, events):
    session = started["session"]
    expect(
        started["http"].post(
            "stream/events/batch",
            headers={"X-Session-Token": session["session_token"]},
            json={
                "session_id": session["session_id"],
                "run_id": session["run_id"],
                "batch_id": mark(),
                "events": events,
            },
        ),
        202,
    )


def test_a_session_and_its_batches_answer_as_described(team):
    opened = {}
    for how, project in (
        ("ID", team.project),
        ("name", team.name),
        ("upper-case name", team.name.upper()),
        ("lower-case name", team.name.lower()),
    ):
        session = team.session(project=project)
        answer = session.answer
        assert answer["project_id"] == team.project, f"A session opened by {how} names another project"
        assert answer["expires_in"] > 0, "A session says it lasts no time"
        assert answer["session_id"] and answer["session_token"] and answer["run_id"], "A session misses an identity"
        opened[session.run] = session
    assert len(opened) == 4, "Two sessions share a run"
    assert len({session.token for session in opened.values()}) == 4, "Two sessions share a token"
    assert set(active(team.viewer, team.project)) >= set(opened), "An open session is missing from the live list"
    session = next(iter(opened.values()))
    for amount in (1, 3, 1000):
        answer = allowed(
            session.post([result(f"n {amount} {n}") for n in range(amount)], mark()), f"A batch of {amount}", (202,)
        ).json()
        assert answer["accepted"] == amount, f"A batch of {amount} states another number accepted"
        assert (answer["run_id"], answer["session_id"]) == (session.run, session.id), "A batch names another run"
    for amount in (0, 1001):
        got = session.post([result(f"no {n}") for n in range(amount)], mark()).status_code
        assert got == 422, f"A batch of {amount} answered {got}"
    counts = soon(lambda: live_counts(team.viewer, team.project, session.run), lambda seen: seen[0] == 1004)
    assert counts[:2] == (1004, 1004), "The live totals differ from the batches accepted"
    context = {"v": 1, "env": {"SOMETHING_ELSE": "x"}}
    for what, body in (
        ("an unlisted variable", context),
        ("a hash that is none", {"v": 1, "dependency_fingerprints": {"poetry.lock": "short"}}),
    ):
        got = team.engineer.send(
            "POST", "stream/sessions", {"project_id": team.project, "client_name": "x", "run_context": body}
        ).status_code
        assert got == 422, f"Opening a session with a context holding {what} answered {got}"


def test_only_engineers_of_the_project_open_a_session(cast, team):
    opener = {"VIEWER": team.viewer, "QA_ENGINEER": team.engineer, "QA_LEAD": team.lead, "ADMIN": cast.admin}
    others = [role for role in ROLES if role not in opener]
    *made, stranger = cast.crowd(*others, "QA_LEAD")
    opener.update(zip(others, made))
    project = cast.project(opener["QA_LEAD"])
    cast.enrol(project, opener)
    engineers = ("QA_ENGINEER", "QA_LEAD", "ADMIN")
    for role in ROLES:
        if role not in engineers:
            answer = opener[role].send("POST", "stream/sessions", {"project_id": project, "client_name": "x"})
            refused(answer, f"Opening a live session as {role}", (403,))
    body = {"project_id": project, "client_name": "x"}
    refused(team.outsider.send("POST", "stream/sessions", body), "Opening a live session from outside the project")
    refused(team.key(team.other).post("stream/sessions", json=body), "Opening a session with another project's key")
    refused(team.key(project, "project:read").post("stream/sessions", json=body), "Opening a session with a read key")
    refused(team.nobody.post("stream/sessions", json=body), "Opening a session without signing in", (401, 403))
    assert active(cast.admin, project) == {}, "A refused session is in the live list"
    assert cast.admin.runs(project) == [], "A refused session left a run"

    sessions = {role: team.session(opener[role], project) for role in engineers}
    assert set(active(opener["VIEWER"], project)) == {session.run for session in sessions.values()}, (
        "The live list does not hold exactly the sessions that were opened"
    )
    run = sessions["QA_ENGINEER"]
    status = "stream/sessions/" + run.id
    for role in ROLES:
        seen = allowed(opener[role].get(status), f"The session status as {role} of the project").json()
        assert (seen["run_id"], seen["project_id"]) == (run.run, project), "The session status names another run"
        for path, name in (("agents/active-runs", "active_runs"), ("stream/active", "sessions")):
            rows = expect(opener[role].get(path), 200).json()[name]
            assert run.run in {row["run_id"] for row in rows}, f"{path} as {role} misses a run of their project"
    allowed(team.key(project).get(status), "The session status with a streaming key of the project")
    refused(team.key(team.other).get(status), "The session status with another project's key")
    for person, who in ((team.outsider, "an engineer"), (stranger, "a lead")):
        refused(person.get(status), f"The session status as {who} from outside")
        refused(person.get("stream/active", project_id=project), f"The live list as {who} from outside")
        for path in ("agents/active-runs", "stream/active"):
            assert project not in expect(person.get(path), 200).text, f"{path} shows {who} a foreign run"
    stream = team.outsider.get("stream/sse/" + project)
    refused(stream, "The live stream as an engineer from outside")


def test_events_need_the_token_of_their_own_session(team):
    first, second = team.session(), team.session()
    foreign = team.session(team.lead, team.other)
    for number, session in enumerate((first, second, foreign), 1):
        session.send(*(result(f"kept {n}") for n in range(number)))
    stray = [result("stray", "FAILED")]
    altered = first.token[:-1] + ("A" if first.token[-1] != "A" else "B")
    for what, token in (
        ("no", None),
        ("an empty", ""),
        ("a made up", "x" * len(first.token)),
        ("an altered", altered),
        ("a shortened", first.token[:-1]),
    ):
        got = first.post(stray, mark(), token=token).status_code
        assert 400 <= got < 500, f"Events with {what} token answered {got}"
    for target, what in ((second, "another session"), (foreign, "a session of another project")):
        for more, name in (
            ({"session": target.id, "run": target.run}, "session and run"),
            ({"session": target.id}, "session"),
            ({"run": target.run}, "run"),
        ):
            got = first.post(stray, mark(), **more).status_code
            assert 400 <= got < 500, f"A token used for the {name} of {what} answered {got}"
    for number, session in enumerate((first, second, foreign), 1):
        reader, project = (team.lead, team.other) if session is foreign else (team.viewer, team.project)
        assert live_counts(reader, project, session.run) == (number, number, 0, 0, 0), (
            "Refused events changed the live totals"
        )
        assert listed(reader, session.run) == ([(f"kept {n}", "PASSED") for n in range(number)], number), (
            "Refused events are in a run's test list"
        )


def test_live_totals_follow_what_was_sent(team):
    """Two runs stream at once, so that one never shows in the other."""
    suites = "Alpha " + mark(), "beta " + mark()
    one, two = (team.session(suite_name=suite) for suite in suites)
    script = [
        (one, [result("a 0", suite_name=suites[0]), result("a 1", suite_name=suites[0])]),
        (two, [result("a 0", "FAILED", suite_name=suites[1])]),
        (one, [result("b 0", "FAILED", suite_name=suites[0]), result("b 1", "SKIPPED", suite_name="Gamma")]),
        (two, [result(f"c {n}", "BROKEN", suite_name=suites[1]) for n in range(3)]),
        (one, [result("d 0", "BROKEN", suite_name="Gamma"), result("d 1", "FAILED", suite_name="Gamma")]),
    ]
    for turn, (session, events) in enumerate(script):
        session.send(*events)
        for shown in (one, two):
            wanted = tally(shown.sent)
            got = soon(functools.partial(live_counts, team.viewer, team.project, shown.run), wanted.__eq__)
            assert got == wanted, f"After batch {turn} the live totals are {got} instead of {wanted}"
            names = (sorted((e["test_name"], e["status"]) for e in shown.sent), len(shown.sent))
            assert soon(functools.partial(listed, team.viewer, shown.run), names.__eq__) == names, (
                "The test list of a streaming run differs from what was sent"
            )
            assert run_page(team.viewer, shown.run)["status"] == "IN_PROGRESS", (
                "A run that still streams does not read IN_PROGRESS"
            )

    # Noise counts for nothing.
    noise = [
        {"event_type": kind, "test_name": "noise", "class_name": "Live"}
        for kind in ("live_heartbeat", "log", "metric", "test_start")
    ]
    for event in noise:
        one.send(event)
        assert live_counts(team.viewer, team.project, one.run) == tally(one.sent), (
            f"A {event['event_type']} event changed the live totals"
        )
    assert listed(team.viewer, one.run)[1] == len(one.sent), "An event that is no result is in the test list"

    # A batch sent again under its own ID counts once, and two different ones both count.
    batch = mark()
    again = [result("again", "FAILED", suite_name=suites[0], timestamp_ms=now_ms())]
    for _ in range(3):
        got = one.post(again, batch).status_code
        assert got in (200, 202), f"A batch sent again answered {got}"
    one.sent += again
    one.send(result("more", suite_name=suites[0]))
    counts = live_counts(team.viewer, team.project, one.run)
    assert counts == tally(one.sent), f"With a repeated batch the live totals are {counts}, not {tally(one.sent)}"

    # Filters of the test list see results that are not stored yet.
    for status in ("PASSED", "FAILED", "BROKEN", "SKIPPED"):
        wanted = sorted((e["test_name"], e["status"]) for e in one.sent if e["status"] == status)
        assert listed(team.viewer, one.run, status=status) == (wanted, len(wanted)), (
            f"Filtering a streaming run by {status} gives other tests"
        )
    for suite in (suites[0], "Gamma"):
        wanted = sorted((e["test_name"], e["status"]) for e in one.sent if e["suite_name"] == suite)
        assert listed(team.viewer, one.run, suite=suite) == (wanted, len(wanted)), (
            "Filtering a streaming run by suite gives other tests"
        )

    rows = active(team.viewer, team.project)
    for session, suite in ((one, suites[0]), (two, suites[1])):
        row = rows[session.run]
        page = run_page(team.viewer, session.run)
        assert row["project_id"] == team.project and row["suite_name"] == suite, (
            "A live run shows another project or suite"
        )
        assert row["build_number"] == page["build_number"], "The live list and the run page name different builds"
        assert row["completed_at"] is None, "A streaming run has a completion time"
        for spelled in (suite.upper(), f"  {suite.lower()} "):
            assert set(active(team.viewer, team.project, suite_name=spelled)) == {session.run}, (
                "Filtering the live list by suite gives other runs"
            )
    for part in ("regression-diff", "duration-regressions"):
        allowed(team.viewer.get(f"runs/{one.run}/{part}"), f"{part} of a streaming run")

    # An administrator cannot delete it while it streams.
    got = team.cast.admin.send("DELETE", "runs/" + one.run, {"confirm": True, "reason": "a test"}).status_code
    assert 400 <= got < 500, f"Deleting a streaming run answered {got}"
    assert run_page(team.viewer, one.run)["status"] == "IN_PROGRESS", "The refused deletion ended the run"
    for session in (one, two):
        expect(session.close(), 204)
        check_finished(team.viewer, session.run, session.sent, "FAILED", "A run that streamed beside another")


def test_a_finished_live_run_holds_everything_that_was_sent(team):
    release, build = "Live release " + mark(), "build " + mark()
    facts = {
        "branch": "feature/größe",
        "commit_hash": "a1" * 20,
        "ci_provider": "gitlab",
        "ci_repo": "team/repo",
        "pr_number": 4217,
        "ci_actor": "someone",
        "ci_run_url": "https://ci.example.com/run/9",
    }
    session = team.session(
        build_number=build, suite_name="Main suite", framework="pytest", release_name=release, **facts
    )
    states = ("PASSED", "PASSED", "FAILED", "SKIPPED", "BROKEN")
    special = ["größe 日本 🚦", "  x[a-b] <c> & \"d\" 'e' \\ %20 ", "n" * 1000, "ü" * 1000, "a/b?c=d#e"]
    events = [result(name, states[n % 5]) for n, name in enumerate(special)]
    events += [result(f"case {n}", states[(n * 7) % 5], class_name=f"Class{n % 4}") for n in range(420)]
    for start in range(0, len(events), 85):
        session.send(*events[start : start + 85])
    wanted = tally(events)
    assert live_counts(team.viewer, team.project, session.run) == wanted, "The last live totals differ from the results"
    answer = session.close()
    assert answer.status_code == 204, "Closing a session failed"
    check_finished(team.viewer, session.run, events, "FAILED", "The finished live run")

    # All the views agree.
    def views():
        page = run_page(team.viewer, session.run)
        rows = expect(team.viewer.get("runs", project_id=team.project, size=500, q=build), 200).json()["items"]
        live = active(team.viewer, team.project, days=1).get(session.run) or {}
        return page, rows, live

    page, rows, live = views()
    assert [row["id"] for row in rows] == [session.run], "One session did not make exactly one run"
    assert rows[0]["status"] == page["status"] == "FAILED", "The run list shows another status than the run page"
    names = ("total", "passed", "failed", "broken", "skipped")
    assert tuple(rows[0][name + "_tests"] for name in names) == wanted, "The run list counts differently"
    assert tuple(live.get(name) for name in names) == wanted, "The live list counts the finished run differently"
    assert live["status"] == "completed" and live["completed_at"], "The live list does not mark the run as completed"
    assert page["build_number"] == build, "The run has another build number than its session"
    for name, value in facts.items():
        assert page[name] == value, f"The {name} given with the session reads differently on the run"
    assert "Main suite" in (page["primary_suite_name"], *page["suite_names"]), "The run lost the suite of its session"
    releases = expect(team.viewer.get("releases", project_id=team.project), 200).json()["items"]
    mine = [row for row in releases if row["name"] == release]
    assert len(mine) == 1 and mine[0]["test_run_count"] == 1, "The run is not attached to the release it names"
    held = {
        row["id"]
        for row in expect(team.viewer.get("runs", project_id=team.project, release_id=mine[0]["id"]), 200).json()[
            "items"
        ]
    }
    assert held == {session.run}, "The release does not hold exactly the run that names it"
    for status in set(states):
        assert listed(team.viewer, session.run, status=status)[1] == wanted[names.index(status.lower())], (
            f"The finished run filtered by {status} has another total"
        )
    answer = team.engineer.send("POST", f"runs/{session.run}/recover-live")
    assert answer.status_code == 422, f"Recovering a complete run answered {answer.status_code}"
    check_finished(team.viewer, session.run, events, "FAILED", "The run read again after a refused recovery")


def test_both_ways_of_ending_give_the_same_run(team):
    kinds = {
        "only passes": (["PASSED"] * 3, "PASSED"),
        "passes and skips": (["PASSED", "SKIPPED"], "PASSED"),
        "one failure": (["PASSED", "FAILED", "PASSED"], "FAILED"),
        "one broken": (["PASSED", "BROKEN"], "FAILED"),
        "only skips": (["SKIPPED"] * 2, "STOPPED"),
        "nothing": ([], "STOPPED"),
    }
    runs = []
    for kind, (states, status) in kinds.items():
        for way in ("close", "complete"):
            session = team.session(build_number=f"{kind} {way} {mark()}")
            if states:
                session.send(*(result(f"t {n}", state) for n, state in enumerate(states)))
                page = run_page(team.viewer, session.run)
                assert page["status"] == "IN_PROGRESS", f"A streaming run with {kind} does not read IN_PROGRESS"
            allowed(getattr(session, way)(), f"Ending a run by {way}")
            runs.append((session, status, f"A run with {kind} ended by {way}"))
    announced = team.session(total_tests=10)
    announced.send(result("t 0"), result("t 1"), result("t 2", "SKIPPED"))
    announced.close()
    runs.append((announced, "PASSED", "A run that announced more tests than it ran"))

    def check(ended):
        session, status, what = ended
        check_finished(team.viewer, session.run, session.sent, status, what)

    each(runs, check)

    def check_closed(ended):
        """Its tests can be opened, and it takes no more results, however it was ended."""
        session, _, what = ended
        for name, key in stored_ids(team.viewer, session.run).items():
            allowed(team.viewer.get(f"runs/{session.run}/tests/{key}"), f"{what}: opening {name}")
        refused(session.post([result("late")], mark()), f"{what}: a late result", (401, 404, 409))

    each(runs, check_closed)

    # Ending them once more changes nothing.
    count = len(expect(team.viewer.get("runs", project_id=team.project, size=500), 200).json()["items"])
    for session, _, what in runs:
        for way in ("close", "complete"):
            assert getattr(session, way)().status_code < 500, f"{what}: ending it again by {way} broke"

    def check_again(ended):
        session, status, what = ended
        check((session, status, what + ", ended again,"))
        assert run_page(team.viewer, session.run)["build_number"] == session.build, f"{what} changed its build number"

    each(runs, check_again)
    assert len(expect(team.viewer.get("runs", project_id=team.project, size=500), 200).json()["items"]) == count, (
        "Ending a run again made another one"
    )


def test_a_repeated_batch_is_stored_once(team):
    for way in ("close", "complete"):
        session, batches = team.session(), [mark() for _ in range(3)]
        sent = [
            [result(f"b {turn} {n}", ("PASSED", "FAILED")[n % 2], timestamp_ms=now_ms()) for n in range(4)]
            for turn in range(3)
        ]
        for turn, events in enumerate(sent):
            for _ in range(2):
                answer = session.post(events, batches[turn])
                assert answer.status_code in (200, 202), "A batch sent again was refused"
        # A late retry of the first batch, after others.
        answer = session.post(sent[0], batches[0])
        assert answer.status_code in (200, 202), "A late retry of a batch was refused"
        everything = sum(sent, [])
        assert live_counts(team.viewer, team.project, session.run) == tally(everything), (
            "A repeated batch shows in the live totals"
        )
        getattr(session, way)()
        check_finished(team.viewer, session.run, everything, "FAILED", f"A run with repeated batches ended by {way}")


def when(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def test_details_of_a_live_result_read_back(team):
    session, start = team.session(), now_ms() - 20_000
    trace = "Traceback:\n  at größe (file.py:12)\n    assert 1 == 2"
    detailed = [
        result("quick", class_name="pkg.Quick", suite_name="Suite A", duration_ms=0),
        result(
            "slow",
            "FAILED",
            class_name="pkg.Slow",
            suite_name="Suite B",
            duration_ms=4321,
            error_message="expected 1\nbut größe was 2",
            stack_trace=trace,
        ),
        result(
            "long",
            "BROKEN",
            class_name="C" * 500,
            suite_name="S" * 500,
            duration_ms=3_600_000,
            error_message="e" * 3000,
        ),
    ]
    timed = result(
        "timed",
        started_at_ms=start,
        timestamp_ms=start + 7000,
        duration_ms=6000,
        setup_ms=400,
        call_ms=6000,
        teardown_ms=600,
        worker_id="gw7",
    )
    old = result("old", timestamp_ms=start - 10 * 365 * 86_400_000, started_at_ms=start - 10 * 365 * 86_400_000 - 1000)
    future = result(
        "future", timestamp_ms=start + 10 * 365 * 86_400_000, started_at_ms=start + 10 * 365 * 86_400_000 - 1000
    )
    session.send(*detailed, timed, old, future)
    session.close()
    finished(team.viewer, session.run, session.sent)
    ids = stored_ids(team.viewer, session.run)
    assert set(ids) == {event["test_name"] for event in session.sent}, "The finished run lost a test"

    def detail(name):
        return allowed(team.viewer.get(f"runs/{session.run}/tests/{ids[name]}/rich-detail"), "A test's detail").json()

    for event in detailed:
        shown = detail(event["test_name"])
        for field in ("status", "class_name", "suite_name", "duration_ms"):
            assert shown[field] == event[field], f"The {field} of a live result reads back differently"
        for field in ("error_message", "stack_trace"):
            assert (shown["execution"][field] or None) == event.get(field), (
                f"The {field} of a live result reads back differently"
            )
    shown = detail("timed")
    assert shown["timing_source"] == "live", "A live result's timing is not marked as live"
    begun = datetime.fromtimestamp(start / 1000, timezone.utc)
    for field, wanted in (("started_at", begun), ("finished_at", begun + timedelta(seconds=7))):
        assert shown[field] and abs(when(shown[field]) - wanted) < timedelta(seconds=1), (
            f"The {field} of a live result is not its event time"
        )
    for field in ("setup_ms", "call_ms", "teardown_ms", "worker_id"):
        assert shown[field] == timed[field], f"The {field} of a live result reads back differently"
    for name in ("old", "future"):
        shown = detail(name)
        for field in ("started_at", "finished_at"):
            assert shown[field] is None or abs(when(shown[field]) - begun) < timedelta(days=1), (
                f"A clock ten years off was stored as {field}"
            )


def test_a_key_streams_only_into_its_own_project(team):
    mine, theirs = team.key(team.project), team.key(team.other)
    run, build = "ci-" + mark(), "keyed " + mark()

    def send(http, events, name=run, **more):
        return http.post("stream/ingest", json={"run_id": name, "events": events, "batch_id": mark(), **more})

    refused(send(team.key(None), [result("x")]), "Streaming with a key of no project", (401, 403))
    refused(send(team.engineer.http, [result("x")]), "Streaming with a sign-in", (401, 403))
    refused(send(team.nobody, [result("x")]), "Streaming without anything", (401, 403))
    refused(send(team.key(team.project, "project:read"), [result("x")]), "Streaming with a read key", (403,))
    meta = {
        "build_number": build,
        "branch": "main-2",
        "commit_hash": "b2" * 20,
        "release_name": "Keyed " + run,
        "framework": "pytest",
    }
    got = send(mine, [result("x")], "bad-" + mark(), meta={"run_context": {"v": 1, "env": {"OTHER": "x"}}}).status_code
    assert got == 422, f"Streaming with a broken run context answered {got}"

    first = allowed(
        send(mine, [result("m 0"), result("m 1", "FAILED")], meta=meta), "Streaming with a key", (202,)
    ).json()
    second = allowed(send(mine, [result("m 2", "SKIPPED")], meta=meta), "Streaming again", (202,)).json()
    assert (first["created_session"], second["created_session"]) == (True, False), (
        "Not exactly the first call for a run opened its session"
    )
    assert first["session_id"] == second["session_id"], "Two calls for one run have two sessions"
    assert (first["accepted"], second["accepted"], first["run_id"]) == (2, 1, run), "A keyed answer states other facts"
    other = allowed(
        send(theirs, [result("m 0", "BROKEN")]), "Streaming the same run ID with another key", (202,)
    ).json()
    assert other["created_session"] is True and other["session_id"] != first["session_id"], (
        "Two projects share a session because their run IDs are equal"
    )

    def find(reader, project, number):
        rows = active(reader, project)
        return [row["test_run_id"] for row in rows.values() if row["build_number"] == number and row["test_run_id"]]

    own = soon(lambda: find(team.lead, team.project, build), bool)
    foreign = soon(lambda: find(team.lead, team.other, run), bool)
    assert len(own) == 1, "The keyed run is not in the live list under the build number it gave"
    assert len(foreign) == 1, "A keyed run without a build number is not listed under its run ID"
    assert own != foreign, "The runs of two projects are one"
    rows = expect(team.viewer.get("runs", project_id=team.project, size=100), 200).json()["items"]
    assert [row["status"] for row in rows if row["id"] == own[0]] == ["IN_PROGRESS"], (
        "The run list does not show a keyed run while it streams"
    )
    for http in (mine, theirs):
        allowed(send(http, [{"event_type": "run_complete"}]), "Completing a keyed run")
    check_finished(
        team.viewer,
        own[0],
        [result("m 0"), result("m 1", "FAILED"), result("m 2", "SKIPPED")],
        "FAILED",
        "The run streamed with a key",
    )
    check_finished(team.lead, foreign[0], [result("m 0", "BROKEN")], "FAILED", "The other project's run")
    page = run_page(team.viewer, own[0])
    assert page["project_id"] == team.project, "The keyed run is in another project"
    for field in ("build_number", "branch", "commit_hash"):
        assert page[field] == meta[field], f"The {field} of a keyed stream reads back differently"
    assert run_page(team.lead, foreign[0])["build_number"] == run, "Without a build number the run ID is not used"
    releases = expect(team.viewer.get("releases", project_id=team.project), 200).json()["items"]
    assert [row["test_run_count"] for row in releases if row["name"] == meta["release_name"]] == [1], (
        "The keyed run is not attached to the release it names"
    )


def test_single_events_count_once_each(team):
    http, run, build = team.key(team.project), "one-" + mark(), "single " + mark()

    def send(kind, name=run, sender=http, **more):
        return single(sender, name, {"type": kind, **more})

    def test(name, status="PASSED", **more):
        return {"kind": "test_result", "test_name": name, "status": status, "duration_ms": 5, **more}

    refused(send(**test("no"), sender=team.nobody), "A single event without a credential", (401, 403))
    refused(send(**test("no"), sender=team.key(team.project, "project:read")), "A single event with a read key", (403,))

    # The event names the other project; the key decides.
    before = set(active(team.lead, team.other))
    allowed(send("run_start", project_id=team.other, build_number=build, total_tests=0), "Starting a run", (202,))
    for _ in range(3):
        allowed(send(**test("same", event_id="e-1")), "One event sent again", (202,))
    allowed(send(**test("second", "FAILED")), "A result without an event ID", (202,))
    allowed(send(**test("third", "SKIPPED")), "Another result without an event ID", (202,))
    wanted = (3, 1, 1, 0, 1)

    def find(number):
        return [row for row in active(team.viewer, team.project).values() if row["build_number"] == number]

    rows = soon(lambda: find(build), lambda seen: seen and seen[0]["total"] == 3)
    assert len(rows) == 1, "The run of single events is not once in the project of its key"
    assert tuple(rows[0][name] for name in ("total", "passed", "failed", "broken", "skipped")) == wanted, (
        "The live totals of single events are wrong"
    )
    assert set(active(team.lead, team.other)) == before, "An event reached the project it names instead of its key's"
    stored = rows[0]["test_run_id"]
    allowed(send("run_complete"), "Completing a run", (202,))
    results = [result("same"), result("second", "FAILED"), result("third", "SKIPPED")]
    check_finished(team.viewer, stored, results, "FAILED", "The run of single events")
    got = send(**test("late")).status_code
    assert got == 409, f"A result for a completed run answered {got}"

    again = "single again " + mark()
    allowed(send("run_start", build_number=again, total_tests=0), "Starting a run under a used ID", (202,))
    allowed(send(**test("fresh")), "A result of the second run", (202,))
    rows = soon(lambda: find(again), lambda seen: seen and seen[0]["total"] == 1)
    assert len(rows) == 1 and rows[0]["test_run_id"] != stored, "A new start under a used ID made no new run"
    allowed(send("run_complete"), "Completing the second run", (202,))
    check_finished(team.viewer, rows[0]["test_run_id"], [result("fresh")], "PASSED", "The second run under one ID")
    check_finished(team.viewer, stored, results, "FAILED", "The first run under one ID")


def test_http_exchanges_stay_with_their_live_test(team):
    session, other = team.session(), team.session()
    session.send(result("calls"), result("quiet"))
    other.send(result("calls"))

    def body(**more):
        return {
            "session_id": session.id,
            "run_id": session.run,
            "test_name": "calls",
            "class_name": "Live",
            "exchanges": [
                {
                    "method": "POST",
                    "url": f"https://api.example.com/orders/{n}",
                    "status": 201 + n,
                    "duration_ms": 30 + n,
                }
                for n in range(2)
            ],
            **more,
        }

    stray = {"exchanges": [{"method": "DELETE", "url": "https://api.example.com/stray", "status": 500}]}
    path = "stream/http-exchanges"
    for run in (other.run, "made-up", mark()):
        got = team.engineer.send("POST", path, body(run_id=run, **stray)).status_code
        assert 400 <= got < 500, f"Exchanges under another run ID answered {got}"
    refused(team.outsider.send("POST", path, body(**stray)), "Exchanges from outside the project")
    refused(team.viewer.send("POST", path, body(**stray)), "Exchanges as a viewer")
    refused(team.key(team.other).post(path, json=body(**stray)), "Exchanges with another project's key")
    refused(team.nobody.post(path, json=body(**stray)), "Exchanges without signing in", (401, 403))
    allowed(team.engineer.send("POST", path, body()), "Exchanges of a live test", (202,))
    for one in (session, other):
        one.close()
        finished(team.viewer, one.run, one.sent)

    def stored(one, name):
        test = stored_ids(team.viewer, one.run)[name]
        answer = team.viewer.get(f"runs/{one.run}/tests/{test}/http-exchanges")
        return allowed(answer, "Reading a test's exchanges").json()["items"]

    kept = soon(lambda: stored(session, "calls"), bool)
    assert [(row["method"], row["url"], row["status"], row["duration_ms"]) for row in kept] == [
        ("POST", "https://api.example.com/orders/0", 201, 30),
        ("POST", "https://api.example.com/orders/1", 202, 31),
    ], "The exchanges of a live test read back differently"
    assert stored(session, "quiet") == [] and stored(other, "calls") == [], "Exchanges are on another test or run"


class Reader(threading.Thread):
    """One connection to the project's live stream."""

    def __init__(self, person, project):
        super().__init__(daemon=True)
        self.person, self.project, self.seen = person, project, []
        self.stop, self.ready, self.problem = threading.Event(), threading.Event(), None
        self.start()

    def run(self):
        try:
            with self.person.http.stream("GET", "stream/sse/" + self.project, timeout=20) as answer:
                self.problem = None if answer.status_code == 200 else f"HTTP {answer.status_code}"
                for line in answer.iter_lines():
                    if line.startswith("data:"):
                        self.seen.append(json.loads(line[5:]))
                        self.ready.set()
                    if self.stop.is_set():
                        return
        except Exception as problem:  # reported by the test, not by the thread
            self.problem = self.problem or type(problem).__name__

    def of(self, run):
        """What was said about one run: the numbers of each message."""
        names = ("type", "total", "passed", "failed", "broken", "skipped")
        return [
            tuple(event.get(name) for name in names)
            for event in self.seen
            if event.get("run_id") == run and event["type"] != "initial_state"
        ]


def test_two_readers_of_the_live_stream_agree(team):
    refused(team.outsider.get("stream/sse/" + team.project), "The live stream from outside the project")
    refused(team.nobody.get("stream/sse/" + team.project), "The live stream without signing in", (401, 403))
    session = team.session()
    status = "stream/sessions/" + session.id
    seen = [
        allowed(person.get(status), "The session status").json()["run_id"] for person in (team.viewer, team.engineer)
    ]
    assert seen == [session.run] * 2, "Two readers of a session's status see different runs"
    refused(team.outsider.get(status), "The session status from outside the project")

    readers = [Reader(person, team.project) for person in (team.viewer, team.engineer)]
    guest = Reader(team.lead, team.project)
    try:
        for reader in (*readers, guest):
            if not reader.ready.wait(20):
                raise SetupFailed(f"the live stream did not open: {reader.problem}")
        session.send(result("s 0"), result("s 1", "FAILED"))
        soon(lambda: guest.of(session.run), bool, 20)
        guest.stop.set()
        session.send(result("s 2", "SKIPPED"))
        late = Reader(team.lead, team.project)
        readers.append(late)
        late.ready.wait(20)
        session.send(result("s 3"), result("s 4", "BROKEN"))
        wanted = tally(session.sent)
        for reader in readers:
            last = soon(lambda: reader.of(session.run)[-1:], lambda got: got and got[0][1:] == wanted, 20)
            assert last and last[0][1:] == wanted, "A reader of the live stream did not get the final counts"
        both = soon(lambda: [reader.of(session.run) for reader in readers[:2]], lambda got: got[0] == got[1], 20)
        assert both[0] == both[1], "Two readers received different events"
        session.close()
        for reader in readers:
            last = soon(lambda: reader.of(session.run)[-1], lambda got: got[0] == "live_run_complete", 20)
            assert last == ("live_run_complete", *wanted), (
                f"A reader of the live stream was not told of the end: {last}"
            )
    finally:
        for reader in (*readers, guest):
            reader.stop.set()
    for person in (team.viewer, team.lead):
        check_finished(person, session.run, session.sent, "FAILED", "A run whose reader came back")


def test_a_long_live_run_keeps_what_came_before_and_after(long_run):
    """Waits until the first results have been moved out of the buffer. The wait starts with the module."""
    if "problem" in long_run:
        raise SetupFailed(long_run["problem"])
    lead, run = long_run["lead"], long_run["session"]["run_id"]
    time.sleep(max(0, long_run["at"] + DRAIN_SECONDS - time.monotonic()))
    first = long_run["first"]
    assert live_counts(lead, long_run["project"], run) == tally(first), "The live totals changed while nothing was sent"
    assert listed(lead, run)[1] == len(first), "Storing early results changed the test list of a streaming run"
    later = [result(f"later {n}", ("SKIPPED", "BROKEN", "PASSED")[n % 3]) for n in range(5)]
    send_long(long_run, later)
    everything = first + later
    assert live_counts(lead, long_run["project"], run) == tally(everything), "The live totals miss a part of a long run"
    names = listed(lead, run)
    assert names == (sorted((e["test_name"], e["status"]) for e in everything), len(everything)), (
        "The test list of a long streaming run misses or repeats a test"
    )
    assert run_page(lead, run)["status"] == "IN_PROGRESS", "A long run ended by itself"
    expect(lead.send("DELETE", "stream/sessions/" + long_run["session"]["session_id"]), 204)
    check_finished(lead, run, everything, "FAILED", "A long live run")
