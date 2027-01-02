"""Report files as real tools write them, each with the tests that must come out of it.

One ``Layout`` is one file. The files of a format travel together in one archive, so every
test name appears in one layout only and a problem can be named by its layout.
"""

import json
import re
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime

from api_client import SetupFailed, day_before
from reports_support import (
    ZIP,
    accept,
    allure_result,
    case,
    count,
    detail,
    ending,
    finish,
    listed_tests,
    post_batch,
    post_file,
    run_of,
    same_moment,
    totals,
    zipped,
)

PASSED, FAILED, SKIPPED = {"PASSED"}, {"FAILED"}, {"SKIPPED"}
BAD = {"FAILED", "BROKEN"}
NOT_GREEN = {"FAILED", "BROKEN", "SKIPPED", "UNKNOWN"}
DAY = day_before(7)
START = datetime.fromisoformat(f"{DAY}T10:00:00+00:00").timestamp()
XML = '<?xml version="1.0" encoding="UTF-8"?>\n'
EXACT = {
    "cls": "class_name",
    "suite": "suite_name",
    "ms": "duration_ms",
    "setup": "setup_ms",
    "call": "call_ms",
    "teardown": "teardown_ms",
    "worker": "worker_id",
}


@dataclass
class Want:
    """One expected result; ``facts`` names only what the layout is about."""

    name: str
    status: set
    facts: dict = field(default_factory=dict)


@dataclass
class Layout:
    what: str
    raw: bytes
    wants: list
    file: str = ""


def want(name, status, **facts):
    return Want(name, status, facts)


def report(problems, about):
    """One assertion for all problems of a test, ten at most."""
    assert not problems, f"{about}: " + "; ".join(sorted(set(problems))[:10])


def together(work, items, readers=6):
    with ThreadPoolExecutor(readers) as pool:
        return list(pool.map(work, items))


def deliver(send, what):
    """The receipt of a delivery; a full queue or a spent budget is not the product's error here."""
    deadline = time.monotonic() + 60
    while (response := send()).status_code in (429, 503):
        if time.monotonic() > deadline:
            raise SetupFailed(f"{what}: no room for an upload")
        time.sleep(1)
    return accept(response, what)


def filed(caller, project, build, raw, form, kind, what="A valid report", **fields):
    return finish(caller, deliver(lambda: post_file(caller, project, build, raw, form, kind, **fields), what), what)


def batched(caller, project, build, results, what="A valid batch", **fields):
    return finish(caller, deliver(lambda: post_batch(caller, project, build, results, **fields), what), what)


def in_turn(caller, what, *sends):
    """The runs of several uploads that are sent one after the other and waited for together."""
    return [finish(caller, receipt, what) for receipt in [deliver(send, what) for send in sends]]


def archive(forms):
    """All layouts of some formats as files of one archive, in folders of different depth, beside files that are no report."""
    folders = ("", "reports/", "target/deep/er reports/")
    files = {
        "readme.txt": "made by a build",
        "reports/build.log": "<testsuite",
        "__MACOSX/reports/._1.xml": b"\x00\x05\x16\x07\x00\x02Mac OS X",
    }
    for form, layouts in forms.items():
        for number, one in enumerate(layouts):
            files[folders[number % 3] + (one.file or f"{form}-{number}{LAYOUTS[form][1]}")] = one.raw
    return zipped(files)


def plain(row):
    """A stored name without the browser or the class that some formats put around it."""
    name = re.sub(r" \[chromium\]$", "", row["test_name"])
    return name.removeprefix((row["class_name"] or "") + ".")


def shown_facts(body):
    shown = {name: body[key] for name, key in EXACT.items()}
    return shown | {
        "message": body["error_message"],
        "trace": body["execution"]["stack_trace"],
        "start": body["started_at"],
        "retries": body["execution"]["retry_count"],
        "tags": set(body["tags"] or ()),
    }


def holds(name, shown, wanted):
    if name in ("message", "trace") and wanted is not None:
        return wanted in (shown or "")
    if name == "start" and wanted is not None:
        return same_moment(shown, wanted)
    return wanted <= shown if name == "tags" else shown == wanted


def differences(caller, run, layouts):
    """What a stored run lacks or invents, each problem named by its layout."""
    rows, total = listed_tests(caller, run)
    stored = {}
    for row in rows:
        stored.setdefault(plain(row), []).append(row)
    problems, looks = [], []
    for layout in layouts:
        for name, group in Counter(one.name for one in layout.wants).items():
            found = stored.pop(name, [])
            wanted = [one for one in layout.wants if one.name == name]
            if len(found) != group:
                problems.append(f"{layout.what}: a test is {'lost' if len(found) < group else 'doubled'}")
            elif len(wanted) > 1:
                left = [one.status for one in wanted]
                for row in found:
                    fits = next((each for each in left if row["status"] in each), None)
                    if fits is None:
                        problems.append(f"{layout.what}: outcome")
                    else:
                        left.remove(fits)
            elif found[0]["status"] not in wanted[0].status:
                problems.append(f"{layout.what}: outcome {found[0]['status']}")
            if len(found) == group == 1 and wanted[0].facts:
                looks.append((layout.what, wanted[0], found[0]["id"]))
    if stored:
        problems.append(f"{sum(map(len, stored.values()))} tests that no layout holds")

    def compare(look):
        what, one, test = look
        shown = shown_facts(detail(caller, run, test))
        return [f"{what}: {name}" for name, value in one.facts.items() if not holds(name, shown[name], value)]

    for found in together(compare, looks):
        problems += found
    page = run_of(caller, run)
    if totals(page) != count(row["status"] for row in rows) or total != len(rows):
        problems.append("the run's totals differ from its test list")
    if page["status"] != "FAILED":
        problems.append("the run's status")
    return problems


# JUnit, as pytest, Surefire, jest-junit, go-junit-report, GoogleTest, JUnit 5 and others write it.


def suite_xml(*cases, name="forms", **more):
    about = "".join(f" {key}={value!r}" for key, value in more.items())
    return f'<testsuite name="{name}"{about}>{"".join(cases)}</testsuite>'


def case_xml(name, inner="", cls="Forms", time=None):
    spent = "" if time is None else f' time="{time}"'
    return f'<testcase name="{name}" classname="{cls}"{spent}>{inner}</testcase>'


def junit_layouts():
    def one(what, text, *wants, file=""):
        return Layout(what, text if isinstance(text, bytes) else text.encode(), list(wants), file)

    surefire = XML + (
        '<testsuite xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:noNamespaceSchemaLocation="https://maven.apache.org/surefire.xsd" '
        'version="3.0" name="com.acme.CartTest" time="3.5" tests="5" errors="0" skipped="1" failures="1">\n  <properties>\n'
        + "".join(f'    <property name="java.option.{number}" value="{"-Dx=y " * 12}"/>\n' for number in range(300))
        + '  </properties>\n  <testcase name="sf adds" classname="com.acme.CartTest" time="0.125"/>\n'
        '  <testcase name="sf flaky" classname="com.acme.CartTest" time="0.5"><flakyFailure message="first" type="E"><stackTrace><![CDATA[a]]></stackTrace>'
        "<system-out><![CDATA[x]]></system-out></flakyFailure></testcase>\n"
        '  <testcase name="sf flaky error" classname="com.acme.CartTest" time="0"><flakyError message="x" type="y"/></testcase>\n'
        '  <testcase name="sf rerun" classname="com.acme.CartTest" time="0.5"><failure message="one" type="E"><![CDATA[E: one\n\tat com.acme.CartTest.rerun(CartTest.java:9)]]></failure>'
        '<rerunFailure message="two" type="E"><stackTrace>two</stackTrace></rerunFailure><system-out><![CDATA[out]]></system-out></testcase>\n'
        '  <testcase name="sf ignored" classname="com.acme.CartTest" time="0"><skipped message="later"/></testcase>\n</testsuite>'
    )
    accents = '<?xml version="1.0" encoding="utf-8"?>' + suite_xml(
        case_xml("bom prüft é 日本", cls="Größe"), name="Ünit"
    )
    trace = (
        "".join(f"  at com.acme.Cart.line{number}(Cart.java:{number})\n" for number in range(150))
        + "Caused by: the end"
    )
    return [
        one(
            "pytest",
            XML
            + '<testsuites><testsuite name="pytest" errors="1" failures="1" skipped="2" tests="6" time="0.12" timestamp="'
            + DAY
            + 'T10:00:00.123456" hostname="h">'
            '<testcase classname="tests.test_a.TestA" name="pt ok" time="0.001"/><testcase classname="tests.test_a" name="pt bad[a-1]" time="0.002">'
            '<failure message="assert 1 == 2">def test():\n&gt; assert 1 == 2</failure></testcase><testcase classname="tests.test_a" name="pt bad[a-2]" time="0.002"/>'
            '<testcase classname="tests.test_a" name="pt skip" time="0.0"><skipped type="pytest.skip" message="no">/w/a.py:3: no</skipped></testcase>'
            '<testcase classname="tests.test_a" name="pt xfail" time="0.0"><skipped type="pytest.xfail" message="known"/></testcase>'
            '<testcase classname="tests.test_a" name="pt setup" time="0.0"><error message="failed on setup with &quot;x&quot;">trace</error></testcase>'
            '<testcase classname="tests.test_a" name="pt both" time="0.0"><failure message="body">t1</failure><error message="failed on teardown">t2</error></testcase></testsuite></testsuites>',
            want("pt ok", PASSED, cls="tests.test_a.TestA", suite="pytest", ms=1, message=None, trace=None),
            want("pt bad[a-1]", FAILED, message="assert 1 == 2", trace="def test():\n> assert 1 == 2"),
            want("pt bad[a-2]", PASSED),
            want("pt skip", SKIPPED),
            want("pt xfail", SKIPPED),
            want("pt setup", BAD, message='failed on setup with "x"', trace="trace"),
            want("pt both", BAD),
        ),
        one(
            "Surefire with 30 KB of properties",
            surefire,
            want("sf adds", PASSED, cls="com.acme.CartTest", suite="com.acme.CartTest", ms=125),
            want("sf flaky", PASSED),
            want("sf flaky error", PASSED),
            want("sf rerun", FAILED, message="one", trace="E: one\n\tat com.acme.CartTest.rerun(CartTest.java:9)"),
            want("sf ignored", SKIPPED),
            file="TEST-com.acme.CartTest.xml",
        ),
        one(
            "Windows line ends",
            surefire.replace("sf ", "crlf ").replace("\n", "\r\n"),
            want("crlf adds", PASSED),
            want("crlf flaky", PASSED),
            want("crlf flaky error", PASSED),
            want("crlf rerun", FAILED, message="one"),
            want("crlf ignored", SKIPPED),
        ),
        one(
            "jest",
            XML
            + '<testsuites name="jest tests" tests="3" failures="1" errors="0" time="4.2">\n  <testsuite name="cart &gt; total" errors="0" failures="1" skipped="1" timestamp="'
            + DAY
            + 'T10:00:00" time="2.1" tests="3">\n'
            '    <testcase classname="cart total adds" name="cart total adds" time="0.004">\n    </testcase>\n    <testcase classname="cart total removes" name="cart total removes" time="0.004">\n'
            '      <failure>Error: expect(received).toBe(expected)\n    at Object.toBe (cart.test.js:4:5)</failure>\n    </testcase>\n    <testcase classname="cart total todo" name="cart total todo" time="0">\n      <skipped/>\n    </testcase>\n  </testsuite>\n</testsuites>',
            want("cart total adds", PASSED, suite="cart > total", ms=4),
            want("cart total removes", FAILED, trace="at Object.toBe (cart.test.js:4:5)"),
            want("cart total todo", SKIPPED),
        ),
        one(
            "Go",
            XML
            + '<testsuites tests="3" failures="1" skipped="1">\n\t<testsuite name="github.com/acme/shop/cart" tests="3" failures="1" errors="0" id="0" hostname="h" skipped="1" time="0.010">\n'
            '\t\t<properties><property name="go.version" value="go1.22"></property></properties>\n\t\t<testcase name="TestTotal" classname="github.com/acme/shop/cart" time="0.000"></testcase>\n'
            '\t\t<testcase name="TestTotal/empty_cart" classname="github.com/acme/shop/cart" time="0.000"><failure message="Failed"><![CDATA[    cart_test.go:9: got 1]]></failure></testcase>\n'
            '\t\t<testcase name="TestSkip" classname="github.com/acme/shop/cart" time="0.000"><skipped message="Skipped"><![CDATA[x]]></skipped></testcase>\n\t</testsuite>\n</testsuites>',
            want("TestTotal", PASSED, cls="github.com/acme/shop/cart", ms=0),
            want("TestTotal/empty_cart", FAILED, message="Failed", trace="cart_test.go:9: got 1"),
            want("TestSkip", SKIPPED),
        ),
        one(
            "GoogleTest",
            XML
            + '<testsuites tests="3" failures="1" errors="0" time="0.01" name="AllTests">\n  <testsuite name="Cart" tests="3" failures="1" skipped="1" errors="0" time="0">\n'
            '    <testcase name="GtAdds" file="a.cc" line="3" status="run" result="completed" time="0." classname="Cart" />\n    <testcase name="GtTwo" status="run" result="completed" time="0" classname="Cart">\n'
            '      <failure message="a.cc:5&#x0A;Expected 1" type=""><![CDATA[a.cc:5]]></failure>\n      <failure message="a.cc:6&#x0A;Expected 2" type=""><![CDATA[a.cc:6]]></failure>\n    </testcase>\n'
            '    <testcase name="GtSkips" status="run" result="skipped" time="0" classname="Cart"><skipped message="why"/></testcase>\n  </testsuite>\n</testsuites>',
            want("GtAdds", PASSED),
            want("GtTwo", FAILED, message="a.cc:5\nExpected 1"),
            want("GtSkips", SKIPPED),
        ),
        one(
            "JUnit 5 legacy names",
            XML
            + '<testsuite name="JUnit Jupiter" tests="2" failures="1" errors="0" time="0.1">\n<properties/>\n<testcase name="adds(int, int)[1]" classname="com.acme.CalcTest" time="0.02">\n'
            '<system-out><![CDATA[\nunique-id: [engine:junit-jupiter]\n]]></system-out>\n</testcase>\n<testcase name="adds(int, int)[2]" classname="com.acme.CalcTest" time="0.001">\n'
            '<failure message="x ==&gt; expected: &lt;1&gt; but was: &lt;2&gt;" type="E"><![CDATA[E: x]]></failure>\n</testcase>\n<system-out/>\n</testsuite>',
            want("adds(int, int)[1]", PASSED, ms=20),
            want("adds(int, int)[2]", FAILED, message="x ==> expected: <1> but was: <2>"),
        ),
        one(
            "no class, bare elements",
            '<testsuite name="s"><testcase name="bare a"/><testcase name="bare b"><failure/></testcase><testcase name="bare c"><error/></testcase><testcase name="bare d"><skipped/></testcase></testsuite>',
            want("bare a", PASSED, message=None, trace=None),
            want("bare b", FAILED),
            want("bare c", BAD),
            want("bare d", SKIPPED),
        ),
        one(
            "unnamed and empty suites",
            '<testsuites><testsuite tests="1"><testcase name="unnamed a" classname="C"/></testsuite><testsuite name="" tests="1"><testcase name="unnamed b" classname="C"/></testsuite>'
            '<testsuite name="empty" tests="0"/><testsuite name="last one"><testcase name="unnamed c" classname="D"/></testsuite></testsuites>',
            want("unnamed a", PASSED),
            want("unnamed b", PASSED),
            want("unnamed c", PASSED, suite="last one", cls="D"),
        ),
        one(
            "one suite name twice",
            "<testsuites>"
            + suite_xml(case_xml("twice a"), name="s")
            + suite_xml(case_xml("twice b"), name="s")
            + suite_xml(case_xml("twice c"), name="t")
            + "</testsuites>",
            want("twice a", PASSED, suite="s"),
            want("twice b", PASSED, suite="s"),
            want("twice c", PASSED, suite="t"),
        ),
        one(
            "comments and instructions",
            "<!-- made by a tool --><?pi x?><testsuites><!-- x --><testsuite name='s'><?pi x?><testcase name='comment \"q\"' classname='C'><!-- c --></testcase></testsuite></testsuites>",
            want('comment "q"', PASSED),
        ),
        one(
            "output before the outcome",
            suite_xml(
                case_xml(
                    "late failure",
                    "<properties><property name='a' value='b'/></properties><system-out>failure</system-out><system-err>x</system-err><failure message='m'>t</failure>",
                ),
                case_xml("late skip", "<system-out>x</system-out><skipped/>"),
                case_xml(
                    "only output", "<system-out>FAILURE error skipped</system-out><system-err>Traceback</system-err>"
                ),
            ),
            want("late failure", FAILED, message="m", trace="t"),
            want("late skip", SKIPPED),
            want("only output", PASSED, message=None, trace=None),
        ),
        one(
            "odd times",
            suite_xml(
                case_xml("time tiny", time="1.5e-3"),
                case_xml("time empty", time=""),
                case_xml("time day", time="86400.5"),
                case_xml("time round", time="0.0004"),
                case_xml("time whole", time="7"),
            ),
            want("time tiny", PASSED),
            want("time empty", PASSED),
            want("time day", PASSED, ms=86_400_500),
            want("time round", PASSED),
            want("time whole", PASSED, ms=7000),
        ),
        one(
            "DOCTYPE",
            '<?xml version="1.0"?><!DOCTYPE testsuites><testsuites>'
            + suite_xml(case_xml("doctype a"))
            + "</testsuites>",
            want("doctype a", PASSED),
        ),
        one(
            "byte order mark",
            b"\xef\xbb\xbf" + accents.encode(),
            want("bom prüft é 日本", PASSED, cls="Größe", suite="Ünit"),
        ),
        one("blank lines around", "\n\n  " + suite_xml(case_xml("blank a")) + "\n\n", want("blank a", PASSED)),
        one(
            "a long stack trace",
            suite_xml(case_xml("long trace", f"<failure message='{'wanted ' * 200}end of it'>{trace}</failure>")),
            want("long trace", FAILED, message="wanted end of it", trace=trace.strip()),
        ),
        one(
            "numeric references",
            suite_xml(case_xml("refs &#233; &#x1F6D2; a&#38;b", "<failure message='1 &#60; 2'>&#x9;tab</failure>")),
            want("refs é \U0001f6d2 a&b", FAILED, message="1 < 2"),
        ),
    ]


# Playwright's JSON reporter and Mochawesome (Cypress).


def attempt(status="passed", ms=100, retry=0, start=0, worker=0, message="boom", **more):
    shown = {
        "workerIndex": worker,
        "parallelIndex": worker,
        "status": status,
        "duration": ms,
        "errors": [],
        "stdout": [],
        "stderr": [],
        "retry": retry,
        "startTime": f"{DAY}T10:00:{start:02}.000Z",
        "annotations": [],
        "attachments": [],
    }
    if status in ("failed", "timedOut", "interrupted"):
        problem = {"message": message, "stack": message + "\n    at a.spec.ts:3:1"}
        shown |= {"error": problem, "errors": [problem]}
    return shown | more


def browser_test(status, attempts, project="chromium", expected="passed"):
    return {
        "timeout": 30000,
        "annotations": [],
        "expectedStatus": expected,
        "projectId": project,
        "projectName": project,
        "results": attempts,
        "status": status,
    }


def spec(title, *tests, file="a.spec.ts", **more):
    return {
        "title": title,
        "ok": True,
        "tags": [],
        "tests": list(tests),
        "id": uuid.uuid4().hex[:20],
        "file": file,
        "line": 3,
        "column": 1,
        **more,
    }


def pw_suite(title, specs=(), suites=None, file="a.spec.ts"):
    shown = {"title": title, "file": file, "column": 0, "line": 0, "specs": list(specs)}
    return shown if suites is None else shown | {"suites": list(suites)}


def pw_config(names):
    return {
        "configFile": "/w/playwright.config.ts",
        "rootDir": "/w/tests",
        "forbidOnly": False,
        "fullyParallel": True,
        "globalSetup": None,
        "globalTimeout": 0,
        "grep": {},
        "metadata": {"actualWorkers": 4},
        "projects": [
            {
                "outputDir": "/w/test-results",
                "repeatEach": 1,
                "retries": 2,
                "metadata": {},
                "id": name,
                "name": name,
                "testDir": "/w/tests",
                "testIgnore": [],
                "testMatch": ["**/*.@(spec|test).?(c|m)[jt]s?(x)"],
                "timeout": 30000,
            }
            for name in names
        ],
        "version": "1.49.0",
        "workers": 4,
    }


def pw_report(*suites, errors=(), names=("chromium",)):
    return json.dumps(
        {
            "config": pw_config(names),
            "suites": list(suites),
            "errors": list(errors),
            "stats": {
                "startTime": f"{DAY}T10:00:00.000Z",
                "duration": 5000.5,
                "expected": 1,
                "skipped": 0,
                "unexpected": 0,
                "flaky": 0,
            },
        },
        indent=2,
    ).encode()


def playwright_layouts():
    def good(**more):
        return browser_test("expected", [attempt(**more)])

    def bad(**more):
        return browser_test("unexpected", [attempt("failed", **more)])

    skip = browser_test("skipped", [attempt("skipped", 0)], expected="skipped")
    hooks = [
        {"title": "Before Hooks", "duration": 40, "steps": []},
        {"title": "click", "duration": 20},
        {"title": "After Hooks", "duration": 30},
    ]
    return [
        Layout(
            "tests beside describes, four deep",
            pw_report(
                pw_suite(
                    "a.spec.ts",
                    [spec("top ok", good()), spec("top bad", bad())],
                    [
                        pw_suite(
                            "outer",
                            [spec("in outer", good())],
                            [pw_suite("inner", [spec("in inner", bad())], [pw_suite("deep", [spec("in deep", skip)])])],
                        ),
                        pw_suite("empty", []),
                    ],
                )
            ),
            [
                want("top ok", PASSED),
                want("top bad", FAILED, message="boom"),
                want("in outer", PASSED),
                want("in inner", FAILED),
                want("in deep", SKIPPED),
            ],
        ),
        Layout(
            "one title in two files",
            pw_report(
                pw_suite("a.spec.ts", [spec("same title", good())]),
                pw_suite("sub/b.spec.ts", [spec("same title", bad(), file="sub/b.spec.ts")], file="sub/b.spec.ts"),
            ),
            [want("same title", PASSED), want("same title", FAILED)],
        ),
        Layout(
            "three browsers",
            pw_report(
                pw_suite(
                    "a.spec.ts",
                    [
                        spec(
                            "pays",
                            good(),
                            browser_test("unexpected", [attempt("failed")], "firefox"),
                            browser_test("skipped", [attempt("skipped")], "webkit", "skipped"),
                        )
                    ],
                ),
                names=("chromium", "firefox", "webkit"),
            ),
            [want("pays", PASSED), want("pays [firefox]", FAILED), want("pays [webkit]", SKIPPED)],
        ),
        Layout(
            "a project without a name",
            pw_report(
                pw_suite("a.spec.ts", [spec("unnamed project", browser_test("expected", [attempt()], ""))]), names=("",)
            ),
            [want("unnamed project", PASSED)],
        ),
        Layout(
            "endings",
            pw_report(
                pw_suite(
                    "a.spec.ts",
                    [
                        spec(
                            "timed out",
                            browser_test(
                                "unexpected", [attempt("timedOut", message="Test timeout of 30000ms exceeded.")]
                            ),
                        ),
                        spec("interrupted", browser_test("unexpected", [attempt("interrupted")])),
                        spec("did not run", browser_test("skipped", [])),
                        spec("fixme", browser_test("skipped", [attempt("skipped")], expected="skipped")),
                    ],
                )
            ),
            [
                want("timed out", BAD, message="Test timeout of 30000ms exceeded."),
                want("interrupted", NOT_GREEN),
                want("did not run", SKIPPED),
                want("fixme", SKIPPED),
            ],
        ),
        Layout(
            "retries",
            pw_report(
                pw_suite(
                    "a.spec.ts",
                    [
                        spec(
                            "flaky after a failure",
                            browser_test("flaky", [attempt("failed"), attempt(retry=1, start=2, worker=3)]),
                        ),
                        spec(
                            "flaky after a timeout",
                            browser_test("flaky", [attempt("timedOut"), attempt(retry=1, start=2)]),
                        ),
                        spec(
                            "never good",
                            browser_test(
                                "unexpected",
                                [
                                    attempt("failed", message="first"),
                                    attempt("timedOut", retry=1, message="second", start=1),
                                    attempt("failed", retry=2, message="third", start=3),
                                ],
                            ),
                        ),
                    ],
                )
            ),
            [
                want("flaky after a failure", PASSED, start=f"{DAY}T10:00:02", worker="3"),
                want("flaky after a timeout", PASSED, start=f"{DAY}T10:00:02"),
                want("never good", FAILED, message="third", start=f"{DAY}T10:00:03"),
            ],
        ),
        Layout(
            "hooks as steps",
            pw_report(pw_suite("a.spec.ts", [spec("with hooks", browser_test("expected", [attempt(steps=hooks)]))])),
            [want("with hooks", PASSED, setup=40, teardown=30, ms=100)],
        ),
        Layout(
            "an error outside all tests",
            pw_report(
                pw_suite("a.spec.ts", [spec("fine all the same", good())]),
                errors=[{"message": "global teardown failed"}],
            ),
            [want("fine all the same", PASSED)],
        ),
        Layout(
            "colours and accents in a message",
            pw_report(
                pw_suite("a.spec.ts", [spec("prüft é", bad(message="Error: \u001b[31mreceived\u001b[39m größe"))])
            ),
            [want("prüft é", FAILED, message="größe")],
        ),
        Layout(
            "tags",
            pw_report(pw_suite("a.spec.ts", [spec("checkout @smoke", good(), tags=["smoke"])])),
            [want("checkout @smoke", PASSED)],
        ),
    ]


def mocha_test(title, state="passed", ms=120, message="expected 1 to equal 2", **more):
    shown = {
        "title": title,
        "fullTitle": title,
        "timedOut": None,
        "duration": ms,
        "state": state,
        "speed": None,
        "pass": state == "passed",
        "fail": state == "failed",
        "pending": state == "pending",
        "context": None,
        "code": "cy.x()",
        "err": {},
        "uuid": str(uuid.uuid4()),
        "parentUUID": "p",
        "isHook": False,
        "skipped": False,
    }
    if state == "failed":
        shown["err"] = {"message": message, "estack": message + "\n    at Context.eval (a.cy.js:4:5)", "diff": None}
    return shown | more


def mocha_suite(title, tests=(), suites=(), root=False, file="", **more):
    return {
        "uuid": str(uuid.uuid4()),
        "title": title,
        "fullFile": file,
        "file": file,
        "beforeHooks": [],
        "afterHooks": [],
        "tests": list(tests),
        "suites": list(suites),
        "passes": [],
        "failures": [],
        "pending": [],
        "skipped": [],
        "duration": 100,
        "root": root,
        "rootEmpty": root and not tests,
        "_timeout": 2000,
        **more,
    }


def mocha_root(tests=(), suites=(), file="cypress/e2e/a.cy.js"):
    return mocha_suite("", tests, suites, True, file)


def mochawesome(*results):
    return json.dumps(
        {
            "stats": {
                "suites": 2,
                "tests": 4,
                "passes": 1,
                "pending": 1,
                "failures": 1,
                "start": f"{DAY}T10:00:00.000Z",
                "end": f"{DAY}T10:00:09.000Z",
                "duration": 9000,
                "skipped": 0,
            },
            "results": list(results),
            "meta": {"mocha": {"version": "7.0.1"}, "mochawesome": {"options": {}, "version": "7.1.3"}},
        }
    ).encode()


def cypress_layouts():
    before = mocha_test('"before all" hook', ms=40, isHook=True)
    return [
        Layout(
            "tests beside suites, four deep",
            mochawesome(
                mocha_root(
                    [mocha_test("cy top ok"), mocha_test("cy top bad", "failed")],
                    [
                        mocha_suite(
                            "Cart",
                            [mocha_test("in cart"), mocha_test("pending one", "pending", 0)],
                            [
                                mocha_suite(
                                    "totals",
                                    [mocha_test("deep bad", "failed")],
                                    [mocha_suite("rounding", [mocha_test("deeper")])],
                                )
                            ],
                        )
                    ],
                )
            ),
            [
                want("cy top ok", PASSED),
                want("cy top bad", FAILED, message="expected 1 to equal 2", trace="at Context.eval (a.cy.js:4:5)"),
                want("in cart", PASSED, ms=120),
                want("pending one", SKIPPED),
                want("deep bad", FAILED),
                want("deeper", PASSED),
            ],
        ),
        Layout(
            "several spec files, one empty, one missing",
            mochawesome(
                mocha_root(),
                False,
                mocha_root([], [mocha_suite("Cart", [mocha_test("first spec")])]),
                mocha_root([], [mocha_suite("Cart", [mocha_test("second spec", "failed")])], "cypress/e2e/b.cy.js"),
            ),
            [want("first spec", PASSED), want("second spec", FAILED)],
        ),
        Layout(
            "incomplete errors",
            mochawesome(
                mocha_root(
                    [],
                    [
                        mocha_suite(
                            "Cart",
                            [
                                mocha_test("only a message", "failed", err={"message": "just this"}),
                                mocha_test("only a stack", "failed", err={"estack": "just at x"}),
                                mocha_test("no error", "failed", err={}),
                            ],
                        )
                    ],
                )
            ),
            [
                want("only a message", FAILED, message="just this"),
                want("only a stack", FAILED, trace="just at x"),
                want("no error", FAILED),
            ],
        ),
        Layout(
            "hooks that pass",
            mochawesome(
                mocha_root(
                    [], [mocha_suite("Cart", [mocha_test("beside hooks")], beforeHooks=[before], afterHooks=[before])]
                )
            ),
            [want("beside hooks", PASSED)],
        ),
        Layout(
            "a top suite without a root",
            mochawesome(mocha_suite("Cart", [mocha_test("rootless")])),
            [want("rootless", PASSED)],
        ),
        Layout(
            "accents and signs",
            mochawesome(mocha_root([], [mocha_suite("Größe > é", [mocha_test('zählt "2" & <3> 🛒')])])),
            [want('zählt "2" & <3> 🛒', PASSED)],
        ),
    ]


# pytest-json-report, Robot Framework and Cucumber.


def phase(seconds=0.01, outcome="passed", problem=None, **more):
    if problem:
        more |= {
            "crash": {"path": "/w/tests/test_a.py", "lineno": 3, "message": problem},
            "traceback": [{"path": "tests/test_a.py", "lineno": 3, "message": "E"}],
            "longrepr": "def test():\nE  " + problem,
        }
    return {"duration": seconds, "outcome": outcome, **more}


def py_test(node, outcome="passed", **phases):
    phases = phases or {"setup": phase(), "call": phase(0.5), "teardown": phase()}
    return {"nodeid": node, "lineno": 1, "outcome": outcome, "keywords": ["x", ""], **phases}


def py_report(*tests, indent=4, **more):
    return json.dumps(
        {
            "created": START + 0.5,
            "duration": 9.0,
            "exitcode": 1,
            "root": "/w",
            "environment": {"Python": "3.12", "Plugins": {"json-report": "1.5"}},
            "summary": {"passed": 1, "total": len(tests), "collected": len(tests)},
            "collectors": [{"nodeid": "", "outcome": "passed", "result": [{"nodeid": "tests", "type": "Dir"}]}],
            "tests": list(tests),
            "warnings": [],
            **more,
        },
        indent=indent,
    ).encode()


def pytest_layouts():
    ran = {"setup": phase(), "teardown": phase()}
    reason = "('/w/t.py', 3, 'Skipped: no')"
    return [
        Layout(
            "modules, classes and parameters",
            py_report(
                *map(
                    py_test,
                    (
                        "tests/test_a.py::test_plain",
                        "tests/test_a.py::TestCart::test_in_class",
                        "tests/test_a.py::TestCart::TestInner::test_nested",
                        "tests/test_a.py::test_p[a-1]",
                        "tests/test_a.py::test_p[a-2]",
                        "tests/test_a.py::test_q[größe 日本]",
                    ),
                )
            ),
            [
                want(name, PASSED)
                for name in (
                    "test_plain",
                    "test_in_class",
                    "test_nested",
                    "test_p[a-1]",
                    "test_p[a-2]",
                    "test_q[größe 日本]",
                )
            ],
        ),
        Layout(
            "one function name in two files",
            py_report(
                py_test("tests/test_b.py::test_same"),
                py_test("tests/deep/test_c.py::test_same", "failed", call=phase(0.1, "failed", "x"), **ran),
            ),
            [want("test_same", PASSED), want("test_same", FAILED)],
        ),
        Layout(
            "where a test ends",
            py_report(
                py_test("t.py::ends_bad", "failed", call=phase(0.2, "failed", "bad é"), **ran),
                py_test("t.py::ends_in_setup", "error", setup=phase(0.2, "failed", "setup broke"), teardown=phase()),
                py_test(
                    "t.py::ends_in_teardown",
                    "error",
                    setup=phase(),
                    call=phase(),
                    teardown=phase(0.3, "failed", "teardown broke"),
                ),
                py_test("t.py::ends_skipped", "skipped", setup=phase(0, "skipped", longrepr=reason), teardown=phase()),
                py_test("t.py::ends_skipped_inside", "skipped", call=phase(0, "skipped", longrepr=reason), **ran),
                py_test("t.py::ends_xfailed", "xfailed", call=phase(0.1, "skipped", "known"), **ran),
            ),
            [
                want("ends_bad", FAILED, message="bad é", trace="def test():"),
                want("ends_in_setup", BAD, trace="setup broke"),
                want("ends_in_teardown", BAD, trace="teardown broke"),
                want("ends_skipped", SKIPPED),
                want("ends_skipped_inside", SKIPPED),
                want("ends_xfailed", SKIPPED),
            ],
        ),
        Layout(
            "tests without phases",
            json.dumps(
                {
                    "created": 1.5,
                    "duration": 1.0,
                    "exitcode": 0,
                    "root": "/w",
                    "tests": [
                        {"nodeid": "t.py::no_phase_a", "outcome": "passed"},
                        {"nodeid": "t.py::no_phase_b", "outcome": "failed"},
                    ],
                }
            ).encode(),
            [want("no_phase_a", PASSED, ms=None, setup=None, teardown=None), want("no_phase_b", FAILED)],
        ),
        Layout(
            "a file that failed to load",
            py_report(
                py_test("t.py::loaded"),
                collectors=[{"nodeid": "u.py", "outcome": "failed", "result": [], "longrepr": "ImportError"}],
            ),
            [want("loaded", PASSED)],
        ),
        Layout(
            "a rerun that passes",
            py_report(py_test("t.py::rerun", "rerun", call=phase(0.1, "failed", "x"), **ran), py_test("t.py::rerun")),
            [want("rerun", PASSED)],
        ),
        Layout(
            "output and properties",
            py_report(
                py_test(
                    "t.py::with_output",
                    setup=phase(0.04),
                    call=phase(0.5, stdout="failed", log=[{"msg": "x"}]),
                    teardown=phase(0.03),
                    user_properties=[{"k": "v"}],
                ),
                indent=None,
            ),
            [want("with_output", PASSED, setup=40, call=500, teardown=30)],
        ),
    ]


def rf_status(word, ms=500, text=""):
    return (
        f'<status status="{word}" starttime="20261220 10:00:00.000" endtime="20261220 10:00:00.{ms:03}">{text}</status>'
    )


def rf7_status(word, seconds="0.500", text=""):
    return f'<status status="{word}" start="{DAY}T10:00:00.000000" elapsed="{seconds}">{text}</status>'


def rf_keyword(name, word, inner="", kind=""):
    return f'<kw name="{name}" library="BuiltIn"{kind}><arg>x</arg>{inner}{rf_status(word, 40 if "SETUP" in kind else 30 if "TEARDOWN" in kind else 100)}</kw>'


RF_TOTALS = (
    '<statistics><total><stat pass="1" fail="1" skip="0">All Tests</stat></total><suite><stat pass="1" fail="1" skip="0" id="s1" name="Shop">Shop</stat></suite></statistics>'
    '<errors><msg timestamp="20261220 10:00:00.000" level="WARN">careful</msg></errors>'
)


def robot_layouts():
    def output(version, body):
        return (
            XML
            + f'<robot generator="Robot {version} (Python 3.12 on linux)" generated="20261220 10:00:09.000" rpa="false" schemaversion="4">{body}{RF_TOTALS}</robot>'
        ).encode()

    six = (
        f'<suite id="s1" name="Shop" source="/w/shop">{rf_keyword("Open", "PASS", kind=" type=&quot;SETUP&quot;".replace("&quot;", chr(34)))}<suite id="s1-s1" name="Cart" source="/w/shop/cart.robot">'
        f'<test id="s1-s1-t1" name="Rf Adds" line="3">{rf_keyword("Prep", "PASS", kind=chr(32) + "type=" + chr(34) + "SETUP" + chr(34))}{rf_keyword("Do", "PASS", rf_keyword("Inner", "PASS"))}'
        f"{rf_keyword('Clean', 'PASS', kind=chr(32) + 'type=' + chr(34) + 'TEARDOWN' + chr(34))}<doc>words</doc><tag>smoke</tag><tag>p1</tag>{rf_status('PASS')}</test>"
        f'<test id="s1-s1-t2" name="Rf Fails" line="9">{rf_keyword("Do", "FAIL")}{rf_status("FAIL", 500, "wanted 1 &amp; got 2")}</test>{rf_status("FAIL")}</suite>'
        f'<suite id="s1-s2" name="Stock"><suite id="s1-s2-s1" name="Deep"><test id="t" name="Rf Deep" line="3">{rf_keyword("Do", "PASS")}{rf_status("PASS")}</test>'
        f'<test id="t3" name="Rf Skipped" line="3">{rf_keyword("Skip", "SKIP")}{rf_status("SKIP", 1, "later")}</test>{rf_status("PASS")}</suite>{rf_status("PASS")}</suite><doc>d</doc>{rf_status("FAIL")}</suite>'
    )
    seven = (
        f'<suite id="s1" name="Seven" source="/w/shop.robot"><test id="s1-t1" name="Rf7 Adds" line="3"><setup name="Prep" owner="B">{rf7_status("PASS", "0.040")}</setup>'
        f'<for flavor="IN"><iter><kw name="Log" owner="B">{rf7_status("PASS")}</kw>{rf7_status("PASS")}</iter><var>${{x}}</var>{rf7_status("PASS")}</for>'
        f'<teardown name="Clean" owner="B">{rf7_status("PASS", "0.030")}</teardown><tag>smoke</tag>{rf7_status("PASS")}</test>'
        f'<test id="s1-t2" name="Rf7 Fails" line="9"><kw name="Do" owner="B"><msg time="{DAY}T10:00:00.1" level="FAIL">boom</msg>{rf7_status("FAIL")}</kw><kw name="Never" owner="B">{rf7_status("NOT RUN", "0")}</kw>'
        f"{rf7_status('FAIL', '0.5', 'boom é')}</test>{rf7_status('FAIL')}</suite>"
    )
    three = (
        f'<suite id="s1" name="Three" source="/w/shop.robot"><test id="s1-t1" name="Rf3 Adds">{rf_keyword("Do", "PASS")}<tags><tag>smoke</tag></tags>{rf_status("PASS")}</test>'
        f'<test id="s1-t2" name="Rf3 Fails">{rf_keyword("Do", "FAIL")}<status status="FAIL" starttime="20261220 10:00:00.000" endtime="20261220 10:00:00.500" critical="no">boom</status></test>{rf_status("FAIL")}</suite>'
    )
    return [
        Layout(
            "version 6, nested suites",
            output("6.1.1", six),
            [
                want("Rf Adds", PASSED, ms=500, setup=40, teardown=30, tags={"smoke", "p1"}),
                want("Rf Fails", FAILED, message="wanted 1 & got 2"),
                want("Rf Deep", PASSED),
                want("Rf Skipped", SKIPPED),
            ],
        ),
        Layout(
            "version 7, loops and set-up elements",
            output("7.1", seven),
            [
                want("Rf7 Adds", PASSED, ms=500, setup=40, teardown=30, start=f"{DAY}T10:00:00", tags={"smoke"}),
                want("Rf7 Fails", FAILED, message="boom é"),
            ],
        ),
        Layout(
            "version 3, old tags",
            output("3.2.2", three),
            [want("Rf3 Adds", PASSED, tags={"smoke"}), want("Rf3 Fails", FAILED, message="boom")],
        ),
        Layout(
            "times that are N/A",
            output(
                "6.1.1",
                '<suite id="s1" name="NA"><test id="s1-t1" name="Rf no time"><status status="PASS" starttime="N/A" endtime="N/A"/></test><status status="PASS"/></suite>',
            ),
            [want("Rf no time", PASSED, start=None)],
        ),
        Layout(
            "no generator",
            b'<robot><suite name="Bare"><test name="Rf bare"><status status="PASS"/></test><status status="PASS"/></suite></robot>',
            [want("Rf bare", PASSED)],
        ),
    ]


def ended(status, nanoseconds=100_000_000, **more):
    return {"result": {"status": status, "duration": nanoseconds}, **more}


def gherkin(status="passed", message=None, name="a step", **more):
    shown = {"keyword": "Given ", "name": name, "line": 4, "match": {"location": "S.x()"}, **ended(status), **more}
    if message:
        shown["result"]["error_message"] = message
    return shown


def scenario(name, *steps, kind="scenario", keyword="Scenario", **more):
    return {
        "id": "cart;" + name,
        "keyword": keyword,
        "type": kind,
        "name": name,
        "line": 3,
        "description": "",
        "tags": [],
        "steps": list(steps),
        **more,
    }


def feature(name, *elements, **more):
    return {
        "uri": f"features/{name}.feature",
        "id": name.lower(),
        "keyword": "Feature",
        "name": name,
        "line": 1,
        "description": "",
        "tags": [],
        "elements": list(elements),
        **more,
    }


def cucumber_layouts():
    def background(status="passed"):
        return {
            key: value
            for key, value in scenario("", gherkin(status), kind="background", keyword="Background").items()
            if key != "id"
        }

    def one(what, wants, *features):
        return Layout(what, json.dumps(list(features), indent=2).encode(), wants)

    hidden = {"keyword": "Before", "hidden": True, "match": {"location": "s.js:1"}}
    return [
        one(
            "backgrounds",
            [
                want("after background", PASSED),
                want("fails after background", FAILED, message="boom"),
                want("under a failed background", BAD),
            ],
            feature(
                "Cart",
                background(),
                scenario("after background", gherkin()),
                background(),
                scenario("fails after background", gherkin("failed", "boom\n\tat x")),
                background("failed"),
                scenario("under a failed background", gherkin("skipped")),
            ),
        ),
        one(
            "outline rows with their own names",
            [want("pays 1", PASSED), want("pays 2", FAILED)],
            feature(
                "Outline",
                scenario("pays 1", gherkin(), keyword="Scenario Outline"),
                scenario("pays 2", gherkin("failed", "m"), keyword="Scenario Outline"),
            ),
        ),
        one(
            "steps that did not pass",
            [
                want("has a pending step", NOT_GREEN),
                want("has an undefined step", NOT_GREEN),
                want("has an ambiguous step", NOT_GREEN),
                want("has only skipped steps", SKIPPED),
                want("fails, then skips", FAILED, message="m"),
            ],
            feature(
                "Statuses",
                scenario("has a pending step", gherkin(), gherkin("pending"), gherkin("skipped")),
                scenario("has an undefined step", gherkin(), gherkin("undefined")),
                scenario("has an ambiguous step", gherkin("ambiguous")),
                scenario("has only skipped steps", gherkin("skipped"), gherkin("skipped")),
                scenario("fails, then skips", gherkin(), gherkin("failed", "m"), gherkin("skipped")),
            ),
        ),
        one(
            "hooks beside the steps",
            [want("hooks pass", PASSED, setup=250, call=100, teardown=500)],
            feature(
                "Hooks",
                scenario(
                    "hooks pass", gherkin(), before=[ended("passed", 250_000_000)], after=[ended("passed", 500_000_000)]
                ),
            ),
        ),
        one(
            "hidden hooks of cucumber-js",
            [want("hidden hooks pass", PASSED), want("a hidden hook fails", BAD)],
            feature(
                "Hidden",
                scenario("hidden hooks pass", hidden | ended("passed", 1), gherkin()),
                scenario(
                    "a hidden hook fails",
                    hidden | {"result": {"status": "failed", "duration": 1, "error_message": "h"}},
                    gherkin("skipped"),
                ),
            ),
        ),
        one(
            "one scenario name in two features",
            [want("same scenario", PASSED), want("same scenario", FAILED)],
            feature("A", scenario("same scenario", gherkin())),
            feature("B", scenario("same scenario", gherkin("failed", "m"))),
        ),
        one(
            "empty features, attachments, tags",
            [want("beside empty features", PASSED, tags={"smoke"})],
            feature("Empty"),
            {"uri": "y", "id": "y", "keyword": "Feature", "name": "No elements"},
            feature(
                "Full",
                scenario(
                    "beside empty features",
                    gherkin(embeddings=[{"mime_type": "text/plain", "data": "eA=="}], output=["x"]),
                    tags=[{"name": "@smoke", "line": 1}],
                ),
            ),
        ),
    ]


# NUnit 3, TRX, xUnit.net v2 and TestNG.

NUNIT_TIMES = f'start-time="{DAY} 10:00:00Z" end-time="{DAY} 10:00:01Z" duration="1.0"'


def nunit_case(name, result="Passed", inner="", cls="Acme.CartTests", label=""):
    about = f' label="{label}"' if label else ""
    return (
        f'<test-case id="0-1" name="{name}" fullname="{cls}.{name}" methodname="{name.split("(")[0]}" classname="{cls}" runstate="Runnable" seed="1" result="{result}"{about} '
        f'{NUNIT_TIMES} asserts="1">{inner}</test-case>'
    )


def nunit_failure(message="Expected: 1", trace="at Acme.CartTests.X() in C:\\w\\CartTests.cs:line 9"):
    return (
        f"<failure><message><![CDATA[{message}]]></message><stack-trace><![CDATA[{trace}]]></stack-trace></failure>"
        f'<assertions><assertion result="Failed"><message><![CDATA[{message}]]></message></assertion></assertions>'
    )


def nunit_suite(kind, name, *inner):
    return f'<test-suite type="{kind}" id="0-{name}" name="{name}" fullname="{name}" runstate="Runnable" result="Failed" {NUNIT_TIMES}>{"".join(inner)}</test-suite>'


def nunit_run(*inner, head=""):
    return (
        XML
        + head
        + f'<test-run id="2" runstate="Runnable" testcasecount="3" result="Failed" total="3" engine-version="3.16.0" {NUNIT_TIMES}><command-line><![CDATA[nunit x.dll]]></command-line><filter/>{"".join(inner)}</test-run>'
    ).encode()


def nunit_layouts():
    reason = "<reason><message>later é</message></reason>"
    return [
        Layout(
            "namespaces, fixtures and rows",
            nunit_run(
                nunit_suite(
                    "Assembly",
                    "Acme.dll",
                    '<environment framework-version="3"/><settings/>',
                    nunit_suite(
                        "TestSuite",
                        "Acme",
                        nunit_suite(
                            "TestSuite",
                            "Shop",
                            nunit_suite(
                                "TestFixture",
                                "CartTests",
                                nunit_case("NuAdds"),
                                nunit_suite(
                                    "ParameterizedMethod",
                                    "Pays",
                                    nunit_case("NuPays(1,&quot;a&quot;)"),
                                    nunit_case("NuPays(2,&quot;b&quot;)", "Failed", nunit_failure()),
                                ),
                            ),
                            nunit_suite(
                                "TestFixture",
                                "StockTests",
                                nunit_case("NuSame"),
                                nunit_case("NuSame", "Failed", nunit_failure(), "Acme.StockTests"),
                            ),
                        ),
                    ),
                )
            ),
            [
                want("NuAdds", PASSED, cls="Acme.CartTests", start=f"{DAY}T10:00:00", ms=1000),
                want('NuPays(1,"a")', PASSED),
                want('NuPays(2,"b")', FAILED, message="Expected: 1", trace="CartTests.cs:line 9"),
                want("NuSame", PASSED),
                want("NuSame", FAILED),
            ],
        ),
        Layout(
            "results and labels",
            nunit_run(
                nunit_suite(
                    "Assembly",
                    "A.dll",
                    nunit_suite(
                        "TestFixture",
                        "CartTests",
                        nunit_case("NuErrors", "Failed", nunit_failure("System.Exception : x"), label="Error"),
                        nunit_case("NuIgnored", "Skipped", reason, label="Ignored"),
                        nunit_case("NuInconclusive", "Inconclusive"),
                        nunit_case("NuWarns", "Warning", reason),
                        nunit_case(
                            "NuInvalid",
                            "Failed",
                            "<failure><message>no constructor</message></failure>",
                            label="Invalid",
                        ),
                        nunit_case("NuCancelled", "Failed", label="Cancelled"),
                    ),
                ),
                head='<?xml-stylesheet type="text/xsl" href="x.xsl"?>\n',
            ),
            [
                want("NuErrors", BAD, message="System.Exception : x"),
                want("NuIgnored", SKIPPED),
                want("NuInconclusive", NOT_GREEN),
                want("NuWarns", NOT_GREEN | PASSED),
                want("NuInvalid", BAD, message="no constructor"),
                want("NuCancelled", BAD),
            ],
        ),
        Layout(
            "two assemblies, one empty",
            nunit_run(
                nunit_suite("Assembly", "Empty.dll"),
                nunit_suite("Assembly", "A.dll", nunit_suite("TestFixture", "CartTests", nunit_case("NuOne"))),
                nunit_suite(
                    "Assembly", "B.dll", nunit_suite("TestFixture", "CartTests", nunit_case("NuTwo", cls="B.CartTests"))
                ),
            ),
            [want("NuOne", PASSED), want("NuTwo", PASSED, cls="B.CartTests")],
        ),
        Layout(
            "no class name",
            nunit_run(
                nunit_suite(
                    "Assembly",
                    "A.dll",
                    nunit_suite(
                        "TestFixture",
                        "CartTests",
                        '<test-case id="1" name="NuBare" fullname="Acme.CartTests.NuBare" result="Passed" duration="0.5"/>',
                    ),
                )
            ),
            [want("NuBare", PASSED, ms=500)],
        ),
    ]


def trx_result(name, outcome="Passed", number=1, inner="", duration="00:00:01.5000000"):
    ending = f' outcome="{outcome}"' if outcome else ""
    spent = f' duration="{duration}"' if duration else ""
    return (
        f'<UnitTestResult executionId="e{number}" testId="t{number}" testName="{name}" computerName="PC"{spent} startTime="{DAY}T12:00:00.0000000+02:00" endTime="{DAY}T12:00:01.5000000+02:00" '
        f'testType="13cdc9d9-ddb5-4fa4-a97d-d965ccfc6d4b"{ending} testListId="l" relativeResultsDirectory="r">{inner}</UnitTestResult>'
    )


def trx_definition(name, number=1, cls="Acme.CartTests"):
    return (
        f'<UnitTest name="{name}" storage="acme.dll" id="t{number}"><Execution id="e{number}"/><TestMethod codeBase="acme.dll" adapterTypeName="executor://x" className="{cls}" '
        f'name="{name.split(".")[-1]}"/></UnitTest>'
    )


def trx_error(message="Assert.Equal() Failure", trace="   at Acme.CartTests.X()"):
    return (
        f"<Output><StdOut>out</StdOut><ErrorInfo><Message>{message}</Message>"
        + (f"<StackTrace>{trace}</StackTrace>" if trace else "")
        + "</ErrorInfo></Output>"
    )


def trx_run(results, definitions, first="results"):
    parts = [
        f"<Results>{''.join(results)}</Results>",
        f"<TestDefinitions>{''.join(definitions)}</TestDefinitions>" if definitions else "",
    ]
    return (
        XML
        + f'<TestRun id="{uuid.uuid4()}" name="u@PC {DAY}" runUser="u" xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010"><Times creation="{DAY}T10:00:00Z" start="{DAY}T10:00:00Z" finish="{DAY}T10:00:09Z"/>'
        + "".join(parts if first == "results" else parts[::-1])
        + '<TestEntries/><TestLists/><ResultSummary outcome="Failed"><Counters total="3" executed="3" passed="1" failed="1"/></ResultSummary></TestRun>'
    ).encode()


def trx_layouts():
    skipped, bad = ("NotExecuted", "Inconclusive"), ("Timeout", "Aborted", "Error")
    odd = [*skipped, *bad, "Disconnected"]
    return [
        Layout(
            "definitions before results",
            b"\xef\xbb\xbf"
            + trx_run(
                [trx_result("Acme.CartTests.TrAdds"), trx_result("Acme.CartTests.TrFails", "Failed", 2, trx_error())],
                [trx_definition("Acme.CartTests.TrAdds"), trx_definition("Acme.CartTests.TrFails", 2)],
                "definitions",
            ),
            [
                want("TrAdds", PASSED, cls="Acme.CartTests", ms=1500, start=f"{DAY}T10:00:00"),
                want("TrFails", FAILED, message="Assert.Equal() Failure", trace="at Acme.CartTests.X()"),
            ],
        ),
        Layout(
            "every other outcome",
            trx_run(
                [trx_result("Tr" + word, word, number) for number, word in enumerate(odd)],
                [trx_definition("Tr" + word, number) for number, word in enumerate(odd)],
            ),
            [want("Tr" + word, SKIPPED if word in skipped else BAD if word in bad else NOT_GREEN) for word in odd],
        ),
        Layout("no definitions", trx_run([trx_result("TrUndefined")], []), [want("TrUndefined", PASSED)]),
        Layout(
            "one name in two classes",
            trx_run(
                [trx_result("TrSame"), trx_result("TrSame", "Failed", 2, trx_error())],
                [trx_definition("TrSame"), trx_definition("TrSame", 2, "Acme.StockTests")],
            ),
            [want("TrSame", PASSED), want("TrSame", FAILED)],
        ),
        Layout(
            "missing parts",
            trx_run(
                [
                    trx_result("TrNoTrace", "Failed", 1, trx_error("größe", None)),
                    trx_result("TrNoTime", "Passed", 2, duration=None),
                ],
                [trx_definition("TrNoTrace"), trx_definition("TrNoTime", 2)],
            ),
            [want("TrNoTrace", FAILED, message="größe"), want("TrNoTime", PASSED)],
        ),
    ]


def xunit_test(name, result="Pass", inner="", cls="Acme.CartTests", shown=None):
    """``shown`` is the display name, if it is not that of the method."""
    shown = shown or f"{cls}.{name}"
    return f'<test name="{shown}" type="{cls}" method="{name}" time="0.0125" result="{result}">{inner}</test>'


def xunit_assembly(name, *collections):
    return (
        f'<assembly name="/w/{name}.dll" run-date="{DAY}" run-time="10:00:00" total="1" time="1.5" test-framework="xUnit.net 2.9.2" environment="64-bit .NET 8">'
        + "".join(
            f'<collection total="1" name="Test collection {number}" time="0.5">{inner}</collection>'
            for number, inner in enumerate(collections)
        )
        + "<errors/></assembly>"
    )


def xunit_layouts():
    problem = '<failure exception-type="Xunit.Sdk.EqualException"><message><![CDATA[Assert.Equal() Failure\nExpected: 1]]></message><stack-trace><![CDATA[   at X() in /w/a.cs:line 9]]></stack-trace></failure>'
    return [
        Layout(
            "several assemblies and collections",
            (
                XML
                + '<assemblies timestamp="12/20/2026 10:00:00">'
                + xunit_assembly(
                    "A",
                    xunit_test("XuAdds")
                    + xunit_test("XuFails", "Fail", problem)
                    + xunit_test("XuSkips", "Skip", "<reason><![CDATA[later]]></reason>"),
                    xunit_test("XuAdds", "Fail", problem, "Acme.StockTests"),
                )
                + xunit_assembly("Empty")
                + xunit_assembly("B", xunit_test("XuAdds", cls="B.CartTests"))
                + "</assemblies>"
            ).encode(),
            [
                want("XuAdds", PASSED),
                want("XuFails", FAILED, message="Expected: 1", trace="at X() in /w/a.cs:line 9"),
                want("XuSkips", SKIPPED),
                want("XuAdds", FAILED),
                want("XuAdds", PASSED),
            ],
        ),
        Layout(
            "one assembly as the root",
            (
                XML
                + xunit_assembly(
                    "C",
                    xunit_test("XuAlone")
                    + xunit_test(
                        "XuTalks",
                        "Pass",
                        '<output><![CDATA[Fail]]></output><traits><trait name="Category" value="smoke"/></traits>',
                    ),
                )
            ).encode(),
            [want("XuAlone", PASSED), want("XuTalks", PASSED, message=None)],
        ),
        Layout(
            "no message",
            (
                XML
                + "<assemblies>"
                + xunit_assembly(
                    "D",
                    xunit_test("XuSilent", "Fail", '<failure exception-type="System.Exception"/>')
                    + xunit_test("XuNotRun", "NotRun"),
                )
                + "</assemblies>"
            ).encode(),
            [want("XuSilent", FAILED), want("XuNotRun", NOT_GREEN)],
        ),
        Layout(
            "display names and the rows of a theory",
            (
                XML
                + "<assemblies>"
                + xunit_assembly(
                    "E",
                    xunit_test("XuNamed", shown="Adds two items")
                    + xunit_test("XuRows", shown="Acme.CartTests.XuRows(count: 1)")
                    + xunit_test("XuRows", "Fail", problem, shown="Acme.CartTests.XuRows(count: 2)"),
                )
                + "</assemblies>"
            ).encode(),
            [want("Adds two items", PASSED), want("XuRows(count: 1)", PASSED), want("XuRows(count: 2)", FAILED)],
        ),
    ]


def ng_method(name, status="PASS", inner="", second=0, **more):
    about = "".join(f' {key.replace("_", "-")}="{value}"' for key, value in more.items())
    return (
        f'<test-method signature="{name}()[pri:0, instance:com.acme.CartTest@1b]" name="{name}" duration-ms="250" started-at="{DAY}T10:00:0{second}Z" finished-at="{DAY}T10:00:0{second}Z" '
        f'status="{status}"{about}>{inner}<reporter-output></reporter-output></test-method>'
    )


def ng_exception(message="expected [1] but found [2]", kind="java.lang.AssertionError"):
    return (
        f'<exception class="{kind}">'
        + (f"<message><![CDATA[{message}]]></message>" if message else "")
        + f"<full-stacktrace><![CDATA[{kind}: {message}\n\tat com.acme.CartTest.x(CartTest.java:9)\n]]></full-stacktrace></exception>"
    )


def ng_class(name, *methods):
    return f'<class name="{name}">{"".join(methods)}</class>'


def ng_test(name, *classes):
    return f'<test name="{name}" started-at="{DAY}T10:00:00Z" finished-at="{DAY}T10:00:09Z" duration-ms="9000">{"".join(classes)}</test>'


def ng_suite(name, *tests):
    return f'<suite name="{name}" duration-ms="9000"><groups><group name="smoke"><method signature="x" name="adds" class="com.acme.CartTest"/></group></groups>{"".join(tests)}</suite>'


def testng_layouts():
    def results(*suites, output="hello"):
        return (
            XML
            + f'<testng-results ignored="0" total="3" passed="1" failed="1" skipped="1"><reporter-output><line><![CDATA[{output}]]></line></reporter-output>{"".join(suites)}</testng-results>'
        ).encode()

    cart = "com.acme.CartTest"
    return [
        Layout(
            "several suites, tests and classes",
            results(
                ng_suite(
                    "Smoke",
                    ng_test(
                        "chrome", ng_class(cart, ng_method("ngAdds"), ng_method("ngRemoves", "FAIL", ng_exception()))
                    ),
                    ng_test("api", ng_class("com.acme.StockTest", ng_method("ngAdds", "SKIP", ng_exception("later")))),
                ),
                ng_suite(
                    "Nightly",
                    ng_test("n", ng_class("com.acme.NightTest", ng_method("ngSweeps", description="sweeps all é"))),
                ),
                output="FAIL " * 3000,
            ),
            [
                want("ngAdds", PASSED),
                want("ngAdds", SKIPPED),
                want(
                    "ngRemoves",
                    FAILED,
                    message="expected [1] but found [2]",
                    trace="at com.acme.CartTest.x(CartTest.java:9)",
                ),
                want("ngSweeps", PASSED, ms=250),
            ],
        ),
        Layout(
            "failed configuration methods",
            results(
                ng_suite(
                    "Config",
                    ng_test(
                        "t",
                        ng_class(
                            cart,
                            ng_method("ngSetUp", "FAIL", ng_exception(), is_config="true"),
                            ng_method("ngDepends", "SKIP", ng_exception("dep")),
                            ng_method("ngTearDown", "SKIP", is_config="true"),
                        ),
                    ),
                )
            ),
            [want("ngDepends", SKIPPED)],
        ),
        Layout(
            "exceptions without a message",
            results(
                ng_suite(
                    "Silent",
                    ng_test(
                        "t",
                        ng_class(
                            cart,
                            ng_method("ngNull", "FAIL", ng_exception(None, "java.lang.NullPointerException")),
                            ng_method("ngBare", "FAIL"),
                        ),
                    ),
                )
            ),
            [want("ngNull", FAILED, trace="java.lang.NullPointerException"), want("ngBare", FAILED)],
        ),
        Layout(
            "empty suites and tests",
            results(
                ng_suite("Empty"),
                ng_suite(
                    "Full",
                    ng_test("empty"),
                    ng_test("t", ng_class(cart, ng_method("ngLast")), ng_class("com.acme.Nothing")),
                ),
            ),
            [want("ngLast", PASSED)],
        ),
    ]


# Allure: one file per result, so a layout is one or more result files.


def allure_layouts():
    def result(name, outcome="passed", cls="com.acme.CartTest", suite="Cart", **more):
        return allure_result(case(name, outcome, cls=cls, suite=suite, message="wanted 1", trace="at x"), **more)

    def without(body, *keys):
        return {key: value for key, value in body.items() if key not in keys}

    def labels(**named):
        return [{"name": name, "value": value} for name, value in named.items()]

    def one(what, bodies, *wants):
        return [
            Layout(
                what,
                json.dumps(body, ensure_ascii=False).encode(),
                list(wants) if not number else [],
                body["uuid"] + "-result.json",
            )
            for number, body in enumerate(bodies)
        ]

    early, late = (dict(start=int(START * 1000) + shift, stop=int(START * 1000) + 1000 + shift) for shift in (0, 5000))
    other = dict(cls="com.acme.StockTest", suite="Stock")
    return [
        *one(
            "each status",
            [
                result("al passes"),
                result("al fails", "failed"),
                result("al breaks", "broken"),
                result("al skips", "skipped"),
                result("al unknown", "unknown"),
            ],
            want("al passes", PASSED, message=None),
            want("al fails", FAILED, message="wanted 1", trace="at x"),
            want("al breaks", {"BROKEN"}),
            want("al skips", SKIPPED),
            want("al unknown", {"UNKNOWN"}),
        ),
        *one(
            "retries, the earlier first",
            [result("al recovers", "failed", historyId="h1", **early), result("al recovers", historyId="h1", **late)],
            want("al recovers", PASSED),
        ),
        *one(
            "retries, the later first",
            [result("al worsens", "failed", historyId="h2", **late), result("al worsens", historyId="h2", **early)],
            want("al worsens", FAILED),
        ),
        *one(
            "empty and missing parts",
            [
                result(
                    "al nulls",
                    steps=None,
                    attachments=None,
                    parameters=None,
                    links=None,
                    statusDetails=None,
                    description=None,
                ),
                without(
                    result("al bare"),
                    "steps",
                    "attachments",
                    "parameters",
                    "stage",
                    "statusDetails",
                    "labels",
                    "historyId",
                    "fullName",
                ),
                without(result("al timeless"), "start", "stop"),
            ],
            want("al nulls", PASSED),
            want("al bare", PASSED),
            want("al timeless", PASSED, ms=None, start=None),
        ),
        *one(
            "no status",
            [without(result("al no status"), "status"), result("al null status", status=None)],
            want("al no status", NOT_GREEN),
            want("al null status", NOT_GREEN),
        ),
        *one(
            "one name in two classes",
            [result("al same"), result("al same", "failed", **other)],
            want("al same", PASSED),
            want("al same", FAILED),
        ),
        *one(
            "half a failure",
            [
                result("al only message", "failed", statusDetails={"message": "only this"}),
                result("al only trace", "failed", statusDetails={"trace": "only at x"}),
            ],
            want("al only message", FAILED, message="only this"),
            want("al only trace", FAILED, trace="only at x"),
        ),
        *one(
            "suite labels",
            [
                result(
                    "al labelled",
                    labels=labels(
                        parentSuite="Shop", suite="Größe", subSuite="Totals", testClass="C", package="com.acme"
                    ),
                )
            ],
            want("al labelled", PASSED, suite="Größe", cls="C"),
        ),
    ]


LAYOUTS = {
    "junit": (junit_layouts, ".xml"),
    "playwright": (playwright_layouts, ".json"),
    "cypress": (cypress_layouts, ".json"),
    "pytest": (pytest_layouts, ".json"),
    "robot": (robot_layouts, ".xml"),
    "cucumber": (cucumber_layouts, ".json"),
    "nunit": (nunit_layouts, ".xml"),
    "trx": (trx_layouts, ".trx"),
    "xunit": (xunit_layouts, ".xml"),
    "testng": (testng_layouts, ".xml"),
    "allure": (allure_layouts, ".json"),
}


def store_formats(caller, project, forms):
    """Send the layouts of some formats in one archive with format auto, so that every file is recognised by its own first lines."""
    sent = {form: LAYOUTS[form][0]() for form in forms}
    names = Counter(
        name for layouts in sent.values() for name in {one.name for layout in layouts for one in layout.wants}
    )
    if max(names.values()) > 1:
        raise SetupFailed("two formats use one test name")
    receipt = deliver(
        lambda: post_file(caller, project, "layouts " + " ".join(forms), archive(sent), "auto", ZIP),
        "An archive of reports",
    )
    return sent, receipt["run_id"], ending(caller, receipt)


def judge_formats(caller, project, sent, run, state):
    """What is wrong with the stored layouts.

    The guide does not say outright that formats may be mixed in one archive: a format of which
    nothing arrives is sent again alone and judged by that.
    """
    if len(sent) == 1:
        ((form, layouts),) = sent.items()
        return (
            [f"{form}, {problem}" for problem in differences(caller, run, layouts)]
            if state == "succeeded"
            else [f"an archive of {form} reports ended {state}"]
        )
    arrived = {plain(row) for row in listed_tests(caller, run)[0]} if state == "succeeded" else set()
    alone = [
        form for form, layouts in sent.items() if not arrived & {one.name for layout in layouts for one in layout.wants}
    ]
    whole = [
        Layout(f"{form}, {one.what}", one.raw, one.wants)
        for form, layouts in sent.items()
        if form not in alone
        for one in layouts
    ]
    problems = differences(caller, run, whole) if whole else []
    return problems + [
        problem
        for form in alone
        for problem in judge_formats(caller, project, *store_formats(caller, project, (form,)))
    ]
