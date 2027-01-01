"""Send report files and result batches, and read every view of a run."""

import csv
import io
import json
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from datetime import UTC, datetime, timedelta

from api_client import SetupFailed

WAIT = 90
COUNTS = ("total", "passed", "failed", "broken", "skipped", "unknown")
JUNIT = ("report.xml", "application/xml")
JSON = ("report.json", "application/json")
ZIP = ("report.zip", "application/zip")


def mark():
    return uuid.uuid4().hex[:8]


def until(read, done, what):
    """Poll ``read`` until ``done`` accepts its value; raise as set-up trouble."""
    deadline = time.monotonic() + WAIT
    while True:
        value = read()
        if done(value):
            return value
        if time.monotonic() > deadline:
            raise SetupFailed(f"{what} not reached after {WAIT} s")
        time.sleep(0.1)


def repeat_503(send):
    """A 503 asks for the identical request again, under the same delivery key."""
    deadline = time.monotonic() + 30
    while True:
        response = send()
        if response.status_code != 503 or time.monotonic() > deadline:
            return response
        time.sleep(1)


def post_file(caller, project, build, raw, form="junit", kind=JUNIT, **fields):
    key = {"Idempotency-Key": uuid.uuid4().hex}
    data = {"project_id": project, "build_number": build, "format": form, "run_ai": "false", **fields}
    return repeat_503(
        lambda: caller.http.post("ingest/file", data=data, files={"file": (kind[0], raw, kind[1])}, headers=key)
    )


def post_batch(caller, project, build, results, **fields):
    key = {"Idempotency-Key": uuid.uuid4().hex}
    body = {"project_id": project, "build_number": build, "results": results, "run_ai": False, **fields}
    return repeat_503(lambda: caller.http.post("ingest", json=body, headers=key))


def accept(response, what="A valid report"):
    assert response.status_code == 202, f"{what} was answered {response.status_code}"
    receipt = response.json()
    for field in ("run_id", "task_id", "total_results"):
        assert receipt.get(field) is not None, f"{what}: the answer has no {field}"
    return receipt


def ending(caller, receipt):
    """The final state of a delivery, read often because many tests wait for one after another."""
    deadline = time.monotonic() + WAIT
    while True:
        state = read(caller, "ingest/uploads/" + receipt["task_id"], "The upload receipt")["state"]
        if state in ("succeeded", "failed"):
            return state
        assert time.monotonic() < deadline, f"An upload is unfinished after {WAIT} s"
        time.sleep(0.1)


def finish(caller, receipt, what="A valid report"):
    """Wait for a receipt that must succeed and return the run id."""
    state = ending(caller, receipt)
    assert state == "succeeded", f"{what} ended {state}"
    return receipt["run_id"]


def settled_error(caller, response):
    """The reason a report was refused with, at once or on its receipt."""
    if response.status_code != 202:
        detail = response.json().get("detail")
        return (
            detail.get("code")
            if isinstance(detail, dict)
            else "too_many_results"
            if "too_many_results" in str(detail)
            else "other"
        )
    receipt = response.json()
    state = ending(caller, receipt)
    assert state == "failed", f"A report that breaks a rule ended {state}"
    return read(caller, "ingest/uploads/" + receipt["task_id"], "The receipt")["error"]["code"]


def store_file(caller, *args, what="A valid report", **fields):
    return finish(caller, accept(post_file(caller, *args, **fields), what), what)


def store_batch(caller, *args, what="A valid batch", **fields):
    return finish(caller, accept(post_batch(caller, *args, **fields), what), what)


def read(caller, path, what, **params):
    response = caller.get(path, **params)
    assert response.status_code == 200, f"{what} answered {response.status_code}"
    return response.json()


def run_of(caller, run):
    return read(caller, f"runs/{run}", "The run's page")


def listed_tests(caller, run, size=200, **params):
    """All rows of a run's test list, over every page."""
    rows, page = [], 1
    while True:
        body = read(caller, f"runs/{run}/tests", "The run's test list", page=page, size=size, **params)
        rows += body["items"]
        if not body["items"] or len(rows) >= body["total"] or page > 400:
            return rows, body["total"]
        page += 1


def detail(caller, run, test):
    return read(caller, f"runs/{run}/tests/{test}/rich-detail", "The test's detail")


def details(caller, run):
    """The enriched detail of every test of a run, by test name."""
    return {row["test_name"]: detail(caller, run, row["id"]) for row in listed_tests(caller, run)[0]}


def run_rows(caller, project, **params):
    return read(caller, "runs", "The run list", project_id=project, size=200, **params)["items"]


def totals(body):
    return {name: body.get(name + "_tests") or 0 for name in COUNTS}


def count(statuses):
    seen = Counter(status.lower() for status in statuses)
    return {"total": sum(seen.values()), **{name: seen[name] for name in COUNTS[1:]}}


def same_moment(shown, utc):
    """Whether a shown time is the instant given as a naive UTC time."""
    if not shown:
        return False
    return datetime.fromisoformat(shown) == datetime.fromisoformat(utc + "+00:00")


def table(caller, run):
    """The timing CSV as (rows, X-Row-Count)."""
    response = caller.get(f"runs/{run}/timing.csv")
    assert response.status_code == 200, f"The timing CSV answered {response.status_code}"
    text = response.content.decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text))), response.headers.get("x-row-count")


# One report in every supported format. A case is a dict with suite, cls, name,
# outcome (passed, failed or skipped), ms, message and trace.


def case(name, outcome="passed", suite="suite", cls="Checks", ms=120, message="", trace="", method=None):
    return dict(
        name=name, outcome=outcome, suite=suite, cls=cls, ms=ms, message=message, trace=trace, method=method or name
    )


def by(cases, field):
    groups = {}
    for one in cases:
        groups.setdefault(one[field], []).append(one)
    return groups.items()


def bytes_of(root):
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def clock(offset_ms=0):
    """A fixed moment of the day before, as a naive ISO time with milliseconds."""
    moment = datetime.now(UTC).replace(hour=9, minute=0, second=0, microsecond=0) - timedelta(days=1)
    return (moment + timedelta(milliseconds=offset_ms)).replace(tzinfo=None).isoformat(timespec="milliseconds")


def junit(cases):
    root = ET.Element("testsuites")
    for suite, group in by(cases, "suite"):
        box = ET.SubElement(root, "testsuite", name=suite, tests=str(len(group)))
        for one in group:
            row = ET.SubElement(box, "testcase", classname=one["cls"], name=one["name"], time=str(one["ms"] / 1000))
            tag = {"failed": "failure", "broken": "error", "skipped": "skipped"}.get(one["outcome"])
            if tag:
                ET.SubElement(row, tag, message=one["message"]).text = one["trace"]
    return bytes_of(root)


def ng_report(cases):
    root = ET.Element("testng-results")
    for suite, group in by(cases, "suite"):
        box = ET.SubElement(ET.SubElement(root, "suite", name=suite), "test", name="all")
        for cls, rows in by(group, "cls"):
            holder = ET.SubElement(box, "class", name="com.acme." + cls)
            for one in rows:
                row = ET.SubElement(
                    holder,
                    "test-method",
                    {
                        "name": one["name"],
                        "signature": one["name"] + "()",
                        "duration-ms": str(one["ms"]),
                        "status": {"passed": "PASS", "failed": "FAIL", "skipped": "SKIP"}[one["outcome"]],
                        "started-at": clock() + "Z",
                        "finished-at": clock(one["ms"]) + "Z",
                    },
                )
                if one["outcome"] == "failed":
                    problem = ET.SubElement(row, "exception", {"class": "java.lang.AssertionError"})
                    ET.SubElement(problem, "message").text = one["message"]
                    ET.SubElement(problem, "full-stacktrace").text = one["trace"]
    return bytes_of(root)


def allure_result(one, **extra):
    failing = one["outcome"] in ("failed", "broken")
    start = int(datetime.fromisoformat(clock() + "+00:00").timestamp() * 1000)
    return {
        "uuid": str(uuid.uuid4()),
        "historyId": uuid.uuid4().hex,
        "name": one["name"],
        "fullName": f"{one['cls']}.{one['name']}",
        "status": one["outcome"],
        "stage": "finished",
        "start": start,
        "stop": start + one["ms"],
        "steps": [],
        "attachments": [],
        "parameters": [],
        "labels": [{"name": "suite", "value": one["suite"]}, {"name": "testClass", "value": one["cls"]}],
        "statusDetails": {"message": one["message"], "trace": one["trace"]} if failing else {},
        **extra,
    }


def zipped(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, raw in files.items():
            archive.writestr(name, raw)
    return buffer.getvalue()


def allure(cases):
    results = [allure_result(one) for one in cases]
    return zipped({f"allure-results/{one['uuid']}-result.json": json.dumps(one) for one in results})


def cypress(cases):
    suites = []
    for suite, group in by(cases, "suite"):
        suites.append(
            {
                "uuid": str(uuid.uuid4()),
                "title": suite,
                "suites": [],
                "beforeHooks": [],
                "afterHooks": [],
                "tests": [
                    {
                        "uuid": str(uuid.uuid4()),
                        "title": one["name"],
                        "fullTitle": f"{suite} {one['name']}",
                        "duration": one["ms"],
                        "state": {"passed": "passed", "failed": "failed", "skipped": "pending"}[one["outcome"]],
                        "pass": one["outcome"] == "passed",
                        "fail": one["outcome"] == "failed",
                        "pending": one["outcome"] == "skipped",
                        "skipped": False,
                        "err": {"message": one["message"], "estack": one["trace"]}
                        if one["outcome"] == "failed"
                        else {},
                    }
                    for one in group
                ],
            }
        )
    seen = Counter(one["outcome"] for one in cases)
    return json.dumps(
        {
            "stats": {
                "suites": len(suites),
                "tests": len(cases),
                "passes": seen["passed"],
                "failures": seen["failed"],
                "pending": seen["skipped"],
                "skipped": 0,
                "start": clock() + "Z",
                "end": clock(9000) + "Z",
                "duration": 9000,
            },
            "results": [
                {
                    "uuid": str(uuid.uuid4()),
                    "title": "",
                    "fullFile": "cypress/e2e/a.cy.js",
                    "file": "cypress/e2e/a.cy.js",
                    "tests": [],
                    "suites": suites,
                }
            ],
            "meta": {"mocha": {"version": "7.2.0"}, "mochawesome": {"version": "7.1.3"}},
        }
    ).encode()


def playwright_attempt(outcome, ms, retry=0, worker=0, message="", trace="", start=0):
    failure = {"message": message, "stack": trace}
    return {
        "workerIndex": worker,
        "parallelIndex": worker,
        "status": outcome,
        "duration": ms,
        "retry": retry,
        "errors": [failure] if outcome == "failed" else [],
        "startTime": clock(start) + "Z",
        "stdout": [],
        "stderr": [],
        "attachments": [],
        **({"error": failure} if outcome == "failed" else {}),
    }


def playwright(cases, attempts=None):
    """``attempts`` maps a test name to its own list of attempts."""
    suites = []
    for suite, group in by(cases, "suite"):
        specs = []
        for one in group:
            tries = (attempts or {}).get(one["name"]) or [
                playwright_attempt(one["outcome"], one["ms"], message=one["message"], trace=one["trace"])
            ]
            status = (
                "flaky"
                if len(tries) > 1 and tries[-1]["status"] == "passed"
                else {"passed": "expected", "failed": "unexpected", "skipped": "skipped"}[one["outcome"]]
            )
            specs.append(
                {
                    "title": one["name"],
                    "ok": status != "unexpected",
                    "tags": [],
                    "id": uuid.uuid4().hex,
                    "file": "a.spec.ts",
                    "line": 3,
                    "column": 1,
                    "tests": [
                        {
                            "timeout": 30000,
                            "annotations": [],
                            "expectedStatus": "skipped" if status == "skipped" else "passed",
                            "projectId": "chromium",
                            "projectName": "chromium",
                            "results": tries,
                            "status": status,
                        }
                    ],
                }
            )
        suites.append({"title": suite, "file": "a.spec.ts", "line": 1, "column": 1, "specs": specs, "suites": []})
    seen = Counter(one["outcome"] for one in cases)
    return json.dumps(
        {
            "config": {"version": "1.49.0", "projects": [{"id": "chromium", "name": "chromium"}]},
            "suites": [
                {"title": "a.spec.ts", "file": "a.spec.ts", "line": 0, "column": 0, "specs": [], "suites": suites}
            ],
            "errors": [],
            "stats": {
                "startTime": clock() + "Z",
                "duration": 9000,
                "expected": seen["passed"],
                "unexpected": seen["failed"],
                "skipped": seen["skipped"],
                "flaky": 0,
            },
        }
    ).encode()


def pytest_json(cases):
    tests = []
    for one in cases:
        call = {"duration": one["ms"] / 1000, "outcome": one["outcome"]}
        if one["outcome"] == "failed":
            call |= {
                "crash": {"path": "tests/test_a.py", "lineno": 3, "message": one["message"]},
                "longrepr": one["trace"],
            }
        tests.append(
            {
                "nodeid": f"tests/{one['suite']}.py::{one['cls']}::{one['name']}",
                "lineno": 2,
                "outcome": one["outcome"],
                "keywords": [one["name"]],
                "setup": {"duration": 0.25, "outcome": "passed"},
                "call": call,
                "teardown": {"duration": 0.5, "outcome": "passed"},
            }
        )
    seen = Counter(one["outcome"] for one in cases)
    return json.dumps(
        {
            "created": time.time() - 7 * 86400,
            "duration": 9.0,
            "exitcode": 1,
            "root": "/work",
            "environment": {},
            "summary": {**seen, "total": len(cases), "collected": len(cases)},
            "collectors": [],
            "tests": tests,
        }
    ).encode()


def robot(cases, modern=False):
    """Robot Framework output.xml, in the version 7 form or the older one."""

    def status(outcome, ms, text=""):
        word = {"passed": "PASS", "failed": "FAIL", "skipped": "SKIP"}[outcome]
        if modern:
            times = {"start": clock() + "000", "elapsed": str(ms / 1000)}
        else:
            times = {
                name: clock(at).replace("-", "").replace("T", " ") for name, at in (("starttime", 0), ("endtime", ms))
            }
        node = ET.Element("status", status=word, **times)
        node.text = text
        return node

    root = ET.Element(
        "robot",
        generator="Robot 7.1 (Python 3.12 on linux)" if modern else "Robot 6.1 (Python 3.12 on linux)",
        generated=clock(),
        rpa="false",
        schemaversion="5" if modern else "4",
    )
    top = ET.SubElement(root, "suite", id="s1", name="All")
    for number, (suite, group) in enumerate(by(cases, "suite"), 1):
        box = ET.SubElement(top, "suite", id=f"s1-s{number}", name=suite, source=f"/work/{number}.robot")
        for index, one in enumerate(group, 1):
            row = ET.SubElement(box, "test", id=f"s1-s{number}-t{index}", name=one["name"], line="3")
            step = ET.SubElement(row, "kw", name="Check", owner="BuiltIn")
            if one["outcome"] == "failed":
                ET.SubElement(step, "msg", timestamp=clock(), level="FAIL").text = one["message"]
            step.append(status(one["outcome"], one["ms"]))
            row.append(status(one["outcome"], one["ms"], one["message"]))
        box.append(status("failed", 9000))
    top.append(status("failed", 9000))
    return bytes_of(root)


def cucumber(cases):
    features = []
    for suite, group in by(cases, "suite"):
        slug = "".join(c if c.isalnum() else "-" for c in suite)
        features.append(
            {
                "uri": f"features/{slug}.feature",
                "id": slug,
                "keyword": "Feature",
                "name": suite,
                "line": 1,
                "tags": [],
                "elements": [
                    {
                        "id": f"{slug};{number}",
                        "keyword": "Scenario",
                        "type": "scenario",
                        "name": one["name"],
                        "line": 3 + number,
                        "start_timestamp": clock() + "Z",
                        "tags": [],
                        "before": [
                            {
                                "match": {"location": "Hooks.before()"},
                                "result": {"status": "passed", "duration": 250_000_000},
                            }
                        ],
                        "after": [
                            {
                                "match": {"location": "Hooks.after()"},
                                "result": {"status": "passed", "duration": 500_000_000},
                            }
                        ],
                        "steps": [
                            {
                                "keyword": "Given ",
                                "name": "a check",
                                "line": 4 + number,
                                "match": {"location": "Steps.check()"},
                                "result": {
                                    "status": one["outcome"],
                                    "duration": one["ms"] * 1_000_000,
                                    **(
                                        {"error_message": one["message"] + "\n" + one["trace"]}
                                        if one["outcome"] == "failed"
                                        else {}
                                    ),
                                },
                            }
                        ],
                    }
                    for number, one in enumerate(group)
                ],
            }
        )
    return json.dumps(features).encode()


def nunit(cases):
    seen = Counter(one["outcome"] for one in cases)
    amounts = dict(
        total=str(len(cases)), passed=str(seen["passed"]), failed=str(seen["failed"]), skipped=str(seen["skipped"])
    )
    times = {"start-time": clock() + "Z", "end-time": clock(9000) + "Z", "duration": "9.0"}
    root = ET.Element("test-run", {"id": "2", "testcasecount": str(len(cases)), "result": "Failed", **amounts, **times})
    outer = ET.SubElement(
        root,
        "test-suite",
        {
            "type": "Assembly",
            "id": "1",
            "name": "Acme.Tests.dll",
            "fullname": "Acme.Tests.dll",
            "result": "Failed",
            **amounts,
            **times,
        },
    )
    for suite, group in by(cases, "suite"):
        for cls, rows in by(group, "cls"):
            box = ET.SubElement(
                outer,
                "test-suite",
                {
                    "type": "TestFixture",
                    "id": "f",
                    "name": suite,
                    "fullname": f"Acme.{suite}",
                    "classname": f"Acme.{cls}",
                    "result": "Failed",
                    **times,
                },
            )
            for number, one in enumerate(rows):
                row = ET.SubElement(
                    box,
                    "test-case",
                    {
                        "id": f"0-{number}",
                        "name": one["name"],
                        "fullname": f"Acme.{cls}.{one['name']}",
                        "methodname": one["method"],
                        "classname": f"Acme.{cls}",
                        "result": one["outcome"].capitalize(),
                        "start-time": clock() + "Z",
                        "end-time": clock(one["ms"]) + "Z",
                        "duration": str(one["ms"] / 1000),
                    },
                )
                if one["outcome"] == "failed":
                    problem = ET.SubElement(row, "failure")
                    ET.SubElement(problem, "message").text = one["message"]
                    ET.SubElement(problem, "stack-trace").text = one["trace"]
    return bytes_of(root)


def trx(cases):
    space = "http://microsoft.com/schemas/VisualStudio/TeamTest/2010"
    root = ET.Element("TestRun", {"xmlns": space, "id": str(uuid.uuid4()), "name": "run"})
    ET.SubElement(
        root, "Times", creation=clock() + "Z", queuing=clock() + "Z", start=clock() + "Z", finish=clock(9000) + "Z"
    )
    results = ET.SubElement(root, "Results")
    definitions = ET.SubElement(root, "TestDefinitions")
    word = {"passed": "Passed", "failed": "Failed", "skipped": "NotExecuted"}
    for one in cases:
        test, run = str(uuid.uuid4()), str(uuid.uuid4())
        seconds = one["ms"] / 1000
        row = ET.SubElement(
            results,
            "UnitTestResult",
            {
                "executionId": run,
                "testId": test,
                "testName": one["name"],
                "computerName": "BUILD-7",
                "testType": "13cdc9d9-ddb5-4fa4-a97d-d965ccfc6d4b",
                "duration": f"00:{int(seconds // 60):02}:{seconds % 60:010.7f}",
                "outcome": word[one["outcome"]],
                "startTime": clock() + "Z",
                "endTime": clock(one["ms"]) + "Z",
            },
        )
        if one["outcome"] == "failed":
            problem = ET.SubElement(ET.SubElement(row, "Output"), "ErrorInfo")
            ET.SubElement(problem, "Message").text = one["message"]
            ET.SubElement(problem, "StackTrace").text = one["trace"]
        unit = ET.SubElement(definitions, "UnitTest", name=one["name"], storage="acme.dll", id=test)
        ET.SubElement(unit, "Execution", id=run)
        ET.SubElement(unit, "TestMethod", codeBase="acme.dll", className="Acme." + one["cls"], name=one["method"])
    return bytes_of(root)


def xunit(cases):
    root = ET.Element("assemblies")
    day, time_of_day = clock().split("T")
    box = ET.SubElement(
        root,
        "assembly",
        {
            "name": "/work/Acme.dll",
            "run-date": day,
            "run-time": time_of_day[:8],
            "time": "9.000",
            "total": str(len(cases)),
            "test-framework": "xUnit.net 2.9.2",
        },
    )
    for suite, group in by(cases, "suite"):
        holder = ET.SubElement(box, "collection", name=suite, total=str(len(group)), time="4.500")
        for one in group:
            row = ET.SubElement(
                holder,
                "test",
                {
                    "name": f"Acme.{one['cls']}.{one['name']}",
                    "type": "Acme." + one["cls"],
                    "method": one["method"],
                    "time": str(one["ms"] / 1000),
                    "result": {"passed": "Pass", "failed": "Fail", "skipped": "Skip"}[one["outcome"]],
                },
            )
            if one["outcome"] == "failed":
                problem = ET.SubElement(row, "failure", {"exception-type": "Xunit.Sdk.EqualException"})
                ET.SubElement(problem, "message").text = one["message"]
                ET.SubElement(problem, "stack-trace").text = one["trace"]
            elif one["outcome"] == "skipped":
                ET.SubElement(row, "reason").text = "later"
    return bytes_of(root)


FORMATS = {
    "junit": (junit, JUNIT),
    "testng": (ng_report, JUNIT),
    "allure": (allure, ZIP),
    "cypress": (cypress, JSON),
    "playwright": (playwright, JSON),
    "pytest": (pytest_json, JSON),
    "robot": (robot, JUNIT),
    "cucumber": (cucumber, JSON),
    "nunit": (nunit, JUNIT),
    "trx": (trx, ("report.trx", "application/xml")),
    "xunit": (xunit, JUNIT),
}
