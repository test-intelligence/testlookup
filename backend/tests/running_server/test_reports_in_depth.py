"""What a run says about itself: after every batch, at every size, from every sender."""

import json
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from functools import partial

from api_client import SetupFailed, day_before, expect
from redaction_support import Live
from reports_in_depth_support import (
    BAD,
    batched,
    deliver,
    filed,
    in_turn,
    report,
    together,
)
from reports_support import (
    COUNTS,
    JUNIT,
    ZIP,
    case,
    count,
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
    table,
    totals,
    zipped,
)


def result(name, status="PASSED", **more):
    return {"test_name": name, "status": status, "class_name": "Checks", "suite_name": "One", **more}


BEFORE, DAY = day_before(8), day_before(7)


def days_ago(*amounts):
    now = datetime.now(UTC)
    return [f"{now - timedelta(days=amount):%Y-%m-%d}" for amount in amounts]


def view_problems(caller, project, run, before, wanted):
    """The views of a run that do not show exactly ``wanted``: {name: (outcome, milliseconds, suite)}."""
    amounts, problems = count(status for status, _, _ in wanted.values()), []
    status = "FAILED" if amounts["failed"] + amounts["broken"] else "PASSED" if amounts["passed"] else "STOPPED"

    def check(view, fine):
        if not fine:
            problems.append(view)

    asked = {
        "page": lambda: run_of(caller, run),
        "runs": lambda: run_rows(caller, project),
        "tests": lambda: listed_tests(caller, run),
        "failing": lambda: listed_tests(caller, run, status=["FAILED", "BROKEN"]),
        "timing": lambda: read(caller, f"runs/{run}/timing", "The timing view"),
        "table": lambda: table(caller, run),
        "latest": lambda: read(caller, "reports/summary", "The summary", project_id=project, mode="latest"),
        "compared": lambda: read(caller, "runs/compare", "The comparison", left=before, right=run),
        "inbox": lambda: read(caller, "me/assigned-failures", "The inbox", project_id=project, scope="team", size=100)[
            "items"
        ],
        "failed": lambda: read(caller, "runs/failed-ids", "The failed runs", project_id=project)["ids"],
    }
    got = dict(zip(asked, together(lambda ask: ask(), asked.values()), strict=True))
    page, row = got["page"], next(row for row in got["runs"] if row["id"] == run)
    check("run page", (totals(page), page["status"]) == (amounts, status))
    check("run list", (totals(row), row["status"]) == (amounts, status))
    rows, total = got["tests"]
    check(
        "test list",
        total == len(rows)
        and {one["test_name"]: (one["status"], one["duration_ms"], one["suite_name"]) for one in rows} == wanted,
    )
    failing = {name for name, (outcome, _, _) in wanted.items() if outcome in BAD}
    check("status filter", {one["test_name"] for one in got["failing"][0]} == failing)

    def one_test(one):
        expected = wanted.get(one["test_name"], ())
        for view, path in (("test detail", ""), ("rich detail", "/rich-detail")):
            body = read(caller, f"runs/{run}/tests/{one['id']}{path}", "A test's detail")
            check(view, (body["status"], body["duration_ms"], body["suite_name"]) == expected)
        points = read(caller, f"runs/{run}/tests/{one['id']}/history", "A test's history")["history"]
        check(
            "history",
            [(point["status"], point["duration_ms"]) for point in points if point["run_id"] == run] == [expected[:2]],
        )

    together(one_test, rows)
    timing = got["timing"]
    by_suite = {
        suite: count(status for status, _, its in wanted.values() if its == suite)
        for suite in {suite for _, _, suite in wanted.values()}
    }
    check(
        "timing",
        timing["run"]["test_count"] == len(wanted)
        and by_suite
        == {
            item["suite_name"]: {"total": item["test_count"], **{name: item[name] for name in COUNTS[1:]}}
            for item in timing["suites"]["items"]
        },
    )
    lines, header = got["table"]
    check(
        "timing CSV",
        header == str(len(wanted))
        and {line["test_name"]: (line["status"], line["duration_ms"], line["suite_name"]) for line in lines}
        == {name: (outcome, "" if ms is None else str(ms), suite) for name, (outcome, ms, suite) in wanted.items()},
    )
    latest = got["latest"]
    named = ("passed", "failed", "broken", "skipped")
    check(
        "latest summary",
        latest["totals"]["total_test_cases"] == len(wanted)
        and all(latest["totals"][name] == amounts[name] for name in named),
    )
    check(
        "suites of the latest summary",
        {one["suite_name"]: [one["total"], *(one[name] for name in named)] for one in latest["suites"]}
        == {suite: [amount["total"], *(amount[name] for name in named)] for suite, amount in by_suite.items()},
    )
    compared = got["compared"]
    check(
        "comparison",
        totals(compared["right"]) == amounts
        and Counter(
            {
                after: sum(item["count"] for item in compared["transitions"] if item["after"] == after)
                for after in named
                if amounts[after]
            }
        )
        == Counter({name: amounts[name] for name in named if amounts[name]}),
    )
    check("inbox", {one["test_name"] for one in got["inbox"] if one["test_run_id"] == run} == failing)
    check("failed runs", (run in got["failed"]) == bool(failing))
    for name in list(wanted)[:2]:
        hits = read(caller, "search", "The search", q=name, project_id=project)["items"]
        check("search", wanted[name][0] in {hit["status"] for hit in hits if hit["test_run_id"] == run})
    return problems


def agreed(look):
    """The problems that are left once the views had 20 seconds to follow."""
    deadline = time.monotonic() + 20
    while (problems := look()) and time.monotonic() < deadline:
        time.sleep(0.3)
    return problems


def test_reports_later_batches_reach_every_view(lead, project):
    """The latest outcome counts. An earlier one that said the opposite stays with the test."""
    m = mark()
    first, second, third, fourth, fifth = (
        f"{word} {m}" for word in ("turns", "steady", "skips", "comes later", "comes last")
    )
    before = batched(
        lead, project, "before", [result(first), result(second, "FAILED"), result("left behind " + m)], branch="main"
    )
    steps = [
        (
            "only skipped tests",
            [result(third, "SKIPPED"), result(first, "SKIPPED")],
            {third: ("SKIPPED", None, "One"), first: ("SKIPPED", None, "One")},
        ),
        (
            "a first pass in another suite",
            [result(second, duration_ms=20), result(fifth, suite_name="Two", duration_ms=5)],
            {second: ("PASSED", 20, "One"), fifth: ("PASSED", 5, "Two")},
        ),
        (
            "an outcome that gets worse",
            [
                result(first, "FAILED", duration_ms=99, error_message="now broken"),
                result(fourth, "BROKEN", duration_ms=0),
                result(second, duration_ms=20),
            ],
            {first: ("FAILED", 99, "One"), fourth: ("BROKEN", 0, "One")},
        ),
        (
            "a rerun that passes and one that fails",
            [result(first, duration_ms=12), result(second, "FAILED", duration_ms=21, error_message="broken since")],
            {first: ("PASSED", 12, "One"), second: ("FAILED", 21, "One")},
        ),
    ]
    wanted, problems, runs = {}, [], set()
    for what, results, changes in steps:
        run = batched(lead, project, "grows", results, branch="main")
        runs.add(run)
        wanted |= changes
        problems += [f"{what}: {view}" for view in agreed(lambda: view_problems(lead, project, run, before, wanted))]
        if problems:
            break
    assert len(runs) == 1, "Batches of one build went to several runs"
    if not problems:
        page, (rows, _) = run_of(lead, run), listed_tests(lead, run)
        earlier = {row["test_name"]: (row["previous_status"], row["is_flaky_run"] or False) for row in rows}
        if earlier != dict.fromkeys(wanted, (None, False)) | {first: ("FAILED", True), second: ("PASSED", True)}:
            problems.append("earlier outcomes in the test list")
        if (page["passed_after_failure_tests"], page["failed_after_pass_tests"]) != (1, 1):
            problems.append("reruns with another outcome on the run page")
    report(problems, "Views that do not follow a later batch")


def test_reports_pages_of_every_size(lead, project):
    """201 tests: one more than the largest page, and three full pages of 67."""
    m = mark()
    sent = [
        result(
            f't{number:03}, "a", b; {m}',
            ("PASSED", "FAILED", "SKIPPED")[number % 3],
            suite_name="Two" if number % 2 else "One",
            duration_ms=number,
        )
        for number in range(201)
    ]
    run, *small = in_turn(
        lead,
        "A valid batch",
        lambda: post_batch(lead, project, "large", sent),
        *(
            partial(
                post_batch,
                lead,
                project,
                f"small {number}",
                [result(f"alone {number} {m}")],
                executed_at=f"{day}T10:00:00Z",
            )
            for number, day in enumerate(days_ago(20, 21))
        ),
    )
    problems = []

    def pages(about, size, amount, **asked):
        names, number = [], 1
        while True:
            body = read(lead, f"runs/{run}/tests", "The test list", page=number, size=size, **asked)
            if body["total"] != amount:
                problems.append(f"{about}: total on page {number}")
            if len(body["items"]) != min(size, max(0, amount - size * (number - 1))):
                problems.append(f"{about}: length of page {number}")
            names += [row["test_name"] for row in body["items"]]
            if number > amount // size + 1:
                return names
            number += 1

    everything = {one["test_name"] for one in sent}
    filters = {
        "one status, one exact page": (67, dict(status="FAILED")),
        "two statuses": (50, dict(status=["FAILED", "SKIPPED"])),
        "a status and a suite": (20, dict(status="SKIPPED", suite="Two")),
        "a suite nobody sent": (50, dict(suite="Three " + m)),
        "pages of 67": (67, {}),
        "pages of 50": (50, {}),
        "pages of 200": (200, {}),
    }

    def one(item):
        about, (size, asked) = item
        statuses = asked.get("status", ["PASSED", "FAILED", "SKIPPED"])
        fits = sorted(
            each["test_name"]
            for each in sent
            if each["status"] in statuses and asked.get("suite", each["suite_name"]) == each["suite_name"]
        )
        if sorted(pages(about, size, len(fits), **asked)) != fits:
            problems.append(f"{about}: tests repeated, missing or not asked for")

    together(one, filters.items(), 4)
    lines, header = table(lead, run)
    if header != "201" or {line["test_name"] for line in lines} != everything:
        problems.append("timing CSV of 201 tests")
    if read(lead, f"runs/{run}/timing", "The timing view")["run"]["test_count"] != 201:
        problems.append("timing view of 201 tests")
    for left, right, amount in ((small[0], run, 202), (run, small[1], 202)):
        if (
            sum(
                item["count"]
                for item in read(lead, "runs/compare", "The comparison", left=left, right=right)["transitions"]
            )
            != amount
        ):
            problems.append("comparison of 201 tests")
    if [row["id"] for row in run_rows(lead, project, order="newest")] != sorted(
        [run, *small], key=lambda each: run_of(lead, each)["created_at"], reverse=True
    ):
        problems.append("the run list with the newest arrival first")
    for size in (1, 2, 3):
        shown = [
            read(lead, "runs", "The run list", project_id=project, page=number, size=size) for number in range(1, 5)
        ]
        if {body["total"] for body in shown} != {3} or Counter(
            row["id"] for body in shown for row in body["items"]
        ) != Counter([run, *small]):
            problems.append(f"run list in pages of {size}")
    report(problems, "Pages that do not hold every test once")


GOOD = junit([case("a")])
HEX = "ab" * 32


def commits(amount):
    return [
        {"sha": f"{number:040x}", "message": f"m{number}", "author": "a", "files": [f"f{number}.py"]}
        for number in range(1, amount + 1)
    ]


SYSTEMS = {
    "GitHub Actions": dict(
        ci_provider="github_actions",
        ci_repo="acme/shop",
        pr_number=421,
        ci_actor="octocat[bot]",
        branch="refs/pull/421/merge",
        ci_run_url="https://github.com/acme/shop/actions/runs/1234567890/attempts/2",
    ),
    "GitLab CI": dict(
        ci_provider="gitlab_ci",
        ci_repo="group/sub.group/shop",
        pr_number=7,
        ci_actor="zoë.k",
        branch="feature/größe",
        ci_run_url="https://gitlab.example.test/group/sub.group/shop/-/pipelines/99",
    ),
    "Jenkins": dict(
        ci_provider="jenkins",
        ci_repo="acme/shop",
        ci_actor="Jane Doe",
        branch="PR-12",
        jenkins_job="shop/PR-12",
        ci_run_url="https://ci.example.test/job/shop/job/PR-12/3/",
    ),
    "Azure DevOps": dict(
        ci_provider="azure_devops",
        ci_repo="Acme Shop/_git/shop",
        pr_number=2147483647,
        branch="refs/heads/main",
        ci_run_url="https://dev.azure.com/acme/Acme%20Shop/_build/results?buildId=55&view=results",
    ),
    "CircleCI": dict(
        ci_provider="circleci",
        ci_repo="acme/shop",
        pr_number=1,
        ci_actor="jane",
        branch="main",
        ci_run_url="https://circleci.com/gh/acme/shop/881",
    ),
}


# What each file and batch below says about its commits: the range sent, what the receipt tells, the source, the base and the number kept.
RANGES = {
    ("GitLab CI", "file"): (
        "bare, short and long commits",
        [
            {"sha": "c" * 40},
            {"sha": "abc1234", "message": "x é"},
            {"sha": "d" * 40, "message": "first\n\nsecond", "files": ["src/ü.py", "with space.txt"]},
        ],
        "stored",
        "supplied",
        None,
        3,
    ),
    ("Jenkins", "batch"): (
        "base, head and commits",
        {"base": "a" * 40, "head": "b" * 40, "commits": commits(3)},
        "stored",
        "supplied",
        "a" * 40,
        3,
    ),
    ("GitHub Actions", "batch"): ("exactly 100 commits", commits(100), "stored", "supplied", None, 100),
    ("CircleCI", "batch"): ("101 commits in a batch", commits(101), "truncated", "supplied", None, 100),
    ("Azure DevOps", "file"): ("101 commits", commits(101), "truncated", "supplied", None, 100),
    ("CircleCI", "file"): ("no usable commit", [{"message": "x"}], "ignored_malformed", "unavailable", None, 0),
}


def range_problems(caller, receipt, what, sent, told, source, base, amount):
    shown = read(caller, f"runs/{receipt['run_id']}/commit-range", "The commit range")
    listed = (sent["commits"] if isinstance(sent, dict) else sent)[:amount]
    facts = [(one["sha"], (one.get("message") or "").split("\n")[0], one.get("files", [])) for one in listed]
    fits = {
        "receipt": read(caller, "ingest/uploads/" + receipt["task_id"], "The receipt")["result"]["commit_range"]
        == told,
        "source": shown["source"] == source,
        "base": shown["base_commit"] == base,
        "commits": len(shown["commits"]) == amount
        if told == "truncated"
        else [(one["sha"], one["message"].split("\n")[0], one["files"]) for one in shown["commits"]] == facts,
    }
    return [f"{what}: {name}" for name, fine in fits.items() if not fine]


def test_reports_every_ci_system_by_every_sender(lead, new_project):
    """The same build number goes to two projects at the same time, with times in every notation and commit ranges of every size."""
    homes = new_project(), new_project()
    release = "R é " + mark()
    made = expect(lead.http.post("releases", json={"name": release, "project_id": homes[1]}), 201).json()["id"]
    fields = sorted({field for facts in SYSTEMS.values() for field in facts})
    # A time more than a year back is replaced by that of the upload, so these move with the calendar.
    before, day, after = days_ago(21, 20, 19)
    times = {
        "GitHub Actions": (f"{day}T10:00:00.250Z", f"{day}T10:00:00.250"),
        "GitLab CI": (f"{day}T10:00:00.250+05:30", f"{day}T04:30:00.250"),
        "Jenkins": (f"{day}T23:30:00-08:00", f"{after}T07:30:00"),
        "Azure DevOps": (f"{day}T10:00:00+14:00", f"{before}T20:00:00"),
        "CircleCI": (f"{day}T10:00:00", f"{day}T10:00:00"),
    }

    def send(job):
        """A run, and its receipt unless it was sent live."""
        system, sender = job
        facts, home = SYSTEMS[system], homes[len(system) % 2]
        named = {"release_name": release} if home == homes[1] else {}
        if sender == "live":
            live = Live(
                lead,
                home,
                **{
                    "build_number": "build 1",
                    **{field: value for field, value in facts.items() if field != "jenkins_job"},
                    **named,
                },
            )
            live.send(result(f"{system} live"))
            return live.finish(), None
        more = {**facts, **named, "executed_at": times[system][0]}
        commit_range = RANGES[job][1]
        receipt = deliver(
            lambda: (
                post_file(
                    lead,
                    home,
                    "build 1",
                    junit([case(f"{system} file")]),
                    commit_range=json.dumps(commit_range),
                    **more,
                )
                if sender == "file"
                else post_batch(lead, home, "build 1", [result(f"{system} batch")], commit_range=commit_range, **more)
            ),
            f"{system} by {sender}",
        )
        return finish(lead, receipt, f"{system} by {sender}"), receipt

    jobs = [*RANGES, ("GitLab CI", "live"), ("Jenkins", "live")]
    runs = dict(zip(jobs, together(send, jobs), strict=True))
    problems = [] if len({run for run, _ in runs.values()}) == len(jobs) else ["two CI systems share a run"]
    listed = {row["id"]: row for home in homes for row in run_rows(lead, home)}
    for (system, sender), (run, receipt) in runs.items():
        page = run_of(lead, run)
        for field in fields:
            sent = SYSTEMS[system].get(field)
            if field == "jenkins_job" and sender == "live":
                continue
            for view, shown in (("page", page), ("list", listed.get(run, {}))):
                if shown.get(field) != sent and (view == "page" or field in shown):
                    problems.append(f"{system} by {sender}: {field} on the run {view}")
        if receipt and not same_moment(page["start_time"], times[system][1]):
            problems.append(f"{system} by {sender}: executed_at")
        if page["project_id"] != homes[len(system) % 2] or [row["test_name"] for row in listed_tests(lead, run)[0]] != [
            f"{system} {sender}"
        ]:
            problems.append(f"{system} by {sender}: tests or project")
        if receipt:
            problems += [f"{problem} by {sender}" for problem in range_problems(lead, receipt, *RANGES[system, sender])]
    linked = {row["id"] for row in read(lead, f"releases/{made}", "The release")["linked_runs"]}
    if linked != {run for (system, _), (run, _) in runs.items() if len(system) % 2}:
        problems.append("the release does not hold exactly the runs sent with its name")
    report(problems, "Facts of CI systems stored wrongly")


def test_reports_builds_that_come_again(lead, project):
    m = mark()
    known = dict(
        ci_provider="github_actions", ci_repo="acme/shop", ci_run_url="https://github.com/acme/shop/actions/runs/1"
    )
    problems = []

    # The files come first: whether a file counts on from a batch of the same build is not said.
    # Each is stored before the next is sent: two that are stored at the same moment can get the same number.
    files = [
        finish(
            lead,
            deliver(partial(post_file, lead, project, m, junit([case(f"file {number}")])), "A valid report"),
            "A valid report",
        )
        for number in range(3)
    ]

    def as_batches():
        return [
            batched(lead, project, m, [result(f"known {number}")], **facts)
            for number, facts in enumerate(
                (
                    dict(known, branch="main", commit_hash="a" * 40),
                    dict(known, branch="other", commit_hash="b" * 40, ci_actor="x", pr_number=4, release_name="R " + m),
                )
            )
        ]

    batch, (first, second), late = together(
        lambda send: send(),
        (
            lambda: batched(lead, project, m, [result("batch 0")]),
            as_batches,
            lambda: filed(lead, project, m, junit([case("file 3")]), "junit", JUNIT, **known),
        ),
        3,
    )
    if first != second:
        problems.append("a later batch with other facts than the CI identity does not join its run")
    named = {row["id"]: row["build_number"] for row in run_rows(lead, project)}
    if {named.get(run) for run in files} != {m, m + "-2", m + "-3"}:
        problems.append("three files of one build are not numbered on")
    holds = {
        **{run: {f"file {number}"} for number, run in enumerate([*files, late])},
        batch: {"batch 0"},
        first: {f"known {number}" for number in range(2)},
    }
    if len(holds) != 6 or {row["id"] for row in run_rows(lead, project)} != set(holds):
        problems.append("other runs than files and CI identities sent")
    for number, (run, names) in enumerate(holds.items()):
        if {row["test_name"] for row in listed_tests(lead, run)[0]} != names or totals(run_of(lead, run))[
            "total"
        ] != len(names):
            problems.append(f"the tests of run {number + 1} are mixed up")
    linked = run_of(lead, first)
    if (linked["branch"], linked["commit_hash"]) != ("main", "a" * 40):
        problems.append("a later batch changed the run's branch or commit")
    report(problems, "Builds that come again")


def test_reports_unusual_values_of_a_batch(lead, project):
    trace = (
        "".join(f"  at com.acme.Cart.line{number}(Cart.java:{number})\n" for number in range(1200)) + "Caused by: größe"
    )
    sent = {
        "signs": result(
            """a "b" 'c' <d> & \\e\\ %s {0} $1 `f` ; -- /*""",
            suite_name="""s "x" <y> & 'z' \\ %d""",
            class_name="com.acme.Outer$Inner<T>[]",
        ),
        "other scripts": result("テスト العربية עברית 🛒👩‍💻 e\u0301", suite_name="Größe 日本", class_name="Ünit"),
        "spaces inside": result("two  spaces\tand a tab"),
        "slashes": result("suite/other::name[a/b::c]"),
        "only digits": result("0"),
        "the word null": result("null", suite_name="None", class_name="undefined"),
        "letter case": result("Case Matters"),
        "the other letter case": result("case matters", "FAILED"),
        "long texts": result("long texts", "FAILED", error_message="wanted " + "é" * 5000 + " end", stack_trace=trace),
        "blank lines": result(
            "blank lines", "FAILED", error_message="one\n\n\n  two\n", stack_trace="\n\tone\r\ntwo\n\n"
        ),
        "only a trace": result("only a trace", "FAILED", stack_trace="at x"),
        "nulls": result("nulls", duration_ms=None, error_message=None, stack_trace=None, tags=None, started_at=None),
        "a day and more": result("a day and more", duration_ms=90_000_000),
        "a suite of 500 characters": result(
            "long suite", suite_name=("suite ñ " * 63)[:499] + "x", class_name=("Class ñ " * 63)[:499] + "x"
        ),
        "a minus offset": result(
            "a minus offset", started_at=f"{BEFORE}T23:30:00-08:00", finished_at=f"{BEFORE}T23:30:01.5-08:00"
        ),
        "a half-hour offset": result(
            "a half-hour offset", started_at=f"{DAY}T13:00:00+05:30", finished_at=f"{DAY}T13:00:01.5+05:30"
        ),
        "Z": result("Z", started_at=f"{DAY}T07:30:00Z", finished_at=f"{DAY}T07:30:01.500Z"),
        "many tags": result("many tags", tags=[f"tag-{number}" for number in range(20)]),
    }
    run = batched(lead, project, "odd", list(sent.values()))
    stored, problems = details(lead, run), []
    for what, one in sent.items():
        body = stored.pop(one["test_name"], None)
        if body is None:
            problems.append(f"{what}: name")
            continue
        for field in ("status", "class_name", "suite_name", "error_message", "duration_ms"):
            if body[field] != one.get(field):
                problems.append(f"{what}: {field}")
        if body["execution"]["stack_trace"] != one.get("stack_trace"):
            problems.append(f"{what}: stack trace")
        if not set(one.get("tags") or ()) <= set(body["tags"] or ()):
            problems.append(f"{what}: tags")
        problems += [
            f"{what}: a {field} nobody sent"
            for field in ("started_at", "finished_at", "setup_ms", "call_ms", "teardown_ms", "worker_id")
            if one.get(field) is None and body[field] is not None
        ]
        if one.get("started_at") and not (
            same_moment(body["started_at"], f"{DAY}T07:30:00")
            and same_moment(body["finished_at"], f"{DAY}T07:30:01.500")
        ):
            problems.append(f"{what}: start or finish")
    if stored:
        problems.append(f"{len(stored)} tests nobody sent")
    for what in ("signs", "other scripts", "a suite of 500 characters", "the word null"):
        kept, total = listed_tests(lead, run, suite=sent[what]["suite_name"])
        if ([row["test_name"] for row in kept], total) != ([sent[what]["test_name"]], 1):
            problems.append(f"{what}: the filter by its suite")
    report(problems, "Results of a batch that read back changed")


def test_reports_histories_and_searches(lead, project):
    """One test sent by file, archive and batch, in builds whose names hold signs that a search could misread."""
    m = mark()
    name, cls = f"pays[größe-1] {m}", "com.acme.CartTest"
    first, second, third = builds = f"100% done {m}", f"1000 done {m}", f"back\\slash {m}"
    rates = [f"rate is {build}" for build in builds]
    alike = [
        case(name, "failed", cls=cls, message="m"),
        case(name.upper(), cls=cls),
        case(name, cls="com.acme.Other"),
        case(rates[0], "failed", message="m"),
    ]
    moved = [case(name, cls=cls, suite="moved"), case(rates[1], "failed", message="m")]
    batch = [
        result(name, "SKIPPED", class_name=cls),
        result(name, class_name="com.acme.Other"),
        result(rates[2], "FAILED", error_message="m"),
    ]
    # The histories of live runs have tests of their own, so no live run is sent.
    runs = dict(
        zip(
            in_turn(
                lead,
                "A valid upload",
                lambda: post_file(
                    lead,
                    project,
                    first,
                    junit(alike),
                    branch="release/1_2",
                    commit_hash="abcdef" + "0" * 34,
                    jenkins_job="Folder/Nightly",
                ),
                lambda: post_file(
                    lead,
                    project,
                    second,
                    zipped({"a.xml": junit(moved)}),
                    "auto",
                    ZIP,
                    branch="release/1x2",
                    commit_hash="0abcdef" + "1" * 33,
                ),
                lambda: post_batch(lead, project, third, batch, branch="größe'; --", commit_hash="1" * 40),
            ),
            ("FAILED", "PASSED", "SKIPPED"),
            strict=True,
        )
    )
    problems, prints = [], set()
    for number, run in enumerate(runs):
        test = next(row for row in listed_tests(lead, run)[0] if (row["test_name"], row["class_name"]) == (name, cls))
        body = read(lead, f"runs/{run}/tests/{test['id']}/history", "The history")
        prints.add(body["test_fingerprint"])
        if Counter((point["run_id"], point["status"]) for point in body["history"]) != Counter(runs.items()):
            problems.append(f"the history seen from sender {number + 1} (file, archive, batch)")
    if len(prints) != 1:
        problems.append("one test has several fingerprints")
    left, _, right = runs
    pairs = Counter(
        {
            (one["before"], one["after"]): one["count"]
            for one in read(lead, "runs/compare", "The comparison", left=left, right=right)["transitions"]
        }
    )
    if pairs != Counter(
        {
            ("failed", "skipped"): 1,
            ("passed", "passed"): 1,
            ("passed", "absent"): 1,
            ("failed", "absent"): 1,
            ("absent", "failed"): 1,
        }
    ):
        problems.append("the comparison of a file and a batch with one name in two classes and in two letter cases")
    asked = {
        "a percent sign": ("0% d", {first}),
        "an underscore": ("1_2", {first}),
        "a backslash": ("back\\s", {third}),
        "a quote": ("'; --", {third}),
        "the start of a commit in capitals": ("ABCDEF", {first}),
        "the middle of a commit": ("bcdef", set()),
        "a whole commit": ("0abcdef" + "1" * 33, {second}),
        "a part of the CI job": ("er/night", {first}),
        "text in every build": (f"done {m}", {first, second}),
    }
    for what, (words, wanted) in asked.items():
        if {row["build_number"] for row in run_rows(lead, project, q=words)} != wanted:
            problems.append(f"the run list with {what}")
    if {
        row["build_number"] for row in run_rows(lead, project, q=f"done {m}", branch="release/1x2", status="FAILED")
    } != {second}:
        problems.append("the run list with words, a branch and a status")
    for what, rate in zip(("a percent sign", "digits only", "a backslash"), rates, strict=True):
        for words in (rate, rate.upper()):
            found = read(lead, "search", "The search", q=words, project_id=project)
            if [hit["test_name"] for hit in found["items"]] != [rate] or found["total"] != 1:
                problems.append(f"the test search with {what}")
    report(problems, "Histories and searches that tell of other runs or tests")


def test_reports_context_drift(lead, project):
    """One baseline, then failing runs with several changes, one change or none."""
    base = {
        "v": 1,
        "runtime": {"python": "3.11.8", "os": "linux"},
        "dependency_fingerprints": {"poetry.lock": HEX},
        "image_digests": {"app": "sha256:" + HEX},
        "env": {"TZ": "UTC"},
    }
    place = {"branch": "main", "environment": "staging"}
    baseline = batched(lead, project, "base", [result("a"), result("b")], run_context=base, **place)

    def look(job):
        what, context, wanted, more = job
        sender = more.pop("sender", "batch")
        if sender == "live":
            live = Live(lead, project, build_number=what, run_context=context, branch="main", framework=None)
            live.send(result("a", "FAILED"))
            run = live.finish()
        else:
            run = batched(
                lead,
                project,
                what,
                [result("a", "FAILED"), result("b", "FAILED")],
                **({"run_context": context} if context else {}),
                **{**place, **more},
            )
        shown = read(lead, f"runs/{run}/regression-diff", "The changes view")["config_drift"]
        if shown["baseline_run_id"] != baseline:
            return [f"{what}: another baseline"]
        found = {
            (entry["key"], entry["change"])
            for entry in shown["entries"]
            if entry["key"] != "environment" or sender != "live"
        }
        problems = [] if found == wanted else [f"{what}: {len(found)} differences, not {len(wanted)}"]
        if not context and shown["context_state"] == "recorded":
            problems.append(f"{what}: shown as recorded")
        return problems

    jobs = [
        (
            "versions, images and lockfiles",
            base
            | {
                "runtime": {"python": "3.12.0", "os": "linux", "node": "20.1.0"},
                "dependency_fingerprints": {},
                "image_digests": {"app": "sha256:" + "cd" * 32},
            },
            {("python", "changed"), ("node", "added"), ("poetry.lock", "removed"), ("app", "changed")},
            {},
        ),
        ("a time zone, sent live", base | {"env": {"TZ": "Asia/Kolkata"}}, {("TZ", "changed")}, {"sender": "live"}),
        ("nothing changed, an unknown part", base | {"secrets": {"a": "b"}}, set(), {}),
        ("no context, another environment", None, {("environment", "changed")}, {"environment": "prod"}),
    ]
    report([problem for found in together(look, jobs, 4) for problem in found], "Drift told wrongly")


def test_reports_refusals_leave_nothing(lead, project):
    """Every refusal is sent by each sender that can carry it."""
    contexts = {
        "17 runtime entries": {"runtime": {f"tool{number}": "1.0" for number in range(17)}},
        "9 images": {"image_digests": {f"i{number}": "sha256:" + HEX for number in range(9)}},
        "more than 8,192 bytes": {"env": {"LANG": "x " * 4200}},
        "a digest without its kind": {"image_digests": {"app": HEX}},
        "a short digest": {"image_digests": {"app": "sha256:" + HEX[1:]}},
        "a variable in small letters": {"env": {"tz": "UTC"}},
        "a lockfile with a path": {"dependency_fingerprints": {"services/go.sum": HEX}},
        "one bad hash of two": {"dependency_fingerprints": {"go.sum": HEX, "yarn.lock": HEX + "0"}},
        "a secret variable": {"env": {"TZ": "UTC", "AWS_SECRET_ACCESS_KEY": "x"}},
    }
    base = {"project_id": project, "build_number": "x", "results": [result("a")], "run_ai": False}
    opened = {"project_id": project, "client_name": "server-tests", "build_number": "x"}
    answers = {}
    for what, part in contexts.items():
        context = {"v": 1, **part}
        answers[f"{what} by file"] = post_file(lead, project, "x", GOOD, run_context=json.dumps(context)), 422
        answers[f"{what} by batch"] = lead.http.post("ingest", json=base | {"run_context": context}), 422
        answers[f"{what} by live session"] = (
            lead.http.post("stream/sessions", json=opened | {"run_context": context}),
            422,
        )
    for what, change in {
        "a status with a space": {"results": [result("b"), result("a", "PASSED ")]},
        "a mixed-case status": {"results": [result("a", "Passed")]},
        "a null status": {"results": [result("a", None)]},
        "a numeric status": {"results": [result("a", 1)]},
        "a bad last result of 300": {
            "results": [*[result(f"r{number}") for number in range(299)], result("last", "pass")]
        },
        "an empty test name": {"results": [result("")]},
        "an empty build number": {"build_number": ""},
        "a negative pull request": {"pr_number": -1},
        "results that are no list": {"results": {"a": "PASSED"}},
    }.items():
        answers[what] = lead.http.post("ingest", json=base | change), 422
    for form in ("xml", "junit4", "../junit", "junit;testng", "x" * 300):
        answers[f"the format {form[:12]}"] = post_file(lead, project, "x", GOOD, form), 400
    answers["an empty file named allure"] = post_file(lead, project, "x", b"", "allure", ZIP), 400
    if any(answer.status_code in (429, 503) for answer, _ in answers.values()):
        raise SetupFailed("no room for the refused uploads")
    problems = [
        f"{what} answered {answer.status_code}"
        for what, (answer, wanted) in answers.items()
        if answer.status_code != wanted
    ]
    broken = {"an archive without a report": zipped({"a.txt": "x"}), "a web page": b"<html><body>Sign in</body></html>"}
    states = together(
        lambda each: lead.settled(
            deliver(lambda: post_file(lead, project, "x", each[1], "auto", ("r", "application/octet-stream")), each[0])
        ),
        list(broken.items()),
        4,
    )
    problems += [f"{what} ended {state}" for what, state in zip(broken, states, strict=True) if state != "failed"]
    if run_rows(lead, project):
        problems.append("a refused delivery left a run")
    report(problems, "Refusals")
