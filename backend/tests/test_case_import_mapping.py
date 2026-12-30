"""TM-1 I4: what an import reads a file's own columns and values as (``core/case_import_mapping.py``).

1. A mapping has one spelling, whoever sends it, and each thing that is wrong with one has its own sentence.
2. The reader imports a column under the name the mapping gives it, leaves one out, and translates priorities and types.
3. The answer lists every column of the file with what became of it, the names on offer, and the different priorities
   and types with how many rows have each. A file without a Title column says so with that list.
4. A saved mapping is a saved view of one project and passes the same reader.
"""
from __future__ import annotations

import io
import json
import uuid

import pytest
from fastapi import HTTPException
from openpyxl import Workbook
from pydantic import ValidationError

from app.core import case_import_mapping as m
from app.core import test_library_vocab as v
from app.models.schemas import SavedViewCreate, SavedViewUpdate
from app.services import test_case_field_vocab as field_vocab
from app.services import test_case_import_file as reader
from app.services import test_case_import_service as svc
from app.services.test_case_field_vocab import Field

BROWSER = Field(key="browser", name="Browser", type="text")


def read(content: str | bytes, name: str = "cases.csv", mapping: dict | None = None, **asked) -> reader.ParsedImport:
    raw = content if isinstance(content, bytes) else content.encode("utf-8")
    return reader.parse_upload(name, raw, mapping=m.read_mapping(mapping or {}), **asked)


def states(report: dict) -> dict[str, tuple[str, str | None]]:
    return {one["name"]: (one["state"], one["reads_as"]) for one in report["columns"]}


# ── 1 ────────────────────────────────────────────────────────────────────────


def test_a_mapping_is_kept_in_one_spelling():
    mapping = m.read_mapping({
        "columns": {"  Case   name ": "title", "Reviewer": None, "Area": "FOLDER PATH", "Browser used": "field: Browser"},
        "values": {"priority": {"Must have": "P1", "Later": "LOW"}, "Type": {"Automated check": " Regression "}},
    })
    assert mapping.as_json() == {
        "columns": {"Case name": "Title", "Reviewer": None, "Area": "Folder path", "Browser used": "Field: Browser"},
        "values": {"Priority": {"Must have": "high", "Later": "low"}, "Type": {"Automated check": "regression"}},
    }
    assert m.read_mapping(mapping.as_json()) == mapping
    assert mapping.stored() == mapping.as_json()


@pytest.mark.parametrize("nothing", [{}, {"columns": None}, {"columns": {}, "values": {"Priority": {}}}])
def test_a_mapping_of_nothing_is_not_kept(nothing):
    assert m.read_mapping(nothing).stored() is None


@pytest.mark.parametrize(("value", "sentence"), [
    ([], m.SHAPE),
    ("Title", m.SHAPE),
    ({"column": {"A": "Title"}}, m.SHAPE),
    ({"columns": ["Title"]}, m.SHAPE),
    ({"columns": {"A": 1}}, m.SHAPE),
    ({"values": {"Priority": {"A": None}}}, m.SHAPE),
    ({"columns": {f"c{n}": None for n in range(m.MAX_COLUMNS + 1)}}, m.TOO_MANY),
    ({"values": {"Type": {f"t{n}": "e2e" for n in range(m.MAX_VALUES + 1)}}}, m.TOO_MANY),
    ({"columns": {"  ": "Title"}}, m.TOO_LONG),
    ({"columns": {"x" * (m.MAX_TEXT + 1): None}}, m.TOO_LONG),
    ({"columns": {"Name": "Titel"}}, m.UNKNOWN_COLUMN.format(name="Titel")),
    ({"columns": {"Name": "Field:  "}}, m.UNKNOWN_COLUMN.format(name="Field:")),
    ({"columns": {"Name": "Title", "Summary": "title"}}, m.SAME_COLUMN.format(name="Title", first="Name", second="Summary")),
    ({"columns": {"Name": "Title", " name": None}}, m.TWICE.format(name="name")),
    ({"values": {"Severity": {"Bad": "major"}}}, m.VALUE_COLUMN.format(name="Severity")),
    ({"values": {"Priority": {}, "priority": {}}}, None),
    ({"values": {"Priority": {"A": "low"}, "priority": {"B": "low"}}}, m.TWICE.format(name="Priority")),
    ({"values": {"Priority": {"Must": "urgent"}}}, m.NOT_A_PRIORITY.format(value="urgent")),
    ({"values": {"Type": {"Other": "e2e (web)"}}}, m.NOT_A_TYPE.format(value="e2e (web)")),
])
def test_what_is_wrong_with_a_mapping_is_said(value, sentence):
    if sentence is None:
        assert m.read_mapping(value).stored() is None
        return
    with pytest.raises(m.MappingError) as refused:
        m.read_mapping(value)
    assert str(refused.value) == sentence


def test_the_column_names_are_every_header_an_import_reads():
    read_headers = {**v.IMPORT_HEADERS, **v.IMPORT_V2_HEADERS, **v.IMPORT_FOLDER_HEADERS, **v.IMPORT_REQUIREMENT_HEADERS,
                    **v.IMPORT_UPSERT_HEADERS, "status": "status"}
    assert {m.header_key(name) for name in m.COLUMN_NAMES} == set(read_headers)
    assert {name: read_headers[m.header_key(name)] for name in m.VALUE_COLUMNS} == m.VALUE_COLUMNS
    assert m.FIELD_PREFIX == field_vocab.HEADER_PREFIX


@pytest.mark.parametrize("text", ["{", "[]", '"Title"', '{"columns": 1}', "[" * 100_000])
def test_a_mapping_in_a_request_that_is_none_is_refused(text):
    with pytest.raises(HTTPException) as refused:
        reader.mapping_of(text)
    assert (refused.value.status_code, refused.value.detail) == (
        422, {"code": "import_mapping_invalid", "message": m.SHAPE})


@pytest.mark.parametrize("text", [None, "", "  ", "{}"])
def test_a_request_without_a_mapping_maps_nothing(text):
    assert reader.mapping_of(text) == m.ImportMapping()


# ── 2 ────────────────────────────────────────────────────────────────────────


def test_a_column_is_read_as_the_name_it_is_given():
    parsed = read(
        "Case Name,Importance,Kind,Reviewer,Notes\nLogin works,Must have,Automated check,Ann,Old\n",
        mapping={"columns": {"case name": "Title", "Importance": "Priority", "Kind": "Type", "Notes": None},
                 "values": {"Priority": {"must HAVE": "high"}, "Type": {"Automated check": "regression"}}},
    )
    assert parsed.rows == [(2, {"title": "Login works", "priority": "high", "test_type": "regression"})]
    assert parsed.headers() == {"recognised": ["Case Name", "Importance", "Kind"], "ignored": ["Notes"], "unknown": ["Reviewer"]}
    assert states(parsed.mapping_report()) == {
        "Case Name": ("mapped", "Title"), "Importance": ("mapped", "Priority"), "Kind": ("mapped", "Type"),
        "Reviewer": ("unknown", None), "Notes": ("left_out", None),
    }


def test_a_mapped_column_comes_before_one_that_has_the_name():
    parsed = read("Title,Summary\nOld,New\n", mapping={"columns": {"Summary": "Title"}})
    assert parsed.rows == [(2, {"title": "New"})]
    assert states(parsed.mapping_report()) == {"Title": ("unknown", None), "Summary": ("mapped", "Title")}


def test_a_column_the_file_does_not_have_changes_nothing():
    parsed = read("Title,Priority\nLogin,P1\n", mapping={
        "columns": {"Case name": "Title", "Area": "Folder path"}, "values": {"Type": {"Other": "e2e"}}})
    assert parsed.rows == [(2, {"title": "Login", "priority": "P1"})]
    assert states(parsed.mapping_report()) == {"Title": ("read", "Title"), "Priority": ("read", "Priority")}


def test_a_column_the_project_or_the_mode_does_not_read_is_as_if_it_had_the_name():
    """``Folder path`` while folders are off and ``ID`` of an import that only adds cases, as without a mapping."""
    content = "Title,Area,Number,Web browser\nLogin,Checkout,7,Firefox\n"
    mapping = {"columns": {"Area": "Folder path", "Number": "ID", "Web browser": "Field: browser"}}
    off = read(content, mapping=mapping)
    assert off.fields == {"title"} and off.headers()["unknown"] == ["Area", "Web browser"] and off.headers()["ignored"] == ["Number"]
    on = read(content, mapping=mapping, folders=True, upsert=True, custom=[BROWSER])
    assert on.rows == [(2, {"title": "Login", "folder_path": "Checkout", "case_id": "7", "custom:browser": "Firefox"})]
    assert states(on.mapping_report()) == {
        "Title": ("read", "Title"), "Area": ("mapped", "Folder path"), "Number": ("mapped", "ID"),
        "Web browser": ("mapped", "Field: Browser")}


def test_a_workbook_is_mapped_the_same_way():
    book = Workbook()
    book.active.append(["Case\nname", "Level"])
    book.active.append(["Login works", 1])
    content = io.BytesIO()
    book.save(content)
    parsed = read(content.getvalue(), "cases.xlsx", {"columns": {"Case name": "Title", "Level": "Priority"},
                                                    "values": {"Priority": {"1": "critical"}}})
    assert parsed.rows == [(2, {"title": "Login works", "priority": "critical"})]


def test_a_mapped_value_wins_over_what_the_word_means_here():
    """``P1`` is High in TestLookup. A tool that counts from P1 needs it to be Critical."""
    parsed = read("Title,Priority\nA,P1\nB,'=P1\nC,low\n", mapping={"values": {"Priority": {"P1": "critical", "=P1": "high"}}})
    assert [row["priority"] for _number, row in parsed.rows] == ["critical", "high", "low"]


def test_a_row_is_judged_by_what_its_words_are_read_as():
    refused = svc.check_row(2, {"title": "Login works", "priority": "Must have", "test_type": "E2E (web)"})
    assert refused.reasons == [v.IMPORT_ROW_PRIORITY, v.IMPORT_ROW_TYPE]
    taken = svc.check_row(2, {"title": "Login works", "priority": " P0 ", "test_type": " E2E "})
    assert taken.reasons == [] and (taken.fields["priority"], taken.fields["test_type"]) == ("critical", "e2e")
    empty = svc.check_row(2, {"title": "Login works"})
    assert (empty.fields["priority"], empty.fields["test_type"]) == ("medium", "functional")


# ── 3 ────────────────────────────────────────────────────────────────────────


def test_the_priorities_and_types_of_the_file_are_counted():
    parsed = read(
        "Title,Priority,Type\nA,Must have,E2E\nB,must  have,e2e\nC,P1,E2E (web)\nD,  ,Other\nE,Someday,Other\n",
        mapping={"values": {"Priority": {"Someday": "low"}, "Type": {"Other": "functional"}}},
    )
    assert parsed.mapping_report()["values"] == [
        {"column": "Priority", "value": "Must have", "rows": 2, "mapped": False, "reads_as": None},
        {"column": "Priority", "value": "P1", "rows": 1, "mapped": False, "reads_as": "high"},
        {"column": "Priority", "value": "Someday", "rows": 1, "mapped": True, "reads_as": "low"},
        {"column": "Type", "value": "E2E", "rows": 2, "mapped": False, "reads_as": "e2e"},
        {"column": "Type", "value": "E2E (web)", "rows": 1, "mapped": False, "reads_as": None},
        {"column": "Type", "value": "Other", "rows": 2, "mapped": True, "reads_as": "functional"},
    ]


def test_the_report_has_a_limit_and_the_mapping_reaches_past_it():
    rows = "\n".join(f"Case {n},word {n}" for n in range(m.MAX_VALUES + 5))
    parsed = read(f"Title,Priority\n{rows}\nLast,{'x' * 300}\n",
                  mapping={"values": {"Priority": {f"word {m.MAX_VALUES + 4}": "low"}}})
    assert len(parsed.mapping_report()["values"]) == m.MAX_VALUES
    assert parsed.rows[m.MAX_VALUES + 4][1]["priority"] == "low"
    assert parsed.rows[-1][1]["priority"] == "x" * 300
    wide = read(",".join(["Title", *(f"Column {n}" for n in range(m.MAX_COLUMNS + 50))]) + "\nLogin\n")
    assert len(wide.mapping_report()["columns"]) == m.MAX_COLUMNS and len(wide.unknown) == m.MAX_COLUMNS + 50
    assert read(f"Title,{'x' * 300}\nLogin,1\n").mapping_report()["columns"][1]["name"] == "x" * m.MAX_TEXT


def test_the_names_on_offer_are_those_this_import_reads():
    plain = read("Title\nLogin\n").targets
    assert plain == [*v.IMPORT_TEMPLATE_HEADERS, "Steps JSON", "Parameters JSON", "Owner", "External Ref"]
    everything = read("Title\nLogin\n", upsert=True, folders=True, requirements=True, custom=[BROWSER], apply_status=True)
    assert everything.targets == [*m.COLUMN_NAMES, "Field: Browser"]
    assert states(read("Title,Status\nA,Active\n").mapping_report())["Status"] == ("ignored", None)
    assert states(read("Title,Status\nA,Active\n", apply_status=True).mapping_report())["Status"] == ("read", "Status")


@pytest.mark.parametrize("mapping", [{}, {"columns": {"Title": None}}])
def test_a_file_without_a_title_column_lists_its_columns(mapping):
    header = "Summary,Priority" if not mapping else "Title,Priority"
    with pytest.raises(reader.NoTitleColumn) as refused:
        read(f"{header}\nLogin,high\n", mapping=mapping)
    detail = refused.value.detail
    assert refused.value.status_code == 422
    assert (detail["code"], detail["message"]) == ("import_no_title_column", v.IMPORT_NO_TITLE_COLUMN)
    assert states(detail["mapping_report"]) == {
        header.split(",")[0]: ("left_out" if mapping else "unknown", None), "Priority": ("read", "Priority")}
    assert "Title" in detail["mapping_report"]["targets"] and json.dumps(detail)


def test_an_empty_file_has_no_columns_to_choose_from():
    with pytest.raises(reader.NoTitleColumn) as refused:
        read("\n\n")
    assert refused.value.report == {"columns": [], "targets": [], "values": []}


# ── 4 ────────────────────────────────────────────────────────────────────────


def saved(**over):
    return SavedViewCreate(**{
        "project_id": uuid.uuid4(), "name": "TestRail export", "page": "test_management",
        "filters": {"kind": "case_import_mapping", "columns": {"Case name": "title"}, "values": {"Priority": {"Must": "P1"}}},
        **over,
    })


def test_a_saved_mapping_passes_the_same_reader():
    stored = {"kind": "case_import_mapping", "columns": {"Case name": "Title"}, "values": {"Priority": {"Must": "high"}}}
    assert saved().filters == stored
    assert SavedViewUpdate(filters=stored).filters == stored


@pytest.mark.parametrize(("over", "sentence"), [
    ({"project_id": None}, m.SAVED_NEEDS_PROJECT),
    ({"page": "trends"}, m.SAVED_PAGE),
    ({"page": None}, m.SAVED_PAGE),
    ({"filters": {"kind": "case_import_mapping"}}, m.EMPTY),
    ({"filters": {"kind": "case_import_mapping", "columns": {"A": "Title"}, "q": "x"}}, m.SAVED_SHAPE),
    ({"filters": {"kind": "case_import_mapping", "columns": {"A": "{x}"}}}, m.UNKNOWN_COLUMN.format(name="{x}")),
])
def test_a_saved_mapping_that_cannot_be_used_is_refused(over, sentence):
    with pytest.raises(ValidationError) as refused:
        saved(**over)
    assert [error["msg"] for error in refused.value.errors()] == [sentence]


def test_a_full_mapping_fits_in_a_saved_view():
    """The bound of ``filters`` (32 KB) is on what is sent; a mapping of a wide export stays well under it."""
    columns = {f"Column number {n} of the other tool": None for n in range(m.MAX_COLUMNS)}
    values = {column: {f"Word {n} of the other tool": to for n in range(m.MAX_VALUES)}
              for column, to in (("Priority", "critical"), ("Type", "accessibility"))}
    assert saved(filters={"kind": "case_import_mapping", "columns": columns, "values": values}).filters["columns"] == columns
