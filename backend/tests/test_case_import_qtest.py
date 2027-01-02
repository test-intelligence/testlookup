"""TM-1 I5: a qTest Manager workbook of test cases read as a sheet of test cases.

1. A whole export: every case of it is a row, with its number, steps, module and fields. The columns, what each
   is read as, and qTest's own words for a priority.
2. Which rows are one case: merged cells, a name and number on every row, no number at all.
3. The sheets: one for each module, all cases in one, a sheet that is no list of cases. Where a row is from.
4. Which workbook is qTest's, and that any other workbook is read as it always was.
5. What the reader has no rule for is kept where somebody sees it.
6. What is too much, or made to be slow to read, is refused with its own sentence.
7. A case is found again by its number.

No workbook of a real qTest project was there: ``tests/qtest_workbooks.py`` says what these are built from.
"""
from __future__ import annotations

import io
import json
import uuid
import weakref
import zipfile

import pytest
from fastapi import HTTPException

from app.core import test_library_vocab as v
from app.core.case_import_mapping import ImportMapping
from app.services import test_case_import_file as reader
from app.services import test_case_import_qtest as qtest
from app.services import test_case_import_service as svc
from app.services import test_case_import_tools as tools
from app.worker import test_case_import_runner as runner
from tests.qtest_workbooks import COLUMNS, EXPORT, ONE_SHEET, book, case, repeated

NAME = "Test Cases.xlsx"


def parse(content: bytes, **reading) -> reader.ParsedImport:
    return reader.parse_upload(NAME, content, **{"folders": True, "requirements": True, **reading})


def by_title(parsed: reader.ParsedImport) -> dict[str, dict[str, str]]:
    return {row["title"]: row for _number, row in parsed.rows}


def states(parsed: reader.ParsedImport) -> dict[str, tuple[str, str | None]]:
    return {column["name"]: (column["state"], column["reads_as"]) for column in parsed.columns}


def refusal(content: bytes, *, status: int = 422, limits: reader.Limits = reader.DIRECT) -> object:
    with pytest.raises(HTTPException) as caught:
        list(reader.read_rows(reader.ParsedImport(format="xlsx"), content, limits=limits))
    assert caught.value.status_code == status
    return caught.value.detail


def sheet_of(*rows, header=("Name", "Id", "Test Step #", "Test Step Description", "Test Step Expected Result")) -> bytes:
    return book({"Test Cases": [list(header), *rows]})


def steps_of(row: dict[str, str]) -> list[tuple[str, str]]:
    return [(step["action"], step["expected_result"]) for step in json.loads(row["steps_json"])]


# ── 1 ──────────────────────────────────────────────────────────────────────


def test_every_case_of_an_export_is_a_row():
    parsed = parse(EXPORT)
    assert (parsed.format, parsed.tool, [number for number, _row in parsed.rows]) == ("xlsx", "qTest", [1, 2, 3, 4])
    rows = by_title(parsed)
    assert rows["Open the home page"] == {
        "title": "Open the home page", "external_ref": "qtest:TC-7", "status": "New", "test_type": "Manual",
        "description": "The home page opens.\n- signed out\n- signed in", "preconditions": "A browser",
        "requirements": "RQ-7; RQ-8", "priority": "critical", "folder_path": "Homepage",
        "steps_json": json.dumps([
            {"action": "Go to the shop", "expected_result": "The home page is shown"},
            {"action": "Choose Sign in", "expected_result": "The sign-in form is shown\nThe basket is kept"},
        ]),
    }
    assert [(row["external_ref"], row["folder_path"], row["priority"], row["test_type"]) for _n, row in parsed.rows] == [
        ("qtest:TC-7", "Homepage", "critical", "Manual"), ("qtest:TC-8", "Homepage", "medium", "Automation"),
        ("qtest:TC-12", "Checkout", "Medium", "Manual"), ("qtest:TC-13", "Checkout", "Low", "Performance"),
    ]
    # A cell that qTest leaves empty is no cell: an update does not take it to clear the case.
    assert set(rows["A basket without steps"]) == {"title", "external_ref", "status", "test_type", "priority", "folder_path"}
    assert parsed.notes == {1: [v.IMPORT_TOOL_NO_STEP_TEXT], 3: [v.IMPORT_TOOL_PICTURE]}


def test_the_rows_are_what_the_service_takes():
    checks = [svc.check_row(number, row, as_written=True) for number, row in parse(EXPORT).rows]
    assert [check.reasons for check in checks] == [[], [], [], []]
    first = checks[0]
    assert [(step["action"], step["expected_result"]) for step in first.fields["steps"]][0] == (
        "Go to the shop", "The home page is shown")
    assert (first.fields["priority"], first.fields["test_type"], first.fields["external_ref"]) == (
        "critical", "manual", "qtest:TC-7")
    assert [one["requirement_key"] for one in first.requirements] == ["RQ-7", "RQ-8"]
    assert [check.fields["test_type"] for check in checks] == ["manual", "automation", "manual", "performance"]


def test_the_columns_are_qtests_own_and_say_what_each_is_read_as():
    parsed = parse(EXPORT)
    assert states(parsed) == {
        "Name": ("read", "Title"), "Id": ("read", "External Ref"), "Attachments": ("unknown", None),
        "Status": ("ignored", None), "Type": ("read", "Type"), "Description": ("read", "Description"),
        "Precondition": ("read", "Preconditions"), "Requirements": ("read", "Requirements"),
        "Version (qTest)": ("unknown", None), "Assigned To": ("unknown", None), "Priority": ("read", "Priority"),
        "Field: Browser": ("unknown", None), "Test Steps": ("read", "Steps JSON"), "Module": ("read", "Folder path"),
    }
    report = parsed.mapping_report()
    assert report is not None and report["tool"] == "qTest"
    assert [one["name"] for one in report["columns"]] == list(states(parsed))
    assert parsed.ignored == ["Status", qtest.STEP_FILES, qtest.no_name_column("Notes")]


def test_with_apply_status_the_status_of_qtest_is_read():
    parsed = parse(EXPORT, apply_status=True)
    assert states(parsed)["Status"] == ("read", "Status") and "Status" not in parsed.ignored
    assert [row["status"] for _number, row in parsed.rows] == ["New", "New", "Baselined", "New"]


def test_without_folders_the_module_is_the_suite_and_without_requirement_links_the_requirements_are_not_read():
    parsed = parse(EXPORT, folders=False, requirements=False)
    told = states(parsed)
    assert told["Module"] == ("read", "Suite") and told["Requirements"] == ("unknown", None)
    assert parsed.rows[0][1]["suite_name"] == "Homepage" and "requirements" not in parsed.rows[0][1]


def test_a_field_of_the_qtest_project_is_read_when_the_project_here_has_one_of_that_name():
    field = svc.Field(key="browser", name="browser", type="text", required=False, options=[])
    parsed = parse(EXPORT, custom=[field])
    assert states(parsed)["Field: Browser"] == ("read", "Field: browser")
    assert by_title(parsed)["Open the home page"]["custom:browser"] == "Chrome"


@pytest.mark.parametrize(("word", "read_as"), [
    ("Undecided", "medium"), ("Low", "low"), ("Medium", "medium"), ("High", "high"), ("Urgent", "critical"),
])
def test_qtests_words_for_a_priority_are_read(word, read_as):
    """qTest's priorities are Undecided, Low, Medium, High and Urgent. The report says what each was read as."""
    parsed = parse(sheet_of(["Pay", "TC-1", word], header=("Name", "Id", "Priority")))
    assert parsed.mapping_report()["values"] == [
        {"column": "Priority", "value": word, "rows": 1, "mapped": False, "reads_as": read_as}]
    check = svc.check_row(1, parsed.rows[0][1], as_written=True)
    assert (check.reasons, check.fields["priority"]) == ([], read_as)


def test_a_mapping_says_otherwise_and_any_other_word_is_left_to_it():
    mapped = parse(EXPORT, mapping=ImportMapping(values={"Priority": {"urgent": "high", "Low": "medium"}}))
    assert [row["priority"] for _number, row in mapped.rows] == ["high", "medium", "Medium", "medium"]
    odd = parse(sheet_of(["Pay", "TC-1", "Showstopper"], header=("Name", "Id", "Priority")))
    assert odd.mapping_report()["values"][0]["reads_as"] is None
    assert svc.check_row(1, odd.rows[0][1], as_written=True).reasons == [v.IMPORT_ROW_PRIORITY]


def test_the_words_are_qtests_and_not_every_files():
    sheet = reader.parse_upload("cases.csv", b"Title,Priority\nPay an order,Urgent\n")
    assert sheet.mapping_report()["values"][0]["reads_as"] is None and sheet.rows[0][1]["priority"] == "Urgent"
    assert "tool" not in sheet.mapping_report() and sheet.tool is None


def test_the_mapping_of_columns_is_the_one_of_any_file():
    mapping = ImportMapping(columns={"Assigned To": "Owner", "Module": None, "Version (qTest)": "Objective"})
    parsed = parse(EXPORT, mapping=mapping)
    told = states(parsed)
    assert told["Assigned To"] == ("mapped", "Owner") and told["Module"] == ("left_out", None)
    row = by_title(parsed)["Open the home page"]
    assert (row["owner"], row["objective"]) == ("mira", "1.0") and "folder_path" not in row


def test_only_the_columns_that_the_workbook_has_are_there():
    parsed = parse(sheet_of(["Pay", "TC-1"], header=("Name", "Id")))
    assert [column["name"] for column in parsed.columns] == ["Name", "Id"] and parsed.ignored == []
    stepped = parse(sheet_of(["Pay", "TC-1", 1, "Open", "Shown"]))
    assert [column["name"] for column in stepped.columns] == ["Name", "Id", "Test Steps"]


# ── 2 ──────────────────────────────────────────────────────────────────────


def test_a_name_and_number_on_every_row_are_one_case_still():
    """"No Cell Merging": the rows of a case repeat its name and number."""
    merged, plain = parse(EXPORT), parse(ONE_SHEET)
    assert [(row["title"], row["external_ref"], row.get("steps_json")) for _n, row in plain.rows] == [
        (row["title"], row["external_ref"], row.get("steps_json")) for _n, row in merged.rows]
    assert plain.notes == merged.notes and qtest.MORE_ON_A_STEP_ROW not in str(plain.notes)


def test_a_number_that_is_another_one_starts_a_case_and_the_same_one_does_not():
    parsed = parse(sheet_of(
        ["Pay", "TC-1", 1, "Open", "Shown"], ["Pay", "TC-1", 2, "Pay", "Paid"],
        ["Pay", "TC-2", 1, "Open again", ""], [None, None, 2, "Leave", ""], ["Another name", "TC-2", 3, "Back", ""],
    ))
    assert [(row["title"], row["external_ref"], steps_of(row)) for _n, row in parsed.rows] == [
        ("Pay", "qtest:TC-1", [("Open", "Shown"), ("Pay", "Paid")]),
        ("Pay", "qtest:TC-2", [("Open again", ""), ("Leave", ""), ("Back", "")]),
    ]
    # The third row of the second case names it otherwise: its first row is the case, and the row says so.
    assert parsed.notes == {2: [qtest.MORE_ON_A_STEP_ROW]}


def test_without_a_number_a_name_starts_a_case_unless_its_steps_go_on():
    header = ("Name", "Test Step #", "Test Step Description")
    parsed = parse(book({"MD-1 Orders": [
        list(header), ["Pay", 1, "Open"], ["Pay", 2, "Pay"], [None, 3, "Leave"],        # one case over three rows
        ["Pay", 1, "Open once more"],                                                    # the same name, from step 1
        ["Refund", 1, "Open"], ["Refund", None, "No number"], ["Refund", 2, "After no number"],
    ]}))
    # A name that is there again is the next case, unless the number of its step says that the steps go on.
    assert [(row["title"], [action for action, _expected in steps_of(row)]) for _n, row in parsed.rows] == [
        ("Pay", ["Open", "Pay", "Leave"]), ("Pay", ["Open once more"]), ("Refund", ["Open"]),
        ("Refund", ["No number"]), ("Refund", ["After no number"]),
    ]
    assert all("external_ref" not in row for _n, row in parsed.rows)


def test_another_name_is_another_case_whatever_the_number_of_its_step():
    """Only a row of the same name can go on with a case's steps: a numbering that runs on over two cases does not join them."""
    parsed = parse(book({"MD-1 Orders": [
        ["Name", "Test Step #", "Test Step Description"], ["Pay", 1, "Open"], ["Ship", 2, "Pack"], [None, 3, "Send"],
    ]}))
    assert [(row["title"], [action for action, _expected in steps_of(row)]) for _n, row in parsed.rows] == [
        ("Pay", ["Open"]), ("Ship", ["Pack", "Send"])]
    assert not parsed.notes


def test_the_steps_stay_in_the_order_of_their_rows_whatever_their_numbers_say():
    parsed = parse(sheet_of(["Pay", "TC-1", 2, "Second row first", ""], [None, None, 1, "Then this", ""],
                            [None, None, "three", "A number that is none", ""]))
    assert [action for action, _e in steps_of(parsed.rows[0][1])] == ["Second row first", "Then this", "A number that is none"]


def test_a_row_without_a_name_or_a_step_before_any_case_is_a_row_that_says_what_it_lacks():
    parsed = parse(sheet_of([None, "TC-1", 1, "Open", ""], ["Pay", "TC-2", 1, "Open", ""]))
    assert [(number, row.get("title")) for number, row in parsed.rows] == [(1, None), (2, "Pay")]
    assert svc.check_row(1, parsed.rows[0][1], as_written=True).reasons == [v.IMPORT_ROW_TITLE]


def test_a_name_is_compared_as_it_reads():
    parsed = parse(book({"MD-1 Orders": [["Name", "Test Step #", "Test Step Description"],
                                         ["Pay  an order", 1, "Open"], ["Pay an order ", 2, "Pay"]]}))
    assert len(parsed.rows) == 1 and len(steps_of(parsed.rows[0][1])) == 2


# ── 3 ──────────────────────────────────────────────────────────────────────


def test_a_row_says_which_sheet_and_row_its_case_starts_on():
    parsed = parse(EXPORT)
    assert parsed.places == {
        1: reader.Place("MD-2 Homepage, row 2"), 2: reader.Place("MD-2 Homepage, row 5"),
        3: reader.Place("MD-3 Checkout, row 2"), 4: reader.Place("MD-3 Checkout, row 4"),
    }
    known = svc.Known(tool=True)
    known.places = parsed.places
    assert known.where(3) == "MD-3 Checkout, row 2"
    assert parse(ONE_SHEET).places[3] == reader.Place("Test Cases, row 6")


@pytest.mark.parametrize(("sheet", "module"), [
    ("MD-2 Homepage", "Homepage"), ("MD-14  Orders and  returns", "Orders and returns"), ("MD-3 A/B tests", "A-B tests"),
    ("Test Cases", ""), ("MD-3", ""), ("MD-x Orders", ""), ("Sheet1", ""), (" MD-5 Billing ", "Billing"),
])
def test_the_module_is_the_name_of_its_sheet(sheet, module):
    assert qtest.module_of(sheet) == module


def test_all_cases_in_one_sheet_have_no_module():
    parsed = parse(ONE_SHEET)
    assert "Module" not in states(parsed) and all("folder_path" not in row for _n, row in parsed.rows)
    assert len(parsed.rows) == 4 and parsed.ignored == ["Status", qtest.STEP_FILES]


def test_the_sheets_need_not_have_the_same_columns():
    parsed = parse(book({
        "MD-1 Orders": [["Name", "Id", "Priority"], ["Pay", "TC-1", "High"]],
        "MD-2 Returns": [["Id", "Region", "Name", "Test Step #", "Test Step Description"], ["TC-2", "EU", "Refund", 1, "Open"]],
        "MD-3 Empty": [],
        "MD-4 Only a header": [["Name", "Id", "Owner"]],
    }))
    assert list(states(parsed)) == ["Name", "Id", "Priority", "Field: Region", "Owner", "Test Steps", "Module"]
    assert [(row["title"], row["external_ref"], row["folder_path"], row.get("priority"), row.get("steps_json") is not None)
            for _n, row in parsed.rows] == [("Pay", "qtest:TC-1", "Orders", "High", False),
                                            ("Refund", "qtest:TC-2", "Returns", None, True)]
    assert parsed.places[2] == reader.Place("MD-2 Returns, row 2")


def test_a_sheet_that_names_no_name_column_is_left_out_and_said():
    parsed = parse(EXPORT)
    assert qtest.no_name_column("Notes") in parsed.ignored and len(parsed.rows) == 4
    # A list of this tool's own (it has a Title column) in a later sheet is no qTest sheet either.
    mixed = parse(book({"MD-1 Orders": [["Name", "Id"], ["Pay", "TC-1"]], "MD-2 Mine": [["Title", "Name"], ["T", "N"]]}))
    assert [row["title"] for _n, row in mixed.rows] == ["Pay"] and qtest.no_name_column("MD-2 Mine") in mixed.ignored


def test_rows_with_nothing_in_them_are_no_rows():
    parsed = parse(book({"Test Cases": [[], [None, "  "], ["Name", "Id"], [], ["Pay", "TC-1"], [None, None], ["Refund", "TC-2"]]}))
    assert [row["title"] for _n, row in parsed.rows] == ["Pay", "Refund"]
    assert parsed.places == {1: reader.Place("Test Cases, row 5"), 2: reader.Place("Test Cases, row 7")}


# ── 4 ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("sheets", [
    {"Test Cases": [["Name", "Id", "Test Step Description"], ["Pay", "17", "Open"]]},
    {"MD-1 Orders": [["Name", "Owner"], ["Pay", "mira"]], "MD-2 Returns": [["Name"], ["Refund"]]},
    {"Sheet1": [["Name", "Id"], ["Pay", "TC-1"]]},
    {"Sheet1": [["Name *", "Type *", "Custom Field 1", "Status", "Description", "Test Step #"], ["Pay", "Manual", "x", "New", "d", 1]]},
], ids=["a column of a step", "a sheet for each module", "cases numbered TC", "the template for an import"])
def test_a_workbook_with_one_of_qtests_marks_is_qtests(sheets):
    parsed = parse(book(sheets))
    assert parsed.tool == "qTest" and parsed.by_reference and parsed.rows[0][1]["title"] == "Pay"


@pytest.mark.parametrize("sheets", [
    {"Sheet1": [["Name", "Id"], ["Pay", "17"]]},
    {"Sheet1": [["Name", "Owner"], ["Pay", "mira"]]},
    {"MD-1 Orders": [["Name", "Owner"], ["Pay", "mira"]], "Notes": [["Name"], ["x"]]},
    {"Sheet1": [["Case", "Test Step Description"], ["Pay", "Open"]]},
], ids=["another numbering", "a name alone", "not every sheet a module's", "no name column"])
def test_a_workbook_without_them_is_a_spreadsheet_and_is_told_what_any_spreadsheet_is(sheets):
    with pytest.raises(reader.NoTitleColumn) as caught:
        parse(book(sheets))
    assert "tool" not in caught.value.report and caught.value.detail["message"] == v.IMPORT_NO_TITLE_COLUMN
    # Its columns are the ones of its first sheet, under their own names: one of them can be chosen as the title.
    assert [column["name"] for column in caught.value.report["columns"]] == next(iter(sheets.values()))[0]


def test_a_spreadsheet_of_test_cases_is_read_as_it_always_was():
    """A Title column makes it this tool's own list, whatever else it has: its first sheet, a row a case."""
    own = book({
        "Cases": [["Title", "Name", "Id", "Test Step Description", "Priority"], ["Pay an order", "n", "TC-1", "Open", "Urgent"],
                  [None, None, None, "A row of its own", None], ["Refund an order", "", "", "", "high"]],
        "MD-2 Homepage": [["Name", "Id"], ["Never read", "TC-9"]],
    })
    parsed = parse(own)
    assert parsed.tool is None and not parsed.by_reference and "tool" not in parsed.mapping_report()
    assert [(number, row.get("title")) for number, row in parsed.rows] == [
        (2, "Pay an order"), (3, None), (4, "Refund an order")]
    assert parsed.rows[0][1]["priority"] == "Urgent" and parsed.places == {}
    assert parsed.mapping_report()["values"][0]["reads_as"] is None


def test_the_header_is_looked_for_at_the_start_of_the_first_sheet_only():
    late = book({"Sheet1": [*[["filler"]] * 2, ["Name", "Id"], ["Pay", "TC-1"]]})
    with pytest.raises(reader.NoTitleColumn):
        parse(late)                                       # the first row with something in it names the columns
    far = book({"Sheet1": [["Name", "Id"], *[[None, None]] * (qtest._LOOKED_AT + 5), ["Pay", "TC-1"]]})
    with pytest.raises(reader.NoTitleColumn):
        parse(far)
    assert parse(book({"Sheet1": [["Name", "Id"], *[[None, None]] * 10, ["Pay", "TC-1"]]})).tool == "qTest"


@pytest.mark.parametrize(("written", "name"), [
    ("Name *", "Name"), ("Type *", "Type"), (" Test  Step  # ", "Test Step #"), ("Name", "Name"), ("Rating **", "Rating"),
    ("*", ""),
])
def test_a_columns_name_is_the_one_qtest_has(written, name):
    assert qtest.column_name(written) == name


def test_the_first_of_two_columns_of_one_name_is_the_column():
    parsed = parse(sheet_of(["Pay", "TC-1", "ignored", "High"], header=("Name", "Id", "name", "Priority")))
    assert [column["name"] for column in parsed.columns] == ["Name", "Id", "Priority"]
    assert parsed.rows[0][1] == {"title": "Pay", "external_ref": "qtest:TC-1", "priority": "High"}


# ── 5 ──────────────────────────────────────────────────────────────────────


def test_what_the_other_columns_hold_is_kept_under_their_names():
    sheet = tools.open_workbook(reader._Workbook(EXPORT, reader.DIRECT).sheets())
    header, first, *_more = list(sheet.rows)
    cells = dict(zip(header, first))
    assert {column: cells[column] for column in ("Attachments", "Version (qTest)", "Assigned To", "Field: Browser")} == {
        "Attachments": "plan.pdf", "Version (qTest)": "1.0", "Assigned To": "mira", "Field: Browser": "Chrome"}


def test_the_version_of_qtest_is_not_the_version_that_an_update_compares():
    """This tool's own Version column says which version of a case a row was written from."""
    parsed = parse(EXPORT, upsert=True)
    assert states(parsed)["Version (qTest)"] == ("unknown", None)
    assert all("version" not in row and "expected_version" not in row for _n, row in parsed.rows)


@pytest.mark.parametrize(("written", "listed"), [
    ("RQ-7, RQ-8", "RQ-7; RQ-8"), ("RQ-7,RQ-8 , RQ-12", "RQ-7; RQ-8; RQ-12"), ("RQ-7", "RQ-7"),
    ("Pay, then leave", "Pay, then leave"), ("RQ-7, see the notes", "RQ-7, see the notes"), ("RQ-7; RQ-8", "RQ-7; RQ-8"),
])
def test_requirements_listed_with_commas_are_listed_as_the_import_lists_them(written, listed):
    assert qtest.links_of(written) == listed


def test_requirement_ids_of_the_template_are_read_as_requirements():
    parsed = parse(sheet_of(["Pay", "TC-1", "RQ-7, RQ-8"], header=("Name", "Id", "Requirement Ids")))
    assert states(parsed)["Requirement Ids"] == ("read", "Requirements")
    assert [one["requirement_key"] for one in svc.check_row(1, parsed.rows[0][1], as_written=True).requirements] == ["RQ-7", "RQ-8"]


def test_the_files_of_a_step_are_named_as_left_out_only_when_the_workbook_has_their_column():
    assert qtest.STEP_FILES in parse(EXPORT).ignored
    assert qtest.STEP_FILES not in parse(sheet_of(["Pay", "TC-1", 1, "Open", "Shown"])).ignored


def test_markup_in_a_text_is_read_for_what_it_says_and_plain_text_stays_as_it_is():
    parsed = parse(sheet_of(
        ["Pay", "TC-1", 1, "Click <Save> then <Cancel>", "x < y > z", "Line one\nLine two", "a &amp; b"],
        header=("Name", "Id", "Test Step #", "Test Step Description", "Test Step Expected Result", "Description", "Precondition")))
    row = parsed.rows[0][1]
    assert steps_of(row) == [("Click <Save> then <Cancel>", "x < y > z")]
    assert (row["description"], row["preconditions"]) == ("Line one\nLine two", "a & b")


def test_a_number_or_a_date_in_a_cell_is_its_text():
    import datetime

    parsed = parse(sheet_of(["Pay", "TC-1", 7, datetime.date(2026, 12, 1), True, 2.5],
                            header=("Name", "Id", "Build", "Due", "Automated?", "Weight")))
    sheet = tools.open_workbook(reader._Workbook(sheet_of(
        ["Pay", "TC-1", 7, datetime.date(2026, 12, 1), True, 2.5],
        header=("Name", "Id", "Build", "Due", "Automated?", "Weight")), reader.DIRECT).sheets())
    header, first = list(sheet.rows)
    assert dict(zip(header, first)) == {"Name": "Pay", "Id": "qtest:TC-1", "Field: Build": "7", "Field: Due": "2026-12-01",
                                       "Field: Automated?": "Yes", "Field: Weight": "2.5"}
    assert len(parsed.rows) == 1


def test_more_columns_than_a_file_can_have_are_left_out_and_said():
    names = [f"F{n}" for n in range(250)]
    parsed = parse(sheet_of(["Pay", "TC-1", 1, "Open", *["x"] * 250],
                            header=("Name", "Id", "Test Step #", "Test Step Description", *names)))
    assert len(parsed.columns) == 200 and parsed.columns[-1]["name"] == "Test Steps"
    assert qtest.MORE_COLUMNS in parsed.ignored


# ── 6 ──────────────────────────────────────────────────────────────────────


def test_a_workbook_without_a_case_says_so():
    assert refusal(sheet_of()) == v.IMPORT_XML_NO_CASE
    assert refusal(book({"MD-1 Orders": [["Name", "Id"]], "MD-2 Returns": []})) == v.IMPORT_XML_NO_CASE


def test_the_steps_of_one_case_have_an_end():
    rows = [["Pay", "TC-1", 1, "Step 1", ""], *[[None, None, n, f"Step {n}", ""] for n in range(2, qtest.MAX_STEPS + 50)]]
    parsed = reader.ParsedImport(format="xlsx")
    [(number, row)] = list(reader.read_rows(parsed, sheet_of(*rows), limits=runner.LIMITS))
    assert len(json.loads(row["steps_json"])) == qtest.MAX_STEPS and parsed.notes == {number: [qtest.MORE_STEPS]}


def test_more_cases_than_the_direct_import_takes_go_to_the_background():
    def cases(count: int) -> bytes:
        return sheet_of(*[[f"Case number {n}", f"TC-{n}", 1, "Open", "Shown"] for n in range(count)])

    assert len(parse(cases(v.IMPORT_MAX_ROWS)).rows) == v.IMPORT_MAX_ROWS
    over = cases(v.IMPORT_MAX_ROWS + 1)
    assert refusal(over) == {"code": "import_too_large", "message": v.IMPORT_TOO_MANY_ROWS}
    parsed = reader.ParsedImport(format="xlsx")
    assert len(list(reader.read_rows(parsed, over, limits=runner.LIMITS))) == v.IMPORT_MAX_ROWS + 1


def test_the_limit_counts_cases_and_not_the_rows_of_their_steps():
    rows = []
    for n in range(300):
        rows += [[f"Case number {n}", f"TC-{n}", 1, "Open", ""], *[[None, None, s, f"Step {s}", ""] for s in range(2, 11)]]
    assert len(rows) == 3_000 > v.IMPORT_MAX_ROWS
    parsed = parse(sheet_of(*rows))
    assert len(parsed.rows) == 300 and all(len(steps_of(row)) == 10 for _n, row in parsed.rows)


def test_an_old_excel_workbook_is_refused_with_the_way_on():
    for name in ("Test Cases.xls", "EXPORT.XLS"):
        with pytest.raises(HTTPException) as caught:
            reader.format_of(name)
        assert (caught.value.status_code, caught.value.detail) == (400, v.IMPORT_XLS)
    assert ".xlsx" in v.IMPORT_XLS and reader.format_of("Test Cases.xlsx") == "xlsx"
    with pytest.raises(HTTPException) as other:
        reader.format_of("cases.xlsm")
    assert other.value.detail == v.IMPORT_NOT_A_FILE


def _zipped(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return out.getvalue()


@pytest.mark.parametrize("inside", [
    {"Test Cases.xlsx": EXPORT}, {"Test Cases.XLS": b"\xd0\xcf\x11\xe0"}, {"export/cases.csv": b"Title\nPay\n"},
    {"SearchRequest.xml": b"<rss/>", "README.txt": b"x"},
], ids=["xlsx", "xls", "csv", "xml"])
def test_the_zip_that_a_tool_downloads_says_to_unzip_it(inside):
    """qTest downloads its export zipped. A .zip is read for feature files only, so the refusal says what to do."""
    for limits in (reader.DIRECT, runner.LIMITS):
        with pytest.raises(HTTPException) as caught:
            list(reader.read_rows(reader.ParsedImport(format=v.GHERKIN, archive=True), _zipped(inside), limits=limits))
        assert (caught.value.status_code, caught.value.detail) == (422, v.IMPORT_ARCHIVE_UNZIP_FIRST)
    with pytest.raises(HTTPException) as caught:
        reader.parse_upload("qTest-export.zip", _zipped(inside))
    assert caught.value.detail == v.IMPORT_ARCHIVE_UNZIP_FIRST


def test_a_zip_with_nothing_that_is_imported_says_only_that_it_has_no_feature_file():
    for inside in ({"README.md": b"x"}, {"notes.xlsx.txt": b"x"}, {"a/b.json": b"{}"}):
        with pytest.raises(HTTPException) as caught:
            reader.parse_upload("files.zip", _zipped(inside))
        assert (caught.value.status_code, caught.value.detail) == (422, v.IMPORT_ARCHIVE_NO_FEATURE)
    # With a feature file in it the .zip is imported, and the workbook beside it is counted as another file.
    parsed = reader.parse_upload("files.zip", _zipped({"Test Cases.xlsx": EXPORT, "a.feature": b"Feature: A\n  Scenario: B\n    Given c\n"}))
    assert (parsed.format, len(parsed.rows), parsed.ignored) == (v.GHERKIN, 1, ["1 other file"])


def test_the_sentences_name_every_tool_whose_workbook_is_read():
    assert v.IMPORT_WORKBOOK_TOOLS == (qtest.LABEL,)
    assert not set(v.IMPORT_WORKBOOK_TOOLS) & set(v.IMPORT_XML_TOOLS)


def test_the_workbook_is_closed_when_the_reading_is_left_early(monkeypatch):
    closed = []
    real = reader._Workbook.close
    monkeypatch.setattr(reader._Workbook, "close", lambda self: (closed.append(1), real(self))[1])
    rows = reader.read_rows(reader.ParsedImport(format="xlsx"), EXPORT)
    next(rows)
    rows.close()
    assert closed == [1]
    with pytest.raises(HTTPException):
        list(reader.read_rows(reader.ParsedImport(format="xlsx"), sheet_of()))
    assert closed == [1, 1]


# ── 7 ──────────────────────────────────────────────────────────────────────


def test_a_qtest_workbook_is_one_whose_cases_are_found_by_their_number():
    assert parse(EXPORT).by_reference and parse(ONE_SHEET).by_reference
    assert v.normalize_external_ref(f"{qtest.REF_SYSTEM}:TC-7") == "qtest:TC-7"
    assert not reader.parse_upload("cases.xlsx", book({"Cases": [["Title"], ["Pay an order"]]})).by_reference


def test_a_case_that_was_imported_before_says_whether_it_changed():
    case_id, owner = uuid.uuid4(), uuid.uuid4()
    ref = "qtest:TC-7"
    run = svc.Run(project_id=owner, file_name=NAME, options=svc.Options(), fingerprints={"same": (case_id, "Open")})
    known = svc.Known(tool=True, refs={ref: (case_id, "Open")})
    of = {"case_id": case_id, "title": "Open"}
    assert svc._duplicate_of(run, known, ref, "same") == (v.IMPORT_DUPLICATE_EXISTING, of)
    assert svc._duplicate_of(run, known, ref, "other") == (v.IMPORT_DUPLICATE_TOOL_CASE, of)


def test_one_case_is_held_at_a_time(monkeypatch):
    """The rows of a sheet are folded as they come: what is held is the case being read, not the sheet."""
    alive: weakref.WeakSet = weakref.WeakSet()

    class Watched(qtest._Case):
        def __post_init__(self) -> None:
            alive.add(self)

    monkeypatch.setattr(qtest, "_Case", Watched)
    rows = []
    for n in range(2_000):
        rows += repeated(case(f"Case number {n}", f"TC-{n}", [("Open", "Shown"), ("Pay", "Paid"), ("Leave", "")]))
    content = book({"Test Cases": [COLUMNS, *rows]})
    parsed = reader.ParsedImport(format="xlsx")
    held = []
    for _number, row in reader.read_rows(parsed, content, limits=runner.LIMITS):
        held.append(len(alive))
        assert len(steps_of(row)) == 3
    # The case that was given, and the one whose first row showed that it had ended.
    assert len(held) == 2_000 and max(held) <= 2, max(held)
