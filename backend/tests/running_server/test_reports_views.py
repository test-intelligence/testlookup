"""Every view of a stored run tells the same facts."""

from collections import Counter

from reports_support import (
    COUNTS,
    case,
    count,
    junit,
    listed_tests,
    mark,
    read,
    run_of,
    run_rows,
    store_file,
    table,
    totals,
)


def mixed(m, amounts, suites=("Pay ", "Ship ", "Ünit ")):
    """Tests of varied suite, class and duration, with the given outcomes."""
    listed = [outcome for outcome, amount in amounts.items() for _ in range(amount)]
    return [
        case(
            f"check {number:02} {m}",
            outcome,
            suite=suites[number % len(suites)] + m,
            cls=f"C{number % 4}",
            ms=(number * 37) % 900 + 1,
            message="wanted 1 got 2",
        )
        for number, outcome in enumerate(listed)
    ]


def test_every_view_of_a_run_shows_the_same_facts(lead, project):
    cases = mixed(mark(), {"passed": 11, "failed": 5, "broken": 3, "skipped": 4})
    run = store_file(lead, project, "views", junit(cases), branch="main")
    rows, total = listed_tests(lead, run)
    page = run_of(lead, run)
    wanted = count(row["status"] for row in rows)
    assert total == len(rows) == len(cases), "The run's test list is incomplete"
    assert totals(page) == wanted, "The run page's totals differ from its test list"
    row = run_rows(lead, project)[0]
    assert totals(row) == wanted, "The run list's totals differ from the test list"
    assert row["status"] == page["status"], "The run list and the run page show different statuses"

    for status in ("PASSED", "FAILED", "BROKEN", "SKIPPED"):
        kept, amount = listed_tests(lead, run, status=status)
        assert {one["status"] for one in kept} <= {status}, f"The {status} filter lets other outcomes through"
        assert amount == len(kept) == wanted[status.lower()], f"The {status} filter counts {amount} tests"
    for union in (["FAILED", "SKIPPED"], ["BROKEN", "PASSED"], ["FAILED", "BROKEN", "SKIPPED"]):
        kept, amount = listed_tests(lead, run, status=union)
        real = {one["id"] for one in rows if one["status"] in union}
        assert {one["id"] for one in kept} == real, "Several statuses together do not give their union"
        assert amount == len(real), "The total of several statuses is not their union"
    for suite in {one["suite"] for one in cases}:
        kept, amount = listed_tests(lead, run, suite=suite)
        assert {one["id"] for one in kept} == {one["id"] for one in rows if one["suite_name"] == suite}, (
            "The suite filter is wrong"
        )
        assert amount == len(kept), "The suite filter's total is wrong"
    for size in (1, 7, 23, 24, 200):
        paged, amount = listed_tests(lead, run, size=size)
        assert amount == total, f"The total changes at page size {size}"
        assert Counter(one["id"] for one in paged) == Counter(one["id"] for one in rows), (
            f"Pages of {size} repeat or miss tests"
        )

    for one in rows[::4]:
        for path in ("", "/rich-detail"):
            body = read(lead, f"runs/{run}/tests/{one['id']}{path}", "The test's detail")
            for field in ("test_name", "suite_name", "class_name", "status", "duration_ms"):
                assert body[field] == one[field], f"The test list and the detail{path} differ in {field}"

    timing = read(lead, f"runs/{run}/timing", "The timing view")
    assert timing["run"]["test_count"] == total, (
        f"The timing view counts {timing['run']['test_count']} of {total} tests"
    )
    items = {item["suite_name"]: item for item in timing["suites"]["items"]}
    by_suite = {}
    for one in rows:
        by_suite.setdefault(one["suite_name"], []).append(one["status"])
    assert set(items) == set(by_suite), "The timing view names other suites than the test list"
    for suite, statuses in by_suite.items():
        real = count(statuses)
        shown = {"total": items[suite]["test_count"], **{name: items[suite][name] for name in COUNTS[1:]}}
        assert shown == real, "The timing view miscounts a suite"
    lines, header = table(lead, run)
    assert header == str(total), "The timing CSV's row count header is wrong"
    keys = [(line["test_name"], line["suite_name"], line["status"], line["duration_ms"]) for line in lines]
    assert sorted(keys) == sorted(
        (one["test_name"], one["suite_name"], one["status"], str(one["duration_ms"])) for one in rows
    ), "The timing CSV differs from the test list"
    spent = [int(line["duration_ms"]) for line in lines]
    assert spent == sorted(spent, reverse=True), "The timing CSV is not slowest first"
    for field in ("started_at", "finished_at", "setup_ms", "call_ms", "teardown_ms", "worker_id"):
        assert {line[field] for line in lines} == {""}, f"The timing CSV invents a {field}"

    for mode in ("window", "latest"):
        report = read(lead, "reports/summary", "The summary report", project_id=project, mode=mode)
        shown = report["totals"]
        assert report["run_count"] == 1 or mode == "latest", "The summary report counts another number of runs"
        assert shown["total_test_cases"] == total, (
            f"The {mode} summary counts {shown['total_test_cases']} of {total} tests"
        )
        for name in ("passed", "failed", "broken", "skipped"):
            assert shown[name] == wanted[name], (
                f"The {mode} summary counts {shown[name]} {name} tests, the run {wanted[name]}"
            )
        for line in report["suites"]:
            real = count(by_suite.get(line["suite_name"], []))
            assert all(line[name] == real[name] for name in ("total", "passed", "failed", "broken", "skipped")), (
                f"The {mode} summary miscounts a suite"
            )


def test_a_comparison_counts_every_test_of_both_runs(lead, project):
    m = mark()
    changes = (
        [("passed", "passed")] * 4
        + [("passed", "failed")] * 3
        + [("failed", "passed")] * 2
        + [
            ("failed", "failed"),
            ("passed", "skipped"),
            ("skipped", "failed"),
            ("broken", "passed"),
            ("passed", None),
            ("passed", None),
            ("failed", None),
            (None, "passed"),
            (None, "failed"),
            (None, "skipped"),
            (None, "passed"),
        ]
    )
    sides = [
        [case(f"t{number} {m}", pair[side], message="m") for number, pair in enumerate(changes) if pair[side]]
        for side in (0, 1)
    ]
    runs = [store_file(lead, project, f"side-{side}", junit(cases)) for side, cases in enumerate(sides)]
    for left, right in ((0, 1), (1, 0)):
        body = read(lead, "runs/compare", "The comparison", left=runs[left], right=runs[right])
        for name, side in (("left", left), ("right", right)):
            assert body[name]["id"] == runs[side], f"The {name} side is another run"
            page = run_of(lead, runs[side])
            assert totals(body[name]) == totals(page), f"The {name} side's totals differ from the run's page"
            assert body[name]["status"] == page["status"], f"The {name} side's status differs from the run's page"
        shown = Counter()
        for item in body["transitions"]:
            assert (item["before"], item["after"]) not in shown, "A transition is listed twice"
            shown[item["before"], item["after"]] = item["count"]
        for index, side in ((0, left), (1, right)):
            present = sum(amount for pair, amount in shown.items() if pair[index] != "absent")
            assert present == len(sides[side]), f"The transitions cover {present} of a run's {len(sides[side])} tests"
        real = Counter((pair[left] or "absent", pair[right] or "absent") for pair in changes)
        assert shown == real, "The comparison counts other transitions than the two reports hold"


def test_a_test_keeps_one_history_across_builds(lead, new_project):
    project, other = new_project(), new_project()
    m = mark()
    course = ("passed", "broken", "skipped", "failed")
    runs = {}
    for number, outcome in enumerate(course):
        cases = [case("steady " + m, outcome, message="m"), case("steady " + m, "passed", cls="Other")]
        runs[store_file(lead, project, f"h{number}", junit(cases))] = outcome
        if number == 1:
            store_file(lead, project, "without", junit([case("another " + m)]))
            store_file(lead, other, "elsewhere", junit([case("steady " + m, "failed", message="m")]))
    for run in list(runs)[::3]:
        row = next(row for row in listed_tests(lead, run)[0] if row["class_name"] == "Checks")
        points = read(lead, f"runs/{run}/tests/{row['id']}/history", "The test's history")["history"]
        assert len(points) == len(runs), f"The history lists {len(points)} runs of {len(runs)}"
        shown = {point["run_id"]: point["status"] for point in points}
        assert set(shown) == set(runs), "The history lists other runs than those that held the test"
        for each, outcome in runs.items():
            allowed = ("FAILED", "BROKEN") if outcome == "broken" else (outcome.upper(),)
            assert shown[each] in allowed, f"The history shows {shown[each]} for a build that {outcome}"


def test_search_and_filters_find_only_what_matches(lead, new_project):
    project, other = new_project(), new_project()
    m = mark()
    facts = {
        "Nightly-101": dict(branch="release/Pay", commit_hash="abc123" + "0" * 34, outcome="passed", suite="Pay " + m),
        "nightly-202": dict(branch="main", commit_hash="0abc12" + "1" * 34, outcome="failed", suite="Ship " + m),
        "hotfix-7": dict(branch="release/pay-2", commit_hash="ffabc1" + "2" * 34, outcome="skipped", suite="Pay " + m),
    }
    for build, fact in facts.items():
        store_file(
            lead,
            project,
            build,
            junit([case(f"finds {build} {m}", fact["outcome"], suite=fact["suite"], message="m")]),
            branch=fact["branch"],
            commit_hash=fact["commit_hash"],
        )
    twin = store_file(lead, other, "Nightly-101", junit([case(f"finds Nightly-101 {m}")]), branch="main")
    asked = {
        "part of a build in another case": (dict(q="NIGHTLY"), {"Nightly-101", "nightly-202"}),
        "the end of a build": (dict(q="-7"), {"hotfix-7"}),
        "part of a branch in another case": (dict(q="E/PAY"), {"Nightly-101", "hotfix-7"}),
        "the start of a commit": (dict(q="abc12"), {"Nightly-101"}),
        "nothing that exists": (dict(q="zzz" + m), set()),
        "one branch": (dict(branch="main"), {"nightly-202"}),
        "two branches": (dict(branch=["main", "release/Pay"]), {"nightly-202", "Nightly-101"}),
        "a status": (dict(status="FAILED"), {"nightly-202"}),
        "another status": (dict(status="STOPPED"), {"hotfix-7"}),
        "a suite": (dict(suite_name="Pay " + m), {"Nightly-101", "hotfix-7"}),
    }
    for what, (question, wanted) in asked.items():
        shown = {row["build_number"] for row in run_rows(lead, project, **question)}
        assert shown == wanted, f"Looking for {what} finds {len(shown)} runs, not the {len(wanted)} that match"
    for home, build in ((project, "Nightly-101"), (project, "hotfix-7"), (other, "Nightly-101")):
        found = read(lead, "search", "The search", q=f"finds {build} {m}", project_id=home)
        assert found["total"] == len(found["items"]) == 1, (
            f"A unique test name is found {found['total']} times in its project"
        )
        hit = found["items"][0]
        assert hit["test_name"] == f"finds {build} {m}", "The search finds another test"
        assert (hit["test_run_id"] == twin) == (home == other), "The search finds another project's result"
