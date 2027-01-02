"""Every supported format gives the tests, outcomes and times its report holds."""

import json
import uuid
import xml.etree.ElementTree as ET

from reports_support import (
    FORMATS,
    JSON,
    JUNIT,
    ZIP,
    accept,
    allure_result,
    bytes_of,
    case,
    clock,
    count,
    cucumber,
    cypress,
    details,
    finish,
    junit,
    listed_tests,
    mark,
    ng_report,
    nunit,
    playwright,
    playwright_attempt,
    post_file,
    pytest_json,
    read,
    robot,
    run_of,
    same_moment,
    store_file,
    totals,
    trx,
    xunit,
    zipped,
)


def reported(name):
    """The name as the report has it: a browser may be added, a class may be put in front."""
    name = name.removesuffix(" [chromium]")
    return name.rsplit(".", 1)[-1] if name.startswith("Acme.") else name


def test_every_format_keeps_its_names_and_outcomes(lead, project):
    outcomes = {
        "adds": "passed",
        "removes": "failed",
        "waits": "skipped",
        "größe_日本": "passed",
        "pays": "failed",
        "ships": "passed",
        "lists": "passed",
    }

    def cases(tag):
        """The same ten tests, under names of their own for each upload."""
        return [
            case(
                f"{name}_{tag}",
                outcome,
                suite="Cart" if number % 2 else "Stock",
                cls="C1" if number % 3 else "C2",
                ms=100 * (number + 1),
                message=f"wanted {number}",
                trace="first line\nsecond line",
            )
            for number, (name, outcome) in enumerate(outcomes.items())
        ]

    sent = {}
    for form, (build, kind) in FORMATS.items():
        for named in (form, "auto"):
            tag = mark()
            response = post_file(lead, project, f"{form} as {named}", build(cases(tag)), named, kind)
            sent[form, named] = tag, accept(response, f"A {form} report sent as {named}")
    for form in ("robot", "pytest"):
        tag = mark()
        raw = zipped({"out/" + FORMATS[form][1][0]: FORMATS[form][0](cases(tag))})
        sent[form, "a zip"] = (
            tag,
            accept(post_file(lead, project, f"{form} zipped", raw, "auto", ZIP), f"A zipped {form} report"),
        )
    wanted = sorted((name, outcome.upper()) for name, outcome in outcomes.items())
    stored = {}
    for (form, named), (tag, receipt) in sent.items():
        what = f"a {form} report sent as {named}"
        run = finish(lead, receipt, what)
        rows, total = listed_tests(lead, run)
        assert total == len(outcomes), f"The run of {what} counts {total} of {len(outcomes)} tests"
        rows = sorted(
            (
                reported(row["test_name"]).replace("_" + tag, ""),
                row["status"],
                row["suite_name"] or "",
                row["class_name"] or "",
                row["duration_ms"],
            )
            for row in rows
        )
        assert [row[0] for row in rows] == [name for name, _ in wanted], f"The names of {what} are not the report's"
        assert [row[:2] for row in rows] == wanted, f"The outcomes of {what} are not the report's"
        page = run_of(lead, run)
        assert totals(page) == count(outcomes.values()), f"The totals of {what} are not the report's"
        assert page["status"] == "FAILED", f"The run of {what} with failures has the status {page['status']}"
        stored[form, named] = rows
    for (form, named), rows in stored.items():
        assert rows == stored[form, form], f"A {form} report is stored differently when sent as {named}"


def test_a_zip_of_several_reports_is_one_run(lead, project):
    parts = [
        [case("a", "failed", message="m"), case("b")],
        [case("c", "skipped"), case("d")],
        [case("a", cls="Other"), case("e", "failed", message="m")],
    ]
    names = ("one.xml", "deep/er/two.xml", "deep/one.xml")
    raw = zipped({name: junit(part) for name, part in zip(names, parts, strict=True)})
    for named in ("junit", "auto"):
        run = store_file(lead, project, f"zip as {named}", raw, named, ZIP, what="A zip of three reports")
        shown = sorted((row["class_name"], row["test_name"], row["status"]) for row in listed_tests(lead, run)[0])
        wanted = sorted((one["cls"], one["name"], one["outcome"].upper()) for part in parts for one in part)
        assert shown == wanted, f"A zip of three reports sent as {named} does not give all their tests in one run"
        assert totals(run_of(lead, run))["total"] == len(wanted), "The run of a zip miscounts its tests"


def test_a_retried_playwright_test_is_one_result(lead, project):
    attempts = {
        "retried twice": [
            playwright_attempt("failed", 900, 0, 1, "first", "t"),
            playwright_attempt("failed", 800, 1, 2, "second", "t", 2000),
            playwright_attempt("passed", 700, 2, 3, start=5000),
        ],
        "never passed": [
            playwright_attempt("failed", 900, 0, 4, "first", "t"),
            playwright_attempt("failed", 650, 1, 5, "last", "t", 3000),
        ],
    }
    cases = [case("retried twice"), case("never passed", "failed"), case("steady", ms=300)]
    run = store_file(lead, project, "retries", playwright(cases, attempts), "playwright", JSON)
    rows, total = listed_tests(lead, run)
    names = sorted(reported(row["test_name"]) for row in rows)
    assert names == sorted(one["name"] for one in cases), "A retried test is not exactly one result"
    assert total == run_of(lead, run)["total_tests"] == 3, "Retries are counted as tests"
    stored = {reported(name): body for name, body in details(lead, run).items()}
    assert stored["never passed"]["status"] == "FAILED", "A test that failed every attempt is not failed"
    for name, start, end, worker in (
        ("retried twice", 5000, 5700, "3"),
        ("never passed", 3000, 3650, "5"),
        ("steady", 0, 300, "0"),
    ):
        body = stored[name]
        assert same_moment(body["started_at"], clock(start)), f"The {name} test does not start with its final attempt"
        assert same_moment(body["finished_at"], clock(end)), f"The {name} test does not finish with its final attempt"
        assert body["worker_id"] == worker, f"The {name} test does not name its final attempt's worker"
        assert body["timing_source"] == "derived", f"The {name} test's computed finish is not marked derived"


def pair(form):
    """A passed and a failed test, named after the format so that no two runs share a test."""
    return [case(f"one_{form}", ms=1000), case(f"two_{form}", "failed", ms=2000, message="m")]


def ng_with_methods():
    """Two tests of one class, each with its own before and after method, one after the other."""
    root = ET.fromstring(ng_report(pair("testng")))
    holder = root.find(".//class")
    one, two = holder

    def method(name, ms):
        return ET.Element(
            "test-method",
            {"name": name, "signature": name + "()", "duration-ms": str(ms), "status": "PASS", "is-config": "true"},
        )

    holder[:] = [
        method("beforeOne", 40),
        one,
        method("afterOne", 50),
        method("beforeTwo", 60),
        two,
        method("afterTwo", 70),
    ]
    moment = 0
    for row in holder:
        row.set("started-at", clock(moment) + "Z")
        moment += int(row.get("duration-ms"))
        row.set("finished-at", clock(moment) + "Z")
    return bytes_of(root)


def allure_with_fixtures():
    results = [allure_result(one) for one in pair("allure")]
    start = results[0]["start"]
    box = {
        "uuid": str(uuid.uuid4()),
        "children": [results[0]["uuid"]],
        "befores": [{"name": "open", "status": "passed", "start": start - 40, "stop": start}],
        "afters": [{"name": "close", "status": "passed", "start": start + 1000, "stop": start + 1050}],
    }
    files = {f"{one['uuid']}-result.json": json.dumps(one) for one in results}
    return zipped(files | {f"{box['uuid']}-container.json": json.dumps(box)})


def test_each_format_brings_the_times_it_carries(lead, project):
    span = {"one": (0, 1000), "two": (0, 2000)}
    unknown = {"one": None, "two": None}
    # A standard TestNG report does not say of its set-up methods whether they ran before or after a test.
    # form: (raw, kind, start and finish, setup and teardown, source)
    reports = {
        "testng": (ng_with_methods(), JUNIT, {"one": (40, 1040), "two": (1150, 3150)}, unknown, "report"),
        "nunit": (nunit(pair("nunit")), JUNIT, span, unknown, "report"),
        "trx": (trx(pair("trx")), JUNIT, span, unknown, "report"),
        "xunit": (xunit(pair("xunit")), JUNIT, unknown, unknown, None),
        "pytest": (pytest_json(pair("pytest")), JSON, unknown, {"one": (250, 500), "two": (250, 500)}, None),
        "cypress": (cypress(pair("cypress")), JSON, unknown, unknown, None),
        "allure": (allure_with_fixtures(), ZIP, span, {"one": (40, 50), "two": None}, None),
        "robot": (robot(pair("robot")), JUNIT, span, unknown, "report"),
        "robot 7": (robot(pair("robot7"), modern=True), JUNIT, span, unknown, "derived"),
        "cucumber": (
            cucumber(pair("cucumber")),
            JSON,
            {"one": (0, 1750), "two": (0, 2750)},
            {"one": (250, 500), "two": (250, 500)},
            "derived",
        ),
    }
    sent = {
        form: accept(post_file(lead, project, form, raw, form.split()[0], kind), f"A {form} report")
        for form, (raw, kind, *_) in reports.items()
    }
    runs = {form: finish(lead, receipt, f"A {form} report") for form, receipt in sent.items()}
    for form, (_, _, spans, phases, source) in reports.items():
        stored = {reported(name).split("_")[0]: body for name, body in details(lead, runs[form]).items()}
        assert set(stored) == {"one", "two"}, f"A {form} report's set-up methods are counted as tests"
        assert run_of(lead, runs[form])["total_tests"] == 2, f"The run of a {form} report miscounts its tests"
        for name, body in stored.items():
            if spans[name]:
                start, end = spans[name]
                assert same_moment(body["started_at"], clock(start)), (
                    f"A {form} test does not start when its report says"
                )
                assert same_moment(body["finished_at"], clock(end)), (
                    f"A {form} test does not finish when its report says"
                )
                assert source is None or body["timing_source"] == source, (
                    f"The times of a {form} test are not marked {source}"
                )
            else:
                assert body["started_at"] is None and body["finished_at"] is None, (
                    f"A {form} test invents a start or finish"
                )
            shown = body["setup_ms"], body["teardown_ms"]
            assert shown == (phases[name] or (None, None)), (
                f"A {form} test has another setup or teardown time than its report"
            )
            assert body["worker_id"] is None, f"A {form} test names a worker its report does not"
            zoned = body["extensions"].get("timing_tz") == "assumed_utc"
            assert zoned == form.startswith("robot"), f"The assumed time zone of a {form} test is flagged wrongly"
    calls = details(lead, runs["pytest"])
    assert (calls["one_pytest"]["call_ms"], calls["two_pytest"]["call_ms"]) == (1000, 2000), (
        "A pytest test's call time is not its report's"
    )
    for form in ("cypress", "xunit"):
        timing = read(lead, f"runs/{runs[form]}/timing", "The timing view")["run"]
        assert same_moment(timing["exec_started_at"], clock()), f"A {form} run does not keep its report's start"
        assert same_moment(timing["exec_finished_at"], clock(9000)), f"A {form} run does not keep its report's end"
    collections = read(lead, f"runs/{runs['xunit']}/timing", "The timing view")["suites"]["items"]
    assert [item["wall_ms"] for item in collections] == [4500], "An xUnit collection does not keep its time"


def test_allure_details_read_back(lead, project):
    def step(name, status="passed", *steps):
        return {
            "name": name,
            "status": status,
            "stage": "finished",
            "steps": list(steps),
            "attachments": [],
            "parameters": [],
            "start": 1,
            "stop": 2,
        }

    tree = [
        step("opens the cart"),
        step("pays é", "failed", step("enters the card"), step("confirms", "failed", step("waits", "broken"))),
        step("logs out", "skipped"),
    ]
    one = allure_result(
        case("pays", "failed", message="m"),
        steps=tree,
        links=[
            {"name": "SHOP-7", "url": "https://issues.example.test/SHOP-7", "type": "issue"},
            {"name": "docs", "url": "https://docs.example.test/pay?x=1", "type": "link"},
        ],
    )
    one["labels"] += [{"name": "severity", "value": "critical"}, {"name": "owner-team", "value": "größe"}]
    run = store_file(lead, project, "steps", zipped({one["uuid"] + "-result.json": json.dumps(one)}), "allure", ZIP)
    row = listed_tests(lead, run)[0][0]
    body = read(lead, f"runs/{run}/tests/{row['id']}/rich-detail", "The test's detail")
    assert {link["url"] for link in body["links"]} == {link["url"] for link in one["links"]}, (
        "The links of an Allure result are not kept"
    )
    assert (body["severity"] or "").lower() == "critical", "The severity of an Allure result is not kept"
    labels = json.dumps(body["classification"]["labels"], ensure_ascii=False)
    assert "owner-team" in labels and "größe" in labels, "A label of an Allure result is not kept"

    def shape(steps):
        return [(each["name"], (each["status"] or "").upper(), shape(each["steps"])) for each in steps]

    shown = read(lead, f"runs/{run}/tests/{row['id']}/steps", "The test's steps")
    assert shape(shown["steps"]) == shape(tree), "The steps differ from the report's in name, order, nesting or outcome"
