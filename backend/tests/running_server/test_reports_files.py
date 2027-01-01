"""What a JUnit file says is what every reader of its run gets."""

from api_client import day_before
from reports_support import (
    ZIP,
    accept,
    allure,
    case,
    count,
    details,
    finish,
    junit,
    listed_tests,
    mark,
    post_file,
    read,
    run_of,
    run_rows,
    same_moment,
    store_batch,
    store_file,
    totals,
)

ODD_NAMES = (
    "prüft_größe_é_ñ",
    "カートの合計を計算する",
    "يحسب المجموع",
    "adds 🛒 to 🧺",
    "a < b && c > \"d\" or 'e'",
    "rounds[1.5-€]",
    "rounds[1.5-£]",
    "rounds[2.5-€]",
    "keeps, commas; and \\ slashes / both",
    "UPPER",
    "upper",
)


def as_row(row):
    return row["test_name"], row["class_name"], row["suite_name"]


def test_every_junit_case_reads_back_whole(lead, new_project):
    project, other = new_project(), new_project()
    m = mark()
    trace = 'Traceback (most recent call last):\n  File "cart.py", line 7, in total\n    assert 99 == 100\nAssertionError: größer 日本'
    outcomes = ("passed", "failed", "broken", "skipped")
    cases = [
        case(
            f"{name} {m}",
            outcomes[number % 4],
            suite=("Zahlung é " if number % 3 else "Cart & <Co> ") + m,
            cls=f"shop.cart.Größe{number % 2}",
            ms=100 + number,
            message=f"wanted 100 but got {number}",
            trace=trace,
        )
        for number, name in enumerate(ODD_NAMES)
    ]
    twins = [
        case("same name " + m, outcome, suite="Twins " + m, cls=cls, message="twin", trace=trace)
        for cls, outcome in (("First", "passed"), ("Second", "failed"), ("Third", "skipped"))
    ]
    cases += twins
    run = store_file(lead, project, "whole", junit(cases))
    rows, total = listed_tests(lead, run)
    sent = {(one["name"], one["cls"], one["suite"]): one for one in cases}
    names = sorted(row["test_name"] for row in rows)
    assert len(rows) == total == len(cases), (
        f"{len(cases)} cases were sent, {len(rows)} are listed and {total} are counted"
    )
    assert names == sorted(one["name"] for one in cases), "The stored test names are not the names in the file"
    assert {as_row(row) for row in rows} == set(sent), "A test reads back with another class or suite than its own"
    for row in rows:
        one = sent[as_row(row)]
        allowed = {
            "passed": ("PASSED",),
            "failed": ("FAILED",),
            "broken": ("FAILED", "BROKEN"),
            "skipped": ("SKIPPED",),
        }[one["outcome"]]
        assert row["status"] in allowed, f"A {one['outcome']} case is stored as {row['status']}"
        assert row["duration_ms"] == one["ms"], "A duration differs from the file's"
        body = read(lead, f"runs/{run}/tests/{row['id']}/rich-detail", "The test's detail")
        shown = body["error_message"], body["execution"]["stack_trace"]
        if one["outcome"] in ("failed", "broken"):
            assert shown[0] == one["message"], f"The message of a {one['outcome']} test is not the file's"
            assert shown[1] == one["trace"], f"The stack trace of a {one['outcome']} test is not the file's"
        elif one["outcome"] == "passed":
            assert not any(shown), "A passed test carries failure text"
    page = run_of(lead, run)
    counts = totals(page)
    assert counts["total"] == len(cases), f"The run counts {counts['total']} of {len(cases)} tests"
    for outcome in ("passed", "skipped"):
        real = sum(one["outcome"] == outcome for one in cases)
        assert counts[outcome] == real, f"The run counts {counts[outcome]} {outcome} tests, the file holds {real}"
    failing = sum(one["outcome"] in ("failed", "broken") for one in cases)
    assert counts["failed"] + counts["broken"] == failing, "The run miscounts its failing tests"
    assert page["project_id"] == project, "The run belongs to another project"
    assert [row["id"] for row in run_rows(lead, project)] == [run], "The project does not list exactly its one run"
    assert run_rows(lead, other) == [], "The run is listed in another project"


def test_repeated_cases_become_one_with_the_worst_outcome(lead, project):
    pairs = {
        "fail last": ("passed", "failed"),
        "fail first": ("failed", "passed"),
        "error first": ("broken", "passed"),
        "fail between": ("passed", "failed", "passed"),
        "always green": ("passed", "passed"),
    }
    listed = [(name, outcome) for name, outcomes in pairs.items() for outcome in outcomes]
    wide = store_file(lead, project, "file", junit([case(name, outcome, message="m") for name, outcome in listed]))
    batch = store_batch(
        lead,
        project,
        "batch",
        [
            {"test_name": name, "class_name": "Checks", "suite_name": "suite", "status": outcome.upper()}
            for name, outcome in listed
        ],
    )
    for source, run in (("file", wide), ("batch", batch)):
        rows, total = listed_tests(lead, run)
        assert sorted(row["test_name"] for row in rows) == sorted(pairs), (
            f"Repeats in one {source} are not one result each"
        )
        assert total == len(pairs), f"Repeats in one {source} are counted as {total} tests"
        for row in rows:
            green = row["test_name"] == "always green"
            assert (row["status"] == "PASSED") == green, (
                f"A repeated test in one {source} does not carry its worst outcome"
            )
        shown = totals(run_of(lead, run))
        assert (shown["total"], shown["passed"]) == (len(pairs), 1), (
            f"The totals of a {source} with repeats count them twice"
        )


def test_a_run_status_follows_its_outcomes(lead, project):
    mixes = {
        "PASSED": ("passed passed", "passed skipped"),
        "FAILED": (
            "broken",
            "passed passed passed failed",
            "passed broken",
            "failed skipped",
            "unknown failed",
            "unknown broken passed",
        ),
        "STOPPED": ("skipped", "skipped skipped", "passed unknown", "skipped unknown"),
    }
    sent = {}
    for status, listed in mixes.items():
        for mix in listed:
            for form, build, kind in (("junit", junit, None), ("allure", allure, ZIP)):
                if (form == "junit") == ("unknown" in mix):
                    continue
                cases = [
                    case(f"{form} {mix} {number}", outcome, message="m") for number, outcome in enumerate(mix.split())
                ]
                extra = {"form": form, "kind": kind} if kind else {}
                receipt = accept(post_file(lead, project, f"{form} {mix}", build(cases), **extra))
                sent[receipt["run_id"]] = (receipt, status, mix, form)
    for receipt, *_ in sent.values():
        finish(lead, receipt)
    rows = {row["id"]: row for row in run_rows(lead, project)}
    assert set(rows) == set(sent), "The run list does not hold every run"
    for run, (_, status, mix, form) in sent.items():
        shown = run_of(lead, run)
        assert shown["status"] == status, f"A {form} run of {mix} has the status {shown['status']}"
        assert rows[run]["status"] == status, f"The run list shows {rows[run]['status']} for a {form} run of {mix}"
        wanted = count(mix.split())
        assert totals(shown) == wanted, f"A {form} run of {mix} has other totals"


def test_junit_times_read_back_as_reported(lead, project):
    day, next_day = day_before(7), day_before(6)
    raw = f"""<testsuites>
      <testsuite name="clocked" timestamp="{day}T10:00:00" time="7.25">
        <testcase classname="T" name="tiny" time="0.001"/><testcase classname="T" name="long" time="3600"/>
        <testcase classname="T" name="zero" time="0"/><testcase classname="T" name="half" time="1.5"/>
      </testsuite>
      <testsuite name="stamped">
        <testcase classname="T" name="naive" time="1.5" timestamp="{day}T10:00:00"/>
        <testcase classname="T" name="east" time="2.25" timestamp="{day}T10:00:00+05:30"/>
        <testcase classname="T" name="west" time="2.25" timestamp="{day}T23:00:00-08:00"/>
        <testcase classname="T" name="utc" time="0.75" timestamp="{day}T10:00:00Z"/>
      </testsuite></testsuites>""".encode()
    run = store_file(lead, project, "times", raw)
    stored = details(lead, run)
    for name, wanted in {"tiny": 1, "long": 3_600_000, "zero": 0, "half": 1500, "naive": 1500, "east": 2250}.items():
        assert stored[name]["duration_ms"] == wanted, f"The {name} test's duration is not its time in milliseconds"
    for name in ("tiny", "long", "zero", "half"):
        for field in ("started_at", "finished_at", "setup_ms", "teardown_ms", "worker_id"):
            assert stored[name][field] is None, f"A JUnit test without {field} shows one"
            assert stored[name]["execution"][field] is None, f"The execution section invents {field}"
    clocks = {
        "naive": (f"{day}T10:00:00", f"{day}T10:00:01.500"),
        "east": (f"{day}T04:30:00", f"{day}T04:30:02.250"),
        "west": (f"{next_day}T07:00:00", f"{next_day}T07:00:02.250"),
        "utc": (f"{day}T10:00:00", f"{day}T10:00:00.750"),
    }
    for name, (start, end) in clocks.items():
        assert same_moment(stored[name]["started_at"], start), f"The {name} test's start is not the reported instant"
        assert same_moment(stored[name]["finished_at"], end), f"The {name} test's finish is not its start plus its time"
        assert stored[name]["timing_source"] == "derived", f"The {name} test's computed finish is not marked derived"
        assumed = stored[name]["extensions"].get("timing_tz") == "assumed_utc"
        assert assumed == (name == "naive"), f"The {name} test's assumed time zone is flagged wrongly"
    timing = read(lead, f"runs/{run}/timing", "The timing view")
    clocked = next(item for item in timing["suites"]["items"] if item["suite_name"] == "clocked")
    assert same_moment(clocked["started_at"], f"{day}T10:00:00"), "The suite's timestamp is not kept"
    assert clocked["wall_ms"] == 7250, "The suite's time is not kept"
    bare = store_file(lead, project, "bare", junit([case("a"), case("b", "failed", message="m")]))
    line = read(lead, f"runs/{bare}/timing", "The timing view")["timeline"]
    assert line["measured"] is False, "A report without timestamps claims a measured timeline"
    assert line["reason"], "An unmeasured timeline gives no reason"
