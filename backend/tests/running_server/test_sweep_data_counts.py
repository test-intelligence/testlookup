"""Every view of six stored runs and one live run agrees with the results that were sent."""

import csv
import io
import re
from collections import Counter

import pytest
from sweep_data_counts_support import (
    NAMES,
    Known,
    Views,
    by_suite,
    count,
    near,
    rates,
    suite_of,
)
from sweep_data_support import TODAY, Reader, enough, naming, part, read_all, setting_up

BAD = ("FAILED", "BROKEN")
OF = {"passed": ("PASSED",), "failed": ("FAILED",), "skipped": ("SKIPPED",), "broken": ("BROKEN",)}


@pytest.fixture(scope="module")
def known(cast):
    """The project with six finished runs, while a seventh one streams."""
    made = Known(cast)
    with setting_up():
        made.store()
        made.start_live()
    return made


def totals_of(shown, sent, names="{}_tests"):
    """The outcomes of which an object shows another number than was sent."""
    for word, statuses in OF.items():
        key = names.format(word)
        if key in shown and shown[key] != count(sent, *statuses):
            yield f"{key} {shown[key]}, sent {count(sent, *statuses)}"
    key = names.format("total")
    if key in shown and shown[key] != len(sent):
        yield f"{key} {shown[key]}, sent {len(sent)}"


def run_facts(known, at):
    """A check of a run object: its totals, rate, build, branch and status."""
    sent, facts = known.sent[at], known.facts[at]

    def look(shown):
        yield from totals_of(shown, sent)
        if shown.get("pass_rate") is not None and not near(shown["pass_rate"], rates(sent)):
            yield "the pass rate"
        for name, value in facts.items():
            if name in shown and shown[name] != value:
                yield f"the {name}"
        if shown["status"] != ("FAILED" if count(sent, *BAD) else "PASSED"):
            yield "the status"
        if shown.get("duration_ms") is not None and shown["duration_ms"] != sum(
            one.get("duration_ms", 0) for one in sent
        ):
            yield "the duration"

    return look


def test_run_lists_and_filters_name_every_run_once(known):
    """The run list in small pages, in both orders and with each filter, the branches and the failed runs."""
    views, project = Views(known), known.project
    builds = [facts["build_number"] for facts in known.facts]
    label = lambda row: row["build_number"]  # noqa: E731
    views.pages("runs", builds, label, sizes=(1, 3, 50), project_id=project)
    for order in ("build", "newest"):
        views.pages("runs", builds, label, project_id=project, order=order)
        views.view(
            "runs",
            lambda body: [] if [label(row) for row in body["items"]] == builds[::-1] else ["the order of the runs"],
            project_id=project,
            size=50,
            order=order,
        )
    for branch in ("main", "feature/basket"):
        views.pages(
            "runs",
            [facts["build_number"] for facts in known.facts if facts["branch"] == branch],
            label,
            project_id=project,
            branch=branch,
        )
    views.pages("runs", builds[:6], label, project_id=project, status="FAILED")
    views.pages("runs", builds[6:], label, project_id=project, status="IN_PROGRESS")
    views.pages("runs", builds[:6], label, project_id=project, suite_name=known.suite("Ship"))
    views.pages("runs", builds[2:3], label, project_id=project, q=builds[2])
    views.view(
        "runs/branches",
        lambda body: [
            f"{row['branch']} has {row['runs']} runs"
            for row in body["items"]
            if row["runs"] not in ({"main": (5, 6), "feature/basket": (1,)}.get(row["branch"], ()))
        ],
        project_id=project,
    )

    def failed(body):
        if not set(known.runs[:6]) <= set(body["ids"]) <= set(known.runs) or body["count"] != len(body["ids"]):
            yield "lists other runs than the six that failed"

    views.view("runs/failed-ids", failed, project_id=project, days=30)
    views.verdict()


def look_at_runs(views, known, which, split=True):
    """Everything that is shown about single finished runs, with ``split`` also how the results divide over suites."""
    project = known.project
    rows = {}
    views.view("runs", lambda body: rows.update({row["id"]: row for row in body["items"]}), project_id=project, size=50)
    for at in which:
        run, sent = known.runs[at], known.sent[at]
        bad, suites, rate = [one for one in sent if one["status"] in BAD], by_suite(sent), rates(sent)
        look = run_facts(known, at)
        for what in look(rows[run]) if run in rows else ():
            views.wrong[f"runs: {what}"] = None
        views.view(f"runs/{run}", look)

        def of_suites(shown, wanted=set(suites)):
            if {suite_of(name) for name in shown} not in (wanted, wanted - {None}):
                yield "names other suites"

        views.view(f"runs/{run}", lambda body: of_suites(body["suite_names"]))

        def timing(body, sent=sent, suites=suites):
            if body["run"]["test_count"] != len(sent) or body["run"]["summed_ms"] != sum(
                one.get("duration_ms", 0) for one in sent
            ):
                yield "the run's tests or time"
            if not split:
                return
            yield from of_suites([item["suite_name"] for item in body["suites"]["items"]], set(suites))
            for item in body["suites"]["items"]:
                mine = suites[suite_of(item["suite_name"])]
                yield from totals_of(item, mine, "{}")
                if item["test_count"] != len(mine) or item["summed_ms"] != sum(
                    one.get("duration_ms", 0) for one in mine
                ):
                    yield "a suite's tests or time"

        views.view(f"runs/{run}/timing", timing)

        def table(body, sent=sent):
            lines = [
                (line["test_name"], line["status"], line["duration_ms"])
                for line in csv.DictReader(io.StringIO(body.lstrip("\ufeff")))
            ]
            if Counter(lines) != Counter(
                (one["test_name"], one["status"], str(one.get("duration_ms", ""))) for one in sent
            ):
                yield "other tests, outcomes or durations"

        views.view(f"runs/{run}/timing.csv", table)
        for path in ("export", "intelligence"):
            views.view(f"runs/{run}/{path}", lambda body, look=look: look(body["run"]))
        if split:
            views.view(
                f"runs/{run}/intelligence",
                lambda body, bad=bad: [
                    f"{row['failed_count']} failed in a suite"
                    for row in body["affected_suites"]
                    if row["failed_count"] != len(by_suite(bad)[suite_of(row["suite"])])
                ],
            )

        def told(text, bad=bad, rate=rate):
            if f"{len(bad)} failing tests" not in text and f"{len(bad)} tests failed" not in text:
                yield "another number of failing tests"
            if not any(f"{one:.1f}%" in text or f"{one:.2f}%" in text or f"{one:.0f}%" in text for one in rate):
                yield "another pass rate"

        views.view(f"runs/{run}/summary", lambda body, told=told: told(body["executive_summary"]))
        views.view(f"agents/runs/{run}/summary", lambda body, told=told: told(body["markdown_report"]))
        views.view(
            "chat/run-summaries",
            lambda body, told=told, run=run: [
                what for row in body if row["test_run_id"] == run for what in told(row["executive_summary"])
            ],
            project_id=project,
        )
        views.view(
            f"release-readiness/{run}",
            lambda body, rate=rate: [] if near(body["pass_rate"], rate) else ["the pass rate"],
        )

        def names(shown, bad=bad):
            if Counter(shown) != Counter(one["test_name"] for one in bad):
                yield f"names {len(shown)} failing tests, {len(bad)} were sent or others"

        views.view(
            f"runs/{run}/attribution", lambda body, names=names: names([row["test_name"] for row in body["items"]])
        )

        kinds = {}
        for one in bad:
            kinds.setdefault(re.sub(r"\d+", "#", one["error_message"]), set()).add(one["test_name"])

        def signatures(body, bad=bad, kinds=kinds):
            """Only the top groups are promised: each must be whole, and none that is left out may be bigger."""
            row = body["items"][0]
            if row["failing_tests"] != len(bad):
                yield f"counts {row['failing_tests']} failing tests, sent {len(bad)}"
            shown = {re.sub(r"\d+", "#", one["label"]): one for one in row["signatures"]}
            if any(
                kind in kinds and (one["count"] != len(kinds[kind]) or not set(one["tests"]) <= kinds[kind])
                for kind, one in shown.items()
            ):
                yield "a signature with other tests"
            if set(shown) <= set(kinds) and min(len(kinds[kind]) for kind in shown) < max(
                (len(kinds[kind]) for kind in set(kinds) - set(shown)), default=0
            ):
                yield "a bigger signature is left out"

        views.view("runs/failure-signatures", signatures, run_id=run)
        views.view(
            f"deep-investigate/{run}/pre-scan",
            lambda body, bad=bad: (
                []
                if body["failing_results"] == len(bad) == sum(one["members"] for one in body["groups"])
                else ["the failing results"]
            ),
        )


def test_every_page_of_a_stored_run_counts_its_results(known):
    """Run page, list row, timing, CSV, exports, summaries, signatures, attribution and readiness of runs 1, 5 (changed by a second batch) and 6."""
    views = Views(known)
    look_at_runs(views, known, (0, 4, 5))
    views.verdict()


def look_at_tests(views, known, which):
    """The test list of a run in small pages, by outcome, by pairs of outcomes and by suite."""

    def label(row):
        return row["test_name"], row["status"], row["duration_ms"], suite_of(row["suite_name"]), row["class_name"]

    for at in which:

        def rows(keep=lambda one: True, sent=known.sent[at]):
            return [
                (
                    one["test_name"],
                    one["status"],
                    one.get("duration_ms"),
                    suite_of(one.get("suite_name")),
                    one.get("class_name"),
                )
                for one in sent
                if keep(one)
            ]

        path = f"runs/{known.runs[at]}/tests"
        views.pages(path, rows(), label, sizes=(5, 23, 100))
        for status in NAMES.values():
            views.pages(path, rows(lambda one, status=status: one["status"] == status), label, status=status)
        views.pages(path, rows(lambda one: one["status"] in BAD), label, sizes=(3,), status=list(BAD))
        for suite in ("Cart", "Pay", "Ship"):
            views.pages(
                path,
                rows(lambda one, suite=suite: one.get("suite_name") == known.suite(suite)),
                label,
                sizes=(4,),
                suite=known.suite(suite),
            )
        views.pages(
            path,
            rows(lambda one: one["status"] == "PASSED" and one.get("suite_name") == known.suite("Pay")),
            label,
            suite=known.suite("Pay"),
            status="PASSED",
        )


def test_the_test_list_of_a_stored_run_pages_and_filters_exactly(known):
    """Small pages, each outcome, pairs of outcomes and each suite of runs 5 and 6, as a viewer; every row as it was sent."""
    views = Views(known, known.viewer)
    look_at_tests(views, known, (4, 5))
    views.verdict()


def test_comparisons_count_what_changed_between_two_runs(known):
    """Runs 1-2, 4-5 (the second batch changed two results) and 5-6: totals, transitions, new, gone and failing tests."""
    views = Views(known)
    for before, after in ((0, 1), (3, 4), (4, 5)):
        old, new = ({one["test_name"]: one["status"] for one in known.sent[at]} for at in (before, after))

        def look(body, old=old, new=new, before=before, after=after):
            yield from run_facts(known, before)(body["left"])
            yield from run_facts(known, after)(body["right"])
            steps = Counter((old.get(name, "absent").lower(), new.get(name, "absent").lower()) for name in old | new)
            if {(one["before"], one["after"]): one["count"] for one in body["transitions"]} != dict(steps):
                yield "the transitions"
            wanted = {
                "delta_total": len(new) - len(old),
                "removed_tests": len(old.keys() - new.keys()),
                "fixed": sum(old.get(name) in BAD and new[name] == "PASSED" for name in new),
                "still_failing": sum(old.get(name) in BAD and new[name] in BAD for name in new),
            }
            wanted |= {
                f"delta_{word}": count([{"status": one} for one in new.values()], *kind)
                - count([{"status": one} for one in old.values()], *kind)
                for word, kind in OF.items()
            }
            yield from (
                f"{name} {body[name]}, should be {value}" for name, value in wanted.items() if body[name] != value
            )
            # A test that is new and fails may be counted as a new failure instead.
            fresh = [new[name] for name in new.keys() - old.keys()]
            if body["new_tests"] not in (len(fresh), sum(one not in BAD for one in fresh)):
                yield f"new_tests {body['new_tests']}, should be {len(fresh)}"
            for one in body["test_deltas"]:
                if (one["left_status"] or None, one["right_status"] or None) != (
                    old.get(one["test_name"]),
                    new.get(one["test_name"]),
                ):
                    yield "the outcomes of a test"

        views.view("runs/compare", look, left=known.runs[before], right=known.runs[after])
    pay = [[one for one in known.sent[at] if one.get("suite_name") == known.suite("Pay")] for at in (4, 5)]
    for path, params in (
        ("runs/compare/latest", {"project_id": known.project}),
        ("runs/compare", {"left": known.runs[4], "right": known.runs[5]}),
    ):
        views.view(
            path,
            lambda body: [
                what for side, sent in zip(("left", "right"), pay, strict=True) for what in totals_of(body[side], sent)
            ],
            suite_name=known.suite("Pay"),
            **params,
        )
    views.view(
        "runs/compare/advisory",
        lambda body: [
            f"{name} {body['denominators'][name]}, sent {wanted}"
            for name, wanted in (("baseline_tests", len(known.sent[3])), ("target_tests", len(known.sent[5])))
            if body["denominators"][name] != wanted
        ],
        left=known.runs[3],
        right=known.runs[5],
    )
    views.verdict()


def six(known):
    return [one for sent in known.sent[:6] for one in sent]


def outcomes(known, name, runs=6):
    """[(run, outcome)] of one test, oldest first."""
    return [(at, one["status"]) for at in range(runs) for one in known.sent[at] if one["test_name"] == name]


def named(results):
    return {one["test_name"] for one in results}


def test_every_suite_view_counts_the_tests_of_that_suite_only(known):
    """Runs mix four suites, one of them the project's default: every suite view gives each only its own tests."""
    views, project = Views(known), known.project
    sent = by_suite(six(known))
    latest = by_suite([one for one in {one["test_name"]: one for one in six(known)}.values()])
    window = {"project_id": project, "days": 30}

    def each(items, name, check):
        """Compare the item of every suite, and the set of suites."""
        if {suite_of(item[name]) for item in items} != set(sent):
            yield "names other suites"
        for item in items:
            mine = sent[suite_of(item[name])]
            yield from (f"{what} of a suite" for what in check(item, mine))

    def unlike(**pairs):
        return [f"{name} {shown}, sent {wanted}" for name, (shown, wanted) in pairs.items() if shown != wanted]

    views.view(
        "suites",
        lambda body: each(
            body["items"],
            "name",
            lambda item, mine: unlike(test_case_count=(item["test_case_count"], len(named(mine)))),
        ),
        project_id=project,
    )

    def managed(item, mine):
        newest = latest[suite_of(item["suite_name"])]
        yield from unlike(
            test_count=(item["test_count"], len(named(mine))),
            total_executions=(item["total_executions"], len(mine)),
            run_count=(item["run_count"], 6),
            passed_count=(item["passed_count"], count(newest, "PASSED")),
        )
        yield from (
            f"total_{word} {item['total_' + word]}, sent {count(mine, *kind)}"
            for word, kind in OF.items()
            if item["total_" + word] != count(mine, *kind)
        )
        if item["failed_count"] not in (count(newest, "FAILED"), count(newest, *BAD)):
            yield "the failed tests"

    views.view("test-management/suites", lambda body: each(body, "suite_name", managed), project_id=project)

    def coverage(item, mine):
        yield from unlike(
            unique_tests=(item["unique_tests"], len(named(mine))),
            passed=(item["passed"], count(mine, "PASSED")),
            skipped=(item["skipped"], count(mine, "SKIPPED")),
        )
        if item["failed"] not in (count(mine, "FAILED"), count(mine, *BAD)):
            yield "the failed tests"
        if not near(item["pass_rate"], rates(mine)):
            yield "the pass rate"

    views.view("analytics/coverage", lambda body: each(body["suites"], "suite_name", coverage), **window)

    def tree(item, mine):
        yield from unlike(value=(item["value"], len(named(mine))), executions=(item["stats"]["executions"], len(mine)))
        if not near(item["measure"], rates(mine)):
            yield "the pass rate"

    views.view(
        "analytics/coverage-map",
        lambda body: each([one for one in body["nodes"] if one["parent_id"] == "all"], "label", tree),
        depth=1,
        **window,
    )

    def cells(body):
        rows = {}
        for cell in body["cells"]:
            kept = rows.setdefault(body["y_labels"][cell["y"]], Counter())
            kept.update(cell["counts"])
            kept["n"] += cell["n"]
        yield from each(
            [{"name": name, **kept} for name, kept in rows.items()],
            "name",
            lambda item, mine: [*totals_of(item, mine, "{}"), *unlike(n=(item["n"], len(mine)))],
        )

    for kind in ("suite_day", "suite_environment", "suite_release"):
        views.view(
            "analytics/heatmap",
            lambda body, kind=kind: [f"{kind}: {what}" for what in cells(body)],
            kind=kind,
            **window,
        )

    def environments(body):
        for cell in body["cells"]:
            where, suite = body["x_labels"][cell["x"]], suite_of(body["y_labels"][cell["y"]])
            mine = [
                one
                for at in range(6)
                if known.facts[at]["environment"] == where
                for one in known.sent[at]
                if suite_of(one.get("suite_name")) == suite
            ]
            if cell["n"] != len(mine):
                yield f"{cell['n']} results of a suite in one environment, sent {len(mine)}"

    views.view("analytics/heatmap", environments, kind="suite_environment", **window)
    views.view(
        "analytics/chart-data",
        lambda body: each(
            [
                {"name": body["x_labels"].get(point["x"], point["x"]), "y": point["y"]}
                for point in body["series"][0]["points"]
            ],
            "name",
            lambda item, mine: unlike(executions=(item["y"], len(mine))),
        ),
        group_by="suite",
        metric="executions",
        **window,
    )
    views.view(
        "analytics/execution-metrics",
        lambda body: each(
            body["suites"]["items"], "suite_name", lambda item, mine: unlike(runs=(item["current"]["runs"], 6))
        ),
        **window,
    )
    views.view(
        "analytics/execution-metrics.csv",
        lambda body: each(
            list(csv.DictReader(io.StringIO(body.lstrip("\ufeff")))),
            "suite_name",
            lambda item, mine: unlike(runs=(item["runs"], "6")),
        ),
        **window,
    )
    views.view(
        "reports/summary",
        lambda body: each(
            body["suites"], "suite_name", lambda item, mine: totals_of(item, latest[suite_of(item["suite_name"])], "{}")
        ),
        project_id=project,
        mode="window",
    )
    for word in ("Pay", "Ship"):
        suite = known.suite(word)
        mine = sent[suite.lower()]

        def detail(body, mine=mine):
            shown = body["summary"]
            yield from unlike(
                unique_tests=(shown["unique_tests"], len(named(mine))),
                total_executions=(shown["total_executions"], len(mine)),
                passed=(shown["passed"], count(mine, "PASSED")),
                skipped=(shown["skipped"], count(mine, "SKIPPED")),
                names=({one["test_name"] for one in body["test_cases"]} == named(mine), True),
            )

        views.view("analytics/suite-detail", detail, suite_name=suite, **window)

        def trend(body, mine=mine):
            points = Counter()
            for point in body["points"]:
                points.update({name: value for name, value in point.items() if isinstance(value, int)})
            yield from unlike(run_count=(points["run_count"], 6), total_tests=(points["total_tests"], len(mine)))
            yield from (
                f"{word}_count"
                for word, kind in OF.items()
                if points[word + "_count"] not in (count(mine, *kind), count(mine, *BAD) if word == "failed" else None)
            )

        views.view(f"test-management/suites/{suite}/trend", trend, **window)
        views.view(
            f"test-management/suites/{suite}/membership",
            lambda body, mine=mine: unlike(
                names=(
                    named(mine) - {f"ship check 2 {known.mark}"} <= {one["test_name"] for one in body} <= named(mine),
                    True,
                )
            ),
            project_id=project,
        )
        views.view(
            "analytics/execution/suite-history",
            lambda body: unlike(total=(body["total"], 6), points=(len(body["points"]), 6)),
            suite_name=suite,
            **window,
        )
        # Not for "Cart", the main suite of the runs: its list holds the tests of all suites (issue 1123).
        views.pages(
            f"test-management/suites/{suite}/cases",
            sorted(named(mine)),
            lambda row: row["test_name"],
            sizes=(2, 50),
            project_id=project,
        )
    ids = {}
    views.view(
        "suites",
        lambda body: ids.update({suite_of(item["name"]): item["id"] for item in body["items"]}),
        project_id=project,
    )
    for suite, key in ids.items():
        views.pages(f"suites/{key}/test-cases", sorted(named(sent[suite])), lambda row: row["test_name"], sizes=(4,))
    gone = {"Cart": {f"cart check 8 {known.mark}"}, "Ship": {f"ship check 2 {known.mark}"}, "Pay": set()}
    for word, wanted in gone.items():
        views.view(
            f"test-management/suites/{known.suite(word)}/deleted",
            lambda body, wanted=wanted: unlike(gone=({one["test_name"] for one in body} == wanted, True)),
            project_id=project,
        )
    views.verdict()


def test_test_histories_and_failure_views_agree_with_the_results(known):
    """History of six tests, most failing, failure groups, flaky tests, the scatter, the test-by-run map and charts by test, status, branch and environment."""
    views, project = Views(known), known.project
    window = {"project_id": project, "days": 30}
    every = six(known)
    fails = Counter(one["test_name"] for one in every if one["status"] in BAD)
    hard = Counter(one["test_name"] for one in every if one["status"] == "FAILED")
    last = {
        row["test_name"]: row["id"] for row in known.lead.get(f"runs/{known.runs[5]}/tests", size=100).json()["items"]
    }
    spent = {(at, one["test_name"]): one["duration_ms"] for at in range(6) for one in known.sent[at]}
    for name in (
        f"cart check 3 {known.mark}",
        f"cart check 4 {known.mark}",
        f"cart check 7 {known.mark}",
        f"pay check 3 {known.mark}",
        f"pay check 6 {known.mark}",
        f"lone check 3 {known.mark}",
    ):
        wanted = [
            (known.facts[at]["build_number"], status, spent[at, name]) for at, status in reversed(outcomes(known, name))
        ]

        def history(body, wanted=wanted):
            if [(row["build_number"], row["status"], row["duration_ms"]) for row in body["history"]] != wanted:
                yield "another history"
            if (body["flakiness"]["total_runs"], body["flakiness"]["passed"]) != (
                len(wanted),
                sum(one[1] == "PASSED" for one in wanted),
            ):
                yield "the flakiness counts"

        views.view(f"runs/{known.runs[5]}/tests/{last[name]}/history", history)

    prints = {}
    views.view(
        "canonical-test-cases",
        lambda body: prints.update({row["test_name"]: row for row in body["items"]}),
        project_id=project,
        size=100,
    )
    for word in ("cart check 3", "cart check 4", "pay check 3", "ship check 2"):
        name = f"{word} {known.mark}"
        wanted = [
            (known.facts[at]["build_number"], status, spent[at, name], known.facts[at]["environment"])
            for at, status in reversed(outcomes(known, name))
        ]
        views.view(
            f"canonical-test-cases/{prints[name]['id']}/runs",
            lambda body, wanted=wanted: (
                []
                if [
                    (row["build_number"], row["status"], row["duration_ms"], row["environment"])
                    for row in body["items"]
                ]
                == wanted
                else ["other results of a test"]
            ),
        )
    views.view(
        f"runs/{known.runs[5]}/bisect",
        lambda body: (
            []
            if [body[side]["build_number"] for side in ("good", "bad")]
            == [known.facts[at]["build_number"] for at in (1, 3)]
            else ["another last pass or first failure"]
        ),
        fingerprint=prints[f"cart check 4 {known.mark}"]["test_fingerprint"],
    )
    for bucket, keep in (
        ({"bucket_suite": known.suite("Pay").lower()}, lambda one: one.get("suite_name") == known.suite("Pay")),
        ({"bucket_status": "broken"}, lambda one: one["status"] == "BROKEN"),
    ):
        views.pages(
            "analytics/chart-data/rows",
            [(one["test_name"], one["status"].lower(), one["duration_ms"]) for one in every if keep(one)],
            lambda row: (row["test_name"], row["status"], row["duration_ms"]),
            sizes=(7,),
            group_by=next(iter(bucket)).removeprefix("bucket_"),
            metric="executions",
            **bucket,
            **window,
        )

    def top(body):
        shown = {row["test_name"]: row["fail_count"] for row in body["items"]}
        if shown not in (dict(fails), dict(hard)):
            yield f"{len(shown)} failing tests or their counts"
        for row in body["items"]:
            newest = [
                [
                    known.facts[at]["build_number"]
                    for at, status in outcomes(known, row["test_name"])
                    if status in kinds
                ][-1:]
                for kinds in (BAD, ("FAILED",))
            ]
            if [row["last_failed_build"]] not in newest:
                yield "the last failed build"

    views.view("analytics/top-failing", top, limit=50, **window)

    def groups(body):
        grouped = sum(
            one["failure_count"] for one in [*body["groups"], body["singletons"], body["omitted"], body["no_message"]]
        )
        if (body["total_failures"], grouped) != (sum(fails.values()),) * 2:
            yield f"{body['total_failures']} failures, {grouped} in groups, sent {sum(fails.values())}"
        for group in body["groups"]:
            for one in group["top_tests"]:
                if one["count"] not in (hard[one["name"]], fails[one["name"]], fails[one["name"]] - hard[one["name"]]):
                    yield "the failures of a test"

    views.view("analytics/failure-groups", groups, **window)

    def flaky(body, rows="items", total="total_runs", bad="fail_count"):
        for row in body[rows]:
            mine = [status for _, status in outcomes(known, row["test_name"])]
            if row[total] not in (len(mine), sum(one != "SKIPPED" for one in mine)) or row[bad] not in (
                sum(one in BAD for one in mine),
                mine.count("FAILED"),
            ):
                yield "the runs or failures of a flaky test"
        if not {f"cart check 3 {known.mark}", f"pay check 2 {known.mark}"} <= {row["test_name"] for row in body[rows]}:
            yield "a test that failed every second time is missing"

    views.view("analytics/flaky-tests", flaky, limit=100, **window)
    views.view(
        f"projects/{project}/flaky-coach", lambda body: flaky(body, "entries", "total_runs", "failed_runs"), days=30
    )

    def scatter(body):
        for point in body["points"]:
            mine = [status for _, status in outcomes(known, point["label"])]
            judged = [one for one in mine if one != "SKIPPED"]
            if point["size"] not in (len(mine), len(judged)) or not near(
                point["y"], [100 * sum(one in BAD for one in mine) / base for base in (len(mine), len(judged) or 1)]
            ):
                yield "the executions or failure rate of a test"

    views.view("analytics/test-scatter", scatter, **window)

    def by_run(body):
        for cell in body["cells"]:
            build, name = body["x_labels"][cell["x"]], body["y_labels"][cell["y"]]
            at = [facts["build_number"] for facts in known.facts].index(build)
            mine = dict(outcomes(known, name)).get(at)
            if at < 6 and (cell["value"] or "none").upper() != (mine or "none").upper() and (mine or cell["n"]):
                yield f"a test that ended {mine} is shown as {cell['value']}"

    views.view("analytics/heatmap", by_run, kind="test_run", **window)

    def points(wanted):
        def look(body):
            shown = {
                str((body.get("x_labels") or {}).get(point["x"], point["x"])).lower(): point["y"]
                for point in body["series"][0]["points"]
                if point["y"]
            }
            if shown != {name.lower(): value for name, value in wanted.items() if value}:
                yield f"other numbers by {body['dimensions'][0]}"

        return look

    views.view(
        "analytics/chart-data",
        points(Counter(one["status"] for one in every)),
        group_by="status",
        metric="executions",
        **window,
    )
    for field in ("branch", "environment"):
        amounts = Counter()
        for at in range(6):
            amounts[known.facts[at][field]] += len(known.sent[at])
        views.view("analytics/chart-data", points(amounts), group_by=field, metric="executions", **window)
    views.view("analytics/chart-data", points(fails), group_by="test", metric="failures", top_n=50, **window)
    views.view(
        "analytics/failure-categories",
        lambda body: [] if sum(row["count"] for row in body["items"]) == sum(fails.values()) else ["the failures"],
        **window,
    )
    views.pages(
        "canonical-test-cases", sorted(named(every)), lambda row: row["test_name"], sizes=(3, 100), project_id=project
    )
    views.verdict()


def test_dashboards_and_reports_add_up_to_the_results(known):
    """Home, trends, coverage, summary report, digest, releases, export estimate and the scope that every analytics answer states."""
    views, project = Views(known), known.project
    every, live = six(known), known.sent[6]
    window = {"project_id": project, "days": 30}
    latest = [one for one in {one["test_name"]: one for one in every}.values()]
    judged = rates(every)
    means = [sum(one) / 6 for one in zip(*(rates(sent) for sent in known.sent[:6]), strict=True)]
    views.view(
        "metrics/summary",
        lambda body: [
            what
            for what, good in (
                ("the executions", body["total_executions_7d"]["value"] == len(every)),
                ("the pass rate", near(body["avg_pass_rate_7d"]["value"], judged)),
                (
                    "the new failures",
                    body["new_failures_24h"]["value"]
                    in (
                        count(every, *BAD),
                        count(every, "FAILED"),
                        len({one["test_name"] for one in every if one["status"] in BAD}),
                    ),
                ),
            )
            if not good
        ],
        project_id=project,
    )

    def trends(body):
        shown = Counter()
        for row in body["data"]:
            shown.update({name: value for name, value in row.items() if isinstance(value, int)})
        yield from totals_of(shown, every, "{}")
        if len(body["data"]) == 1 and not near(body["data"][0]["pass_rate"], judged):
            yield "the pass rate"

    views.view("metrics/trends", trends, project_id=project, days=7)
    views.view(
        "analytics/trend-summary",
        lambda body: [
            *totals_of(body["executions"], every, "{}"),
            *([] if near(body["pass_rate"], judged) else ["the pass rate"]),
        ],
        project_id=project,
    )

    def coverage(body):
        shown = body["summary"]
        if (shown["unique_tests"], shown["suite_count"], shown["total_executions"]) != (
            len(named(every)),
            4,
            len(every),
        ) or not near(shown["avg_pass_rate"], judged):
            yield "the summary"

    views.view("analytics/coverage", coverage, **window)

    def report(body):
        shown = dict(body["totals"])
        shown["total"] = shown["total_test_cases"]
        yield from totals_of(shown, latest, "{}")
        if not near(shown["pass_rate_pct"], rates(latest)):
            yield "the pass rate"
        if body["run_count"] not in (6, 7):
            yield f"{body['run_count']} runs"
        fails = Counter(one["test_name"] for one in every if one["status"] in BAD)
        if any(row["failures"] != fails[row["test_name"]] for row in body["top_failing_tests"]):
            yield "the failures of a test"

    views.view("reports/summary", report, project_id=project, mode="window")
    views.view(
        "digests/preview",
        lambda body: (
            []
            if body["total_runs"] in (6, 7) and near(body["avg_pass_rate"], [*judged, *means])
            else ["the runs or the pass rate"]
        ),
        project_id=project,
        period="weekly",
    )
    views.view(
        "releases",
        lambda body: (
            [] if sum(row["test_run_count"] for row in body["items"]) in (6, 7) else ["the runs of the releases"]
        ),
        project_id=project,
    )
    views.view(
        f"projects/{project}/export-estimate",
        lambda body: (
            []
            if (body["runs"], body["test_cases"]) in ((6, len(every)), (7, len(every)), (7, len(every) + len(live)))
            else ["the runs or tests"]
        ),
        include_history=True,
    )
    views.view(
        "search/entity-counts",
        lambda body: (
            []
            if body["test_case"] in (len(every), len(every) + len(live), len(named(every)))
            and body["test_run"] in (6, 7)
            and body["suite"] == 4
            else ["the counts"]
        ),
        project_id=project,
    )

    def scope(body):
        shown = body["meta"]["totals"]
        if shown["total_runs"] not in (6, 7) or shown["total_executions"] not in (len(every), len(every) + len(live)):
            yield f"states {shown['total_runs']} runs and {shown['total_executions']} results"

    for path in (
        "analytics/coverage",
        "analytics/failure-categories",
        "analytics/flaky-tests",
        "analytics/top-failing",
        "analytics/time-to-fix",
        "analytics/trend-summary",
        "metrics/summary",
        "quarantine/stats",
        "value-metrics",
    ):
        views.view(path, scope, project_id=project)
    views.verdict()


def test_searches_page_through_every_match_once(known):
    """The two searches for a word of the project's tests, in small pages and by outcome."""
    views, project = Views(known), known.project
    wanted = sorted(named(six(known)) & {f"pay check {at} {known.mark}" for at in range(1, 8)})
    for path, label in (("search", "test_name"), ("search/global", "title")):
        extra = {"search_type": "keyword"} if path == "search" else {"entity_types": "test_case"}
        found, page = [], 1
        while page < 30:
            body = views.view(
                path, lambda body: body["items"] and None, q="pay check", project_id=project, page=page, size=3, **extra
            )
            if not body or not body.get("items"):
                break
            found += [(row.get(label), row.get("test_case_id") or row.get("entity_id")) for row in body["items"]]
            page += 1
        if not set(wanted) <= {name for name, _ in found}:
            views.wrong[
                f"{path}: small pages miss {len(set(wanted) - {name for name, _ in found})} of {len(wanted)} tests"
            ] = None
        if len({key for _, key in found}) != len(found):
            views.wrong[f"{path}: small pages repeat an item"] = None
        if body and body.get("total") not in (len(found), None):
            views.wrong[f"{path}: total {body['total']} of {len(found)}"] = None
    views.verdict()


def test_a_streaming_run_is_listed_and_counted_completely(known):
    """The live run after three batches: live views, its test list in small pages and with every filter, as a viewer.

    Left out: the totals on runs, runs/{run_id} and reports/summary, which stay 0 while a run streams (issue 1136)."""
    views, run, sent = Views(known, known.viewer), known.runs[6], known.sent[6]
    look_at_tests(views, known, (6,))

    def live(shown):
        yield from totals_of(shown, sent, "{}")
        if not near(shown["pass_rate"], rates(sent)):
            yield "the pass rate"
        if shown["build_number"] != known.facts[6]["build_number"]:
            yield "the build"

    mine = lambda rows: [row for row in rows if row["run_id"] == run]  # noqa: E731
    views.view(
        "stream/active",
        lambda body: live(mine(body["sessions"])[0]) if mine(body["sessions"]) else ["the run is missing"],
        project_id=known.project,
    )
    views.view(
        "agents/active-runs",
        lambda body: live(mine(body["active_runs"])[0]) if mine(body["active_runs"]) else ["the run is missing"],
        project_id=known.project,
    )
    views.view(f"agents/active-runs/{run}", live)
    opener = Views(known)
    opener.view(
        f"stream/sessions/{known.live['session_id']}",
        lambda body: [
            *live(body["live_stats"]),
            *([] if body["events_received"] == len(sent) else ["the events received"]),
        ],
    )
    views.wrong |= opener.wrong
    views.view(
        f"runs/{run}",
        lambda body: [
            what
            for what, good in (
                ("the status", body["status"] == "IN_PROGRESS"),
                ("the branch", body["branch"] == "main"),
            )
            if not good
        ],
    )
    views.verdict()


@pytest.fixture(scope="module")
def ended(cast):
    """A project with one live run, of three batches and one result without its optional fields, that is finished."""
    made = Known(cast)
    made.runs, made.sent, made.facts = [None] * 6, [[]] * 6, [{}] * 6
    made.start_live()
    made.finish_live()
    made.runs = [part(9)] * 6 + made.runs[6:]
    return made


def test_a_finished_live_run_reads_like_a_stored_one(ended):
    """Run page, list row, timing, exports, summaries, signatures, test list and the totals of the project.

    Left out: how its tests divide over suites on runs/{run_id}/timing, runs/{run_id}/intelligence, analytics/*, reports/summary
    and test-management/suites*, where all of them are counted under the run's first suite, and that a test reported live is
    not the same test as in a batch (issue 1119)."""
    views, sent, project = Views(ended), ended.sent[6], ended.project
    look_at_runs(views, ended, (6,), split=False)
    look_at_tests(views, ended, (6,))
    judged = rates(sent)
    views.view(
        "runs/branches",
        lambda body: (
            [] if [(row["branch"], row["runs"]) for row in body["items"]] == [("main", 1)] else ["other branches"]
        ),
        project_id=project,
    )
    views.view(
        "analytics/trend-summary",
        lambda body: [
            *totals_of(body["executions"], sent, "{}"),
            *([] if near(body["pass_rate"], judged) else ["the pass rate"]),
        ],
        project_id=project,
    )
    views.view("metrics/trends", lambda body: totals_of(body["data"][-1], sent, "{}"), project_id=project, days=7)
    views.view(
        "metrics/summary",
        lambda body: (
            []
            if body["total_executions_7d"]["value"] == len(sent) and near(body["avg_pass_rate_7d"]["value"], judged)
            else ["the results or the pass rate"]
        ),
        project_id=project,
    )
    views.view(
        "analytics/coverage",
        lambda body: (
            []
            if body["summary"]["total_executions"] == len(sent) == body["summary"]["unique_tests"]
            else ["the results or tests"]
        ),
        project_id=project,
        days=30,
    )
    views.view(
        "reports/summary",
        lambda body: totals_of(body["totals"] | {"total": body["totals"]["total_test_cases"]}, sent, "{}"),
        project_id=project,
        mode="window",
    )
    views.view(
        "stream/active",
        lambda body: [
            what for row in body["sessions"] if row["run_id"] == ended.runs[6] for what in totals_of(row, sent, "{}")
        ],
        project_id=project,
    )
    views.verdict()


def test_no_route_contradicts_the_results_under_a_known_name(known):
    """Every GET route that names results today and every new one: whatever names a stored run or one of its tests beside totals or an outcome must agree."""
    facts = {run: at for at, run in enumerate(known.runs[:6])}
    sent = {
        (run, one["test_name"], suite_of(one.get("suite_name"))): one["status"]
        for run, results in zip(known.runs, known.sent, strict=True)
        for one in results
    }
    reader, tests = Reader(), known.lead.get(f"runs/{known.runs[5]}/tests", size=100).json()["items"]
    for name, value in {
        "project_id": known.project,
        "suite_name": known.suite("Pay"),
        "suite": known.suite("Pay"),
        "q": known.mark,
        "days": 30,
        "from": TODAY,
        "to": TODAY,
        "period": "weekly",
        "left": known.runs[4],
        "right": known.runs[5],
        "size": 100,
    }.items():
        reader.learn(name, value)
    bad = next(row for row in tests if row["status"] == "FAILED")
    context = {"run_id": known.runs[5], "test_run_id": known.runs[5], "test_id": bad["id"], "test_case_id": bad["id"]}
    wrong = {}
    answers = read_all(
        {"a member": known.lead.http},
        reader.jobs(
            [context],
            lambda route: naming(route) and not route["path"].endswith(("/pdf", "/word", "/xlsx", "/excel", "/stream")),
        ),
    )
    enough(answers)
    for _, answer in answers:
        route = answer.route.removeprefix("/api/v1/")
        if answer.status != 200:
            continue
        for one in objects(answer.json):
            run = next((one[name] for name in ("run_id", "test_run_id", "id") if one.get(name) in facts), None)
            if run and "total_tests" in one and "passed_tests" in one:
                whole = known.sent[facts[run]]
                # Asked for a suite, a comparison may count that suite only.
                if any(totals_of(one, [two for two in whole if two.get("suite_name") == known.suite("Pay")])):
                    for what in totals_of(one, whole):
                        wrong[f"{route}: {what}"] = None
            if "test_name" in one and "suite_name" in one and one.get("status") in NAMES.values():
                key = (one.get("test_run_id") or one.get("run_id"), one["test_name"], suite_of(one["suite_name"]))
                if key in sent and sent[key] != one["status"]:
                    wrong[f"{route}: the outcome of a test"] = None
    assert not wrong, "; ".join(list(wrong)[:10])


def objects(value):
    """Every object inside an answer."""
    if isinstance(value, dict):
        yield value
        for one in value.values():
            yield from objects(one)
    elif isinstance(value, list):
        for one in value:
            yield from objects(one)
