"""TM-2 E1 + TM-1 I2: the lossless export formats, and the import that reads them back.

The v1 workbook wrote a step as its action alone and the import set every
step's expected result to empty, so an export followed by an import lost each
step's expected result, the test data and the parameters. ``GET
/api/v1/test-management/cases/export/v2`` (``xlsx-v2`` / ``csv`` / ``json``)
keeps columns 1-21 where they were and appends ``Test Data``, ``Steps JSON``
and ``Parameters JSON``; ``test_case_import_service`` reads those back.
"""
from __future__ import annotations

import io
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

openpyxl = pytest.importorskip("openpyxl")

from app.core import test_library_vocab as V  # noqa: E402
from app.services import test_case_export_service as export_service  # noqa: E402
from app.services import test_case_import_service as import_service  # noqa: E402

STEPS = [
    {"step_number": 1, "action": "Open the basket; then =SUM(A1)", "expected_result": "Two items, total 40"},
    {"step_number": 2, "action": "Pay by card", "expected_result": None},
]
PARAMETERS = [
    {"name": "user", "value": "anna", "mode": None, "masked": False},
    {"name": "password", "value": "hunter2", "mode": "masked", "masked": True},
]


def _row(**overrides):
    base = dict(
        id=uuid.uuid4(), title="=Pay by card", status="active", test_type="functional", priority="high",
        severity="major", feature_area="Checkout", objective="A card payment succeeds", description="-desc",
        preconditions="A basket with two items", steps=STEPS, expected_result="The order is confirmed",
        test_data="card 4111", parameters=PARAMETERS, is_automated=False, automation_status="not_automated",
        ai_generated=False, ai_quality_score=None, tags=["smoke", "pay"],
        suite_name="Checkout", version=3, created_at=datetime(2026, 10, 1, 9, 30, tzinfo=timezone.utc),
        external_ref="testrail:C12", owner_id=None, custom_fields=None, folder_id=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _records(*rows):
    return [export_service.case_record(row, None) for row in (rows or (_row(),))]


# ── the record ────────────────────────────────────────────────────────────────


def test_record_keeps_each_steps_expected_result_and_never_a_masked_value():
    record = _records()[0]
    assert record["steps"] == [
        {"step_number": 1, "action": "Open the basket; then =SUM(A1)", "expected_result": "Two items, total 40"},
        {"step_number": 2, "action": "Pay by card", "expected_result": None},
    ]
    by_name = {p["name"]: p for p in record["parameters"]}
    assert by_name["user"]["value"] == "anna"
    assert by_name["password"]["value"] is None and by_name["password"]["masked"] is True
    assert "hunter2" not in json.dumps(record)


def test_steps_without_an_action_are_dropped_and_the_rest_renumbered():
    steps = [{"step_number": 4, "action": "  "}, "not a step", {"step_number": 9, "action": "Pay"}]
    assert export_service.normalised_steps(steps) == [
        {"step_number": 1, "action": "Pay", "expected_result": None},
    ]
    assert export_service.normalised_steps(None) == []


# ── the three formats ─────────────────────────────────────────────────────────


def test_v2_headers_keep_columns_1_to_21_and_append_the_rest():
    assert export_service.V2_HEADERS[:18] == export_service.V1_HEADERS
    assert export_service.V2_HEADERS[18:21] == V.EXPORT_APPENDED_HEADERS
    assert export_service.V2_HEADERS[21:] == ("Test Data", "Steps JSON", "Parameters JSON", "Owner", "External Ref")
    assert {h.lower() for h in export_service.V2_HEADERS[21:]} <= set(V.IMPORT_HEADERS) | set(V.IMPORT_V2_HEADERS)


def test_workbook_escapes_formula_text_but_not_the_json_cells():
    sheet = openpyxl.load_workbook(io.BytesIO(export_service.to_xlsx(_records()))).active
    header = [cell.value for cell in sheet[1]]
    assert tuple(header) == export_service.V2_HEADERS
    row = {name: sheet.cell(row=2, column=i + 1).value for i, name in enumerate(header)}
    assert row["Title"] == "'=Pay by card" and row["Description"] == "'-desc"
    assert row["Steps"] == "Step 1: Open the basket; then =SUM(A1); Step 2: Pay by card"
    assert json.loads(row["Steps JSON"]) == export_service.case_record(_row(), None)["steps"]
    assert "hunter2" not in row["Parameters JSON"]
    assert row["Test Data"] == "card 4111"


def test_workbook_refuses_a_json_cell_longer_than_excel_holds():
    from fastapi import HTTPException

    long_steps = [{"step_number": 1, "action": "x" * (V.EXCEL_MAX_CELL_CHARS + 1), "expected_result": None}]
    with pytest.raises(HTTPException) as refused:
        export_service.to_xlsx(_records(_row(steps=long_steps)))
    assert refused.value.status_code == 422 and refused.value.detail == V.EXPORT_V2_CELL_TOO_LONG
    # csv and json have no such limit
    assert export_service.to_csv(_records(_row(steps=long_steps)))


@pytest.mark.parametrize("column", ["objective", "test_data", "description"])
def test_workbook_refuses_any_text_excel_would_cut(column):
    from fastapi import HTTPException

    longest = _records(_row(**{column: "x" * V.EXCEL_MAX_CELL_CHARS}))
    assert export_service.to_xlsx(longest)
    # The case that does not fit may be any of them, and its reader is told before a row is written.
    with pytest.raises(HTTPException) as refused:
        export_service.to_xlsx(longest + _records(_row(**{column: "x" * (V.EXCEL_MAX_CELL_CHARS + 1)})))
    assert refused.value.detail == V.EXPORT_V2_CELL_TOO_LONG


def test_the_workbooks_second_sheet_has_a_row_for_each_step():
    row, other = _row(), _row(title="Refund", steps=[])
    book = openpyxl.load_workbook(io.BytesIO(export_service.to_xlsx(_records(row, other))))
    assert book.sheetnames == ["Test Cases", export_service.STEPS_SHEET]
    assert [list(line) for line in book[export_service.STEPS_SHEET].iter_rows(values_only=True)] == [
        list(export_service.STEPS_SHEET_HEADERS),
        [str(row.id), "'=Pay by card", 1, "Open the basket; then =SUM(A1)", "Two items, total 40"],
        [str(row.id), "'=Pay by card", 2, "Pay by card", None],
    ]


def test_json_document_validates_against_the_published_schema():
    jsonschema = pytest.importorskip("jsonschema")
    schema_path = Path(__file__).resolve().parents[2] / "contracts/test-management/test-cases-export.v1.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    project_id = uuid.uuid4()
    document = json.loads(export_service.to_json(_records(_row(), _row(steps=None, parameters=None, tags=None)),
                                                 project_id=project_id))
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.Draft202012Validator(schema).validate(document)
    assert document["schema_version"] == V.EXPORT_JSON_SCHEMA_VERSION == schema["properties"]["schema_version"]["const"]
    assert document["count"] == 2 and document["project_id"] == str(project_id)
    assert document["cases"][0]["title"] == "=Pay by card", "JSON carries the text as stored"

    leaked = json.loads(json.dumps(document))
    leaked["cases"][0]["parameters"][1]["value"] = "hunter2"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.Draft202012Validator(schema).validate(leaked)


# ── the round trip: export -> import keeps every step's expected result ───────


@pytest.mark.parametrize("fmt,file_name", [("csv", "cases.csv"), ("xlsx-v2", "cases.xlsx")])
def test_an_exported_file_imports_with_nothing_lost(fmt, file_name):
    content = export_service.render(fmt, _records(), project_id=None)
    parsed = import_service.parse_upload(file_name, content)
    assert parsed.unknown == [], "every v2 column is one the import knows"
    assert {"Steps JSON", "Parameters JSON", "Test Data"} <= set(parsed.recognised)
    (number, raw), = parsed.rows
    check = import_service.check_row(number, raw)
    assert check.reasons == []
    assert check.fields["title"] == "=Pay by card", "the export's one leading ' is removed again"
    assert check.fields["description"] == "-desc"
    assert check.fields["steps"] == [
        {"step_number": 1, "action": "Open the basket; then =SUM(A1)", "expected_result": "Two items, total 40"},
        {"step_number": 2, "action": "Pay by card", "expected_result": ""},
    ]
    assert check.fields["test_data"] == "card 4111"
    assert check.fields["parameters"] == [
        {"name": "user", "value": "anna", "mode": None, "masked": False},
        {"name": "password", "value": None, "mode": "masked", "masked": True},
    ]
    assert check.status == "active", "Status is still reported and never applied"

    from app.models.schemas import ManagedTestCaseCreate

    payload = ManagedTestCaseCreate(project_id=uuid.uuid4(), **check.fields)
    assert [s.expected_result for s in payload.steps] == ["Two items, total 40", ""]


def test_a_v1_file_still_imports_as_before():
    content = "Title,Steps\r\nPay by card,Step 1: open; Step 2: pay\r\n".encode()
    (number, raw), = import_service.parse_upload("v1.csv", content).rows
    check = import_service.check_row(number, raw)
    assert check.reasons == [] and "parameters" not in check.fields
    assert [s["action"] for s in check.fields["steps"]] == ["open", "pay"]


@pytest.mark.parametrize("cell", [
    "not json", "{}", '["a step"]', '[{"expected_result": "x"}]', '[{"action": "  "}]',
    '[{"action": "pay", "expected_result": 5}]',
])
def test_an_unreadable_steps_json_cell_is_the_rows_reason_never_a_silent_loss(cell):
    check = import_service.check_row(2, {"title": "Pay by card", "steps": "Step 1: pay", "steps_json": cell})
    assert check.reasons == [V.IMPORT_ROW_STEPS_JSON]


@pytest.mark.parametrize("cell", ["nope", '[{"value": "x"}]', '[{"name": "a", "masked": "yes"}]',
                                  '[{"name": "a", "value": 1}]'])
def test_an_unreadable_parameters_json_cell_is_the_rows_reason(cell):
    check = import_service.check_row(2, {"title": "Pay by card", "parameters_json": cell})
    assert check.reasons == [V.IMPORT_ROW_PARAMETERS_JSON]


# ── the route ─────────────────────────────────────────────────────────────────


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Session:
    def __init__(self, rows):
        self.rows, self.statements = rows, []

    async def execute(self, stmt, *_a, **_k):
        self.statements.append(stmt)
        return _Rows(self.rows)


@pytest.fixture
def scoped(monkeypatch):
    from app.routers import test_management_exports as exports

    project_id = uuid.uuid4()
    calls: list = []

    async def _scope(_db, _user, raw):
        calls.append(raw)
        return project_id, None

    async def _never_ran(_db, _case_ids):
        return {}

    monkeypatch.setattr(exports, "resolve_project_scope", _scope)
    # Its own queries: tests/integration/test_case_last_run_postgres.py.
    monkeypatch.setattr(export_service, "last_runs", _never_ran)
    # TM-6: folders off, as this file's fake session has no flag to read (on: test_test_case_folders_unit.py).
    monkeypatch.setattr("app.services.test_case_folder_service.folders_enabled", AsyncMock(return_value=False))
    monkeypatch.setattr("app.services.test_case_field_service.fields_enabled", AsyncMock(return_value=False))
    monkeypatch.setattr("app.services.requirement_traceability_service.traceability_enabled",
                        AsyncMock(return_value=False))
    return project_id, calls


async def _export(fmt, rows, project_id, **kwargs):
    from app.routers.test_management_exports import export_test_cases_v2

    session = _Session(rows)
    user = SimpleNamespace(id=uuid.uuid4(), role="QA_ENGINEER")
    response = await export_test_cases_v2(
        format=fmt, project_id=project_id, status=None, test_type=None, priority=None, search=None,
        owner=None, automation=None, requirement=None, db=session, current_user=user, **kwargs,
    )
    return response, session


@pytest.mark.asyncio
@pytest.mark.parametrize("fmt", V.EXPORT_V2_FORMATS)
async def test_route_answers_each_format_scoped_to_the_project(fmt, scoped):
    project_id, calls = scoped
    response, session = await _export(fmt, [_row()], project_id)
    assert calls == [str(project_id)], "the project-scope check ran"
    assert response.media_type == export_service.MEDIA_TYPES[fmt]
    assert export_service.FILE_NAMES[fmt] in response.headers["content-disposition"]
    compiled = str(session.statements[-1].compile(compile_kwargs={"literal_binds": False}))
    assert "managed_test_cases.project_id =" in compiled
    assert b"hunter2" not in response.body


@pytest.mark.asyncio
async def test_route_refuses_an_unknown_format_after_the_scope_check(scoped):
    from fastapi import HTTPException

    project_id, calls = scoped
    with pytest.raises(HTTPException) as refused:
        await _export("pdf", [_row()], project_id)
    assert refused.value.status_code == 422 and refused.value.detail == V.EXPORT_V2_FORMAT_INVALID
    assert calls == [str(project_id)]


@pytest.mark.asyncio
async def test_route_answers_nothing_to_a_member_of_no_project(monkeypatch):
    from app.routers import test_management_exports as exports

    async def _no_project(*_a, **_k):
        return None, []

    monkeypatch.setattr(exports, "resolve_project_scope", _no_project)
    response, session = await _export("json", [_row()], None)
    assert response.body == b"" and session.statements == []
