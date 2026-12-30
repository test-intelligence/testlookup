"""Regression controls for the four December exploratory import findings."""
from __future__ import annotations

import pytest

from app.services import test_case_import_service as service


@pytest.mark.parametrize("text", [
    "Step 1: Open\nStep 2: Pay",
    "Step 1: Open\r\nStep 2: Pay",
    "Step 1: Open; Step 2: Pay",
    "Open\nPay",
    "step 5: Open\n\n STEP 9: Pay",
])
def test_c1_numbered_and_plain_steps_keep_their_boundaries(text):
    assert service.parse_steps(text) == [
        {"step_number": 1, "action": "Open", "expected_result": ""},
        {"step_number": 2, "action": "Pay", "expected_result": ""},
    ]


def test_c1_action_semicolons_and_continuation_lines_are_preserved():
    steps = service.parse_steps("Step 1: Open; inspect\ncontinued text\nStep 2: Pay")
    assert [step["action"] for step in steps] == ["Open; inspect\ncontinued text", "Pay"]


def test_c1_steps_json_still_takes_precedence():
    checked = service.check_row(2, {
        "title": "Checkout", "steps": "Step 1: Open\nStep 2: Pay",
        "steps_json": '[{"action":"Read receipt","expected_result":"Paid"}]',
    })
    assert checked.reasons == []
    assert checked.fields["steps"] == [{"step_number": 1, "action": "Read receipt", "expected_result": "Paid"}]


@pytest.mark.parametrize("typed", ["TeamRed", " teamRED ", "teamred"])
def test_c3_custom_severity_warning_names_the_stored_value(typed):
    checked = service.check_row(2, {"title": "Checkout", "severity": typed})
    assert checked.reasons == []
    assert checked.fields["severity"] == "teamred"
    assert checked.warnings == [
        f"Severity '{typed.strip()}' is not one of blocker, critical, major, minor, trivial: imported as 'teamred'."
    ]


def test_c3_standard_severity_has_no_warning():
    checked = service.check_row(2, {"title": "Checkout", "severity": "major"})
    assert checked.fields["severity"] == "major"
    assert checked.warnings == []
