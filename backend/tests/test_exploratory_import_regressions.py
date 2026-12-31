"""December 30 exploratory QA C1-C4: file parsing and edit detection controls."""
import csv
import io

import pytest

from app.models.schemas import ManagedTestCaseCreate
from app.services import test_case_export_service as exports
from app.services import test_case_file_columns as columns
from app.services import test_case_import_changes as changes
from app.services import test_case_import_service as imports
from tests.test_test_case_export_v2 import _row


@pytest.mark.parametrize("separator", ["\n", "\r\n", "; ", ";\r\n"])
def test_c1_numbered_boundaries_keep_two_steps(separator):
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerows([["Title", "Steps"], ["Checkout", f"Step 1: Open; inspect{separator}Step 2: Pay"]])
    parsed = imports.parse_upload("cases.csv", text.getvalue().encode())
    number, raw = parsed.rows[0]
    assert imports.check_row(number, raw).fields["steps"] == [
        {"step_number": 1, "action": "Open; inspect", "expected_result": ""},
        {"step_number": 2, "action": "Pay", "expected_result": ""},
    ]


def test_c1_plain_lines_and_json_precedence():
    assert [s["action"] for s in imports.parse_steps("Open\n\nPay")] == ["Open", "Pay"]
    check = imports.check_row(2, {"title": "Checkout", "steps": "Step 1: Open\nStep 2: Pay",
                                  "steps_json": '[{"action":"JSON wins","expected_result":"Paid"}]'})
    assert check.fields["steps"] == [{"step_number": 1, "action": "JSON wins", "expected_result": "Paid"}]


@pytest.mark.parametrize("fmt,name", [("csv", "cases.csv"), ("xlsx-v2", "cases.xlsx")])
@pytest.mark.parametrize("slashes", [0, 1, 2, 3, 4])
@pytest.mark.parametrize("link_type", ["verifies", "partially_verifies", "related"])
def test_c2_requirement_keys_round_trip(fmt, name, slashes, link_type):
    keys = ["REQ-1" + "\\" * slashes, "A;B", "REQ-2", "Path\\part;end\\"]
    links = [{"requirement_key": key, "requirement_key_norm": key.upper(), "link_type": link_type} for key in keys]
    record = {**exports.case_record(_row(), None), "requirements": links}
    content = exports.render(fmt, [record], project_id=None)
    parsed = imports.parse_upload(name, content, requirements=True)
    number, raw = parsed.rows[0]
    check = imports.check_row(number, raw)
    assert check.reasons == []
    assert check.requirements == links


def test_c2_legacy_backslashes_are_not_reinterpreted():
    # Old files never escaped literal backslashes. Keep their established meaning.
    keys = [r"Path\part", r"Path\\part", "A;B"]
    links = columns.parse_requirements(r"Path\part; Path\\part; A\;B")
    assert [link["requirement_key"] for link in links] == keys


@pytest.mark.parametrize("tail", ["REQ\\", r"REQ\x"])
def test_c2_invalid_versioned_escapes_have_a_preview_reason(tail):
    check = imports.check_row(2, {"title": "Checkout", "requirements": "testlookup-requirements-v2:" + tail})
    assert len(check.reasons) == 1 and check.reasons[0].startswith("Requirements v2:")
    assert check.requirements is None


def test_c2_a_key_starting_with_the_format_marker_round_trips():
    links = [{"requirement_key": "testlookup-requirements-v2:REQ", "link_type": "verifies"}]
    assert columns.parse_requirements(columns.requirements_cell(links))[0]["requirement_key"] == links[0]["requirement_key"]


@pytest.mark.parametrize("severity", ["TeamRed", " teamRED ", "teamred"])
def test_c3_warning_names_the_value_that_will_be_stored(severity):
    check = imports.check_row(2, {"title": "Checkout", "severity": severity})
    payload = ManagedTestCaseCreate(project_id="00000000-0000-0000-0000-000000000001", **check.fields)
    assert payload.severity == "teamred"
    assert check.warnings == [
        f"Severity '{severity.strip()}' is not one of blocker, critical, major, minor, trivial: stored as 'teamred'."
    ]
    assert imports.check_row(2, {"title": "Checkout", "severity": "major"}).warnings == []


@pytest.mark.parametrize("text", ["'Tis ready", "''Tis ready", "'=literal"])
def test_c4_removing_a_literal_apostrophe_is_an_edit(text):
    raw = {"description": text[1:]}
    remaining, names = changes.edited(raw, set(raw), {"description": text})
    assert remaining == raw and names == set(raw)
    assert changes.edited({"description": text}, set(raw), {"description": text}) == ({}, set())
