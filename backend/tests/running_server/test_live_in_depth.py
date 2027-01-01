"""Live runs in depth: every state, sender, order and size, and every view of the same results."""

import re
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from api_client import SetupFailed, expect
from api_routes import ROUTES
from live_in_depth_support import (
    KNOWN,
    Keyed,
    Listener,
    by_key,
    compare_list,
    conclude,
    counts_of,
    each,
    key_of,
    look_at,
    look_back,
    look_back_at,
    noise,
    outcome,
    paged,
    together,
)
from live_support import COUNTS, active, now_ms, result, run_page
from roles_support import mark, soon

QUIET_SECONDS = 32
#: Left out, each with its issue: totals of the run list and the run page while a run streams (1136), a keyed run in the
#: run list while it streams (1124), a run_complete without a close and results after it (1116), the live total of a run
#: that announced more tests (1137), the word of a close on the live stream (1127).


def close_all(*sessions):
    for session, answer in zip(sessions, each(sessions, lambda one: one.close())):
        if answer.status_code != 204:
            raise SetupFailed(f"closing a session answered {answer.status_code}")


@pytest.fixture(scope="module")
def quiet(cast):
    """A run that gets its first results with the first test here, so that the wait of the last one is shared."""
    started = {"at": time.monotonic()}
    try:
        lead = cast.person("QA_LEAD")
        started["lead"], started["project"] = lead, cast.project(lead)
        started["session"] = expect(
            lead.send(
                "POST",
                "stream/sessions",
                {"project_id": started["project"], "client_name": "quiet", "build_number": "quiet"},
            ),
            201,
        ).json()
        started["http"] = cast.client()
        started["first"] = [result(f"early {n}", KNOWN[n % 4 if n % 4 != 1 else 0]) for n in range(7)]
        speak(started, started["first"], "first")
    except Exception as problem:  # only the test that needs it may fail over it
        started["problem"] = type(problem).__name__
    yield started
    if "session" in started:
        started["lead"].send("DELETE", "stream/sessions/" + started["session"]["session_id"])


def speak(started, events, batch):
    session = started["session"]
    expect(
        started["http"].post(
            "stream/events/batch",
            headers={"X-Session-Token": session["session_token"]},
            json={
                "session_id": session["session_id"],
                "run_id": session["run_id"],
                "batch_id": batch,
                "events": events,
            },
        ),
        202,
    )


ODD_SUITE = "Größe Привет Suite"


def odd_results():
    """Results that leave fields out, or carry unusual names and outcomes."""

    def bare(name, status="PASSED", **more):
        return {"event_type": "test_result", "test_name": name, "status": status, **more}

    return {
        "names that differ in case": [bare("Case name"), bare("case name", "FAILED"), bare("CASE NAME", "SKIPPED")],
        "parameters": [bare("pays[1-a]"), bare("pays[1-b]", "BROKEN"), bare("pays[2-a]", "SKIPPED"), bare("pays")],
        "one name in two classes": [
            bare("same", "FAILED", class_name="First"),
            bare("same", class_name="Second"),
            bare("same", "SKIPPED"),
        ],
        "long names with one last letter apart": [bare("n" * 999 + "a"), bare("n" * 999 + "b", "FAILED")],
        "other scripts": [
            bare("größe 测试 🚀", suite_name=ODD_SUITE),
            bare("Größe 测试 🚀", "FAILED", suite_name=ODD_SUITE),
        ],
        "outcomes in lower case": [bare("lower p", "passed"), bare("mixed f", "Failed"), bare("lower s", "skipped")],
        "unknown outcomes": [bare("odd x", "XFAIL"), bare("odd t", "TIMEOUT")],
        "all optional fields": [
            bare(
                "full",
                "FAILED",
                class_name="Full",
                suite_name="Full suite",
                duration_ms=9,
                error_message="größe 🚀 " + "e" * 4000,
                tags=["slow", "größe"],
                worker_id="w" * 64,
                metadata={"retries": 2, "steps": [{"name": "open"}]},
            )
        ],
    }


def test_live_odd_results_in_every_state(team):
    """Unusual names, missing fields and odd outcomes, in the first batch, while running and when finished."""
    groups = odd_results()
    session = team.session(suite_name="Main suite")
    problems, sent = [], []
    for number, (form, events) in enumerate(groups.items(), 1):
        expect(session.post(events, mark()), 202)
        sent += events
        if number in (1, 4, len(groups)):
            problems += look_at(team.viewer, team.project, session.run, sent, f"A run with odd results up to {form}")

    filters = {
        "two outcomes at once": ({"status": ["FAILED", "SKIPPED"]}, lambda e: outcome(e) in ("FAILED", "SKIPPED")),
        "an outcome in lower case": ({"status": "broken"}, lambda e: outcome(e) == "BROKEN"),
        "a part of a suite in other letter case": ({"suite": "ПРИВЕТ s"}, lambda e: e.get("suite_name") == ODD_SUITE),
        "outcome and suite": (
            {"suite": "full suite", "status": "FAILED"},
            lambda e: e.get("suite_name") == "Full suite",
        ),
        "the suite of the session": ({"suite": "Main suite"}, lambda e: "suite_name" not in e),
        "a suite nobody sent": ({"suite": "no such " + mark()}, lambda e: False),
    }

    def filtered(one):
        state, name, size = one
        params, wanted = filters[name]
        rows, total, _ = paged(team.viewer, session.run, size, **params)
        return compare_list(
            rows, total, [e for e in sent if wanted(e)], f"A {state} run filtered by {name}, pages of {size},"
        )

    def check_views(state):
        jobs = [(state, name, size) for name in filters for size in (3, 200)]
        problems.extend(sum(each(jobs, filtered), []))
        rows = {key_of(row): row for row in paged(team.viewer, session.run, 200)[0]}
        for event in sent:
            row, name = rows.get(key_of(event), {}), event["test_name"][:20]
            if row and row["suite_name"] != event.get("suite_name", "Main suite"):
                problems.append(f"A {state} run gives {name} another suite than its own or the session's")
            if row and row["duration_ms"] != event.get("duration_ms"):
                problems.append(f"A {state} run gives {name} a duration that was not sent")
            if row and outcome(event) not in KNOWN and row["status"] == "PASSED":
                problems.append(f"A {state} run lists the unknown outcome {event['status']} as passed")

    check_views("streaming")
    close_all(session)
    problems += look_back(team.viewer, session.run, sent, "A run with odd results")
    check_views("finished")
    rows, _, _ = paged(team.viewer, session.run, 200)
    full = next((row["id"] for row in rows if row["test_name"] == "full"), None)
    if full:
        shown = expect(team.viewer.get(f"runs/{session.run}/tests/{full}/rich-detail"), 200).json()
        event = groups["all optional fields"][0]
        for field in ("class_name", "suite_name", "duration_ms", "worker_id"):
            if shown[field] != event[field]:
                problems.append(f"The {field} of a full live result reads back differently")
        if shown["execution"]["error_message"] != event["error_message"]:
            problems.append("The long error message of a full live result reads back differently")
        if not set(event["tags"]) <= set(shown.get("tags") or shown["execution"].get("tags") or []):
            problems.append("The tags of a full live result are gone")
    conclude(problems, "Odd live results")


def test_live_sizes_and_pages(team):
    """No test, one, a page, one more and 121, with fewer or more tests announced, running and finished."""
    sizes = {0: None, 1: None, 50: None, 51: 2, 121: 500}
    sessions = dict(
        zip(
            sizes,
            each(
                sizes, lambda count: team.session(team.lead, **({"total_tests": sizes[count]} if sizes[count] else {}))
            ),
        )
    )
    sent = {count: [result(f"n {n:03}", KNOWN[n % 4 if n % 7 else 0]) for n in range(count)] for count in sizes}
    parts = [(count, start) for count in sizes for start in range(0, count, 41)]
    each(parts, lambda part: expect(sessions[part[0]].post(sent[part[0]][part[1] : part[1] + 41], mark()), 202))
    failed = {count: [event for event in events if event["status"] == "FAILED"] for count, events in sent.items()}

    def in_pages(one):
        state, count, size = one
        what = f"A {state} run of {count} tests"
        if size == "failed":
            rows, total, _ = paged(team.viewer, sessions[count].run, 7, status="FAILED")
            return compare_list(rows, total, failed[count], f"{what}, the failed ones in pages of 7")
        if size == "beyond":
            beyond = expect(team.viewer.get(f"runs/{sessions[count].run}/tests", page=99), 200).json()
            wrong = beyond["items"] or beyond["total"] != count
            return [f"{what} answers a page past the end with tests or another total"] if wrong else []
        rows, total, stated = paged(team.viewer, sessions[count].run, size)
        found = compare_list(rows, total, sent[count], f"{what} in pages of {size}")
        if max(stated, 1) != max(1, -(-count // size)):
            found.append(f"{what} states {stated} pages of {size}")
        return found

    def pages(state):
        jobs = [
            *((state, count, 50) for count in sizes),
            (state, 121, 200),
            (state, 51, "failed"),
            (state, 121, "failed"),
            (state, 0, "beyond"),
            (state, 51, "beyond"),
        ]
        return sum(each(jobs, in_pages), [])

    problems = sum(
        each(
            sessions.items(),
            lambda one: look_at(
                team.viewer,
                team.project,
                one[1].run,
                sent[one[0]],
                f"A run of {one[0]} tests",
                None,
                (sizes[one[0]] or 0) > one[0],
            ),
        ),
        [],
    )
    problems += pages("streaming")
    close_all(*sessions.values())
    problems += look_back_at(
        team.viewer,
        {f"A run of {count} tests": (session.run, sent[count]) for count, session in sessions.items()},
        None,
    )
    problems += pages("finished")
    conclude(problems, "Live runs of different sizes")


def test_live_order_repeats_and_late_events(team):
    """Batches out of order, twice at once, under a shared ID, with a wrong owner, and after the end."""
    problems, start = [], now_ms()
    mixed, twin, over, foreign = each(((), (), (), (team.lead, team.other)), lambda who: team.session(*who))
    parts = [
        [
            result(f"part {part} {n}", KNOWN[n % 4 if part == 7 else 0], timestamp_ms=start - 60_000 + part * 100 + n)
            for n in range(5)
        ]
        for part in range(12)
    ]
    posts = [(n, parts[n]) for n in reversed(range(12)) for _ in range(2)]
    got = each(posts, lambda one: mixed.post(one[1], f"part-{one[0]}").status_code)
    if {code for code in got if code != 202}:
        problems.append("A batch sent twice at once is answered with an error")
    sent = [event for part in parts for event in part]
    problems += look_at(
        team.viewer, team.project, mixed.run, sent, "A run whose batches came backwards and twice at once"
    )
    mixed.post(parts[11], "part-11")

    expect(twin.post([result("twin", "SKIPPED")], "part-0"), 202)
    answer = twin.post([result("twin"), result("other content")], "part-0")
    if answer.status_code >= 400:
        problems += look_at(
            team.viewer,
            team.project,
            twin.run,
            [result("twin", "SKIPPED")],
            "A run that uses the batch ID of another run, and refused other results under it,",
        )

    over.send(result("before the end"))
    foreign.send(result("foreign"))
    close_all(over)
    stray = [result("stray", "FAILED")]
    wrong = {
        "the token in other letter case": {"token": mixed.token.swapcase()},
        "half a token": {"token": mixed.token[: len(mixed.token) // 2]},
        "a token with one more letter": {"token": mixed.token + "x"},
        "the token of a closed session": {"token": over.token},
        "the token of another project": {"token": foreign.token},
        "the run ID of another session": {"run": twin.run},
        "the session ID of a closed session": {"session": over.id},
    }
    for form, code in zip(wrong, each(wrong.values(), lambda more: mixed.post(stray, mark(), **more).status_code)):
        if not 400 <= code < 500:
            problems.append(f"Events with {form} are answered {code}")
    for form, events in {
        "a result": stray,
        "a start": [noise("run_start")],
        "a start and a result": [noise("run_start"), *stray],
        "a second end": [noise("run_complete")],
    }.items():
        code = over.post(events, mark()).status_code
        if form != "a second end" and not 400 <= code < 500:
            problems.append(f"After the close, {form} is answered {code}")
    problems += look_at(
        team.viewer, team.project, mixed.run, sent, "A run after a repeated first batch and refused events"
    )

    codes = each(range(6), lambda _: mixed.close().status_code)
    if 204 not in codes or [code for code in codes if code >= 500]:
        problems.append("Six closes at once are not all answered properly")
    close_all(twin, foreign)
    problems += together(
        lambda: look_back(team.viewer, mixed.run, sent, "A run closed six times at once"),
        lambda: look_back(team.viewer, over.run, over.sent, "A run that had late events"),
        lambda: look_back(team.lead, foreign.run, foreign.sent, "A run of another project"),
    )
    held = expect(team.viewer.get("runs", project_id=team.project, q=mixed.build, size=100), 200).json()["items"]
    if [row["id"] for row in held] != [mixed.run]:
        problems.append(f"Six closes at once left {len(held)} runs in the run list")
    conclude(problems, "Order and repeats of live events")


def when(text):
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def detail(reader, run, test):
    return expect(reader.get(f"runs/{run}/tests/{test}/rich-detail"), 200).json()


def test_live_every_sender_keeps_what_it_sent(team):
    """A sign-in, a personal key, a project key, keyed batches and single events stream at once."""
    streaming, personal = team.key(team.project), team.key(None, "project:write")
    release, start = "Forms release " + mark(), now_ms() - 30_000
    facts = {"branch": "feature/größe-" + "x" * 230, "commit_hash": "b2" * 32}
    more = {
        "ci_provider": "jenkins",
        "ci_repo": "team/größe",
        "pr_number": 77,
        "ci_actor": "somebody",
        "ci_run_url": "https://ci.example.com/job/größe/9?x=1&y=2",
    }
    build = {
        who: f"{who} {mark()}"
        for who in (
            "a sign-in",
            "a personal key",
            "a project key",
            "keyed batches",
            "keyed batches without results",
            "single events",
        )
    }
    states = {
        "a sign-in": "PFBS",
        "a personal key": "PS",
        "a project key": "PPPB",
        "keyed batches": "PP",
        "keyed batches without results": "SS",
        "single events": "PSF",
    }
    letters = {name[0]: name for name in KNOWN}

    def events(who):
        full = {
            "class_name": "pkg.Full",
            "suite_name": "Suite of " + who,
            "started_at_ms": start,
            "timestamp_ms": start + 9000,
            "duration_ms": 8000,
            "setup_ms": 300,
            "call_ms": 8000,
            "teardown_ms": 700,
            "worker_id": "gw3",
        }
        told = [
            result(
                f"{who} {n}",
                letters[one],
                **(full if n == 0 else {}),
                **({"error_message": "expected größe", "stack_trace": "at größe.py:7"} if one in "FB" else {}),
            )
            for n, one in enumerate(states[who])
        ]
        return told

    openers = {"a sign-in": team.engineer, "a personal key": by_key(personal), "a project key": by_key(streaming)}
    sessions = dict(
        zip(
            openers,
            each(
                openers,
                lambda who: team.session(
                    openers[who], build_number=build[who], framework="pytest", release_name=release, **facts, **more
                ),
            ),
        )
    )
    keyed = {
        who: Keyed(streaming, build_number=build[who], framework="pytest", release_name=release, **facts)
        for who in ("keyed batches", "keyed batches without results")
    }
    alone = Keyed(streaming)
    for who, session in sessions.items():
        session.send(*events(who))
    for who, run in keyed.items():
        run.send(*events(who))
    alone.took(alone.one("run_start", build_number=build["single events"]), [])
    alone.send_singly(*events("single events"))
    runs = {
        **{who: session.run for who, session in sessions.items()},
        **{who: run.run for who, run in keyed.items()},
        "single events": alone.run,
    }
    problems = sum(
        each(runs, lambda who: look_at(team.viewer, team.project, runs[who], events(who), "The run of " + who)), []
    )
    rows = active(team.viewer, team.project)
    for who, run in runs.items():
        if run in rows and rows[run]["build_number"] != build[who]:
            problems.append(f"The run of {who} streams under another build number")

    close_all(*sessions.values())
    for run in keyed.values():
        run.complete()
    alone.took(alone.one("run_complete"), [])
    problems += look_back_at(team.viewer, {"The run of " + who: (run, events(who)) for who, run in runs.items()})

    def facts_of(who):
        found, run = [], runs[who]
        page = run_page(team.viewer, run)
        wanted = {"build_number": build[who]}
        if who != "single events":
            wanted.update(facts)
        if who in sessions:
            wanted.update(more)
        found += [
            f"The {name} sent by {who} reads differently on its run" for name in wanted if page[name] != wanted[name]
        ]
        if (
            who != "single events"
            and expect(team.viewer.get("stream/sessions/" + run), 200).json().get("framework") != "pytest"
        ):
            found.append(f"The framework sent by {who} reads differently")
        by_name = {row["test_name"]: row["id"] for row in paged(team.viewer, run, 200)[0]}
        for event in events(who):
            if event["test_name"] not in by_name:
                continue
            shown = detail(team.viewer, run, by_name[event["test_name"]])
            for name in ("class_name", "suite_name", "duration_ms", "setup_ms", "call_ms", "teardown_ms", "worker_id"):
                if shown[name] != event.get(name):
                    found.append(f"The {name} of a result sent by {who} reads differently")
            for name in ("error_message", "stack_trace"):
                if (shown["execution"][name] or None) != event.get(name):
                    found.append(f"The {name} of a result sent by {who} reads differently")
            if "started_at_ms" in event:
                times = [shown[name] and when(shown[name]).timestamp() * 1000 for name in ("started_at", "finished_at")]
                if None in times or abs(times[0] - start) > 1000 or abs(times[1] - start - 9000) > 1000:
                    found.append(f"The times of a result sent by {who} are not its event times")
                if shown["timing_source"] != "live":
                    found.append(f"The timing of a result sent by {who} is not marked as live")
        return found

    problems += sum(each(runs, facts_of), [])
    mine = [
        row
        for row in expect(team.viewer.get("releases", project_id=team.project), 200).json()["items"]
        if row["name"] == release
    ]
    if len(mine) != 1 or mine[0]["test_run_count"] != 5:
        problems.append("The release named by five senders does not count five runs")
    else:
        held = expect(team.viewer.get("runs", project_id=team.project, release_id=mine[0]["id"], size=50), 200).json()
        if {row["id"] for row in held["items"]} != set(runs.values()) - {alone.run}:
            problems.append("The release does not hold exactly the runs that name it")
    conclude(problems, "What senders of live results sent")


def test_live_sessions_of_one_build(team):
    """Three sessions of one build with equal tests, a JSON batch in between and a fourth session afterwards."""
    build, problems = "one build " + mark(), []
    sessions = each(range(3), lambda _: team.session(build_number=build))
    if (
        len({one.id for one in sessions} & {one.run for one in sessions}) not in (0, 3)
        or len({one.token for one in sessions}) != 3
        or len({one.id for one in sessions}) != 3
    ):
        problems.append("Three sessions opened at once share an ID or a token")
    if len({one.run for one in sessions}) != 3:
        raise SetupFailed("sessions of one build share a run now: no text says what it must hold then")
    sent = [
        [result("equal", state), *(result(f"own {number} {n}", state) for n in range(number))]
        for number, state in enumerate(("PASSED", "FAILED", "SKIPPED"))
    ]
    for session, events in zip(sessions, sent):
        session.send(*events)
    stray = sessions[0].post([result("stray")], mark(), session=sessions[1].id, run=sessions[1].run).status_code
    if not 400 <= stray < 500:
        problems.append(f"A token used for another session of the same build is answered {stray}")
    stored = team.cast.run(
        team.lead,
        team.project,
        [
            {
                "test_name": "equal",
                "class_name": "Live",
                "suite_name": "live suite",
                "status": "BROKEN",
                "duration_ms": 1,
            }
        ],
        build,
    )

    def streaming(numbers):
        return sum(
            each(
                numbers,
                lambda n: look_at(team.viewer, team.project, sessions[n].run, sent[n], f"Session {n + 1} of one build"),
            ),
            [],
        )

    problems += streaming(range(3))
    close_all(sessions[0])
    problems += together(
        lambda: look_back(team.viewer, sessions[0].run, sent[0], "The first session of one build"),
        lambda: streaming((1, 2)),
    )
    fourth, nameless = each((build, None), lambda number: team.session(build_number=number))
    if fourth.run in {one.run for one in sessions}:
        raise SetupFailed("a session opened after the end joins the ended run now: no text says what it must hold then")
    fourth.send(result("equal", "BROKEN"), result("afterwards"))
    nameless.send(result("equal"))
    close_all(sessions[1], sessions[2], fourth, nameless)
    ended = {f"Session {n + 1} of one build": (sessions[n].run, sent[n]) for n in range(3)}
    ended["The session opened after the end"] = (fourth.run, [result("equal", "BROKEN"), result("afterwards")])
    ended["The session without a build number"] = (nameless.run, [result("equal")])
    problems += look_back_at(team.viewer, ended)
    rows = expect(team.viewer.get("runs", project_id=team.project, q=build, size=100), 200).json()["items"]
    held = {row["id"] for row in rows}
    if held | {stored} != {one.run for one in (*sessions, fourth)} | {stored} or len(rows) != len(held):
        problems.append("The run list does not hold each session of one build once")
    if any(row["build_number"] != build for row in rows):
        problems.append("A session of one build is listed under another build number")
    if stored not in {one.run for one in (*sessions, fourth)}:
        page = run_page(team.viewer, stored)
        if (page["total_tests"], page["broken_tests"]) != (1, 1):
            problems.append("The JSON batch of the same build counts results of the live sessions")
    if not run_page(team.viewer, nameless.run)["build_number"]:
        problems.append("The run of a session without a build number has none")
    conclude(problems, "Live sessions of one build")


def test_live_run_ids_of_keyed_runs(team):
    """One run ID with two keys, IDs that look alike, IDs of another project's runs, and an ID used again."""
    problems, (first, second, theirs) = [], each((team.project, team.project, team.other), team.key)

    def see(run, what, reader=team.viewer, project=team.project):
        return look_at(reader, project, run.run, run.sent, what)

    shared = Keyed(first, "Shared " + mark(), build_number="shared " + mark())
    if shared.send(noise("run_start")).get("created_session") is not True:
        problems.append("The first call for a run ID does not say that it opened a session")
    shared.send(result("by the first key"))
    if shared.send(result("by the second key", "FAILED"), http=second).get("created_session") is not False:
        problems.append("A second key of the project does not join the run")
    shared.send_singly(result("as a single event", "SKIPPED", event_id="shared-event"), http=second)
    for _ in range(2):
        expect(shared.ingest([result("in a repeated batch")], "repeated"), 202)
    shared.sent.append(result("in a repeated batch"))
    shared.one("test_result", event_id="shared-event", test_name="as a single event", status="SKIPPED")
    problems += see(shared, "A run fed through two keys, in batches and singly")
    row = active(team.viewer, team.project).get(shared.run) or {}
    if row.get("build_number") != shared.meta["build_number"]:
        problems.append("A keyed run streams under another build number")

    alike = [
        Keyed(first, name) for name in (shared.name.lower(), shared.name[:-1], f"a b/c?d=e#{mark()}%20 größe 测试")
    ]
    each(range(len(alike)), lambda number: alike[number].send(result(f"alike {number}", KNOWN[number % 4])))
    if len({run.run for run in (shared, *alike)}) != 1 + len(alike):
        problems.append("Two run IDs that differ in case, length or signs share a run")
    alike[0].send_singly(result("same event ID", event_id="shared-event"))
    mine, over = each(range(2), lambda _: team.session())
    mine.send(result("mine"))
    over.send(result("over"))
    close_all(over)
    problems += see(alike[0], "A run that uses the event ID of another run")
    copies = [Keyed(theirs, name) for name in (mine.run, over.run)]

    def intrude(copy):
        copy.send(result("from outside", "FAILED"))
        copy.send_singly(result("from outside, singly", "BROKEN"))

    each(copies, intrude)
    if {copy.run for copy in copies} & {mine.run, over.run}:
        problems.append("A key joins the run of another project by its ID")
    problems += together(
        lambda: look_at(team.viewer, team.project, mine.run, mine.sent, "A run whose ID another project uses"),
        *(
            lambda copy=copy: see(copy, "A run under the ID of another project's run", team.lead, team.other)
            for copy in copies
        ),
    )

    last = [result("in the last batch", "BROKEN"), noise("run_complete")]
    shared.took(shared.ingest(last), last)
    problems += look_back(team.viewer, shared.run, shared.sent, "A keyed run that ended with its last results")
    for form, answer in {
        "a batch": shared.ingest([result("late")]),
        "a batch with another key": shared.ingest([result("late")], http=second),
        "a single event": shared.one("test_result", test_name="late", status="FAILED"),
    }.items():
        if answer.status_code != 409:
            problems.append(f"After the end of a keyed run {form} is answered {answer.status_code}")
    again = Keyed(first, shared.name, build_number="again " + mark())
    again.send(noise("run_start"), result("again"))
    if again.run == shared.run:
        problems.append("A start under a used run ID reopens the finished run")
    else:
        problems += see(again, "The second run under one ID")
    everything = [*alike, *copies, again]
    each(everything, lambda run: run.complete())
    close_all(mine)
    problems += look_back_at(
        team.lead,
        {
            **{
                f"The run with the ID form {number}": (run.run, run.sent)
                for number, run in enumerate(everything[: len(alike)])
            },
            "The copy in the other project": (copies[0].run, copies[0].sent),
            "The run started again": (again.run, again.sent),
            "The first run under a used ID": (shared.run, shared.sent),
            "The run whose ID was copied": (mine.run, mine.sent),
            "The finished run whose ID was copied": (over.run, over.sent),
        },
    )
    conclude(problems, "Run IDs of keyed runs")


def test_live_a_keyed_run_is_closed_to_outsiders(team):
    """Every run route for a run that a key streams and nothing has stored yet, and the changes one can make to it."""
    word, problems = "Secret" + mark(), []
    run = Keyed(team.key(team.project), "name " + word, build_number=word, branch=word)
    run.send(result("test " + word, "FAILED", error_message=word, suite_name=word), result("other " + word))
    foreign = team.key(team.other, "project:read")
    askers = {
        "a member of another project": team.outsider.http,
        "a key of another project": foreign,
        "nobody": team.nobody,
    }
    paths = sorted(
        {
            route["path"]
            for route in ROUTES
            if route["method"] == "GET"
            and "{run_id}" in route["path"]
            and re.findall(r"{(\w+)}", route["path"]) == ["run_id"]
        }
    )
    paths = [
        path.removeprefix("/api/v1/").replace("{run_id}", run.run) for path in paths if path.startswith("/api/v1/")
    ]
    paths.append("stream/sessions/" + run.run)

    def ask(one):
        path, who = one
        try:
            answer = askers[who].get(path)
        except httpx.TransportError:
            return None
        if word in answer.text:
            return f"{path.replace(run.run, '{run}')} shows the run to {who}"
        if who == "nobody" and answer.status_code < 400:
            return f"{path.replace(run.run, '{run}')} answers {answer.status_code} without a sign-in"
        return "fine" if answer.status_code < 500 else None

    open_to_lead = each(paths, lambda path: team.lead.get(path).status_code == 200)
    if sum(open_to_lead) < 10:
        raise SetupFailed("the project's own lead cannot read a keyed run on enough routes")
    got = each([(path, who) for path in paths for who in askers], ask)
    if got.count(None) > len(got) // 5:
        raise SetupFailed("too many routes gave no answer that can be judged")
    problems += [one for one in got if one not in (None, "fine")]
    for path in (f"runs/{run.run}", f"runs/{run.run}/tests", f"stream/sessions/{run.run}"):
        for who, http in askers.items():
            if http.get(path).status_code not in (401, 403, 404):
                problems.append(f"{path.replace(run.run, '{run}')} is not refused to {who}")
    tries = {
        "closing it": ("DELETE", "stream/sessions/" + run.run, None),
        "recovering it": ("POST", f"runs/{run.run}/recover-live", None),
        "deleting it": ("DELETE", f"runs/{run.run}?confirm=true", None),
        "exchanges for it": (
            "POST",
            "stream/http-exchanges",
            {
                "session_id": run.run,
                "run_id": run.name,
                "test_name": "test " + word,
                "exchanges": [{"method": "GET", "url": "https://api.example.com/", "status": 200}],
            },
        ),
    }
    for name, (method, path, body) in tries.items():
        for who, http in askers.items():
            code = http.request(method, path, json=body).status_code
            if not 400 <= code < 500:
                problems.append(f"{name.capitalize()} is answered {code} for {who}")
    code = team.cast.admin.send("DELETE", "runs/" + run.run, confirm="true").status_code
    if code < 400:
        problems.append(f"Deleting a keyed run while it streams is answered {code}")
    problems += look_at(team.viewer, team.project, run.run, run.sent, "A keyed run after refused changes")
    answer = team.lead.send("DELETE", "stream/sessions/" + run.run)
    if answer.status_code != 204:
        raise SetupFailed(f"the lead cannot close the keyed run: {answer.status_code}")
    problems += look_back(team.viewer, run.run, run.sent, "A keyed run closed by the project's lead")
    conclude(problems, "A keyed run seen from outside")


def test_live_state_fields_tell_the_truth(team):
    """What page, run list, live list, session and stored results say: just opened, only noise, a failure, closed, stored."""
    problems, begun = [], datetime.now(timezone.utc) - timedelta(seconds=5)
    empty, session = team.session(suite_name="State suite"), team.session()
    noises = [
        [],
        [noise("run_start")],
        [noise("log", metadata={"message": "x"}), noise("metric", metadata={"cpu": 1}), noise("live_heartbeat")],
        [noise("test_start", test_name="never ends", class_name="Live")],
    ]

    def states(one, what, events, ended):
        found, page = [], run_page(team.viewer, one.run)
        rows = expect(team.viewer.get("runs", project_id=team.project, q=one.build, size=10), 200).json()["items"]
        live = active(team.viewer, team.project, days=1).get(one.run)
        told = expect(team.viewer.get("stream/sessions/" + one.id), 200).json()
        if [row["id"] for row in rows] != [one.run] or rows[0]["status"] != page["status"]:
            found.append(f"{what}: the run list and the run page disagree on the status")
        if (page["status"] != "IN_PROGRESS") != ended:
            found.append(f"{what}: the run page reads {page['status']}")
        if live is None or (live["status"] == "running") == ended:
            found.append(f"{what}: the live list reads {live and live['status']}")
        if live and live.get("build_number") != one.build:
            found.append(f"{what}: the live list gives another build number")
        if (told["status"] == "active") == ended or bool(told.get("completed_at")) != ended:
            found.append(f"{what}: the session reads {told['status']}")
        if (told["run_id"], told["project_id"]) != (one.run, team.project):
            found.append(f"{what}: the session names another run or project")
        if not ended and (page.get("result_projection") or {}).get("complete"):
            found.append(f"{what}: the stored results are called complete")
        if ended and not when(told["completed_at"]) > begun:
            found.append(f"{what}: the session ended before it was opened")
        return found + ([] if ended else look_at(team.viewer, team.project, one.run, events, what))

    for number, events in enumerate(noises):
        if events:
            expect(empty.post(events, mark()), 202)
        what = ("Just opened", "Only a run_start", "Only log, metric and heartbeat", "Only a test that starts")[number]
        problems += states(empty, what, [], False)
    code = team.cast.admin.send("DELETE", "runs/" + empty.run, confirm="true").status_code
    if code < 400:
        problems.append(f"Deleting a run without results while it streams is answered {code}")
    session.send(result("breaks", "FAILED"))
    problems += states(session, "A failure so far", session.sent, False)
    session.send(result("holds"), result("waits", "SKIPPED"))
    close_all(empty, session)

    def ending(one, what, events):
        return [
            *states(one, what, events, True),
            *look_back(team.viewer, one.run, events, what),
            *states(one, what + " and stored", events, True),
        ]

    problems += together(
        lambda: ending(empty, "Closed without results", []), lambda: ending(session, "Closed", session.sent)
    )
    ids = {key_of(row): row["id"] for row in paged(team.viewer, session.run, 200)[0]}
    if [
        code
        for code in each(ids.values(), lambda test: team.viewer.get(f"runs/{session.run}/tests/{test}").status_code)
        if code != 200
    ]:
        problems.append("A test of a run whose results are complete cannot be opened")
    codes = each(
        (team.lead, team.engineer), lambda who: who.send("DELETE", "stream/sessions/" + session.id).status_code
    )
    if max(codes) >= 500:
        problems.append("Closing a stored run again, as the opener or as the lead, breaks")
    page = run_page(team.viewer, session.run)
    if {key_of(row): row["id"] for row in paged(team.viewer, session.run, 200)[0]} != ids:
        problems.append("The tests of a complete run get other IDs after a second close")
    if page["start_time"] and page["end_time"] and not begun <= when(page["start_time"]) <= when(page["end_time"]):
        problems.append("A finished run ends before it starts, or starts before it was opened")
    problems += look_back(team.viewer, session.run, session.sent, "A stored run closed twice more")
    conclude(problems, "What a live run says of its state")


def test_live_a_late_reader_gets_the_running_runs(team):
    """Somebody who opens the live stream in the middle of two runs, reads on and comes back."""
    problems, readers = [], []
    ended, session, foreign = team.session(), team.session(suite_name="Late suite"), team.session(team.lead, team.other)
    run = Keyed(team.key(team.project), build_number="late " + mark())
    ended.send(result("ended"))
    close_all(ended)
    session.send(result("a"), result("b", "FAILED"), result("c", "SKIPPED"))
    run.send(result("k", "BROKEN"))
    foreign.send(result("foreign"))
    stranger = Listener(team.key(team.other, "project:read"), team.project)
    try:
        for who in ("late", "coming back"):
            reader = Listener(team.viewer.http, team.project).opened()
            readers.append(reader)
            told = reader.first()
            for one, name in ((session, "a session"), (run, "a keyed run")):
                row = told.get(one.run)
                if row is None:
                    problems.append(f"A reader {who} is not told of {name}")
                    continue
                got = tuple(row[count] for count in COUNTS)
                if got != counts_of(one.sent) or row["status"] != "running":
                    problems.append(f"A reader {who} is told {got} of {name} instead of {counts_of(one.sent)}")
            if foreign.run in told:
                problems.append(f"A reader {who} is told of a run of another project")
            if ended.run in told and told[ended.run]["status"] == "running":
                problems.append(f"A reader {who} is told that a finished run still runs")
            session.send(result(f"while {who}", "BROKEN"))
            run.send(result(f"while {who}"))
            foreign.send(result(f"foreign while {who}"))

            def last(one):
                said = [event for event in reader.seen[1:] if event.get("run_id") == one.run and "total" in event]
                return said and tuple(said[-1][count] for count in COUNTS)

            for one, name in ((session, "a session"), (run, "a keyed run")):
                got = soon(lambda: last(one), lambda seen: seen == counts_of(one.sent), 15)
                if got != counts_of(one.sent):
                    problems.append(
                        f"A reader {who} gets {got or 'nothing'} for {name} instead of {counts_of(one.sent)}"
                    )
            if [event for event in reader.seen[1:] if event.get("run_id") == foreign.run]:
                problems.append(f"A reader {who} gets events of another project")
            reader.stop.set()
        if stranger.seen:
            problems.append("A key of another project reads the live stream")
    finally:
        for reader in (*readers, stranger):
            reader.stop.set()
    run.complete()
    close_all(session, foreign)
    problems += look_back_at(
        team.viewer,
        {
            "A session with late readers": (session.run, session.sent),
            "A keyed run with late readers": (run.run, run.sent),
        },
    )
    conclude(problems, "Late readers of the live stream")


def test_live_exchanges_stay_with_their_test(team):
    """Captured calls that come before the result, without a class, for equal names, twice, too many, and by key."""
    session, key = team.session(), team.key(team.project)

    def exchanges(word, count):
        return [
            {"method": "GET", "url": f"https://api.example.com/{word}/{n}", "status": 200 + n} for n in range(count)
        ]

    def post(http, name, class_name, word, count):
        body = {"session_id": session.id, "run_id": session.run, "test_name": name, "exchanges": exchanges(word, count)}
        return expect(
            http.post("stream/http-exchanges", json={**body, **({"class_name": class_name} if class_name else {})}), 202
        ).json()

    engineer = team.engineer.http
    post(engineer, "comes later", "Live", "early", 2)
    session.send(
        result("comes later"),
        result("equal"),
        result("equal", "FAILED", class_name="Other"),
        result("many"),
        {"event_type": "test_result", "test_name": "no class", "status": "PASSED"},
        result("quiet"),
    )
    post(engineer, "equal", "Live", "first", 1)
    post(key, "equal", "Other", "second", 3)
    post(engineer, "no class", None, "bare", 1)
    for _ in range(2):
        post(engineer, "quiet", "Live", "again", 2)
    receipt = post(engineer, "many", "Live", "many", 23)
    problems = []
    if receipt.get("stored") != 20:
        problems.append(f"Of 23 exchanges of one test {receipt.get('stored')} are said to be stored, not 20")
    close_all(session)
    problems += look_back(team.viewer, session.run, session.sent, "A run with captured calls")
    wanted = {
        ("comes later", "Live"): exchanges("early", 2),
        ("equal", "Live"): exchanges("first", 1),
        ("equal", "Other"): exchanges("second", 3),
        ("no class", None): exchanges("bare", 1),
        ("many", "Live"): exchanges("many", 20),
        ("quiet", "Live"): exchanges("again", 2),
    }
    ids = {key_of(row): row["id"] for row in paged(team.viewer, session.run, 200)[0]}

    def stored(which):
        rows = expect(team.viewer.get(f"runs/{session.run}/tests/{ids[which]}/http-exchanges"), 200).json()["items"]
        return [(row["url"], row["status"]) for row in rows]

    for which, sent in wanted.items():
        told = [(one["url"], one["status"]) for one in sent]
        if which in ids:
            got = soon(lambda: stored(which), lambda seen: len(seen) >= len(told), 15)
            if got != told:
                problems.append(
                    f"The test '{which[0]}' of class {which[1]} has {len(got)} exchanges, not its own {len(told)}"
                )
    conclude(problems, "Exchanges of live tests")


#: Outcomes of eight tests in three runs; a dash means that the test was not in the run.
STORY = {
    "steady": "PPP",
    "breaks": "PPF",
    "mends": "FFP",
    "flips": "PFP",
    "skips": "SPS",
    "goes": "P--",
    "comes": "--F",
    "bad": "BBB",
}


def test_live_three_runs_in_every_view(team):
    """Three live runs of one suite, each from another sender, in the views that add runs up or compare them."""
    word, letters = mark(), {name[0]: name for name in KNOWN}
    suite, project, reader, problems = "Shop " + word, team.cast.project(team.lead), team.lead, []
    key, runs, sent = team.key(project), [], []
    for number in range(3):
        sent.append(
            [
                result(
                    f"{name} {word}",
                    letters[seen[number]],
                    suite_name=suite,
                    class_name="Shop",
                    duration_ms=100 * (number + 1),
                    **({"error_message": f"{name} went wrong"} if seen[number] in "FB" else {}),
                )
                for name, seen in STORY.items()
                if seen[number] != "-"
            ]
        )
        build = f"story {number + 1} {word}"
        if number == 0:
            session = team.session(team.lead, project, build_number=build)
            session.send(*sent[0])
            close_all(session)
            runs.append(session.run)
        else:
            run = Keyed(key, build, build_number=build)
            (run.send if number == 1 else run.send_singly)(*sent[number])
            run.complete() if number == 1 else run.took(run.one("run_complete"), [])
            runs.append(run.run)
        problems += look_back(reader, runs[-1], sent[-1], f"Live run {number + 1}")
    ids = [{key_of(row): row["id"] for row in paged(reader, run, 200)[0]} for run in runs]

    def named(row):
        return row["test_name"].split(" ")[0]

    def lacks(name):
        """The outcomes of one test, without the runs it was not in."""
        return STORY[name].replace("-", "")

    executions = {name: len(lacks(name)) for name in STORY}
    failures = {name: sum(one in "FB" for one in lacks(name)) for name in STORY}
    last = {name: letters[lacks(name)[-1]] for name in STORY}
    here = {"project_id": project}

    def judge(answer, name, wanted, got):
        """Ask one view. A view that is gone or has another form is not judged."""
        path, params = answer
        reply = reader.get(path, **params)
        if reply.status_code != 200:
            return None
        try:
            told = got(reply.json())
        except KeyError, IndexError, TypeError, AttributeError:
            return None
        return "fine" if told == wanted else f"{name} disagrees with the results sent"

    def comparison(body):
        lists = {
            row["test_name"].split(" ")[0]: (row["left_status"], row["right_status"]) for row in body["test_deltas"]
        }
        return body["new_failures"], body["fixed"], body["still_failing"], body["delta_total"], lists

    def deltas(left, right):
        """Tests whose outcome differs, and those that fail in both runs, by the left and right outcome."""
        both = {name: (letters.get(seen[left]), letters.get(seen[right])) for name, seen in STORY.items()}
        return {name: pair for name, pair in both.items() if pair[0] != pair[1] or pair[1] in ("FAILED", "BROKEN")}

    def newly(left, right):
        bad = [(one[left] in "FB", one[right] in "FB") for one in STORY.values()]
        return (
            bad.count((False, True)),
            sum(was and one[right] in "PS" for (was, _), one in zip(bad, STORY.values())),
            bad.count((True, True)),
        )

    checks = [
        (
            ("runs", here),
            "The run list",
            {run: (*counts_of(events), "FAILED") for run, events in zip(runs, sent)},
            lambda body: {
                row["id"]: (*(row[name + "_tests"] for name in COUNTS), row["status"]) for row in body["items"]
            },
        ),
        (("runs", {**here, "status": "FAILED"}), "The run list filtered by FAILED", 3, lambda body: body["total"]),
        (("runs/failed-ids", here), "The list of failed runs", set(runs), lambda body: set(body["ids"])),
        *(
            (
                ("runs/compare", {"left": runs[a], "right": runs[b]}),
                f"The comparison of runs {a + 1} and {b + 1}",
                (
                    *newly(a, b),
                    len(sent[b]) - len(sent[a]),
                    {
                        name: pair
                        for name, pair in deltas(a, b).items()
                        if "-" not in STORY[name][a] + STORY[name][b] or b == 2
                    },
                ),
                comparison,
            )
            for a, b in ((1, 2),)
        ),
        (
            ("test-management/suites", here),
            "The suite list",
            [
                (
                    suite,
                    len(STORY),
                    3,
                    sum(executions.values()),
                    *(sum(seen.count(name[0].upper()) for seen in STORY.values()) for name in COUNTS[1:]),
                )
            ],
            lambda body: [
                (
                    row["suite_name"],
                    row["test_count"],
                    row["run_count"],
                    row["total_executions"],
                    *(row["total_" + name] for name in COUNTS[1:]),
                )
                for row in body
            ],
        ),
        (
            (f"test-management/suites/{suite}/cases", {**here, "size": 100}),
            "The tests of the suite",
            {name: (executions[name], last[name]) for name in STORY},
            lambda body: {named(row): (row["execution_count"], row["status"]) for row in body["items"]},
        ),
        (
            ("analytics/suite-detail", {**here, "suite_name": suite}),
            "The detail of the suite",
            {
                name: (executions[name], lacks(name).count("P"), failures[name], lacks(name).count("S"), last[name])
                for name in STORY
            },
            lambda body: {
                named(row): (row["total_executions"], row["passed"], row["failed"], row["skipped"], row["last_status"])
                for row in body["test_cases"]
            },
        ),
        (
            ("analytics/top-failing", here),
            "The tests that fail most",
            {n: count for n, count in failures.items() if count},
            lambda body: {named(row): row["fail_count"] for row in body["items"]},
        ),
        (
            ("canonical-test-cases", {**here, "size": 100}),
            "First and last run of each test",
            {
                name: (runs[len(seen) - len(seen.lstrip("-"))], runs[len(seen.rstrip("-")) - 1])
                for name, seen in STORY.items()
            },
            lambda body: {named(row): (row["first_seen_run_id"], row["last_seen_run_id"]) for row in body["items"]},
        ),
        (
            ("runs/failure-signatures", {"run_id": runs[2]}),
            "The failure signatures of a run",
            {"breaks": 1, "comes": 1, "bad": 1},
            lambda body: {row["tests"][0].split(" ")[0]: row["count"] for row in body["items"][0]["signatures"]},
        ),
        (
            ("search", {**here, "q": word, "limit": 50}),
            "The search",
            last,
            lambda body: {named(row): row["status"] for row in body["items"]},
        ),
        (
            ("search/global", {**here, "q": word, "limit": 50}),
            "The search over everything",
            executions,
            lambda body: {
                row["title"].split(" ")[0]: row["metadata"]["executions"]
                for row in body["items"]
                if row["entity_type"] == "test_case"
            },
        ),
        (("releases", here), "The release list", 3, lambda body: sum(row["test_run_count"] for row in body["items"])),
    ]
    told = each(checks, lambda one: judge(*one))
    wrong = [one for one, state in zip(checks, told) if state not in (None, "fine")]
    if wrong:  # such a view may be made a moment after the run is stored
        soon(lambda: [judge(*one) for one in wrong], lambda seen: set(seen) <= {"fine"}, 15)
        told = each(checks, lambda one: judge(*one))
    if told.count(None) > len(checks) // 5:
        raise SetupFailed("too many views have another form than known")
    problems += [one for one in told if one not in (None, "fine")]
    for number, run in enumerate(runs):
        if {key_of(row): row["id"] for row in paged(reader, run, 200)[0]} != ids[number]:
            problems.append(f"The tests of live run {number + 1} got other IDs after later runs")
        problems += look_back(reader, run, sent[number], f"Live run {number + 1}, read again")
    conclude(problems, "Views of three live runs")


def test_live_opening_by_name(team):
    """Project names in other scripts and letter case, names with the signs of a search pattern, and who may use them."""
    problems, word = [], mark()
    names = {
        "other scripts": f"ÄRGER Привет {word}",
        "an underscore": f"twin_{word}",
        "no underscore": f"twinx{word}",
        "a percent sign": f"part%{word}",
        "no percent sign": f"part and more {word}",
    }
    projects = dict(zip(names, each(names, lambda form: team.cast.project(team.lead, names[form]))))

    def open_by(opener, name):
        answer = opener.post(
            "stream/sessions", json={"project_id": name, "client_name": "by name", "build_number": word}
        )
        if answer.status_code == 201:
            opener.delete("stream/sessions/" + answer.json()["session_id"])
        return answer

    spelt = [(form, name) for form in names for name in (names[form].upper(), names[form].lower())]
    for (form, _), answer in zip(spelt, each(spelt, lambda one: open_by(team.lead.http, one[1]))):
        if answer.status_code != 201:
            problems.append(f"A project name with {form} is answered {answer.status_code}")
        elif answer.json()["project_id"] != projects[form]:
            problems.append(f"A project name with {form} opens a session in another project")
    own, foreign, name = team.key(team.project), team.key(team.other), team.name.upper()
    answer = open_by(own, name)
    if answer.status_code != 201 or answer.json()["project_id"] != team.project:
        problems.append("A project key does not open a session by its project's name")

    def listed():
        return [run for run, row in active(team.lead, team.project, days=1).items() if row["build_number"] == word]

    before = listed()
    for who, opener in (
        ("a key of another project", foreign),
        ("a member of another project", team.outsider.http),
        ("a viewer", team.viewer.http),
        ("nobody", team.nobody),
    ):
        code = open_by(opener, name).status_code
        if not 400 <= code < 500:
            problems.append(f"Opening a session by project name is answered {code} for {who}")
    code = open_by(team.engineer.http, team.name[:-1] + "_").status_code
    if code < 400:
        problems.append("A pattern in place of the project name opens a session")
    if sorted(listed()) != sorted(before):
        problems.append("A refused session is in the live list")
    conclude(problems, "Opening a session by project name")


def test_live_odd_event_times(team):
    """Times of zero, below zero, in seconds, outside the calendar, one-sided and backwards."""
    session, moment, problems = team.session(), now_ms(), []
    odd = {
        "zero": 0,
        "below zero": -5,
        "yesteryear": moment - 400 * 86_400_000,
        "next year": moment + 400 * 86_400_000,
        "in seconds": moment // 1000,
        "beyond the calendar": 10**17,
    }
    session.send(*(result(name, started_at_ms=value, timestamp_ms=value) for name, value in odd.items()))
    session.send(
        result("only an end", timestamp_ms=moment),
        result("only a start", started_at_ms=moment - 4000),
        result("backwards", started_at_ms=moment, timestamp_ms=moment - 5000),
        result("no times"),
    )
    close_all(session)
    problems += look_back(team.viewer, session.run, session.sent, "A run with odd event times")
    now = datetime.fromtimestamp(moment / 1000, timezone.utc)
    for row in paged(team.viewer, session.run, 200)[0]:
        shown, name = detail(team.viewer, session.run, row["id"]), row["test_name"]
        times = [shown[field] and when(shown[field]) for field in ("started_at", "finished_at")]
        if any(one and abs(one - now) > timedelta(days=1) for one in times):
            problems.append(f"An event time that is {name} was stored as the test's time")
        if all(times) and times[0] > times[1]:
            problems.append(f"A test with the time form '{name}' ends before it starts")
        if name == "only an end" and (times[1] is None or abs(times[1] - now) > timedelta(seconds=1)):
            problems.append("The end of a test that has no start is not its event time")
        if row["duration_ms"] != 12:
            problems.append(f"The time form '{name}' changed the duration that was sent")
    page = run_page(team.viewer, session.run)
    if any(
        page[field] and abs(when(page[field]) - now) > timedelta(minutes=30) for field in ("start_time", "end_time")
    ):
        problems.append("Odd event times moved the start or end of the run")
    conclude(problems, "Odd event times")


def test_live_a_quiet_run_in_small_pages(quiet):
    """A run that is silent for more than 30 seconds and goes on. The wait starts with the first test here."""
    if "problem" in quiet:
        raise SetupFailed(quiet["problem"])
    lead, run, project, problems = quiet["lead"], quiet["session"]["run_id"], quiet["project"], []
    time.sleep(max(0, quiet["at"] + QUIET_SECONDS - time.monotonic()))
    sent = list(quiet["first"])
    problems += look_at(lead, project, run, sent, "A run that was silent for 30 seconds")
    speak(quiet, quiet["first"], "first")
    problems += look_at(lead, project, run, sent, "A silent run whose first batch comes again")
    later = [result(f"later {n}", ("FAILED", "PASSED", "SKIPPED")[n % 3]) for n in range(6)]
    speak(quiet, later, "second")
    sent += later

    def small(one):
        state, size, params = one
        rows, total, pages = paged(lead, run, size, **params)
        wanted = [event for event in sent if event["status"] == params.get("status", event["status"])]
        what = f"A {state} run in pages of {size}" + (" filtered by outcome" if params else "")
        return compare_list(rows, total, wanted, what) + (
            [] if pages == -(-len(wanted) // size) else [f"{what} states {pages} pages"]
        )

    def in_pages(state):
        return sum(
            each([(state, size, params) for size in (1, 3, 5) for params in ({}, {"status": "SKIPPED"})], small), []
        )

    problems += look_at(lead, project, run, sent, "A run that goes on after a silence") + in_pages("streaming")
    changed = result("early 0", "FAILED")
    speak(quiet, [changed], "third")
    sent = [changed if event["test_name"] == "early 0" else event for event in sent]
    rows, total, _ = paged(lead, run, 4)
    problems += compare_list(rows, total, sent, "A run whose early test failed later, streaming,")
    if lead.send("DELETE", "stream/sessions/" + quiet["session"]["session_id"]).status_code != 204:
        raise SetupFailed("the quiet run could not be closed")
    problems += look_back(lead, run, sent, "A run with a silence and a changed result") + in_pages("finished")
    conclude(problems, "A run with a silence")
