"""TM-1 I1: update on import (``POST /cases/import?mode=upsert``), judged row by row.

The import could only create. With ``mode=upsert`` a row whose ``ID`` names a
case of the project updates it, when the row's ``Version`` is the case's
current version. These tests pin the judgement (``plan_update``) without a
database; ``tests/integration/test_test_case_import_postgres.py`` applies an
edited export on a real one.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.core import test_library_vocab as V
from app.services import test_case_import_service as svc

FILE = "cases.csv"


def _stored(**overrides):
    base = dict(
        id=uuid.uuid4(), version=3, status="active", title="Pay by card", tags=["smoke"],
        steps=[{"step_number": 1, "action": "Open the basket", "expected_result": "Two items"}],
        parameters=[{"name": "password", "value": "s3cret", "mode": "masked", "masked": True}],
        feature_area="Checkout", objective="A payment succeeds", preconditions=None, expected_result="Paid",
        suite_name="Checkout", description=None, test_data=None,
        test_type="functional", priority="high", severity="major", is_automated=False,
        automation_status="not_automated",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _plan(stored, raw, *, columns=None, seen=None):
    raw = {"case_id": str(stored.id), "version": str(stored.version), "title": stored.title, **raw}
    columns = set(raw) | set(columns or ())
    check = svc.check_row(2, raw)
    return svc.plan_update(check, raw, columns, {stored.id: stored}, {} if seen is None else seen, FILE)


def test_upsert_reads_id_and_version_and_the_default_mode_ignores_them():
    content = b"ID,Version,Title\r\nabc,1,Pay by card\r\n"
    default = svc.parse_upload(FILE, content)
    upsert = svc.parse_upload(FILE, content, upsert=True)
    assert set(default.ignored) == {"ID", "Version"} and "case_id" not in default.rows[0][1]
    assert {"ID", "Version"} <= set(upsert.recognised) and upsert.rows[0][1]["case_id"] == "abc"
    assert not set(V.IMPORT_UPSERT_HEADERS) & set(V.IMPORT_HEADERS)


def test_a_row_equal_to_the_stored_case_is_unchanged():
    stored = _stored()
    planned = _plan(stored, {"objective": "A payment succeeds", "priority": "high", "tags": "smoke"})
    assert planned.result["outcome"] == "unchanged" and planned.payload is None
    assert planned.result["case_id"] == stored.id


def test_only_changed_fields_are_sent_at_the_stored_version():
    stored = _stored()
    planned = _plan(stored, {"objective": "A new objective", "priority": "P0", "tags": "smoke"})
    assert planned.result["outcome"] == "update"
    assert planned.result["changed_fields"] == ["objective", "priority"]
    sent = planned.payload.model_dump(exclude_unset=True)
    assert sent == {"expected_version": 3, "objective": "A new objective", "priority": "critical",
                    "change_summary": "Imported from cases.csv (row 2)"}


def test_an_empty_text_cell_clears_and_an_empty_vocabulary_cell_keeps():
    stored = _stored()
    planned = _plan(stored, {}, columns={"objective", "priority", "severity", "is_automated"})
    assert planned.result["changed_fields"] == ["objective"], "blank Priority is not 'medium'"
    assert planned.payload.model_dump(exclude_unset=True)["objective"] is None


def test_a_column_the_file_does_not_have_is_left_alone():
    stored = _stored()
    planned = _plan(stored, {})
    assert planned.result["outcome"] == "unchanged", "no Objective / Tags / Steps JSON column: nothing cleared"


def test_the_v1_steps_column_never_replaces_steps_and_says_so():
    stored = _stored()
    planned = _plan(stored, {"steps": "Step 1: something else"})
    assert planned.result["outcome"] == "unchanged"
    assert V.IMPORT_WARN_STEPS_V1 in planned.result["warnings"]


def test_steps_json_updates_steps_with_their_expected_results():
    stored = _stored()
    cell = '[{"action":"Open the basket","expected_result":"Two items"},{"action":"Pay","expected_result":"Paid"}]'
    planned = _plan(stored, {"steps_json": cell})
    assert planned.result["changed_fields"] == ["steps"]
    steps = planned.payload.model_dump(exclude_unset=True)["steps"]
    assert [(s["action"], s["expected_result"]) for s in steps] == [("Open the basket", "Two items"), ("Pay", "Paid")]
    same = _plan(stored, {"steps_json": '[{"action":"Open the basket","expected_result":"Two items"}]'})
    assert same.result["outcome"] == "unchanged"


def test_a_masked_parameter_exported_without_its_value_is_no_change():
    stored = _stored()
    exported = '[{"name":"password","value":null,"mode":"masked","masked":true}]'
    assert _plan(stored, {"parameters_json": exported}).result["outcome"] == "unchanged"
    typed = '[{"name":"password","value":"new","mode":"masked","masked":true}]'
    assert _plan(stored, {"parameters_json": typed}).result["changed_fields"] == ["parameters"]


def test_a_stale_version_is_a_conflict_and_sends_nothing():
    stored = _stored()
    planned = _plan(stored, {"version": "2", "objective": "Must not be written"})
    assert planned.result["outcome"] == "conflict" and planned.payload is None
    assert planned.result["reasons"] == [V.IMPORT_ROW_CONFLICT.format(current=3, expected=2)]


@pytest.mark.parametrize("version", ["", "abc", "0", "-1", "1.5"])
def test_a_missing_or_unreadable_version_is_invalid(version):
    planned = _plan(_stored(), {"version": version, "objective": "x"})
    assert planned.result["outcome"] == "invalid" and V.IMPORT_ROW_VERSION in planned.result["reasons"]


def test_a_workbook_number_cell_is_a_version():
    assert _plan(_stored(), {"version": "3.0"}).result["outcome"] == "unchanged"


@pytest.mark.parametrize("case_id", ["not-a-uuid", str(uuid.uuid4())])
def test_an_id_that_is_no_case_of_the_project_reads_the_same(case_id):
    planned = _plan(_stored(), {"case_id": case_id})
    assert planned.result["outcome"] == "invalid" and planned.result["reasons"] == [V.IMPORT_ROW_ID]
    assert planned.result["case_id"] is None, "nothing about another project's case is answered"


def test_the_same_id_twice_updates_once():
    stored, seen = _stored(), {}
    first = _plan(stored, {"objective": "one"}, seen=seen)
    second = _plan(stored, {"objective": "two"}, seen=seen)
    assert first.result["outcome"] == "update"
    assert second.result["outcome"] == "invalid"
    assert second.result["reasons"] == [V.IMPORT_ROW_ID_REPEATED.format(row=2)]


def test_a_retired_case_is_not_edited():
    from app.services.test_management_service import RETIRED_STATES

    retired = next(iter(RETIRED_STATES))
    planned = _plan(_stored(status=retired), {"objective": "x"})
    assert planned.result["outcome"] == "invalid" and planned.payload is None


def test_status_is_never_applied_and_only_a_different_one_is_mentioned():
    stored = _stored(status="active")
    same = _plan(stored, {"status": "active"})
    other = _plan(stored, {"status": "approved"})
    assert same.result["warnings"] == []
    assert other.result["warnings"] == [V.IMPORT_WARN_STATUS_UPDATE.format(value="approved")]
    assert other.result["outcome"] == "unchanged"


def test_an_invalid_row_is_invalid_before_anything_else():
    planned = _plan(_stored(), {"title": "x", "priority": "urgent"})
    assert planned.result["outcome"] == "invalid" and planned.payload is None
