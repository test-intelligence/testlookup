"""TM-1 I5: a TestRail XML export read as a sheet of test cases.

1. An export as TestRail writes it: every case is a row, with TestRail's own columns and what each is read as.
2. The file TestRail's own import takes (no ``<suite>`` around it), with separated steps and every kind of field.
3. Only a column that some case fills is there; the mapping of columns and values is the one of any file.
4. What is no TestRail export, no XML, or unsafe XML is refused with its own sentence, and so is a file too large.
5. A case is found again by its TestRail ID: the service treats the file as one no export of TestLookup wrote.
6. The file is read as a stream: no case stays in memory after its row.

``fixtures/testrail/export.xml`` has the shape of the sample export on TestRail's help site (its element
order, its tabs, its empty elements, the space before a choice's name), with other words in it.
``fixtures/testrail/import_format.xml`` follows the examples of TestRail's "Importing test cases (XML)".
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core import test_library_vocab as v
from app.core.case_import_mapping import ImportMapping
from app.services import test_case_import_file as reader
from app.services import test_case_import_job_vocab as vocab
from app.services import test_case_import_service as svc
from app.services import test_case_import_testrail as testrail
from app.services import test_case_import_tools as tools
from app.worker import test_case_import_runner as runner

FIXTURES = Path(__file__).parent / "fixtures" / "testrail"
EXPORT = (FIXTURES / "export.xml").read_bytes()
DOCUMENTED = (FIXTURES / "import_format.xml").read_bytes()
NAME = "master.xml"


def parse(content: bytes | str, **reading) -> reader.ParsedImport:
    raw = content if isinstance(content, bytes) else content.encode("utf-8")
    return reader.parse_upload(NAME, raw, **{"folders": True, "requirements": True, **reading})


def by_title(parsed: reader.ParsedImport) -> dict[str, dict[str, str]]:
    return {row["title"]: row for _number, row in parsed.rows}


def states(parsed: reader.ParsedImport) -> dict[str, tuple[str, str | None]]:
    return {column["name"]: (column["state"], column["reads_as"]) for column in parsed.columns}


def refusal(content: bytes | str, *, status: int = 422, limits: reader.Limits = reader.DIRECT) -> object:
    raw = content if isinstance(content, bytes) else content.encode("utf-8")
    with pytest.raises(HTTPException) as caught:
        list(reader.read_rows(reader.ParsedImport(format=v.XML), raw, limits=limits))
    assert caught.value.status_code == status
    return caught.value.detail


def suite(cases: str, *, around: str = "{}") -> str:
    """Cases in one section, as an export has them."""
    body = f"<sections><section><name>S</name><cases>{cases}</cases></section></sections>"
    return '<?xml version="1.0" encoding="UTF-8"?>\n<suite><id>S1</id><name>Master</name>' + around.format(body) + "</suite>"


def case(title: str = "A case", inside: str = "", custom: str = "") -> str:
    return f"<case><title>{title}</title>{inside}<custom>{custom}</custom></case>"


# ── 1 ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("content", [EXPORT, EXPORT.replace(b"\n", b"\r\n")], ids=["lf", "crlf as TestRail writes it"])
def test_every_case_of_an_export_is_a_row(content):
    parsed = parse(content)
    assert (parsed.format, [number for number, _row in parsed.rows]) == ("xml", [1, 2, 3, 4, 5, 6])
    rows = by_title(parsed)
    assert rows["Sign in with an account from the company directory"] == {
        "external_ref": "testrail:C3863", "title": "Sign in with an account from the company directory",
        "folder_path": "Administration", "suite_name": "Master", "test_type": "Other", "priority": "Medium",
        "requirements": "DH-22",
        "objective": ("Find out how the sign-in page treats an account from the company directory:\n\n\t\th1 {\n"
                      "\t\t\tfont-size: 20px;\n\t\t\tmargin-top: 0.5em;\n\t\t}\n\t\t\n"
                      "Try a name with **an accent** and one with <angle brackets>."),
        "description": "The page never shows a password, and a wrong one says so within a second.\n\n1. Sign in\n2. Sign out",
    }
    assert [(row["external_ref"], row["folder_path"]) for _number, row in parsed.rows] == [
        ("testrail:C3863", "Administration"),
        ("testrail:C3848", "Administration/Users & Roles"),
        ("testrail:C3852", "Administration/Users & Roles/Permissions"),
        ("testrail:C3853", "Administration/Users & Roles/Permissions"),
        ("testrail:C3861", "Administration/Users & Roles/Groups"),
        ("testrail:C3870", "Prerequisites"),
    ]
    assert rows["An editor can share a document with a group"]["requirements"] == "DH-44; DH-28"
    # An element TestRail writes empty is no cell: an update does not take it to clear the case.
    assert set(rows["A viewer cannot change the margins of a shared document"]) == {
        "external_ref", "title", "folder_path", "suite_name", "test_type", "priority"}


def test_the_columns_are_testrails_own_and_say_what_each_is_read_as():
    parsed = parse(EXPORT)
    assert states(parsed) == {
        "TestRail ID": ("read", "External Ref"), "Title": ("read", "Title"), "Section": ("read", "Folder path"),
        "Suite": ("read", "Suite"), "Template": ("unknown", None), "Type": ("read", "Type"),
        "Priority": ("read", "Priority"), "Assigned To": ("unknown", None), "Estimate": ("unknown", None),
        "References": ("read", "Requirements"), "Mission": ("read", "Objective"), "Goals": ("read", "Description"),
        "Field: Automation Type": ("unknown", None),
    }
    assert parsed.headers() == {
        "recognised": ["TestRail ID", "Title", "Section", "Suite", "Type", "Priority", "References", "Mission", "Goals"],
        "ignored": [], "unknown": ["Template", "Assigned To", "Estimate", "Field: Automation Type"],
    }
    report = parsed.mapping_report()
    assert report is not None and [one["name"] for one in report["columns"]] == list(states(parsed))


def test_a_type_testlookup_cannot_keep_as_written_is_read_without_what_stops_it():
    parsed = parse(EXPORT)
    assert by_title(parsed)["A group with no members is listed"]["test_type"] == "smoke and sanity"
    assert by_title(parsed)["A new user gets the default role"]["test_type"] == "Acceptance"   # one it can keep stays
    told = {(one["column"], one["value"]): one["reads_as"] for one in parsed.mapping_report()["values"]}
    assert told[("Type", "Smoke & Sanity")] == "smoke and sanity" and told[("Type", "Security")] == "security"
    assert told[("Priority", "Critical")] == "critical"
    # A type the person maps is theirs.
    mapped = parse(EXPORT, mapping=ImportMapping(values={"Type": {"Smoke & Sanity": "smoke"}}))
    assert by_title(mapped)["A group with no members is listed"]["test_type"] == "smoke"


@pytest.mark.parametrize(("written", "kept"), [
    ("Smoke & Sanity", "smoke and sanity"), ("UI/UX", "ui ux"), ("Functional", "functional"), ("  ", None),
    ("&&&", "and and and"), ("???", None), ("x" * 80, "x" * 50), ("Regression (nightly)", "regression nightly"),
])
def test_a_tools_name_for_a_type_as_one_that_can_be_kept(written, kept):
    assert tools.type_like(written) == kept
    assert kept is None or reader.read_type(kept) == kept


def test_without_folders_the_sections_are_the_suite_and_without_requirement_links_the_references_are_not_read():
    parsed = parse(EXPORT, folders=False, requirements=False)
    told = states(parsed)
    assert (told["Section"], told["Suite"], told["References"]) == (("read", "Suite"), ("unknown", None), ("unknown", None))
    row = by_title(parsed)["A group with no members is listed"]
    assert row["suite_name"] == "Administration/Users & Roles/Groups" and "folder_path" not in row and "requirements" not in row


def test_a_field_of_the_testrail_project_is_read_when_the_project_has_one_of_that_name():
    own = SimpleNamespace(key="automation_type", name="Automation type")
    parsed = parse(EXPORT, custom=[own])
    assert states(parsed)["Field: Automation Type"] == ("read", "Field: Automation type")
    rows = by_title(parsed)
    # A choice is its name, without the space TestRail writes before it.
    assert rows["Sign in with an account from the company directory"]["custom:automation_type"] == "Cypress"
    assert rows["An editor can share a document with a group"]["custom:automation_type"] == "Ranorex"


# ── 2 ────────────────────────────────────────────────────────────────────────


def test_the_file_testrails_own_import_takes_is_read_too():
    parsed = parse(DOCUMENTED)
    assert states(parsed) == {
        "Title": ("read", "Title"), "Section": ("read", "Folder path"), "Type": ("read", "Type"),
        "Priority": ("read", "Priority"), "Estimate": ("unknown", None), "Milestone": ("unknown", None),
        "References": ("read", "Requirements"), "Preconditions": ("read", "Preconditions"), "Steps": ("read", "Steps JSON"),
        "Expected Result": ("read", "Expected Result"), "Field: Browsers": ("unknown", None),
        "Field: Reviewed": ("unknown", None), "Field: Due": ("unknown", None), "Field: Owner Team": ("unknown", None),
    }
    assert parsed.ignored == [testrail.SECTION_DESCRIPTIONS]       # no column holds them, and the report says so
    saved, new, refund = (row for _number, row in parsed.rows)
    assert (saved["title"], saved["folder_path"], saved["test_type"], saved["priority"]) == (
        "Pay with a saved card", "Checkout", "Usability", "2")
    assert (saved["requirements"], saved["preconditions"]) == ("REQ-1; REQ-2", "A basket with one item.\nA saved card.")
    assert "external_ref" not in saved and "suite_name" not in saved      # the file has no ids and no suite
    assert json.loads(saved["steps_json"]) == [
        {"action": "Open the basket", "expected_result": "The basket lists one item"},
        {"action": "Choose the saved card\nand confirm", "expected_result": "The order is paid"},
        {"action": "Open the receipt", "expected_result": ""},
    ]
    # Steps written as one text: a step for each line, and the expected result is the case's.
    assert json.loads(new["steps_json"]) == [
        {"action": "Open the basket", "expected_result": ""}, {"action": "Enter the card", "expected_result": ""},
        {"action": "Confirm", "expected_result": ""},
    ]
    assert new["expected_result"] == "The order is paid"
    # A "/" in a section's name would be read as two folders.
    assert (refund["folder_path"], refund["priority"]) == ("Checkout/Refunds - returns", "4")
    assert set(refund) == {"title", "folder_path", "test_type", "priority"}


def test_the_steps_are_what_the_service_takes_as_steps_json():
    saved = {**parse(DOCUMENTED).rows[0][1], "priority": "medium"}
    check = svc.check_row(1, saved, as_written=True)
    assert check.reasons == [] and [step["action"] for step in check.fields["steps"]] == [
        "Open the basket", "Choose the saved card\nand confirm", "Open the receipt"]
    assert check.fields["steps"][1]["expected_result"] == "The order is paid"


def test_a_priority_testlookup_does_not_know_is_left_to_the_mapping():
    """TestRail's import takes a priority as a number, and what a number means is the installation's."""
    told = {one["value"]: one["reads_as"] for one in parse(DOCUMENTED).mapping_report()["values"] if one["column"] == "Priority"}
    assert told == {"2": None, "4": None}
    assert svc.check_row(1, parse(DOCUMENTED).rows[0][1], as_written=True).reasons == [v.IMPORT_ROW_PRIORITY]
    mapped = parse(DOCUMENTED, mapping=ImportMapping(values={"Priority": {"2": "medium", "4": "critical"}}))
    assert [row.get("priority") for _number, row in mapped.rows] == ["medium", None, "critical"]


@pytest.mark.parametrize(("field", "cell"), [
    ("<kind><id>5</id><value> Cypress</value></kind>", "Cypress"),          # a choice, as an export has it
    ("<kind><id>5</id></kind>", "5"),                                       # and as the import format has it
    ("<kind><item><id>1</id><value>Chrome</value></item><item><id>3</id><value> Firefox</value></item></kind>",
     "Chrome; Firefox"),
    ("<kind><item><id>1</id></item><item><id>3</id></item></kind>", "1; 3"),
    ("<kind>true</kind>", "true"), ("<kind>2026-03-01</kind>", "2026-03-01"), ("<kind>12</kind>", "12"),
    ("<kind>  two\n  lines </kind>", "  two\n  lines "),                    # text stays as it is written
    ("<kind>a <b>bold</b> word</kind>", "a bold word"),
])
def test_a_field_is_the_text_of_a_cell(field, cell):
    row = parse(suite(case(custom=field)), custom=[SimpleNamespace(key="kind", name="Kind")]).rows[0][1]
    assert row["custom:kind"] == cell


@pytest.mark.parametrize("field", ["<kind></kind>", "<kind>  \n </kind>", "<kind><id></id><value> </value></kind>", "<kind><item/></kind>"])
def test_an_empty_field_is_no_cell_and_no_column(field):
    parsed = parse(suite(case(custom=field)))
    assert [column["name"] for column in parsed.columns] == ["Title", "Section", "Suite"]


def test_a_step_without_text_is_left_out_and_the_row_says_so():
    steps = ("<steps_separated><step><index>1</index><content>Open</content><expected>It opens</expected></step>"
             "<step><index>2</index><content> </content><expected>Nothing else moves</expected></step>"
             "<step><index>3</index><content></content></step>"
             "<step><index>4</index><content>Close</content><additional_info>Use the menu</additional_info><refs>R-1</refs></step>"
             "</steps_separated>")
    parsed = parse(suite(case(custom=steps) + case("The next case")))
    assert json.loads(parsed.rows[0][1]["steps_json"]) == [
        {"action": "Open", "expected_result": "It opens"}, {"action": "Close", "expected_result": ""}]
    assert parsed.notes == {1: [v.IMPORT_TOOL_NO_STEP_TEXT]}
    # The parts of a step that have no place in a TestLookup step are named in the report.
    assert parsed.ignored == ["Additional Info of a step", "Refs of a step"]


def test_separated_steps_win_over_steps_written_as_one_text():
    both = "<steps>Typed\nsteps</steps><steps_separated><step><content>Separate</content></step></steps_separated>"
    parsed = parse(suite(case(custom=both)))
    assert json.loads(parsed.rows[0][1]["steps_json"]) == [{"action": "Separate", "expected_result": ""}]
    assert parsed.notes == {1: [v.IMPORT_TOOL_STEPS_TWICE]}


def test_a_steps_field_of_any_name_is_found_by_what_it_holds():
    """The field's system name is the project's own (``steps_separated`` is only the one TestRail starts with)."""
    own = "<our_steps><step><index>1</index><content>Do</content><expected>Done</expected></step></our_steps>"
    parsed = parse(suite(case(custom=own)))
    assert json.loads(parsed.rows[0][1]["steps_json"]) == [{"action": "Do", "expected_result": "Done"}]
    assert "Field: Our Steps" not in states(parsed)


# ── 3 ────────────────────────────────────────────────────────────────────────


def test_only_a_column_that_some_case_fills_is_there():
    assert "Steps" not in states(parse(EXPORT)) and "Milestone" not in states(parse(EXPORT))
    assert "Preconditions" not in parse(EXPORT).fields and "steps_json" not in parse(EXPORT).fields
    one = parse(suite(case("First") + case("Second", inside="<milestone>Beta 1</milestone>")))
    assert [column["name"] for column in one.columns] == ["Title", "Section", "Suite", "Milestone"]


def test_the_mapping_of_columns_is_the_one_of_any_file():
    mapping = ImportMapping(columns={"Assigned To": "Owner", "Section": None, "Goals": "Objective", "Estimate": "Test Data"})
    parsed = parse(EXPORT, mapping=mapping)
    told = states(parsed)
    assert told["Assigned To"] == ("mapped", "Owner") and told["Section"] == ("left_out", None)
    assert told["Goals"] == ("mapped", "Objective") and told["Estimate"] == ("mapped", "Test Data")
    assert told["Mission"] == ("unknown", None)                 # the mapped column has the objective first
    row = by_title(parsed)["Sign in with an account from the company directory"]
    assert (row["owner"], row["test_data"]) == ("Dana", "600") and "folder_path" not in row
    assert row["objective"].startswith("The page never shows a password")


def test_an_element_of_a_case_that_the_reader_does_not_know_is_a_column_of_its_own():
    extra = "<is_deleted>1</is_deleted><version>7</version><id>C9</id><status>Approved</status><created_on>2026-01-02</created_on>"
    parsed = parse(suite(case(inside=extra)), upsert=True, apply_status=True)
    told = states(parsed)
    # Never under a name the import reads by itself: an "ID" or a "Version" would be taken for TestLookup's.
    assert told["Version (TestRail)"] == ("unknown", None) and told["Status (TestRail)"] == ("unknown", None)
    assert told["Is Deleted"] == ("unknown", None) and told["Created On"] == ("unknown", None)
    assert set(parsed.rows[0][1]) == {"external_ref", "title", "folder_path", "suite_name"}
    assert "case_id" not in parsed.fields and "version" not in parsed.fields and "status" not in parsed.fields


def test_more_fields_than_a_file_can_have_columns_are_left_out_and_said():
    many = "".join(f"<field_{n}>x</field_{n}>" for n in range(testrail.MAX_COLUMNS + 20))
    parsed = parse(suite(case(custom=many)))
    assert len(parsed.columns) == testrail.MAX_COLUMNS and parsed.ignored == [testrail.MORE_FIELDS]


def test_control_characters_that_a_tool_exported_are_dropped_before_the_file_is_read():
    """XML has no way to write them, and a tool that exports what was pasted into it writes them anyway."""
    parsed = parse(suite(case("Pas\x00ted\x0b title", custom="<preconds>one&#9;two&#10;three\x1f\tfour</preconds>")).encode())
    assert parsed.rows[0][1] == {"title": "Pasted title", "folder_path": "S", "suite_name": "Master",
                                 "preconditions": "one\ttwo\nthree\tfour"}
    tools.refuse_unknown(b"\x0b" + EXPORT[:200])


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_a_file_in_utf_16_is_read_as_utf_16(encoding):
    text = suite(case("Zahlung \u00fcber Karte")).replace("UTF-8", "UTF-16")
    content = (("" if encoding == "utf-16" else "\ufeff") + text).encode(encoding)
    assert tools.cleaned(content) is content                     # a zero byte is half a letter here
    assert parse(content).rows[0][1]["title"] == "Zahlung \u00fcber Karte"
    assert tools.root_of(content[:120]) == "suite"


def test_a_file_in_an_encoding_the_parser_does_not_read_is_refused_and_not_garbled():
    content = suite(case("Zahlung \u00fcber Karte")).replace("UTF-8", "UTF-32").encode("utf-32")
    assert refusal(content) == v.IMPORT_XML_UNREADABLE


def test_a_file_in_latin_1_is_read_as_latin_1():
    content = suite(case("Zahlung \u00fcber Karte")).replace("UTF-8", "ISO-8859-1").encode("latin-1")
    assert parse(content).rows[0][1]["title"] == "Zahlung \u00fcber Karte"


# ── 4 ────────────────────────────────────────────────────────────────────────


JUNIT = '<?xml version="1.0"?><testsuites><testsuite name="s" tests="1"><testcase name="t"/></testsuite></testsuites>'


@pytest.mark.parametrize("content", [
    JUNIT, "<testsuite/>", "<testCases><testCase><name>T</name></testCase></testCases>",
    "<cases><case><title>T</title></case></cases>", "<Suite><sections/></Suite>", "<Project><testCases/></Project>",
])
def test_an_xml_file_that_is_no_testrail_export_is_refused_as_that(content):
    assert refusal(content) == v.IMPORT_XML_UNKNOWN
    with pytest.raises(HTTPException) as caught:
        tools.refuse_unknown(content.encode())
    assert (caught.value.status_code, caught.value.detail) == (422, v.IMPORT_XML_UNKNOWN)


@pytest.mark.parametrize("content", [
    b"", b"Title,Steps\nPay,Open\n", b"PK\x03\x04", b"<suite><sections>", suite(case()).encode()[:-9],
    b"<suite><sections></suite>", "<suite>\ufffe</suite>".encode(), b'<?xml version="1.0" encoding="no-such"?><suite/>',
    b"\xff\xfe\x00\x00<suite/>",
])
def test_what_is_no_xml_is_refused(content):
    assert refusal(content) == v.IMPORT_XML_UNREADABLE


BILLION = ('<?xml version="1.0"?><!DOCTYPE suite [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">'
           '<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;">]><suite><sections><section><name>&c;</name><cases>'
           "<case><title>&c;</title></case></cases></section></sections></suite>")
EXTERNAL = ('<?xml version="1.0"?><!DOCTYPE suite [<!ENTITY file SYSTEM "file:///etc/hostname">]>'
            "<suite><sections><section><cases><case><title>&file; title</title></case></cases></section></sections></suite>")
DOCTYPE_ONLY = '<?xml version="1.0"?><!DOCTYPE suite SYSTEM "http://127.0.0.1:9/suite.dtd">' + suite(case()).split("\n", 1)[1]


@pytest.mark.parametrize("content", [BILLION, EXTERNAL, DOCTYPE_ONLY], ids=["entities", "a file by an entity", "a doctype"])
def test_a_document_type_definition_is_never_read(content):
    assert refusal(content) == v.IMPORT_XML_UNREADABLE
    with pytest.raises(HTTPException) as caught:
        tools.refuse_unknown(content.encode())
    assert caught.value.detail == v.IMPORT_XML_UNREADABLE


def test_a_file_without_a_case_says_so():
    assert refusal("<suite><name>Empty</name><sections><section><name>S</name></section></sections></suite>") == v.IMPORT_XML_NO_CASE
    assert refusal("<sections/>") == v.IMPORT_XML_NO_CASE


def test_a_case_without_a_title_is_a_row_that_says_what_it_lacks():
    parsed = parse(suite("<case><id>C1</id><title></title></case><case><id>C2</id><title>Second one</title></case>"))
    assert [(number, row.get("title")) for number, row in parsed.rows] == [(1, None), (2, "Second one")]
    assert svc.check_row(1, parsed.rows[0][1], as_written=True).reasons == [v.IMPORT_ROW_TITLE]


def test_elements_nested_deeper_than_any_export_are_refused_before_they_cost_memory():
    def nested(levels: int) -> str:
        return ("<suite><sections>" + "<section>" * levels + "<cases>" + case() + "</cases>"
                + "</section>" * levels + "</sections></suite>")

    # Well formed and closed, so that only the depth refuses it.
    assert refusal(nested(testrail.MAX_DEPTH)) == v.IMPORT_XML_UNREADABLE
    # It is refused at the element that is too deep, not when the file ends: one that never closes says the same.
    for deep in (nested(testrail.MAX_DEPTH), "<suite><sections>" + "<section>" * (testrail.MAX_DEPTH + 1)):
        with pytest.raises(tools.Unreadable, match="nested too deep"):
            list(testrail._cases(deep.encode(), {}))
    assert len(parse(nested(testrail.MAX_DEPTH - 10)).rows) == 1
    at_limit = "<suite>" + "<sections><section>" * 20 + "<cases>" + case() + "</cases>" + "</section></sections>" * 20 + "</suite>"
    assert len(parse(at_limit).rows) == 1


def test_a_case_with_more_parts_than_any_case_has_is_refused():
    parts = "<x/>" * testrail.MAX_CASE_PARTS
    assert refusal(suite(case(custom=parts))) == v.IMPORT_XML_UNREADABLE
    assert len(parse(suite(case(custom="<x/>" * (testrail.MAX_CASE_PARTS - 10)))).rows) == 1


def test_more_cases_than_the_direct_import_takes_go_to_the_background():
    def cases(count: int) -> str:
        return suite("".join(f"<case><id>C{n}</id><title>Case number {n}</title></case>" for n in range(count)))

    assert len(parse(cases(v.IMPORT_MAX_ROWS)).rows) == v.IMPORT_MAX_ROWS
    over = cases(v.IMPORT_MAX_ROWS + 1)
    assert refusal(over) == {"code": "import_too_large", "message": v.IMPORT_TOO_MANY_ROWS}
    parsed = reader.ParsedImport(format=v.XML)
    assert len(list(reader.read_rows(parsed, over.encode(), limits=runner.LIMITS))) == v.IMPORT_MAX_ROWS + 1


def test_the_name_of_the_file_says_xml_and_what_it_holds_says_whose():
    assert [reader.format_of(name) for name in ("suite.xml", "Suite.XML", "a.b.xml")] == ["xml", "xml", "xml"]
    assert v.XML in v.IMPORT_FORMATS and vocab.MEDIA_TYPES[v.XML] == "application/xml"
    # Its own outermost elements, and no other tool's (test_case_import_zephyr_scale.py holds the whole table).
    assert {root for root, tool in tools.ROOTS.items() if tool == testrail.TOOL} == set(testrail.ROOTS)
    assert (tools.root_of(EXPORT), tools.root_of(DOCUMENTED), tools.root_of(JUNIT.encode())) == ("suite", "sections", "testsuites")


@pytest.mark.parametrize("head", [b"", b"<?xml version", b'<?xml version="1.0" encoding="UTF-8"?>\n', b"<!-- a long comment",
                                  b'<?xml version="1.0"?>\n<sui'])
def test_the_start_of_an_upload_that_ends_before_its_first_element_says_nothing(head):
    assert tools.root_of(head) is None
    tools.refuse_unknown(head)                                   # let through: the whole file is judged when it is read


def test_the_start_of_an_upload_is_enough_to_tell_whose_export_it_is():
    assert tools.root_of(EXPORT[:60]) == "suite"
    tools.refuse_unknown(EXPORT[:tools.HEAD_BYTES])
    with pytest.raises(HTTPException):
        tools.refuse_unknown(JUNIT.encode()[:40])
    with pytest.raises(HTTPException) as caught:
        tools.refuse_unknown(b"Title,Steps\nPay,Open\n")
    assert caught.value.detail == v.IMPORT_XML_UNREADABLE


# ── 5 ────────────────────────────────────────────────────────────────────────


def test_a_testrail_file_is_one_whose_cases_are_found_by_their_reference():
    assert parse(EXPORT).by_reference and reader.ParsedImport(format=v.GHERKIN).by_reference
    assert not reader.ParsedImport(format="csv").by_reference and not reader.ParsedImport(format="xlsx").by_reference


def test_a_leading_quote_in_a_testrail_case_is_its_own():
    """TestLookup's export puts a ``'`` before a cell a spreadsheet would run; no TestRail export does."""
    row = {"title": "'Quoted' titles stay", "preconditions": "'=1+1"}
    kept = svc.check_row(1, row, as_written=True)
    assert (kept.fields["title"], kept.fields["preconditions"]) == ("'Quoted' titles stay", "'=1+1")
    assert svc.check_row(1, row).fields["preconditions"] == "=1+1"            # a spreadsheet's cell loses the quote


def test_the_columns_of_a_testrail_file_are_called_what_any_file_calls_them():
    long = svc.check_row(3, {"title": "A long case", "preconditions": "x" * (v.IMPORT_MAX_CELL_CHARS + 1)}, as_written=True)
    assert long.reasons == [v.IMPORT_ROW_CELL_TOO_LONG.format(column="Preconditions")]
    assert svc.check_row(3, {"title": "No"}, as_written=True).reasons == [v.IMPORT_ROW_TITLE]


def test_a_case_that_was_imported_before_says_whether_it_changed():
    case_id, project = uuid.uuid4(), uuid.uuid4()
    ref = "testrail:C3863"
    run = svc.Run(project_id=project, file_name=NAME, options=svc.Options(), fingerprints={"same": (case_id, "Sign in")})
    known = svc.Known(tool=True, refs={ref: (case_id, "Sign in")})
    of = {"case_id": case_id, "title": "Sign in"}
    assert svc._duplicate_of(run, known, ref, "same") == (v.IMPORT_DUPLICATE_EXISTING, of)
    assert svc._duplicate_of(run, known, ref, "other") == (v.IMPORT_DUPLICATE_TOOL_CASE, of)
    assert "--update" in v.IMPORT_DUPLICATE_TOOL_CASE and "scenario" not in v.IMPORT_DUPLICATE_TOOL_CASE
    assert known.where(4) == "row 4"                                          # a case is a row, not a line


# ── 6 ────────────────────────────────────────────────────────────────────────


def test_no_case_stays_in_memory_after_its_row(monkeypatch):
    """What the parser holds is what it has read ahead (a few kilobytes), however long the file is."""
    roots = []
    real = testrail.ElementTree.iterparse

    def watched(*args, **kwargs):
        for event, element in real(*args, **kwargs):
            if event == "start" and element.tag == "suite":
                roots.append(element)
            yield event, element

    monkeypatch.setattr(testrail.ElementTree, "iterparse", watched)
    count = 3_000
    cases = "".join(case(f"Case number {n}", custom="<preconds>" + "p" * 500 + "</preconds>") for n in range(count))
    content = suite(cases, around="<description>d</description>{}").encode()
    assert len(content) > 1_500_000
    sheet = testrail.read(content)
    held: list[int] = []
    for _ in sheet.rows:                                         # after each row: how much of the file is still held
        held.append(sum(1 for _element in roots[-1].iter()))
    assert len(held) == count + 1 and len(roots) == 2            # the file is read twice: the columns, then the rows
    # 4 elements a case, 12,000 in the file; never more than one piece of reading ahead is there at once.
    assert max(held) < 400, max(held)
    assert sorted(held[100::500])[-1] < 400 and held[-1] <= 8
    assert sum(1 for _element in roots[0].iter()) == 1           # after the first reading nothing is left but the suite
