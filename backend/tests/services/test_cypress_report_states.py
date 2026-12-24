"""How a Cypress (Mochawesome) test's state is read when the report carries it only as flags."""
from __future__ import annotations

import json

import pytest

from app.services.cypress_parser import parse_cypress_json


def cases(*tests, results=None) -> dict[str, str]:
    spec = {"file": "pay.cy.ts", "suites": [{"title": "Pay", "tests": list(tests)}]}
    report = json.dumps({"stats": {}, "results": [spec] if results is None else results(spec)})
    return {case["test_name"]: case["status"] for case in parse_cypress_json(report, "run-1")}


@pytest.mark.parametrize("flags, status", [
    ({"pass": True, "fail": False, "pending": False}, "PASSED"),
    ({"pass": False, "fail": True, "pending": False}, "FAILED"),
    ({"pass": False, "fail": False, "pending": True}, "SKIPPED"),
    ({"pass": False, "fail": False, "pending": False}, "BROKEN"),
])
def test_a_test_without_a_state_is_read_from_its_flags(flags, status):
    assert cases({"title": "pays", "state": None, **flags}) == {"pays": status}


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "product bug: _normalize_test (cypress_parser.py:300-312) reads pending, pass and fail but never the report's own "
    "skipped flag, so every test Mocha skipped after a failed hook is stored as BROKEN"))
def test_a_test_skipped_after_a_failed_hook_is_not_a_failure():
    """Mochawesome writes ``state: null, skipped: true`` for the tests a failed ``before`` hook kept from running."""
    skipped = {"title": "never ran", "state": None, "pass": False, "fail": False, "pending": False, "skipped": True}
    assert cases({"title": "pays", "state": "failed"}, skipped) == {"pays": "FAILED", "never ran": "SKIPPED"}


def test_entries_that_are_not_tests_do_not_cost_the_rest_of_the_report():
    def with_debris(spec):
        return ["not a file", {**spec, "suites": ["not a suite", *spec["suites"]]}, {"file": "empty.cy.ts"}]

    read = cases("not a test", {"title": "  ", "state": "passed"}, {"title": "pays", "state": "passed"}, results=with_debris)
    assert read == {"pays": "PASSED"}
