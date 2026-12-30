"""Lossless ("v2") exports of authored test cases: Excel, CSV and JSON (TM-2 E1).

The v1 workbook (``GET /cases/export/excel``) writes a step as its action
alone, so each step's expected result, the test data and the parameters never
left the product. The v2 formats keep the v1 columns in their places (1-21)
and append ``Test Data``, ``Steps JSON``, ``Parameters JSON``, ``Owner`` and
``External Ref``; the import (``test_case_import_service``) reads those back, so
a file exported here imports without losing a step's expected result, and one
that nobody edited changes nothing.

Rules every format follows:

* The rows are the case list's rows: the caller passes the statement filters
  the list and the v1 export already share.
* A masked parameter's value never leaves (``mask_parameters``): the row keeps
  its name, ``masked: true`` and ``value: null``.
* Stored text is untrusted. A spreadsheet cell that starts like a formula is
  written inert: the workbook with the v1 export's one leading ``'`` (which
  the import removes again), the CSV by the same rule. JSON cells
  (``Steps JSON``, ``Parameters JSON``) start with ``[`` and are never escaped,
  so they parse as written. The JSON document carries the text as stored.
* ``Owner`` is a username: the assignee, or the author of a case without one.
* ``Requirements`` (JSON: ``requirements``) comes after them, while requirement
  links are on for the project, and then ``Folder path`` (JSON:
  ``folder_path``), while it has folders on (TM-6 L1).
* The workbook has a second sheet with one step per row, to read. The import
  reads the first sheet only.
* A ``Field: <name>`` column for each of the project's own fields is last, in
  the project's order (TM-6 L3). The JSON document lists the fields as
  ``custom_fields`` and each case has its values by the field's key. A person is
  written as their username.

Read-only: nothing here writes, flushes or commits.
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.test_library_vocab import (
    EXCEL_MAX_CELL_CHARS,
    EXPORT_APPENDED_HEADERS,
    EXPORT_JSON_SCHEMA_VERSION,
    EXPORT_V2_APPENDED_HEADERS,
    EXPORT_V2_CELL_TOO_LONG,
    FOLDER_HEADER,
    FORMULA_PREFIXES,
    REQUIREMENTS_HEADER,
    STEPS_SHEET,
    STEPS_SHEET_HEADERS,
)
from app.models.postgres import ManagedTestCase
from app.services.case_last_run_service import last_runs
from app.services.csv_safe import CSV_BOM
from app.services.test_case_field_service import usernames
from app.services.shared_step_vocab import link_keys, link_of
from app.services.test_case_field_vocab import HEADER_PREFIX, LIST_SEPARATOR, USER, Field, people_in
from app.services.test_case_file_columns import requirements_cell
from app.services.test_case_folder_service import paths_of
from app.services.test_case_lifecycle_service import requirement_links_of_cases
from app.services.test_case_parameters import mask_parameters

#: Columns 1-18 of the v1 workbook, in its order (pinned by the export tests).
V1_HEADERS: tuple[str, ...] = (
    "Title", "Status", "Type", "Priority", "Severity",
    "Feature Area", "Objective", "Preconditions", "Steps", "Expected Result",
    "Automated", "Automation Status", "AI Generated", "AI Quality Score",
    "Last Execution Status", "Tags", "Version", "Created At",
)
V2_HEADERS: tuple[str, ...] = (*V1_HEADERS, *EXPORT_APPENDED_HEADERS, *EXPORT_V2_APPENDED_HEADERS)

_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")     # = test_management_exports._strip_control_chars

MEDIA_TYPES = {
    "xlsx-v2": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv; charset=utf-8",
    "json": "application/json",
}
FILE_NAMES = {"xlsx-v2": "test-cases-v2.xlsx", "csv": "test-cases.csv", "json": "test-cases.json"}


def case_export_statement() -> Select:
    """Every stored column a v2 row needs, newest case first (the v1 export's order)."""
    return select(
        ManagedTestCase.id,
        ManagedTestCase.title,
        ManagedTestCase.status,
        ManagedTestCase.test_type,
        ManagedTestCase.priority,
        ManagedTestCase.severity,
        ManagedTestCase.feature_area,
        ManagedTestCase.objective,
        ManagedTestCase.description,
        ManagedTestCase.preconditions,
        ManagedTestCase.steps,
        ManagedTestCase.expected_result,
        ManagedTestCase.test_data,
        ManagedTestCase.parameters,
        ManagedTestCase.is_automated,
        ManagedTestCase.automation_status,
        ManagedTestCase.ai_generated,
        ManagedTestCase.ai_quality_score,
        ManagedTestCase.tags,
        ManagedTestCase.suite_name,
        ManagedTestCase.folder_id,
        ManagedTestCase.custom_fields,
        ManagedTestCase.version,
        ManagedTestCase.created_at,
        ManagedTestCase.external_ref,
        func.coalesce(ManagedTestCase.assignee_id, ManagedTestCase.author_id).label("owner_id"),
    ).order_by(ManagedTestCase.created_at.desc())


def _text(value: Any) -> Optional[str]:
    return None if value is None else str(value)


def normalised_steps(steps: Any) -> list[dict]:
    """The stored steps as ``{step_number, action, expected_result}``, renumbered 1..n.

    A stored step that is not an object, or has no action, is left out: the
    same rule the editor applies ("a step with no action is dropped"). A step
    from shared steps also says which and at which version (TM-6 L2).
    """
    result: list[dict] = []
    if not isinstance(steps, list):
        return result
    for step in steps:
        if not isinstance(step, dict):
            continue
        action = str(step.get("action") or "").strip()
        if not action:
            continue
        expected = step.get("expected_result")
        result.append({
            "step_number": len(result) + 1,
            "action": action,
            "expected_result": str(expected) if expected not in (None, "") else None,
            **link_keys(link_of(step)),
        })
    return result


async def case_records(db: AsyncSession, rows: Sequence[Any], *, folders: bool = False,
                       fields: Sequence[Field] = (), requirements: bool = False, last_run: bool = True) -> list[dict]:
    """The rows of :func:`case_export_statement` as records, each with how its case's last run went.

    ``folders`` (they are on for the project): each record also has its ``folder_path``.
    ``requirements`` (their links are on): each record also has its ``requirements``.
    ``fields``: the project's own fields in use; each record has ``custom_fields``, every field with its
    value (``None`` for none), a person by username.
    ``last_run=False``: the caller does not need how the last run went, and it is not read."""
    ran = await last_runs(db, [row.id for row in rows]) if last_run else {}
    names = await usernames(db, {
        *(str(row.owner_id) for row in rows if row.owner_id is not None),
        *(one for row in rows for one in people_in(fields, row.custom_fields or {})),
    })
    records = [
        case_record(row, ran[row.id].status if row.id in ran else None, owner=names.get(str(row.owner_id)))
        for row in rows
    ]
    if requirements:
        links = await requirement_links_of_cases(db, [row.id for row in rows])
        for row, record in zip(rows, records):
            record["requirements"] = links[row.id]
    if folders:
        paths = await paths_of(db, (row.folder_id for row in rows))
        for row, record in zip(rows, records):
            record["folder_path"] = paths.get(row.folder_id)
    if fields:
        for row, record in zip(rows, records):
            values = row.custom_fields or {}
            record["custom_fields"] = {
                field: names.get(str(values.get(field.key))) if field.type == USER else values.get(field.key)
                for field in fields
            }
    return records


def headers_of(records: Sequence[dict]) -> tuple[str, ...]:
    """The columns of a sheet with these records, in the order of :func:`cells_of`."""
    return tuple(cells_of(records[0])) if records else V2_HEADERS


def case_record(row: Any, last_run_status: Optional[str], *, owner: Optional[str] = None) -> dict:
    """One case as the JSON export writes it (and the base of a spreadsheet row)."""
    created_at = getattr(row, "created_at", None)
    tags = getattr(row, "tags", None)
    return {
        "id": str(row.id),
        "title": row.title,
        "status": _text(row.status.value if hasattr(row.status, "value") else row.status),
        "version": row.version,
        "test_type": row.test_type,
        "priority": row.priority,
        "severity": row.severity,
        "feature_area": row.feature_area,
        "objective": row.objective,
        "description": row.description,
        "preconditions": row.preconditions,
        "steps": normalised_steps(row.steps),
        "expected_result": row.expected_result,
        "test_data": row.test_data,
        "parameters": mask_parameters(row.parameters) or [],
        "tags": [str(tag) for tag in tags] if isinstance(tags, list) else [],
        "suite": row.suite_name,
        "owner": owner,
        "external_ref": row.external_ref,
        "is_automated": bool(row.is_automated),
        "automation_status": row.automation_status,
        "ai_generated": bool(row.ai_generated),
        "ai_quality_score": row.ai_quality_score,
        "last_execution_status": last_run_status,
        "created_at": created_at.astimezone(timezone.utc).isoformat() if isinstance(created_at, datetime) else None,
    }


def _steps_text(steps: Sequence[dict]) -> str:
    """The v1 ``Steps`` cell: actions only, kept so a v1 reader still works."""
    return "; ".join(f"Step {step['step_number']}: {step['action']}" for step in steps)


def _json_cell(value: Sequence[dict]) -> str:
    return json.dumps(list(value), ensure_ascii=False, separators=(",", ":")) if value else ""


def _field_cell(value: Any) -> Any:
    return "" if value is None else f"{LIST_SEPARATOR} ".join(value) if isinstance(value, list) else value


def cells_of(record: dict) -> dict[str, Any]:
    """One record as column header -> cell, in the order of the columns. Text is as stored (not yet escaped).

    The import compares a row with these cells, so what nobody edited is no change."""
    created = record["created_at"]
    cells = dict(zip(V2_HEADERS, [
        record["title"], record["status"], record["test_type"], record["priority"], record["severity"],
        record["feature_area"] or "", record["objective"] or "", record["preconditions"] or "",
        _steps_text(record["steps"]), record["expected_result"] or "",
        "Yes" if record["is_automated"] else "No", record["automation_status"],
        "Yes" if record["ai_generated"] else "No", record["ai_quality_score"],
        record["last_execution_status"] or "", ", ".join(record["tags"]), record["version"],
        created[:10] if created else "",
        record["id"], record["suite"] or "", record["description"] or "",
        record["test_data"] or "", _json_cell(record["steps"]), _json_cell(record["parameters"]),
        record["owner"] or "", record["external_ref"] or "",
    ], strict=True))
    if "requirements" in record:
        cells[REQUIREMENTS_HEADER] = requirements_cell(record["requirements"])
    if "folder_path" in record:
        cells[FOLDER_HEADER] = record["folder_path"] or ""
    for field, value in record.get("custom_fields", {}).items():
        cells[HEADER_PREFIX + field.name] = _field_cell(value)
    return cells


#: The cells that hold JSON: written as they are, never formula-escaped.
_JSON_COLUMNS = frozenset({"Steps JSON", "Parameters JSON"})


def file_cells(record: dict) -> dict[str, Any]:
    """:func:`cells_of` as both files write them: what looks like a formula made inert, except in a JSON cell."""
    return {
        header: _XML_INVALID.sub("", value) if header in _JSON_COLUMNS else _excel_cell(value)
        for header, value in cells_of(record).items()
    }


def _excel_cell(value: Any) -> Any:
    """= ``test_management_exports._excel_text`` for text; a number or ``None`` passes through."""
    if not isinstance(value, str):
        return value
    value = _XML_INVALID.sub("", value)
    if value.lstrip().startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def to_xlsx(records: Sequence[dict]) -> bytes:
    """The v2 workbook. 422 when a cell is longer than Excel's limit: it would be cut without a word.

    Written row by row to disk: a background export of 50,000 cases holds no sheet in memory."""
    import openpyxl
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Alignment, Font, PatternFill

    for record in records:                                 # before the first row is written
        if any(isinstance(value, str) and len(value) > EXCEL_MAX_CELL_CHARS for value in file_cells(record).values()):
            raise HTTPException(status_code=422, detail=EXPORT_V2_CELL_TOO_LONG)
    workbook = openpyxl.Workbook(write_only=True)
    sheet, steps = workbook.create_sheet("Test Cases"), workbook.create_sheet(STEPS_SHEET)
    fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
    font = Font(bold=True, color="FFFFFF", size=11)
    for page, headers in ((sheet, headers_of(records)), (steps, STEPS_SHEET_HEADERS)):
        row = []
        for header in headers:
            cell = WriteOnlyCell(page, value=header)
            cell.font, cell.fill = font, fill
            cell.alignment = Alignment(horizontal="center", vertical="center")
            row.append(cell)
        page.append(row)
    for record in records:
        sheet.append(list(file_cells(record).values()))
        for step in record["steps"]:
            steps.append([
                record["id"], _excel_cell(record["title"]), step["step_number"], _excel_cell(step["action"]),
                _excel_cell(step["expected_result"]),
            ])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def to_csv(records: Sequence[dict]) -> bytes:
    """UTF-8 with a BOM and CRLF rows; every field is quoted.

    Text cells follow the WORKBOOK's rule (one leading ``'`` before a formula
    character), not ``csv_safe``'s: the import removes exactly that one ``'``,
    so the file round-trips, and ``csv_safe`` also marks segments after a
    ``;`` inside a cell, which would break the JSON cells.
    """
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(headers_of(records))
    for record in records:
        writer.writerow(["" if value is None else value for value in file_cells(record).values()])
    return (CSV_BOM + buffer.getvalue()).encode("utf-8")


def _json_case(record: dict) -> dict:
    case = dict(record)
    if "requirements" in case:
        case["requirements"] = [
            {"key": link["requirement_key"], "title": link["requirement_title"], "link_type": link["link_type"]}
            for link in case["requirements"]
        ]
    if "custom_fields" in case:
        case["custom_fields"] = {
            field.key: value for field, value in case["custom_fields"].items() if value is not None
        }
    return case


def to_json(records: Sequence[dict], *, project_id: Any, exported_at: Optional[datetime] = None) -> bytes:
    """The schema-versioned document described by ``contracts/test-management/test-cases-export.v1.schema.json``."""
    moment = exported_at or datetime.now(timezone.utc)
    document = {
        "kind": "testlookup.test_cases",
        "schema_version": EXPORT_JSON_SCHEMA_VERSION,
        "exported_at": moment.astimezone(timezone.utc).isoformat(),
        "project_id": str(project_id) if project_id else None,
        "count": len(records),
        **({"custom_fields": [{"key": field.key, "name": field.name, "type": field.type}
                              for field in records[0]["custom_fields"]]}
           if records and "custom_fields" in records[0] else {}),
        "cases": [_json_case(record) for record in records],
    }
    return json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")


def render(fmt: str, records: Sequence[dict], *, project_id: Any) -> bytes:
    if fmt == "csv":
        return to_csv(records)
    if fmt == "json":
        return to_json(records, project_id=project_id)
    return to_xlsx(records)
