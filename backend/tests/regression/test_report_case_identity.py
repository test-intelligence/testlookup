"""Report identities, expected failures and hook verdicts (#1110–#1114, #1131)."""
from __future__ import annotations

import json

import pytest

from app.services.allure_parser import parse_allure_zip
from app.services.cucumber_parser import parse_cucumber_json
from app.services.ingestion import cases_by_fingerprint, collapse_duplicate_cases, make_test_fingerprint
from app.services.playwright_parser import parse_playwright_json
from app.services.testng_parser import parse_testng_xml_with_timings
from app.services.trx_parser import parse_trx_xml
from app.services.xunit_parser import parse_xunit_xml
from app.worker.tasks import _parse_file_to_results
from tests.report_parser_examples import NESTED_JUNIT, SAME_NAME_FORMATS, same_name_report, theory_report


@pytest.mark.parametrize(("xml", "expected"), [
    ('<testsuite name="outer"><testcase name="a"/>'
     '<testsuite name="inner"><testcase name="b"/></testsuite></testsuite>',
     [("a", "outer"), ("b", "outer > inner")]),
    ('<testsuites><testsuite name="outer"><testsuite name="one"><testcase name="a"/></testsuite>'
     '<testsuite name="two"><testcase name="b"/></testsuite></testsuite></testsuites>',
     [("a", "outer > one"), ("b", "outer > two")]),
    ('<testsuites><testcase name="beside"/><testsuite name="s"><testcase name="inside"/></testsuite></testsuites>',
     [("beside", "Unknown Suite"), ("inside", "s")]),
], ids=["mixed", "nested-only", "direct"])
def test_junit_keeps_each_case_with_its_own_suite(xml, expected):
    cases, _ = parse_testng_xml_with_timings(xml, "run")
    assert [(case["test_name"], case["suite_name"]) for case in cases] == expected


def test_junit_nested_failure_keeps_its_details_and_suite_clock():
    cases, timings = parse_testng_xml_with_timings(NESTED_JUNIT, "run")
    case = cases[-1]
    assert (case["test_name"], case["status"], case["error_message"]) == ("nested", "failed", "missing")
    assert case["suite_name"] == "outer > inner > leaf"
    assert {s["name"]: s["wall_ms"] for s in timings["suites"]}[case["suite_name"]] == 100


def test_nested_junit_paths_fit_the_suite_column_and_distinguish_parents():
    xml = "<testsuites>" + "".join(
        f'<testsuite name="{parent}{" checkout " * 49}"><testsuite name="checkout flow" time="1">'
        '<testcase name="buy"/></testsuite></testsuite>' for parent in ("one", "two")
    ) + "</testsuites>"
    cases, timings = parse_testng_xml_with_timings(xml, "run")
    names = {case["suite_name"] for case in collapse_duplicate_cases(cases)}
    assert len(names) == 2
    assert names == {suite["name"] for suite in timings["suites"]}
    assert all(len(name) <= 500 and name.endswith("checkout flow") for name in names)


def test_junit_distinguishes_missing_time_from_measured_zero():
    cases, _ = parse_testng_xml_with_timings(
        '<testsuite><testcase name="a"/><testcase name="b" time="0"/><testcase name="c" time="0.1"/></testsuite>',
        "run",
    )
    assert [case["duration_ms"] for case in cases] == [None, 0, 100]


@pytest.mark.parametrize(("fmt", "parse"), [("trx", parse_trx_xml), ("xunit", parse_xunit_xml)])
def test_theory_rows_keep_arguments_and_the_failing_row(fmt, parse):
    cases = collapse_duplicate_cases(parse(theory_report(fmt), "run"))
    prefix = "Adds " if fmt == "trx" else "Adds"
    assert [case["test_name"] for case in cases] == [f"{prefix}(x: {i})" for i in range(4)]
    assert [case["status"] for case in cases] == ["PASSED", "PASSED", "FAILED", "PASSED"]


def test_xunit_keeps_custom_display_name_and_uses_method_when_missing():
    cases = parse_xunit_xml(
        '<assembly><collection><test name="adds two numbers" type="N.T" method="Adds" result="Pass"/>'
        '<test type="N.T" method="Subtracts" result="Pass"/>'
        '<test type="N.T" name="N.T.Sparse" result="Pass"/></collection></assembly>', "run",
    )
    assert [case["test_name"] for case in cases] == ["adds two numbers", "Subtracts", "N.T.Sparse"]


def test_trx_qualified_row_has_one_class_prefix_and_a_method_fallback():
    cases = parse_trx_xml(
        '<TestRun><Results><UnitTestResult testId="a" testName="N.T.Adds (x: 0)" outcome="Passed"/>'
        '<UnitTestResult testId="a" outcome="Passed"/></Results><TestDefinitions>'
        '<UnitTest id="a"><TestMethod className="N.T" name="Adds"/></UnitTest>'
        '</TestDefinitions></TestRun>', "run",
    )
    assert [(case["test_name"], case["full_name"]) for case in cases] == [
        ("Adds (x: 0)", "N.T.Adds (x: 0)"), ("Adds", "N.T.Adds"),
    ]


@pytest.mark.parametrize("fmt", SAME_NAME_FORMATS)
def test_same_name_in_two_locations_survives_a_retry_in_one(fmt):
    cases = _parse_file_to_results(same_name_report(fmt), fmt, "report", "run")
    assert [case["test_name"] for case in cases] == ["same", "same"]
    retry = {**cases[1], "status": "passed"}
    winners = collapse_duplicate_cases([*cases, retry])
    assert [case["status"].lower() for case in winners] == ["passed", "failed"]
    assert collapse_duplicate_cases([cases[1], retry]) == [cases[1]]

    # A partial report and true retries keep the original identity. A clash
    # must never hand that key (and any quarantine) to an arbitrary winner.
    legacy = make_test_fingerprint("same", cases[1]["class_name"])
    assert cases_by_fingerprint([cases[1], retry]) == {legacy: cases[1]}
    split = cases_by_fingerprint(cases)
    assert legacy not in split
    assert cases_by_fingerprint(list(reversed(cases))) == split


def test_cucumber_example_line_distinguishes_rows_when_ids_are_absent():
    feature = {"name": "Feature", "uri": "a.feature", "elements": [
        {"line": line, "name": "same", "steps": [{"result": {"status": "passed"}}]}
        for line in (10, 11)
    ]}
    cases = parse_cucumber_json(json.dumps([feature]), "run")
    assert len(collapse_duplicate_cases(cases)) == 2


def test_allure_without_history_id_uses_stable_parameters_and_ignores_excluded_values():
    files = {}
    for attempt, value in enumerate([0, 1, 0]):
        params = [{"name": "x", "value": value}, {"name": "nonce", "value": attempt, "excluded": True}]
        files[f"{attempt}-result.json"] = json.dumps({
            "name": "same", "uuid": str(attempt), "stop": attempt + 1, "status": "passed",
            "parameters": params if attempt < 2 else list(reversed(params)),
        }).encode()
    cases = collapse_duplicate_cases(parse_allure_zip(files, "run"))
    assert [(c["source_uuid"], c.get("retry_count", 0)) for c in cases] == [("2", 1), ("1", 0)]


@pytest.mark.parametrize(("owner", "hook"), [
    ("scenario", "before"), ("scenario", "after"), ("step", "before"), ("step", "after"),
])
def test_failed_cucumber_hooks_fail_the_scenario_with_the_hook_error(owner, hook):
    step = {"result": {"status": "skipped" if hook == "before" else "passed", "duration": 2_000_000}}
    scenario = {"name": "example", "steps": [step]}
    target = scenario if owner == "scenario" else step
    target[hook] = [{"match": {"location": "h"}, "result": {
        "status": "failed", "error_message": "hook failed\ntrace", "duration": 3_000_000,
    }}]
    case, = parse_cucumber_json(json.dumps([{"elements": [scenario]}]), "run")
    assert case["status"] == "FAILED"
    assert "hook failed" in case["error_message"]
    assert case["stack_trace"] == "hook failed\ntrace"
    assert case["duration_ms"] == 5


@pytest.mark.parametrize(("expected", "outcome", "final", "status"), [
    ("failed", "expected", "failed", "PASSED"),
    ("failed", "unexpected", "passed", "FAILED"),
    ("passed", "expected", "passed", "PASSED"),
    ("passed", "unexpected", "failed", "FAILED"),
    ("passed", "flaky", "passed", "PASSED"),
    ("skipped", "skipped", "skipped", "SKIPPED"),
    ("passed", "unexpected", "timedOut", "BROKEN"),
])
def test_playwright_respects_expected_failures(expected, outcome, final, status):
    test = {"expectedStatus": expected, "status": outcome, "results": [{"status": final}]}
    report = {"suites": [{"specs": [{"title": "check", "tests": [test]}]}]}
    case, = parse_playwright_json(json.dumps(report), "run")
    assert case["status"] == status
    assert case["is_flaky"] is (outcome == "flaky")
