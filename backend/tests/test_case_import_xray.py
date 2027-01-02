"""TM-1 I5: Jira's XML export of issues read as a sheet of test cases: the tests of Xray, and of Zephyr Squad.

1. A whole export: every test of it is a row, with its key, steps, folder, fields and what it covers. The columns,
   what each is read as, and Jira's own words for a priority.
2. The steps: both spellings Xray writes, by their number; a scenario written as one text; Zephyr Squad's.
3. Step texts that are not XML: the file is read once more with them taken as they are written.
4. Which issues are test cases, and what the file is called.
5. What the reader has no rule for is kept where somebody sees it.
6. What is no export of Jira, no XML, or unsafe XML is refused with its own sentence.
7. A case is found again by its key. The file is read as a stream.

No export of a real Jira project was there. ``fixtures/xray/export.xml`` holds the elements that SmartBear's
converter of these files reads (github.com/SmartBear/zephyr-scale-file-converter, ``app/testCaseXMLParser.js``: an
item's ``key``, ``summary``, ``description``, ``status``, ``priority``, ``labels``, ``component``, ``issuelinks``,
``assignee``, ``reporter`` and ``customfields``, and Xray's steps with ``index``, ``step``, ``data`` and ``result``,
or ``Action``, ``Data`` and ``Expected_Result``), the fields that Xray's documentation of its custom fields names
(Test Type, Cucumber Scenario, Test Repository Path), and the other elements Jira is known to write for an issue.
``fixtures/xray/steps_not_xml.xml`` has step texts with markup that is never closed and an ``&`` alone, which is
what that converter repairs before it parses a file.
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
from app.services import test_case_import_service as svc
from app.services import test_case_import_tools as tools
from app.services import test_case_import_xray as xray
from app.worker import test_case_import_runner as runner

FIXTURES = Path(__file__).parent / "fixtures" / "xray"
EXPORT = (FIXTURES / "export.xml").read_bytes()
NOT_XML = (FIXTURES / "steps_not_xml.xml").read_bytes()
NAME = "SearchRequest.xml"
KEY = f'key="{xray.XRAY_STEPS}"'
SQUAD_KEY = f'key="{xray.SQUAD_STEPS}"'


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


def feed(items: str, *, channel: str = '<issue start="0" end="1" total="1"/>') -> str:
    """Issues in the channel of an export."""
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<rss version="0.92"><channel><title>Jira</title>{channel}{items}</channel></rss>'


def item(summary: str = "A case", inside: str = "", *, key: str = "SHOP-1", kind: str = "Test") -> str:
    return (f'<item><key id="1">{key}</key><summary>{summary}</summary>'
            f'{f"<type id=\"1\">{kind}</type>" if kind else ""}{inside}</item>')


def custom(name: str, values: str, attributes: str = "") -> str:
    return (f"<customfields><customfield {attributes}><customfieldname>{name}</customfieldname>"
            f"<customfieldvalues>{values}</customfieldvalues></customfield></customfields>")


def steps(*each: str, attributes: str = KEY) -> str:
    return custom("Manual Test Steps", "<steps>" + "".join(f"<step>{one}</step>" for one in each) + "</steps>", attributes)


def cells(content: str | bytes) -> dict[str, str]:
    """The first case of the file, by the reader's own columns."""
    raw = content if isinstance(content, bytes) else content.encode()
    header, first, *_more = list(xray.read(raw).rows)
    return {column: text for column, text in zip(header, first) if text}


# ── 1 ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("content", [EXPORT, EXPORT.replace(b"\n", b"\r\n")], ids=["lf", "crlf"])
def test_every_test_of_an_export_is_a_row(content):
    parsed = parse(content)
    assert (parsed.format, parsed.tool, [number for number, _row in parsed.rows]) == ("xml", "Xray", [1, 2, 3])
    rows = by_title(parsed)
    assert rows["Return an order"] == {
        "external_ref": "jira:SHOP-12", "title": "Return an order", "folder_path": "Orders/Returns",
        "status": "To Do", "priority": "critical", "test_type": "Manual", "feature_area": "Orders, Payments",
        "tags": "returns; smoke", "requirements": "SHOP-3; SHOP-4",
        "description": "A customer returns an order within 30 days.\n- paid by card\n- paid by voucher",
        "steps_json": json.dumps([
            {"action": "Open the order", "expected_result": "The order is shown"},
            {"action": "Choose Return and confirm", "expected_result": 'The order reads "Return requested"'},
            {"action": "Print the label", "expected_result": ""},
        ]),
        "test_data": "Step 2: reason: too small\nStep 3:\nprinter: A4\ntray: 2",
    }
    assert [(row["external_ref"], row.get("folder_path"), row["priority"], row["test_type"])
            for _number, row in parsed.rows] == [
        ("jira:SHOP-12", "Orders/Returns", "critical", "Manual"), ("jira:SHOP-13", None, "Medium", "Cucumber"),
        ("jira:SHOP-14", None, "Low", "Manual"),
    ]
    # An element Jira writes empty is no cell: an update does not take it to clear the case.
    assert "description" not in rows["A return after 30 days is refused"]
    assert parsed.notes == {3: [v.IMPORT_TOOL_PICTURE, v.IMPORT_TOOL_NO_STEP_TEXT]}


def test_the_rows_are_what_the_service_takes():
    checks = [svc.check_row(number, row, as_written=True) for number, row in parse(EXPORT).rows]
    assert [check.reasons for check in checks] == [[], [], []]
    first = checks[0]
    assert [(step["action"], step["expected_result"]) for step in first.fields["steps"]][0] == (
        "Open the order", "The order is shown")
    assert (first.fields["priority"], first.fields["test_type"], first.fields["tags"]) == (
        "critical", "manual", ["returns", "smoke"])
    assert [one["requirement_key"] for one in first.requirements] == ["SHOP-3", "SHOP-4"]
    assert first.fields["external_ref"] == "jira:SHOP-12"


def test_the_columns_are_jiras_own_and_say_what_each_is_read_as():
    parsed = parse(EXPORT)
    assert states(parsed) == {
        "Key": ("read", "External Ref"), "Summary": ("read", "Title"),
        "Test Repository Path": ("read", "Folder path"), "Issue Type": ("unknown", None), "Status": ("ignored", None),
        "Priority": ("read", "Priority"), "Test Type": ("read", "Type"), "Component": ("read", "Feature Area"),
        "Labels": ("read", "Tags"), "Coverage": ("read", "Requirements"), "Links": ("unknown", None),
        "Description": ("read", "Description"), "Steps": ("read", "Steps JSON"), "Test Data": ("read", "Test Data"),
        "Environment": ("unknown", None), "Affects Version": ("unknown", None), "Fix Version": ("unknown", None),
        "Assignee": ("unknown", None), "Reporter": ("unknown", None), "Resolution": ("unknown", None),
        "Created": ("unknown", None), "Updated": ("unknown", None), "Link": ("unknown", None),
        "Field: Automation": ("unknown", None), "Field: Browsers": ("unknown", None), "Field: Rank": ("unknown", None),
        "Field: Cucumber Test Type": ("unknown", None),
    }
    report = parsed.mapping_report()
    assert report is not None and report["tool"] == "Xray"
    assert [one["name"] for one in report["columns"]] == list(states(parsed))
    assert parsed.ignored == [
        "Status", "Votes and watchers", "Time tracking", "Comments", "Attachments",
        f"{xray.NOT_TESTS}: 3 (Pre-Condition, Test Set, Story)",
    ]


def test_what_the_other_columns_hold():
    first = cells(EXPORT)
    assert {column: first[column] for column in (
        "Issue Type", "Links", "Environment", "Affects Version", "Fix Version", "Assignee", "Reporter", "Resolution",
        "Link", "Field: Automation", "Field: Browsers", "Field: Rank")} == {
        "Issue Type": "Test", "Links": "relates to SHOP-90", "Environment": "Staging, shop 4.2",
        "Affects Version": "4.1", "Fix Version": "4.2", "Assignee": "mira", "Reporter": "jonas",
        "Resolution": "Unresolved", "Link": "https://jira.example.test/browse/SHOP-12",
        "Field: Automation": "Planned", "Field: Browsers": "Chrome; Firefox", "Field: Rank": "0|i0003r:",
    }
    # A person is read by the username, which is what an owner is found by; nobody is no assignee: Jira writes
    # "Unassigned" with the username -1.
    second = dict(zip(*list(xray.read(EXPORT).rows)[0:3:2]))
    assert second["Assignee"] == "" and second["Reporter"] == "jonas"


def test_with_apply_status_the_status_of_jira_is_read():
    parsed = parse(EXPORT, apply_status=True)
    assert states(parsed)["Status"] == ("read", "Status") and "Status" not in parsed.ignored
    assert [row["status"] for _number, row in parsed.rows] == ["To Do", "Done", "To Do"]


def test_without_folders_the_path_is_the_suite_and_without_requirement_links_the_coverage_is_not_read():
    parsed = parse(EXPORT, folders=False, requirements=False)
    told = states(parsed)
    assert told["Test Repository Path"] == ("read", "Suite") and told["Coverage"] == ("unknown", None)
    assert parsed.rows[0][1]["suite_name"] == "Orders/Returns" and "requirements" not in parsed.rows[0][1]


def test_a_custom_field_is_read_when_the_project_has_one_of_that_name():
    field = svc.Field(key="automation", name="automation", type="text", required=False, options=[])
    parsed = parse(EXPORT, custom=[field])
    assert states(parsed)["Field: Automation"] == ("read", "Field: automation")
    assert by_title(parsed)["Return an order"]["custom:automation"] == "Planned"


@pytest.mark.parametrize(("word", "read_as"), [
    ("Highest", "critical"), ("High", "high"), ("Medium", "medium"), ("Low", "low"), ("Lowest", "low"),
    ("Blocker", "critical"), ("Critical", "critical"), ("Major", "high"), ("Minor", "low"), ("Trivial", "low"),
])
def test_jiras_words_for_a_priority_are_read(word, read_as):
    """Jira's priorities are Highest to Lowest, and Blocker to Trivial on an older site. The report says what each
    was read as, and a mapping can say otherwise."""
    parsed = parse(feed(item(inside=f"<priority>{word}</priority>")))
    assert parsed.mapping_report()["values"] == [
        {"column": "Priority", "value": word, "rows": 1, "mapped": False, "reads_as": read_as}]
    check = svc.check_row(1, parsed.rows[0][1], as_written=True)
    assert (check.reasons, check.fields["priority"]) == ([], read_as)


def test_a_mapping_says_otherwise_and_any_other_word_is_left_to_it():
    mapped = parse(EXPORT, mapping=ImportMapping(values={"Priority": {"highest": "high", "Low": "medium"}}))
    assert [row["priority"] for _number, row in mapped.rows] == ["high", "Medium", "medium"]
    odd = parse(feed(item(inside="<priority>P1 - Now</priority>")))
    assert odd.mapping_report()["values"][0]["reads_as"] is None
    assert svc.check_row(1, odd.rows[0][1], as_written=True).reasons == [v.IMPORT_ROW_PRIORITY]


def test_the_words_are_jiras_and_not_every_files():
    sheet = reader.parse_upload("cases.csv", b"Title,Priority\nPay an order,Highest\n")
    assert sheet.mapping_report()["values"][0]["reads_as"] is None and sheet.rows[0][1]["priority"] == "Highest"


def test_the_mapping_of_columns_is_the_one_of_any_file():
    mapping = ImportMapping(columns={"Environment": "Preconditions", "Test Repository Path": None, "Reporter": "Owner"})
    parsed = parse(EXPORT, mapping=mapping)
    told = states(parsed)
    assert told["Environment"] == ("mapped", "Preconditions") and told["Test Repository Path"] == ("left_out", None)
    row = by_title(parsed)["Return an order"]
    assert (row["preconditions"], row["owner"]) == ("Staging, shop 4.2", "jonas") and "folder_path" not in row


def test_only_a_column_that_some_case_fills_is_there():
    one = parse(feed(item("First one") + item("Second one", inside="<component>Billing</component>", key="SHOP-2")))
    assert [column["name"] for column in one.columns] == ["Key", "Summary", "Issue Type", "Component"]


@pytest.mark.parametrize(("written", "path"), [
    ("/Orders/Returns", "Orders/Returns"), ("Orders/Returns", "Orders/Returns"), ("/", ""), ("", ""),
    (" / Orders  and   returns / Refunds / ", "Orders and returns/Refunds"), ("//A///B", "A/B"),
])
def test_a_repository_path_is_the_path_the_import_takes(written, path):
    assert xray.folder_path(written) == path


# ── 2 ──────────────────────────────────────────────────────────────────────


def test_the_steps_come_in_the_order_of_their_numbers_in_both_spellings():
    older = steps("<index>2</index><step>Second</step><data>d2</data><result>r2</result>",
                  "<index>1</index><step>First</step><data/><result>r1</result>",
                  "<index>10</index><step>Last</step><data></data><result/>")
    newer = steps("<index>2</index><Action>Second</Action><Data>d2</Data><Expected_Result>r2</Expected_Result>",
                  "<index>1</index><Action>First</Action><Data/><Expected_Result>r1</Expected_Result>",
                  "<index>10</index><Action>Last</Action><Data></Data><Expected_Result/>")
    for written in (older, newer):
        found = cells(feed(item(inside=written)))
        assert json.loads(found["Steps"]) == [
            {"action": "First", "expected_result": "r1"}, {"action": "Second", "expected_result": "r2"},
            {"action": "Last", "expected_result": ""}]
        assert found["Test Data"] == "Step 2: d2"


def test_steps_that_do_not_all_have_a_number_stay_as_the_file_has_them():
    written = steps("<index>2</index><step>Written first</step>", "<step>Written second</step>")
    assert [step["action"] for step in json.loads(cells(feed(item(inside=written)))["Steps"])] == [
        "Written first", "Written second"]


def test_the_markup_of_a_step_is_read_for_what_it_says():
    escaped = steps("<index>1</index><step>&lt;p&gt;Open &lt;b&gt;Orders&lt;/b&gt;&lt;/p&gt;&lt;p&gt;Choose one&lt;/p&gt;</step>"
                    "<data>a &amp;amp; b</data><result>&lt;ul&gt;&lt;li&gt;listed&lt;/li&gt;&lt;li&gt;sorted&lt;/li&gt;&lt;/ul&gt;</result>")
    as_elements = steps("<index>1</index><step><p>Open <b>Orders</b></p><p>Choose one</p></step>"
                        "<data>a &amp; b</data><result><ul><li>listed</li><li>sorted</li></ul></result>")
    in_cdata = steps("<index>1</index><step><![CDATA[<p>Open <b>Orders</b></p><p>Choose one</p>]]></step>"
                     "<data><![CDATA[a & b]]></data><result><![CDATA[<ul><li>listed</li><li>sorted</li></ul>]]></result>")
    for written in (escaped, as_elements, in_cdata):
        found = cells(feed(item(inside=written)))
        assert json.loads(found["Steps"]) == [{"action": "Open Orders\nChoose one", "expected_result": "- listed\n- sorted"}]
        assert found["Test Data"] == "Step 1: a & b"


def test_a_step_without_text_of_its_own_is_left_out_and_the_row_says_so():
    written = steps("<index>1</index><step></step><data>only data</data><result>only a result</result>",
                    "<index>2</index><step>Pay</step><result>Paid</result>",
                    "<index>3</index><step/><data/><result/>")
    parsed = parse(feed(item(inside=written)))
    assert json.loads(parsed.rows[0][1]["steps_json"]) == [{"action": "Pay", "expected_result": "Paid"}]
    assert parsed.notes == {1: [v.IMPORT_TOOL_NO_STEP_TEXT]} and "test_data" not in parsed.rows[0][1]


def test_a_picture_in_a_step_and_its_attachments_are_said():
    written = steps('<index>1</index><step>See &lt;img src="https://jira.example.test/a.png"/&gt; here</step>'
                    '<attachments><attachment id="7" name="a.png"/></attachments>')
    parsed = parse(feed(item(inside=written)))
    assert parsed.notes == {1: [v.IMPORT_TOOL_PICTURE]} and xray.STEP_ATTACHMENTS in parsed.ignored
    assert json.loads(parsed.rows[0][1]["steps_json"]) == [{"action": "See  here", "expected_result": ""}]
    assert xray.STEP_ATTACHMENTS not in parse(feed(item(inside=steps("<index>1</index><step>Go</step><attachments/>")))).ignored


def test_what_else_a_step_holds_is_its_text_or_is_named():
    alone = steps("<index>1</index><step/><callTestKey>SHOP-9</callTestKey>")
    assert json.loads(cells(feed(item(inside=alone)))["Steps"]) == [{"action": "Call Test Key: SHOP-9", "expected_result": ""}]
    beside = parse(feed(item(inside=steps("<index>1</index><step>Go</step><customNote>n</customNote>"))))
    assert json.loads(beside.rows[0][1]["steps_json"]) == [{"action": "Go", "expected_result": ""}]
    assert "Custom Note of a step" in beside.ignored


def test_a_scenario_written_as_one_text_is_a_step_for_each_of_its_lines():
    rows = by_title(parse(EXPORT))
    assert [step["action"] for step in json.loads(rows["A return after 30 days is refused"]["steps_json"])] == [
        "Given an order delivered 31 days ago", "When the customer asks to return it", "Then the return is refused"]


def test_separate_steps_win_over_a_scenario_written_as_one_text():
    both = (f"<customfields><customfield {KEY}><customfieldname>Manual Test Steps</customfieldname><customfieldvalues>"
            "<steps><step><index>1</index><step>Pay</step></step></steps></customfieldvalues></customfield>"
            f'<customfield key="{xray._XRAY_KEYS}steps-editor-custom-field"><customfieldname>Cucumber Scenario</customfieldname>'
            "<customfieldvalues><customfieldvalue>Given a basket</customfieldvalue></customfieldvalues></customfield></customfields>")
    parsed = parse(feed(item(inside=both)))
    assert json.loads(parsed.rows[0][1]["steps_json"]) == [{"action": "Pay", "expected_result": ""}]
    assert parsed.notes == {1: [v.IMPORT_TOOL_STEPS_TWICE]}


def test_the_steps_of_zephyr_squad_are_read_the_same_way():
    written = steps("<orderId>2</orderId><step>Second</step><data>d</data><result>r2</result>",
                    "<orderId>1</orderId><step>First</step><data/><result>r1</result>", attributes=SQUAD_KEY)
    parsed = parse(feed(item(inside=written, kind="")))
    assert parsed.tool == "Zephyr Squad"
    assert json.loads(parsed.rows[0][1]["steps_json"]) == [
        {"action": "First", "expected_result": "r1"}, {"action": "Second", "expected_result": "r2"}]
    assert parsed.rows[0][1]["test_data"] == "Step 2: d"


# ── 3 ──────────────────────────────────────────────────────────────────────


def test_step_texts_that_are_not_xml_are_read_as_they_are_written():
    with pytest.raises(tools.Unreadable):
        xray._scan(NOT_XML)
    parsed = parse(NOT_XML)
    assert parsed.tool == "Xray" and [number for number, _row in parsed.rows] == [1, 2]
    first, second = (row for _number, row in parsed.rows)
    assert json.loads(first["steps_json"]) == [
        {"action": "Open Orders & choose Filter\nType a name",
         "expected_result": "Only matching orders are listed\nThe count is shown</step> is not the end"},
        {"action": "Clear the filter", "expected_result": ""},
    ]
    assert first["test_data"] == "Step 1:\nname: O'Neil & Sons\nstatus < shipped"
    assert (first["title"], first["priority"], first["custom:owner"] if "custom:owner" in first else None) == (
        "Search & filter the orders", "high", None)
    assert json.loads(second["steps_json"]) == [{"action": "Choose Export > CSV", "expected_result": "A file is downloaded"}]
    assert second["test_data"] == "Step 1: rows <= 500 \xa0only"
    assert parsed.notes == {1: [v.IMPORT_TOOL_NO_STEP_TEXT]}
    # An "&" alone outside the steps is one too: the field beside them says "Orders & Returns".
    assert cells(NOT_XML)["Field: Owner team"] == "Orders & Returns"


def test_a_file_that_is_xml_is_read_as_it_is(monkeypatch):
    """The second reading is for a file that cannot be read at all, and never changes one that can."""
    monkeypatch.setattr(xray, "as_written", lambda content: pytest.fail("a readable file was read a second time"))
    assert len(parse(EXPORT).rows) == 3


def test_a_file_without_xrays_steps_that_is_not_xml_stays_refused():
    broken = feed(item(inside="<description>Tom & Jerry</description>"))
    assert refusal(broken) == v.IMPORT_XML_UNREADABLE
    # With Xray's steps in it, the same "&" is read, and what is not a step's text still has to be XML.
    assert cells(feed(item(inside="<description>Tom & Jerry</description>" + steps("<index>1</index><step>Go</step>")))
                 )["Description"] == "Tom & Jerry"
    assert refusal(feed(item(inside="<description><b>never closed</description>" + steps("<index>1</index><step>Go</step>")))
                   ) == v.IMPORT_XML_UNREADABLE


@pytest.mark.parametrize("text", [
    "a ]]> b", "<![CDATA[kept]]>", "x <br> y", "1 < 2 & 3 > 2", "</step>", "<data>not the data</data>", "&nbsp;&copy;&#169;",
    "<step>inner</step>", "", "   ",
])
def test_a_text_taken_as_written_comes_back_as_the_text_it_is(text):
    written = steps(f"<index>1</index><step>{text}</step><data>{text}</data><result>{text}</result>").encode()
    repaired = xray.as_written(feed(item(inside=written.decode())).encode())
    tree = xray.ElementTree.fromstring(repaired, forbid_dtd=True)
    step = tree.find("channel/item/customfields/customfield/customfieldvalues/steps/step")
    expected = "kept" if text == "<![CDATA[kept]]>" else text
    assert [step.find(name).text or "" for name in ("step", "data", "result")] == [expected] * 3


def test_the_key_of_the_steps_in_a_text_is_only_text():
    said = f"The field {KEY} holds the steps & more"
    content = feed(item(inside=f"<description>{said}</description>"
                               + steps("<index>1</index><step>a <br> b</step><data></data><result>c & d</result>")))
    found = cells(content)
    assert found["Description"] == said and json.loads(found["Steps"]) == [{"action": "a\nb", "expected_result": "c & d"}]


def test_the_key_of_the_steps_in_the_text_of_another_field_is_only_text():
    """After a field of the item the key is still text: what follows it is not taken for the steps."""
    said = f"The field {KEY} holds the steps"
    notes = custom("Notes", f"<customfieldvalue>{said}</customfieldvalue><customfieldvalue>R & D</customfieldvalue>",
                   'id="customfield_10200" key="com.example:notes"')
    found = cells(feed(item(inside=notes + steps("<index>1</index><step>a <br> b</step><data></data><result>c</result>"))))
    assert found["Field: Notes"] == f"{said}; R & D"
    assert json.loads(found["Steps"]) == [{"action": "a\nb", "expected_result": "c"}]


def test_a_step_is_taken_as_written_only_when_all_three_of_its_texts_are_there():
    """Xray writes the three of them for every step. Where one is missing, nothing says where a text ends."""
    whole = steps("<index>1</index><step>a <br> b</step><data/><result>c</result>")
    assert json.loads(cells(feed(item(inside="<description>x & y</description>" + whole)))["Steps"]) == [
        {"action": "a\nb", "expected_result": "c"}]
    short = steps("<index>1</index><step>a <br> b</step>")
    assert refusal(feed(item(inside="<description>x & y</description>" + short))) == v.IMPORT_XML_UNREADABLE


def test_a_file_in_two_bytes_a_character_is_not_touched():
    content = feed(item(inside=steps("<index>1</index><step>Go</step>"))).replace("UTF-8", "UTF-16").encode("utf-16")
    assert xray.as_written(content) is content and len(parse(content).rows) == 1


class _Counted(bytes):
    """Bytes that count how much of them ``find`` was asked to look through."""

    looked_through = 0

    def find(self, what, start=0, end=None):  # type: ignore[override]
        at = bytes.find(self, what, start) if end is None else bytes.find(self, what, start, end)
        type(self).looked_through += (len(self) if at < 0 else at + len(what)) - start
        return at


@pytest.mark.parametrize("field", [
    b"</index><step>x" * 3_000,                                            # no text ever ends
    b"</index><step>x</step> " * 3_000,                                    # every end is followed by nothing
    b"</index><step>x" * 3_000 + b"</step><data>never",                    # the one end is far away
    b"</index><step>x" * 3_000 + b"</step><data>y</data><result>never",
    b"</index><step>x</step><data>y</data><result>z" * 3_000,
    b"<step><index>1</index><step>a</step></step></data><data>b</data><result>c</result></step>" * 3_000,
], ids=["no end", "ends that are none", "a far end", "two far ends", "no last end", "every step"])
def test_the_texts_of_the_steps_are_found_in_one_pass_whatever_the_file_holds(field, monkeypatch):
    """Not a measure of time: how many bytes were looked through, and how often a run of spaces was skipped."""
    skipped = []
    real = xray._after_space
    monkeypatch.setattr(xray, "_after_space", lambda content, at: skipped.append(at) or real(content, at))
    _Counted.looked_through = 0
    content = _Counted(field)
    out = xray._steps_as_written(content)
    assert _Counted.looked_through <= 8 * len(content), _Counted.looked_through / len(content)
    assert len(skipped) <= 12 * 3_000 + 12, len(skipped)
    assert len(out) >= len(content)                        # nothing of the field is lost


# ── 4 ──────────────────────────────────────────────────────────────────────


def test_an_issue_of_the_type_test_is_a_case_and_so_is_one_with_steps_or_xrays_test_type():
    typed = item("Typed", key="SHOP-1")
    stepped = item("Stepped", inside=steps("<index>1</index><step>Go</step>"), key="SHOP-2", kind="Manual check")
    kind = item("With a test type", key="SHOP-3", kind="", inside=custom(
        "Test Type", "<customfieldvalue>Generic</customfieldvalue>", f'key="{xray._XRAY_KEYS}test-type-custom-field"'))
    story = item("A story", key="SHOP-4", kind="Story")
    bare = item("No type at all", key="SHOP-5", kind="")
    parsed = parse(feed(typed + stepped + kind + story + bare))
    assert [row["title"] for _number, row in parsed.rows] == ["Typed", "Stepped", "With a test type"]
    assert f"{xray.NOT_TESTS}: 2 (Story, no type)" in parsed.ignored
    assert parsed.rows[2][1]["test_type"] == "Generic"


def test_a_field_called_test_type_that_is_not_xrays_is_a_field_like_any_other():
    other = item("A story", kind="Story", inside=custom(
        "Test Type", "<customfieldvalue>Regression</customfieldvalue>",
        'key="com.atlassian.jira.plugin.system.customfieldtypes:select"'))
    assert refusal(feed(other)) == v.IMPORT_XML_NO_CASE
    own = parse(feed(item(inside=custom("Test Type", "<customfieldvalue>Regression</customfieldvalue>",
                                       'key="com.atlassian.jira.plugin.system.customfieldtypes:select"'))))
    assert states(own)["Field: Test Type"] == ("unknown", None) and "test_type" not in own.rows[0][1]


def test_more_kinds_of_other_issues_than_a_line_holds_are_counted():
    others = "".join(item(f"Issue {n}", key=f"SHOP-{n}", kind=f"Kind {n}") for n in range(8))
    parsed = parse(feed(item() + others))
    assert f"{xray.NOT_TESTS}: 8 (Kind 0, Kind 1, Kind 2, Kind 3, Kind 4 and others)" in parsed.ignored


def test_the_file_is_called_by_the_add_on_whose_fields_it_has():
    plain = parse(feed(item()))
    assert (plain.tool, plain.mapping_report()["tool"]) == ("Jira", "Jira")
    assert parse(feed(item(inside=steps("<index>1</index><step>Go</step>")))).tool == "Xray"
    assert parse(feed(item(inside=steps("<orderId>1</orderId><step>Go</step>", attributes=SQUAD_KEY)))).tool == "Zephyr Squad"
    # A field of Xray's on an issue that is no test says nothing about the tests of the file.
    precondition = item("Before", key="SHOP-2", kind="Pre-Condition", inside=custom(
        "Pre-Condition Type", "<customfieldvalue>Manual</customfieldvalue>", f'key="{xray._XRAY_KEYS}pre-condition-type-custom-field"'))
    assert parse(feed(item() + precondition)).tool == "Jira"


def test_tests_without_steps_say_that_the_file_has_none():
    """Xray for Jira Cloud keeps its steps outside Jira's issues: the cases come without them, and the report says so."""
    parsed = parse(feed(item() + item("Another one", key="SHOP-2")))
    assert xray.NO_STEPS in parsed.ignored and "steps_json" not in parsed.rows[0][1]
    assert xray.NO_STEPS not in parse(EXPORT).ignored


# ── 5 ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("written", "read_as"), [
    ('<assignee username="mira">Mira Okafor</assignee>', "mira"),                 # Jira Server and Data Center
    ('<assignee username=" mira.okafor@example.test ">Mira Okafor</assignee>', "mira.okafor@example.test"),
    ('<assignee accountid="5b10a2844c20165700ede21g">Mira Okafor</assignee>', "Mira Okafor"),      # Jira Cloud
    ('<assignee accountid="5b10a2844c20165700ede21g"/>', "5b10a2844c20165700ede21g"),
    ('<assignee username="">Mira Okafor</assignee>', "Mira Okafor"),
    ('<assignee username="-1">Unassigned</assignee>', None), ('<assignee accountid="-1">Unassigned</assignee>', None),
    ("<assignee/>", None),
])
def test_a_person_is_read_by_the_username_where_the_file_has_one(written, read_as):
    """An owner of a test case is found by a username or an address: a name alone finds nobody."""
    assert cells(feed(item(inside=written))).get("Assignee") == read_as
    assert cells(feed(item(inside=written.replace("assignee", "reporter")))).get("Reporter") == read_as


def test_an_element_of_an_item_that_the_reader_does_not_know_is_a_column_of_its_own():
    parsed = parse(feed(item(inside='<storyPoints unit="points">5</storyPoints><title>[SHOP-1] A case</title>'
                                    "<steps>said by an issue</steps><timeSpent/>")))
    assert states(parsed) == {
        "Key": ("read", "External Ref"), "Summary": ("read", "Title"), "Issue Type": ("unknown", None),
        "Story Points": ("unknown", None), "Steps (Jira)": ("unknown", None),
    }
    assert cells(feed(item(inside='<storyPoints unit="points">5</storyPoints>')))["Story Points"] == "unit: points; 5"


@pytest.mark.parametrize(("inside", "named"), [
    ('<comments><comment id="1">said</comment></comments>', "Comments"),
    ('<attachments><attachment id="1" name="a.png"/></attachments>', "Attachments"),
    ('<subtasks><subtask id="2">SHOP-2</subtask></subtasks>', "Sub-tasks"),
    ("<votes>3</votes>", "Votes and watchers"), ("<watches>1</watches>", "Votes and watchers"),
    ('<timespent seconds="60">1 minute</timespent>', "Time tracking"),
])
def test_what_no_column_shows_is_named_in_the_report(inside, named):
    assert named in parse(feed(item(inside=inside))).ignored
    empty = inside.split(">", 1)[0].split(" ", 1)[0] + "/>"
    assert named not in parse(feed(item(inside=empty + "<votes>0</votes>"))).ignored


@pytest.mark.parametrize(("fields", "told"), [
    (custom("Browsers", "<customfieldvalue>Chrome</customfieldvalue><customfieldvalue>Edge</customfieldvalue>"),
     {"Field: Browsers": "Chrome; Edge"}),
    (custom("Sprint", "<label>S1</label><label>S2</label>"), {"Field: Sprint": "S1; S2"}),
    (custom("Notes", "<customfieldvalue>&lt;p&gt;one&lt;/p&gt;&lt;p&gt;two&lt;/p&gt;</customfieldvalue>"), {"Field: Notes": "one\ntwo"}),
    (custom("", "<customfieldvalue>x</customfieldvalue>", 'id="customfield_10050"'), {"Field: customfield_10050": "x"}),
    (custom("Empty", ""), {}),
    (custom("Progress", "<progress><done>3</done><total>5</total></progress>"), {"Field: Progress": "3; 5"}),
], ids=["values", "labels", "markup", "no name", "nothing", "another shape"])
def test_a_custom_field_is_a_column_under_its_name(fields, told):
    found = cells(feed(item(inside=fields)))
    assert {column: text for column, text in found.items() if column.startswith("Field: ")} == told


def test_the_links_of_an_item_are_its_coverage_or_say_how_they_are_linked():
    links = ("<issuelinks>"
             '<issuelinktype id="1"><name>Tests</name><outwardlinks description="tests">'
             '<issuelink><issuekey id="3">SHOP-3</issuekey></issuelink></outwardlinks></issuelinktype>'
             '<issuelinktype id="2"><name>Blocks</name><inwardlinks description="is blocked by">'
             '<issuelink><issuekey id="5">SHOP-5</issuekey></issuelink><issuelink><issuekey id="6">SHOP-6</issuekey></issuelink>'
             '</inwardlinks><outwardlinks description="blocks"><issuelink><issuekey id="7">SHOP-7</issuekey></issuelink></outwardlinks>'
             "</issuelinktype>"
             '<issuelinktype id="3"><name>Tests</name><inwardlinks description="is tested by">'
             '<issuelink><issuekey id="8">SHOP-8</issuekey></issuelink></inwardlinks></issuelinktype>'
             "</issuelinks>")
    found = cells(feed(item(inside=links)))
    assert found["Coverage"] == "SHOP-3"
    assert found["Links"] == "is blocked by SHOP-5; is blocked by SHOP-6; blocks SHOP-7; is tested by SHOP-8"


def test_more_fields_than_a_file_can_have_columns_are_left_out_and_said():
    many = "<customfields>" + "".join(
        f"<customfield><customfieldname>F{n}</customfieldname><customfieldvalues><customfieldvalue>{n}</customfieldvalue>"
        "</customfieldvalues></customfield>" for n in range(250)) + "</customfields>"
    parsed = parse(feed(item(inside=many)))
    assert len(parsed.columns) == 200 and xray.MORE_FIELDS in parsed.ignored


@pytest.mark.parametrize(("tag", "label"), [
    ("fixVersion", "Fix Version"), ("storyPoints", "Story Points"), ("epic_link", "Epic Link"), ("x", "X"),
])
def test_an_element_name_as_a_columns_name(tag, label):
    assert xray.label_of(tag) == label


def test_control_characters_that_jira_exported_are_dropped_before_the_file_is_read():
    parsed = parse(feed(item("Pas\x00ted\x0b name", inside="<description>one&#9;two&#10;three\x1f\tfour</description>")).encode())
    assert (parsed.rows[0][1]["title"], parsed.rows[0][1]["description"]) == ("Pasted name", "one\ttwo\nthree\tfour")


# ── 6 ──────────────────────────────────────────────────────────────────────

BLOG = ('<?xml version="1.0"?><rss version="2.0"><channel><title>News</title><link>https://example.test</link>'
        "<item><title>A post</title><link>https://example.test/1</link><description>Said</description></item></channel></rss>")


@pytest.mark.parametrize("content", [
    BLOG, "<rss/>", "<rss><channel/></rss>", "<rss><channel><title>Empty</title></channel></rss>",
    "<rss><item><key>SHOP-1</key><summary>Outside a channel</summary><type>Test</type></item></rss>",
], ids=["a feed of posts", "an empty feed", "an empty channel", "a channel without issues", "an item outside the channel"])
def test_a_feed_that_is_no_export_of_jira_is_refused_as_that(content):
    assert refusal(content) == v.IMPORT_XML_UNKNOWN
    # Its outermost element alone does not say so: the start of the upload is let through, and the reading refuses it.
    tools.refuse_unknown(content.encode())


@pytest.mark.parametrize("content", [
    "<suite><channel><item><key>K-1</key><summary>T</summary></item></channel></suite>",
    "<RSS><channel><item><key>K-1</key><summary>T</summary></item></channel></RSS>",
    '<rss xmlns="urn:x"><channel><item><key>K-1</key><summary>T</summary></item></channel></rss>',
], ids=["another tool's root", "another spelling of the root", "a namespace"])
def test_the_reader_takes_only_a_file_whose_outermost_element_is_its_own(content):
    with pytest.raises(tools.NotThisTool):
        list(xray.read(content.encode()).rows)


def test_an_export_without_a_test_says_so():
    assert refusal(feed(item("A story", kind="Story"))) == v.IMPORT_XML_NO_CASE
    assert refusal(feed("", channel='<issue start="0" end="0" total="0"/>')) == v.IMPORT_XML_NO_CASE


@pytest.mark.parametrize("content", [
    b"<rss><channel>", feed(item()).encode()[:-12], b"<rss><channel></rss>", "<rss>\ufffe</rss>".encode(),
    b'<?xml version="1.0" encoding="no-such"?><rss><channel/></rss>',
])
def test_what_is_no_xml_is_refused(content):
    assert refusal(content) == v.IMPORT_XML_UNREADABLE


BILLION = ('<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">'
           '<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;">]><rss><channel><item><key>K-1</key><summary>&c;</summary></item></channel></rss>')
EXTERNAL = ('<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY file SYSTEM "file:///etc/hostname">]>'
            "<rss><channel><item><key>K-1</key><summary>&file; name</summary></item></channel></rss>")
DOCTYPE_ONLY = '<?xml version="1.0"?><!DOCTYPE rss SYSTEM "http://127.0.0.1:9/rss.dtd">' + feed(item()).split("\n", 1)[1]
#: The same with Xray's steps in them, which is what makes the reader try a second time.
WITH_STEPS = [content.replace("</item>", steps("<index>1</index><step>a & b</step>") + "</item>")
              for content in (BILLION, EXTERNAL, DOCTYPE_ONLY)]


@pytest.mark.parametrize("content", [BILLION, EXTERNAL, DOCTYPE_ONLY, *WITH_STEPS], ids=[
    "entities", "a file by an entity", "a doctype", "entities and steps", "a file by an entity and steps", "a doctype and steps"])
def test_a_document_type_definition_is_never_read(content):
    assert refusal(content) == v.IMPORT_XML_UNREADABLE
    with pytest.raises(HTTPException) as caught:
        tools.refuse_unknown(content.encode())
    assert caught.value.detail == v.IMPORT_XML_UNREADABLE
    # The reader refuses it by itself, whatever was checked before it was called, and the second reading too.
    with pytest.raises(tools.Unreadable):
        list(xray.read(content.encode()).rows)
    with pytest.raises(tools.Unreadable):
        list(xray._items(xray.as_written(content.encode())))


def test_a_case_without_a_summary_is_a_row_that_says_what_it_lacks():
    parsed = parse(feed('<item><key>SHOP-1</key><summary></summary><type>Test</type></item>' + item("Second one", key="SHOP-2")))
    assert [(number, row.get("title")) for number, row in parsed.rows] == [(1, None), (2, "Second one")]
    assert svc.check_row(1, parsed.rows[0][1], as_written=True).reasons == [v.IMPORT_ROW_TITLE]


def test_elements_nested_deeper_than_any_export_are_refused_before_they_cost_memory():
    def nested(levels: int) -> str:
        return feed(item(inside="<a>" * levels + "</a>" * levels))

    assert refusal(nested(xray.MAX_DEPTH)) == v.IMPORT_XML_UNREADABLE
    for deep in (nested(xray.MAX_DEPTH), "<rss>" + "<a>" * (xray.MAX_DEPTH + 1)):
        with pytest.raises(tools.Unreadable, match="nested too deep"):
            list(xray._items(deep.encode()))
    assert len(parse(nested(xray.MAX_DEPTH - 10)).rows) == 1


def test_a_case_with_more_parts_than_any_case_has_is_refused():
    assert refusal(feed(item(inside="<x/>" * xray.MAX_CASE_PARTS))) == v.IMPORT_XML_UNREADABLE
    assert len(parse(feed(item(inside="<x/>" * (xray.MAX_CASE_PARTS - 10)))).rows) == 1


def test_more_cases_than_the_direct_import_takes_go_to_the_background():
    def tests(count: int) -> str:
        return feed("".join(item(f"Case number {n}", key=f"SHOP-{n}") for n in range(count)))

    assert len(parse(tests(v.IMPORT_MAX_ROWS)).rows) == v.IMPORT_MAX_ROWS
    over = tests(v.IMPORT_MAX_ROWS + 1)
    assert refusal(over) == {"code": "import_too_large", "message": v.IMPORT_TOO_MANY_ROWS}
    parsed = reader.ParsedImport(format=v.XML)
    assert len(list(reader.read_rows(parsed, over.encode(), limits=runner.LIMITS))) == v.IMPORT_MAX_ROWS + 1


def test_what_a_file_holds_says_whose_it_is():
    assert {root for root, tool in tools.ROOTS.items() if tool == xray.TOOL} == set(xray.ROOTS)
    assert tools._adapter("rss") is xray and tools.root_of(EXPORT) == "rss"
    assert tools.open_sheet(EXPORT).tool == "xray"
    tools.refuse_unknown(EXPORT[:tools.HEAD_BYTES])


# ── 7 ──────────────────────────────────────────────────────────────────────


def test_a_jira_file_is_one_whose_cases_are_found_by_their_key():
    assert parse(EXPORT).by_reference
    assert v.normalize_external_ref(f"{xray.REF_SYSTEM}:SHOP-12") == "jira:SHOP-12"
    # The key is Jira's, whichever add-on has the steps: a case keeps its reference when the add-on changes.
    squad = parse(feed(item(inside=steps("<orderId>1</orderId><step>Go</step>", attributes=SQUAD_KEY))))
    assert squad.rows[0][1]["external_ref"] == parse(feed(item())).rows[0][1]["external_ref"] == "jira:SHOP-1"


def test_a_case_that_was_imported_before_says_whether_it_changed():
    case_id, owner = uuid.uuid4(), uuid.uuid4()
    ref = "jira:SHOP-12"
    run = svc.Run(project_id=owner, file_name=NAME, options=svc.Options(), fingerprints={"same": (case_id, "Return")})
    known = svc.Known(tool=True, refs={ref: (case_id, "Return")})
    of = {"case_id": case_id, "title": "Return"}
    assert svc._duplicate_of(run, known, ref, "same") == (v.IMPORT_DUPLICATE_EXISTING, of)
    assert svc._duplicate_of(run, known, ref, "other") == (v.IMPORT_DUPLICATE_TOOL_CASE, of)


def test_no_issue_stays_in_memory_after_its_row(monkeypatch):
    """What the parser holds is what it has read ahead (a few kilobytes), however long the file is."""
    roots = []
    real = xray.ElementTree.iterparse

    def watched(*args, **kwargs):
        for event, element in real(*args, **kwargs):
            if event == "start" and element.tag == "rss":
                roots.append(element)
            yield event, element

    monkeypatch.setattr(xray.ElementTree, "iterparse", watched)
    count = 3_000
    inside = "<description>" + "p" * 500 + "</description>" + steps("<index>1</index><step>Do it</step><data/><result>Done</result>")
    stories = "".join(item(f"Story {n}", key=f"S-{n}", kind="Story") for n in range(1_000))
    content = feed(stories + "".join(item(f"Case number {n}", inside=inside, key=f"SHOP-{n}") for n in range(count))).encode()
    assert len(content) > 2_000_000
    sheet = xray.read(content)
    held: list[int] = []
    for _ in sheet.rows:                                         # after each row: how much of the file is still held
        held.append(sum(1 for _element in roots[-1].iter()))
    assert len(held) == count + 1 and len(roots) == 2            # the file is read twice: the columns, then the rows
    assert max(held) < 400, max(held)
    assert sum(1 for _element in roots[0].iter()) <= 2           # after the first reading: the feed and its channel
