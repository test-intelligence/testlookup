"""TM-1 I5: a Zephyr Scale XML export read as a sheet of test cases.

1. The example file of SmartBear's documentation: every element it shows is read.
2. A whole export: a key, a folder, custom fields, a script written as one text. Zephyr Scale's own columns,
   what each is read as, and its own word for a priority.
3. What the reader has no rule for is kept where somebody sees it: a column of its own, or a line of the report.
4. What is no Zephyr Scale export, no XML, or unsafe XML is refused with its own sentence.
5. Which tool's file an ``.xml`` file is: the adapters, their outermost elements and the sentences that name them.
6. A case is found again by its key: the service treats the file as one no export of TestLookup wrote.
7. The file is read as a stream: no case stays in memory after its row.

``fixtures/zephyr_scale/documented.xml`` holds exactly the elements that the example export in SmartBear's
documentation shows ("Working with test cases", the picture of ``atm-exporter.xml``: its ``<issues>``,
``<labels>``, ``<name>``, ``<objective>``, ``<owner>``, ``<precondition>``, ``<priority>``, ``<status>`` and
``<testScript type="steps">`` with its steps, their HTML and the picture in one of them), with other words in it.
The picture does not show the start of the file, so ``fixtures/zephyr_scale/export.xml`` adds what an export is
known to hold beside them and no published example shows: the project's key and folders, a case's ``key``,
``<folder>``, ``<customFields>``, a script of type ``plain`` and ``bdd``. Those were not checked against a file
from a Zephyr Scale installation.

``fixtures/zephyr_scale/converter.xml`` is a file as SmartBear's own converter builds one for Zephyr Scale to
import (github.com/SmartBear/zephyr-scale-file-converter, ``app/xmlCreator.js``, read on 2027-01-01), with other
words in it: ``<modelVersion>`` and ``<exportDate>`` before the cases, ``<component>``, ``<customFields>`` with
a ``<customField name type>`` and its ``<value>``, steps counted from 0 with their data before what is expected,
and a script of type ``plain`` in ``<details>``. Its README says that the converter can write one ``<testCases>``
for each case and one ``<customFields>`` for each field, so the fixture does. That checks those parts against the
vendor's writer; the project's key and folders, a case's ``key``, ``<folder>`` and a script of type ``bdd`` are
still as unchecked as before.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.core import test_library_vocab as v
from app.core.case_import_mapping import ImportMapping
from app.services import test_case_import_file as reader
from app.services import test_case_import_qtest as qtest
from app.services import test_case_import_service as svc
from app.services import test_case_import_testrail as testrail
from app.services import test_case_import_tools as tools
from app.services import test_case_import_xray as xray
from app.services import test_case_import_zephyr_scale as zephyr
from app.worker import test_case_import_runner as runner

FIXTURES = Path(__file__).parent / "fixtures"
DOCUMENTED = (FIXTURES / "zephyr_scale" / "documented.xml").read_bytes()
EXPORT = (FIXTURES / "zephyr_scale" / "export.xml").read_bytes()
CONVERTER = (FIXTURES / "zephyr_scale" / "converter.xml").read_bytes()
TESTRAIL = (FIXTURES / "testrail" / "export.xml").read_bytes()
NAME = "atm-exporter.xml"
#: A Maven project of the old kind, which names no namespace: its outermost element is the one of an export.
POM = '<?xml version="1.0"?><project><modelVersion>4.0.0</modelVersion><artifactId>shop</artifactId></project>'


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


def project(cases: str, *, before: str = "", after: str = "") -> str:
    """Cases in the list of an export."""
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<project>{before}<testCases>{cases}</testCases>{after}</project>'


def case(name: str = "A case", inside: str = "", attributes: str = "") -> str:
    return f"<testCase{attributes}><name><![CDATA[{name}]]></name>{inside}</testCase>"


def steps(*each: str) -> str:
    return '<testScript type="steps"><steps>' + "".join(
        f'<step index="{index}">{one}</step>' for index, one in enumerate(each)) + "</steps></testScript>"


def cells(content: str) -> dict[str, str]:
    """The first case of the file, by Zephyr Scale's own columns."""
    header, first, *_more = list(zephyr.read(content.encode()).rows)
    return {column: text for column, text in zip(header, first) if text}


# ── 1 ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("content", [DOCUMENTED, DOCUMENTED.replace(b"\n", b"\r\n")], ids=["lf", "crlf"])
def test_every_element_of_the_documented_example_is_read(content):
    parsed = parse(content)
    assert (parsed.format, parsed.tool, [number for number, _row in parsed.rows]) == ("xml", "Zephyr Scale", [1])
    assert parsed.rows[0][1] == {
        "title": "Pay an order by card", "status": "Approved", "priority": "medium", "tags": "Checkout",
        "requirements": "SHOP-41", "objective": "A card payment completes the order",
        "preconditions": "A basket with one item",
        "steps_json": json.dumps([
            {"action": "Open the basket", "expected_result": "The basket lists one item"},
            {"action": "Pay with the test card", "expected_result": "The order is confirmed"},
        ]),
        "test_data": "Step 1: Item 4410\nStep 2: Card ending 4242",
    }
    # Nothing of the example is dropped unseen: its owner is a column nobody reads until somebody maps it,
    assert parsed.headers() == {
        "recognised": ["Name", "Priority", "Labels", "Coverage", "Objective", "Precondition", "Steps", "Test Data"],
        "ignored": ["Status"], "unknown": ["Owner (Zephyr Scale)"],
    }
    # and the picture in its first step is said on the row.
    assert parsed.notes == {1: [v.IMPORT_TOOL_PICTURE]}


def test_every_kind_of_element_in_the_documented_example_has_a_rule_of_its_own():
    """A real sample decides what the reader must know: no element of it may fall to the rule for the unknown."""
    seen: set[str] = set()
    real = zephyr._own_column

    def watched(tag: str) -> str:
        seen.add(tag)
        return real(tag)

    zephyr._own_column, before = watched, zephyr._own_column
    try:
        header, row = list(zephyr.read(DOCUMENTED).rows)
    finally:
        zephyr._own_column = before
    assert seen == set() and len([cell for cell in row if cell]) == len(header) == 10


def test_the_steps_are_what_the_service_takes_as_steps_json():
    check = svc.check_row(1, parse(DOCUMENTED).rows[0][1], as_written=True)
    assert check.reasons == [] and [(step["action"], step["expected_result"]) for step in check.fields["steps"]] == [
        ("Open the basket", "The basket lists one item"), ("Pay with the test card", "The order is confirmed")]
    assert (check.fields["priority"], check.fields["tags"]) == ("medium", ["Checkout"])
    assert [one["requirement_key"] for one in check.requirements] == ["SHOP-41"]
    assert check.fields["test_data"] == "Step 1: Item 4410\nStep 2: Card ending 4242"


# ── 2 ────────────────────────────────────────────────────────────────────────


def test_every_case_of_an_export_is_a_row():
    parsed = parse(EXPORT)
    assert [number for number, _row in parsed.rows] == [1, 2, 3, 4]
    rows = by_title(parsed)
    assert rows["Pay an order by card"] == {
        "external_ref": "zephyr-scale:SHOP-T1", "title": "Pay an order by card", "folder_path": "Checkout/Payments",
        "status": "Approved", "priority": "High", "feature_area": "Payments", "tags": "Checkout; Smoke",
        "requirements": "SHOP-41; SHOP-57",
        "objective": "A card payment completes the order.\nFees & taxes are shown before paying.",
        "preconditions": "- A basket with one item\n- A signed-in customer",
        "steps_json": json.dumps([
            {"action": "Open the basket", "expected_result": "The basket lists one item"},
            {"action": "Pay with the test card", "expected_result": "The order is confirmed:\na number is shown, and an e-mail is sent"},
            {"action": "Open My orders (https://shop.example.invalid/orders)", "expected_result": ""},
        ]),
        "test_data": "Step 1: Item 4410\nStep 2:\nCard ending 4242\nExpiry 12/30",
    }
    assert [(row["external_ref"], row.get("folder_path"), row["priority"]) for _number, row in parsed.rows] == [
        ("zephyr-scale:SHOP-T1", "Checkout/Payments", "High"), ("zephyr-scale:SHOP-T2", "Checkout/Payments", "medium"),
        ("zephyr-scale:SHOP-T3", "Accounts", "Low"), ("zephyr-scale:SHOP-T4", None, "medium"),
    ]
    # An element Zephyr Scale writes empty is no cell: an update does not take it to clear the case.
    assert set(rows["A declined card is explained"]) == {"external_ref", "title", "folder_path", "status", "priority", "steps_json"}
    assert parsed.notes == {1: [v.IMPORT_TOOL_PICTURE]}


def test_a_script_written_as_one_text_is_a_step_for_each_of_its_lines():
    rows = by_title(parse(EXPORT))
    assert [step["action"] for step in json.loads(rows["A declined card is explained"]["steps_json"])] == [
        "Pay with the card that is always declined.", "The page says that the card was declined and keeps the basket."]
    assert [step["action"] for step in json.loads(rows["Sign in with a wrong password"]["steps_json"])] == [
        "Given a customer with an account", "When they sign in with a wrong password",
        "Then the page says that the e-mail or the password is wrong"]


def test_a_file_as_smartbears_converter_writes_it_is_read_whole():
    """What the file says about itself (its model version, its date) is no part of a case, and nothing is left out."""
    sheet = zephyr.read(CONVERTER)
    header, *found = list(sheet.rows)
    assert sheet.left_out == []
    assert header == ["Name", "Status", "Priority", "Component", "Labels", "Coverage", "Objective", "Precondition",
                      "Steps", "Test Data", "Owner (Zephyr Scale)", "Field: Automation", "Field: Browsers"]
    first, second = ({column: text for column, text in zip(header, row) if text} for row in found)
    assert first == {
        "Name": "Return an order", "Status": "Draft", "Priority": "Normal", "Component": "Orders",
        "Labels": "Returns; Regression", "Coverage": "SHOP-88; SHOP-91",
        "Objective": "A customer can send an order back within 30 days.",
        "Precondition": "An order that was delivered last week",
        "Steps": json.dumps([{"action": "Open the order", "expected_result": "The order has a Return button"},
                             {"action": "Choose Return and a reason", "expected_result": "A return label is shown"}]),
        "Test Data": "Step 1: Order 7731", "Owner (Zephyr Scale)": "JIRAUSER10100",
        "Field: Automation": "Manual", "Field: Browsers": "Firefox, Safari",
    }
    # A script of type ``plain`` is in ``<details>``: a step for each of its lines.
    assert second == {"Name": "A return after 30 days is refused", "Status": "Draft", "Priority": "High", "Steps": json.dumps([
        {"action": "Open an order that was delivered 31 days ago.", "expected_result": ""},
        {"action": "The page says that the order can no longer be returned.", "expected_result": ""}])}
    assert sheet.notes == {}


def test_the_import_takes_the_converters_file_as_any_export():
    parsed = parse(CONVERTER)
    assert parsed.tool == zephyr.LABEL and parsed.ignored == ["Status"]      # no "Model Version" beside it
    rows = by_title(parsed)
    assert rows["Return an order"] == {
        "title": "Return an order", "status": "Draft", "priority": "medium", "feature_area": "Orders",
        "tags": "Returns; Regression", "requirements": "SHOP-88; SHOP-91",
        "objective": "A customer can send an order back within 30 days.",
        "preconditions": "An order that was delivered last week",
        "steps_json": json.dumps([{"action": "Open the order", "expected_result": "The order has a Return button"},
                                  {"action": "Choose Return and a reason", "expected_result": "A return label is shown"}]),
        "test_data": "Step 1: Order 7731",
    }
    assert rows["A return after 30 days is refused"]["priority"] == "High"


def test_every_list_of_cases_and_of_fields_in_a_file_is_read():
    """The converter can write a ``<testCases>`` for each case and a ``<customFields>`` for each field of a case."""
    lists = project(case("First"), after="<testCases>" + case("Second") + case("Third") + "</testCases>")
    header, *found = list(zephyr.read(lists.encode()).rows)
    assert [row[header.index("Name")] for row in found] == ["First", "Second", "Third"]
    fields = "".join(f'<customFields><customField name="{name}" type="SINGLE_LINE_TEXT"><value>{value}</value></customField>'
                     "</customFields>" for name, value in (("Team", "Blue"), ("Area", "North")))
    assert cells(project(case(inside=fields))) == {"Name": "A case", "Field: Team": "Blue", "Field: Area": "North"}


def test_the_columns_are_zephyr_scales_own_and_say_what_each_is_read_as():
    parsed = parse(EXPORT)
    assert states(parsed) == {
        "Key": ("read", "External Ref"), "Name": ("read", "Title"), "Folder": ("read", "Folder path"),
        "Status": ("ignored", None), "Priority": ("read", "Priority"), "Component": ("read", "Feature Area"),
        "Labels": ("read", "Tags"), "Coverage": ("read", "Requirements"), "Objective": ("read", "Objective"),
        "Precondition": ("read", "Preconditions"), "Steps": ("read", "Steps JSON"), "Test Data": ("read", "Test Data"),
        "Owner (Zephyr Scale)": ("unknown", None), "Created By": ("unknown", None), "Created On": ("unknown", None),
        "Field: Automation": ("unknown", None), "Field: Browsers": ("unknown", None), "Estimated Time": ("unknown", None),
        "Updated By": ("unknown", None), "Updated On": ("unknown", None),
    }
    report = parsed.mapping_report()
    assert report is not None and report["tool"] == "Zephyr Scale"
    assert [one["name"] for one in report["columns"]] == list(states(parsed))
    assert parsed.ignored == ["Status", zephyr.EMPTY_FOLDERS]       # "Returns" is listed and no case is in it


def test_with_apply_status_the_status_of_zephyr_scale_is_read():
    parsed = parse(EXPORT, apply_status=True)
    assert states(parsed)["Status"] == ("read", "Status") and parsed.ignored == [zephyr.EMPTY_FOLDERS]
    assert [row["status"] for _number, row in parsed.rows] == ["Approved", "Draft", "Deprecated", "Draft"]


def test_without_folders_the_folder_is_the_suite_and_without_requirement_links_the_coverage_is_not_read():
    parsed = parse(EXPORT, folders=False, requirements=False)
    told = states(parsed)
    assert told["Folder"] == ("read", "Suite") and told["Coverage"] == ("unknown", None)
    assert parsed.rows[0][1]["suite_name"] == "Checkout/Payments" and "requirements" not in parsed.rows[0][1]


def test_a_custom_field_is_read_when_the_project_has_one_of_that_name():
    field = svc.Field(key="automation", name="automation", type="text", required=False, options=[])
    parsed = parse(EXPORT, custom=[field])
    assert states(parsed)["Field: Automation"] == ("read", "Field: automation")
    assert by_title(parsed)["Pay an order by card"]["custom:automation"] == "Planned"


def test_normal_is_zephyr_scales_word_for_a_medium_priority():
    """Zephyr Scale's priorities are High, Normal and Low. The report says what Normal was read as, and a mapping can say otherwise."""
    told = {one["value"]: (one["reads_as"], one["mapped"], one["rows"]) for one in parse(EXPORT).mapping_report()["values"]}
    assert told == {"High": ("high", False, 1), "Normal": ("medium", False, 2), "Low": ("low", False, 1)}
    assert all(svc.check_row(number, row, as_written=True).reasons == [] for number, row in parse(EXPORT).rows)
    mapped = parse(EXPORT, mapping=ImportMapping(values={"Priority": {"normal": "low", "High": "critical"}}))
    assert [row["priority"] for _number, row in mapped.rows] == ["critical", "low", "Low", "low"]
    assert {one["value"]: (one["reads_as"], one["mapped"]) for one in mapped.mapping_report()["values"]}["Normal"] == ("low", True)
    # A word that is neither TestLookup's nor Zephyr Scale's own is left to the mapping, as in any file.
    odd = parse(project(case(inside="<priority>Blocker</priority>")))
    assert odd.mapping_report()["values"] == [{"column": "Priority", "value": "Blocker", "rows": 1, "mapped": False, "reads_as": None}]
    assert svc.check_row(1, odd.rows[0][1], as_written=True).reasons == [v.IMPORT_ROW_PRIORITY]


def test_the_word_is_zephyr_scales_and_not_every_files():
    """In a TestRail export, or a spreadsheet, a priority called Normal is nobody's own word: it needs the mapping."""
    changed = TESTRAIL.replace(b"<priority>Medium</priority>", b"<priority>Normal</priority>")
    assert changed != TESTRAIL
    told = {one["value"]: one["reads_as"] for one in reader.parse_upload("master.xml", changed).mapping_report()["values"]
            if one["column"] == "Priority"}
    assert told["Normal"] is None
    sheet = reader.parse_upload("cases.csv", b"Title,Priority\nPay an order,Normal\n")
    assert sheet.mapping_report()["values"][0]["reads_as"] is None and sheet.rows[0][1]["priority"] == "Normal"
    assert "tool" not in sheet.mapping_report() and sheet.tool is None


def test_only_a_column_that_some_case_fills_is_there():
    one = parse(project(case("First") + case("Second", inside="<component>Billing</component>")))
    assert [column["name"] for column in one.columns] == ["Name", "Component"]
    assert "Steps" not in states(parse(project(case(inside='<testScript type="steps"><steps/></testScript>'))))


def test_the_mapping_of_columns_is_the_one_of_any_file():
    mapping = ImportMapping(columns={"Owner (Zephyr Scale)": "Owner", "Folder": None, "Estimated Time": "Description"})
    parsed = parse(EXPORT, mapping=mapping)
    told = states(parsed)
    assert told["Owner (Zephyr Scale)"] == ("mapped", "Owner") and told["Folder"] == ("left_out", None)
    assert told["Estimated Time"] == ("mapped", "Description")
    row = by_title(parsed)["Pay an order by card"]
    assert (row["owner"], row["description"]) == ("admin", "1800") and "folder_path" not in row


@pytest.mark.parametrize(("written", "path"), [
    ("/Checkout/Payments", "Checkout/Payments"), ("Checkout/Payments", "Checkout/Payments"), ("/", ""), ("", ""),
    (" / Orders  and   returns / Refunds / ", "Orders and returns/Refunds"), ("//A///B", "A/B"),
])
def test_a_folder_is_the_path_the_import_takes(written, path):
    assert zephyr.folder_path(written) == path
    assert cells(project(case(inside=f"<folder><![CDATA[{written}]]></folder>"))).get("Folder", "") == path


# ── 3 ────────────────────────────────────────────────────────────────────────


def test_an_element_of_a_case_that_the_reader_does_not_know_is_a_column_of_its_own():
    extra = ("<version>7</version><description>Old text</description><estimatedTime>1800</estimatedTime>"
             '<attachments><attachment id="12" name="flow.png"/></attachments><archived>false</archived>'
             "<webLinks><webLink><url>https://wiki.example.invalid/pay</url><description>The flow</description></webLink></webLinks>"
             "<parameters/><testDataWrapper></testDataWrapper>")
    parsed = parse(project(case(inside=extra)), upsert=True)
    assert states(parsed) == {
        "Name": ("read", "Title"),
        # Never under a name the import reads by itself: a "Version" would be taken for TestLookup's.
        "Version (Zephyr Scale)": ("unknown", None), "Description (Zephyr Scale)": ("unknown", None),
        "Estimated Time": ("unknown", None), "Attachments": ("unknown", None), "Archived": ("unknown", None),
        "Web Links": ("unknown", None),
    }
    assert parsed.rows[0][1] == {"title": "A case"} and "version" not in parsed.fields
    told = cells(project(case(inside=extra)))
    # What an element says is all there: its attributes too, since that is where an export may keep a name.
    assert told["Attachments"] == "id: 12; name: flow.png"
    assert told["Web Links"] == "https://wiki.example.invalid/pay; The flow"


def test_the_key_of_a_case_is_read_where_the_file_has_it():
    assert cells(project(case(attributes=' id="9" key="SHOP-T9"')))["Key"] == "zephyr-scale:SHOP-T9"
    assert cells(project(case(inside="<key>SHOP-T9</key>")))["Key"] == "zephyr-scale:SHOP-T9"
    assert "Key" not in cells(project(case()))
    # The key of an issue that a case covers is the issue's, never the case's.
    covered = cells(project(case(inside="<issues><issue><key>SHOP-41</key></issue></issues>")))
    assert "Key" not in covered and covered["Coverage"] == "SHOP-41"
    assert svc.check_row(1, parse(project(case("Pay an order", attributes=' key="SHOP-T9"'))).rows[0][1], as_written=True).fields[
        "external_ref"] == "zephyr-scale:SHOP-T9"


@pytest.mark.parametrize(("fields", "told"), [
    ('<customField name="Risk" type="SINGLE_LINE_TEXT"><value><![CDATA[High]]></value></customField>', {"Field: Risk": "High"}),
    ('<customField name="Browsers"><value>Chrome</value><value>Firefox</value></customField>', {"Field: Browsers": "Chrome; Firefox"}),
    ("<customField><name>Risk</name><value>High</value></customField>", {"Field: Risk": "High"}),
    ('<customField name="Notes"><![CDATA[<p>one</p><p>two</p>]]></customField>', {"Field: Notes": "one\ntwo"}),
    ('<customField name="Empty"><value></value></customField>', {}),
    ("<risk>High</risk>", {"Field: Risk": "High"}),
    ('<customField name="Risk"><value>High</value></customField><customField name="Risk"><value>Low</value></customField>',
     {"Field: Risk": "High\nLow"}),
])
def test_a_custom_field_is_a_column_under_its_name(fields, told):
    found = cells(project(case(inside=f"<customFields>{fields}</customFields>")))
    assert {column: text for column, text in found.items() if column != "Name"} == told


def test_a_step_without_text_of_its_own_is_left_out_and_the_row_says_so():
    content = project(case(inside=steps(
        "<description>Open the page</description><expectedResult>It opens</expectedResult><testData>a</testData>",
        "<description></description><expectedResult>Nothing to do here</expectedResult><testData>b</testData>",
        "<description><![CDATA[<br/>]]></description>",
        "<description>Close it</description><testData>c</testData>",
    )))
    parsed = parse(content)
    assert json.loads(parsed.rows[0][1]["steps_json"]) == [
        {"action": "Open the page", "expected_result": "It opens"}, {"action": "Close it", "expected_result": ""}]
    # The data is numbered as the steps that are kept.
    assert parsed.rows[0][1]["test_data"] == "Step 1: a\nStep 2: c"
    assert parsed.notes == {1: [v.IMPORT_TOOL_NO_STEP_TEXT]}


def test_a_step_that_holds_something_else_than_a_text_keeps_its_place():
    """A step that calls another test case has no description. What it holds instead is its text, so the order stays."""
    content = project(case(inside=steps(
        "<testCaseKey>SHOP-T1</testCaseKey>", '<testCase key="SHOP-T2"/>',
        "<description>Pay again</description><customFields><customField name=\"Env\"><value>UAT</value></customField></customFields>",
    )))
    sheet = zephyr.read(content.encode())
    header, row = list(sheet.rows)
    assert [step["action"] for step in json.loads(row[header.index("Steps")])] == [
        "Test Case Key: SHOP-T1", "Test Case: key: SHOP-T2", "Pay again"]
    # A step with a text of its own keeps that text, and what else it holds is named in the report.
    assert sheet.left_out == ["Custom Fields of a step"] and sheet.notes == {}
    # A case inside a step is part of that step, never a row.
    assert len(parse(content).rows) == 1


def test_separated_steps_win_over_a_script_written_as_one_text():
    both = ('<testScript type="steps"><details>Old text</details><steps><step index="0"><description>Do it</description>'
            "</step></steps></testScript>")
    parsed = parse(project(case(inside=both)))
    assert json.loads(parsed.rows[0][1]["steps_json"]) == [{"action": "Do it", "expected_result": ""}]
    assert parsed.notes == {1: [v.IMPORT_TOOL_STEPS_TWICE]}


def test_folders_that_no_case_is_in_are_named_in_the_report():
    listed = '<folders><folder fullPath="A" index="0"/><folder fullPath="A/B" index="1"/>{}</folders>'
    inside = case(inside="<folder>/A/B</folder>")
    assert zephyr.read(project(inside, before=listed.format("")).encode()).left_out == []
    assert zephyr.read(project(inside, before=listed.format('<folder fullPath="C"/>')).encode()).left_out == [zephyr.EMPTY_FOLDERS]
    # Written as a tree, or as text, a folder is known the same way.
    tree = '<folders><folder name="A"><folder name="B"/><folder name="D"/></folder></folders>'
    assert zephyr.read(project(inside, before=tree).encode()).left_out == [zephyr.EMPTY_FOLDERS]
    assert zephyr.read(project(inside, before="<folders><folder>/A/B</folder></folders>").encode()).left_out == []
    assert zephyr.read(project(inside, before="<folders><folder>/A/B</folder><folder>X</folder></folders>").encode()).left_out == [
        zephyr.EMPTY_FOLDERS]


def test_what_the_file_holds_outside_its_cases_is_named_in_the_report():
    around = ("<modelVersion>1.0</modelVersion><projectId>10400</projectId><projectKey>SHOP</projectKey>"
              "<exportDate>2026-11-03 10:02:11 UTC</exportDate>")
    assert zephyr.read(project(case(), before=around).encode()).left_out == []
    more = '<testRuns><testRun key="SHOP-R1"><name>Sprint 4</name></testRun></testRuns><testPlans/><note>kept by hand</note>'
    assert zephyr.read(project(case(), before=around, after=more).encode()).left_out == ["Test Runs", "Note"]


def test_only_a_case_of_the_files_list_is_a_row():
    """A ``<testCase>`` anywhere else is a part of what holds it (a run's item, an archive), and is named with it."""
    elsewhere = ('<testRuns><testRun><items><testCase key="SHOP-T7"><name>In a run</name></testCase></items></testRun></testRuns>'
                 '<testCase key="SHOP-T8"><name>Beside the list</name></testCase>')
    sheet = zephyr.read(project(case("In the list", attributes=' key="SHOP-T1"'), after=elsewhere).encode())
    header, *found = list(sheet.rows)
    assert [dict(zip(header, row)) for row in found] == [{"Key": "zephyr-scale:SHOP-T1", "Name": "In the list"}]
    assert sheet.left_out == ["Test Runs", "Test Case"]


def test_more_fields_than_a_file_can_have_columns_are_left_out_and_said():
    many = "".join(f"<field{n}>x</field{n}>" for n in range(zephyr.MAX_COLUMNS + 20))
    parsed = parse(project(case(inside=many)))
    assert len(parsed.columns) == zephyr.MAX_COLUMNS and parsed.ignored == [zephyr.MORE_FIELDS]


@pytest.mark.parametrize(("tag", "label"), [
    ("estimatedTime", "Estimated Time"), ("createdOn", "Created On"), ("testDataWrapper", "Test Data Wrapper"),
    ("automation_type", "Automation Type"), ("webLinks", "Web Links"), ("URL", "URL"), ("owner", "Owner"),
    ("confluencePageLinks", "Confluence Page Links"), ("x", "X"),
])
def test_an_element_name_as_a_columns_name(tag, label):
    assert zephyr.label_of(tag) == label


def test_control_characters_that_a_tool_exported_are_dropped_before_the_file_is_read():
    parsed = parse(project(case("Pas\x00ted\x0b name", inside="<objective>one&#9;two&#10;three\x1f\tfour</objective>")).encode())
    assert parsed.rows[0][1] == {"title": "Pasted name", "objective": "one\ttwo\nthree\tfour"}


# ── 4 ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("content", [
    POM, "<project/>", "<project><testcases/></project>", "<project><name>Shop</name><testCase><name>T</name></testCase></project>",
    "<project><modules><testCases><testCase><name>Nested one</name></testCase></testCases></modules></project>",
], ids=["a Maven project", "an empty project", "another spelling", "a case outside the list", "a list deeper in"])
def test_a_project_that_is_no_zephyr_scale_export_is_refused_as_that(content):
    assert refusal(content) == v.IMPORT_XML_UNKNOWN
    # Its outermost element alone does not say so: the start of the upload is let through, and the reading refuses it.
    tools.refuse_unknown(content.encode())


def test_a_namespace_makes_it_another_programs_file():
    """A Maven project of today names its namespace, and no export does: the start of the upload is enough to refuse it."""
    maven = POM.replace("<project>", '<project xmlns="http://maven.apache.org/POM/4.0.0">')
    for content in (maven, project(case()).replace("<project>", '<project xmlns="urn:x">')):
        assert refusal(content) == v.IMPORT_XML_UNKNOWN
        with pytest.raises(HTTPException) as caught:
            tools.refuse_unknown(content.encode())
        assert (caught.value.status_code, caught.value.detail) == (422, v.IMPORT_XML_UNKNOWN)


@pytest.mark.parametrize("content", [
    "<suite><testCases><testCase><name>T</name></testCase></testCases></suite>",
    "<Project><testCases><testCase><name>T</name></testCase></testCases></Project>",
    '<project xmlns="urn:x"><testCases><testCase><name>T</name></testCase></testCases></project>',
], ids=["another tool's root", "another spelling of the root", "a namespace"])
def test_the_reader_takes_only_a_file_whose_outermost_element_is_its_own(content):
    """Whatever chose the reader: handed another file, it says so and gives no row."""
    with pytest.raises(tools.NotThisTool):
        list(zephyr.read(content.encode()).rows)


def test_a_list_without_a_case_says_so():
    assert refusal("<project><testCases/></project>") == v.IMPORT_XML_NO_CASE
    assert refusal(project("", before="<projectKey>SHOP</projectKey>")) == v.IMPORT_XML_NO_CASE


@pytest.mark.parametrize("content", [
    b"<project><testCases>", project(case()).encode()[:-12], b"<project><testCases></project>",
    '<project>\ufffe</project>'.encode(), b'<?xml version="1.0" encoding="no-such"?><project><testCases/></project>',
])
def test_what_is_no_xml_is_refused(content):
    assert refusal(content) == v.IMPORT_XML_UNREADABLE


BILLION = ('<?xml version="1.0"?><!DOCTYPE project [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">'
           '<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;">]><project><testCases><testCase><name>&c;</name></testCase></testCases></project>')
EXTERNAL = ('<?xml version="1.0"?><!DOCTYPE project [<!ENTITY file SYSTEM "file:///etc/hostname">]>'
            "<project><testCases><testCase><name>&file; name</name></testCase></testCases></project>")
DOCTYPE_ONLY = '<?xml version="1.0"?><!DOCTYPE project SYSTEM "http://127.0.0.1:9/project.dtd">' + project(case()).split("\n", 1)[1]


@pytest.mark.parametrize("content", [BILLION, EXTERNAL, DOCTYPE_ONLY], ids=["entities", "a file by an entity", "a doctype"])
def test_a_document_type_definition_is_never_read(content):
    assert refusal(content) == v.IMPORT_XML_UNREADABLE
    with pytest.raises(HTTPException) as caught:
        tools.refuse_unknown(content.encode())
    assert caught.value.detail == v.IMPORT_XML_UNREADABLE
    # The reader refuses it by itself, whatever was checked before it was called.
    with pytest.raises(tools.Unreadable):
        list(zephyr.read(content.encode()).rows)
    with pytest.raises(tools.Unreadable):
        list(zephyr._cases(content.encode()))


def test_a_case_without_a_name_is_a_row_that_says_what_it_lacks():
    parsed = parse(project('<testCase key="SHOP-T1"><name></name></testCase><testCase key="SHOP-T2"><name>Second one</name></testCase>'))
    assert [(number, row.get("title")) for number, row in parsed.rows] == [(1, None), (2, "Second one")]
    assert svc.check_row(1, parsed.rows[0][1], as_written=True).reasons == [v.IMPORT_ROW_TITLE]


def test_elements_nested_deeper_than_any_export_are_refused_before_they_cost_memory():
    def nested(levels: int) -> str:
        return project(case(inside="<a>" * levels + "</a>" * levels))

    assert refusal(nested(zephyr.MAX_DEPTH)) == v.IMPORT_XML_UNREADABLE
    for deep in (nested(zephyr.MAX_DEPTH), "<project>" + "<a>" * (zephyr.MAX_DEPTH + 1)):
        with pytest.raises(tools.Unreadable, match="nested too deep"):
            list(zephyr._cases(deep.encode()))
    assert len(parse(nested(zephyr.MAX_DEPTH - 10)).rows) == 1


def test_a_case_with_more_parts_than_any_case_has_is_refused():
    assert refusal(project(case(inside="<x/>" * zephyr.MAX_CASE_PARTS))) == v.IMPORT_XML_UNREADABLE
    assert len(parse(project(case(inside="<x/>" * (zephyr.MAX_CASE_PARTS - 10)))).rows) == 1


def test_more_cases_than_the_direct_import_takes_go_to_the_background():
    def cases(count: int) -> str:
        return project("".join(f'<testCase key="SHOP-T{n}"><name>Case number {n}</name></testCase>' for n in range(count)))

    assert len(parse(cases(v.IMPORT_MAX_ROWS)).rows) == v.IMPORT_MAX_ROWS
    over = cases(v.IMPORT_MAX_ROWS + 1)
    assert refusal(over) == {"code": "import_too_large", "message": v.IMPORT_TOO_MANY_ROWS}
    parsed = reader.ParsedImport(format=v.XML)
    assert len(list(reader.read_rows(parsed, over.encode(), limits=runner.LIMITS))) == v.IMPORT_MAX_ROWS + 1


# ── 5 ────────────────────────────────────────────────────────────────────────

ADAPTERS = (testrail, zephyr, xray)


def test_what_a_file_holds_says_whose_it_is():
    assert tools.ROOTS == {root: adapter.TOOL for adapter in ADAPTERS for root in adapter.ROOTS}
    assert [tools._adapter(root) for root in ("suite", "sections", "project", "rss", "testsuites", None)] == [
        testrail, testrail, zephyr, xray, None, None]
    assert (tools.root_of(EXPORT), tools.root_of(DOCUMENTED), tools.root_of(TESTRAIL)) == ("project", "project", "suite")
    assert (tools.open_sheet(EXPORT).tool, tools.open_sheet(TESTRAIL).tool) == ("zephyr_scale", "testrail")
    assert (parse(EXPORT).tool, reader.parse_upload("master.xml", TESTRAIL).tool) == ("Zephyr Scale", "TestRail")
    assert reader.parse_upload("master.xml", TESTRAIL).mapping_report()["tool"] == "TestRail"


def test_the_start_of_an_upload_is_enough_to_let_it_through():
    assert tools.root_of(EXPORT[:80]) == "project" and tools.root_of(EXPORT[:60]) is None
    tools.refuse_unknown(EXPORT[:tools.HEAD_BYTES])
    tools.refuse_unknown(b'<?xml version="1.0"?>\n<proj')             # ends before its first element: says nothing


def test_the_sentences_name_every_tool_that_is_read():
    assert v.IMPORT_XML_TOOLS == tuple(adapter.LABEL for adapter in ADAPTERS)
    for sentence in (v.IMPORT_XML_UNKNOWN, v.IMPORT_NOT_A_FILE):
        assert all(label in sentence for label in v.IMPORT_XML_TOOLS), sentence


def test_a_reference_of_each_tool_is_one_the_import_keeps():
    for adapter, number in ((testrail, "C3863"), (zephyr, "SHOP-T12"), (xray, "SHOP-12"), (qtest, "TC-7")):
        assert v.normalize_external_ref(f"{adapter.REF_SYSTEM}:{number}") == f"{adapter.REF_SYSTEM}:{number}"
    assert len({adapter.REF_SYSTEM for adapter in (testrail, zephyr, xray, qtest)}) == 4


# ── 6 ────────────────────────────────────────────────────────────────────────


def test_a_zephyr_scale_file_is_one_whose_cases_are_found_by_their_reference():
    assert parse(EXPORT).by_reference and parse(DOCUMENTED).by_reference


def test_a_case_that_was_imported_before_says_whether_it_changed():
    case_id, owner = uuid.uuid4(), uuid.uuid4()
    ref = "zephyr-scale:SHOP-T1"
    run = svc.Run(project_id=owner, file_name=NAME, options=svc.Options(), fingerprints={"same": (case_id, "Pay")})
    known = svc.Known(tool=True, refs={ref: (case_id, "Pay")})
    of = {"case_id": case_id, "title": "Pay"}
    assert svc._duplicate_of(run, known, ref, "same") == (v.IMPORT_DUPLICATE_EXISTING, of)
    assert svc._duplicate_of(run, known, ref, "other") == (v.IMPORT_DUPLICATE_TOOL_CASE, of)


# ── 7 ────────────────────────────────────────────────────────────────────────


def test_no_case_stays_in_memory_after_its_row(monkeypatch):
    """What the parser holds is what it has read ahead (a few kilobytes), however long the file is."""
    roots = []
    real = zephyr.ElementTree.iterparse

    def watched(*args, **kwargs):
        for event, element in real(*args, **kwargs):
            if event == "start" and element.tag == "project":
                roots.append(element)
            yield event, element

    monkeypatch.setattr(zephyr.ElementTree, "iterparse", watched)
    count = 3_000
    inside = "<objective>" + "p" * 500 + "</objective>" + steps("<description>Do it</description><expectedResult>Done</expectedResult>")
    folders = "<folders>" + "".join(f'<folder fullPath="F{n}" index="{n}"/>' for n in range(2_000)) + "</folders>"
    content = project("".join(case(f"Case number {n}", inside=inside) for n in range(count)), before=folders).encode()
    assert len(content) > 2_000_000
    sheet = zephyr.read(content)
    held: list[int] = []
    for _ in sheet.rows:                                         # after each row: how much of the file is still held
        held.append(sum(1 for _element in roots[-1].iter()))
    assert len(held) == count + 1 and len(roots) == 2            # the file is read twice: the columns, then the rows
    # 8 elements a case, 24,000 in the file; never more than one piece of reading ahead is there at once.
    assert max(held) < 400, max(held)
    # At the end: the project, its list, and the last case, which goes when the reading is picked up again.
    assert sorted(held[100::500])[-1] < 400 and held[-1] <= 10
    assert sum(1 for _element in roots[0].iter()) == 1           # after the first reading nothing is left but the project
