"""TM-1 I4: ``testlookup cases import --map / --map-value / --mapping`` read a file that has its own column names and words.

Pinned: the options become the ``mapping`` of the request, on the check and on the import, direct and in the background;
a saved mapping is found by its name among the project's saved views and the options win over it; a file without a Title
column names its columns and the option that says which one is the title; columns that nothing was read from are named.

TM-1 I5: the columns of a TestRail export that were read under a TestLookup name are said, with what each was read as.
So is the tool whose export the file is, and a priority of Zephyr Scale that was read as another word.
An export of Xray's tests and a qTest workbook are said the same way; a qTest case is named by its sheet and row.
"""
from __future__ import annotations

import json
import re

import httpx
import pytest
from typer.testing import CliRunner

from testlookup_cli import client
from testlookup_cli.app import app
from testlookup_cli.commands import cases

P1 = "11111111-1111-4111-8111-111111111111"
JOB = "22222222-2222-4222-8222-222222222222"
ME, OTHER = "33333333-3333-4333-8333-333333333333", "44444444-4444-4444-8444-444444444444"
JOBS = "/api/v1/test-management/case-imports"
DIRECT = "/api/v1/test-management/cases/import"
NO_TITLE = "The first row must name the columns, and one of them must be Title."
REPORT = {"columns": [{"name": "Case name", "state": "unknown", "reads_as": None}, {"name": "Priority", "state": "read", "reads_as": "Priority"},
                      {"name": "Reviewer", "state": "unknown", "reads_as": None}], "targets": ["Title", "Priority"], "values": []}


def _summary(**over):
    return {**dict.fromkeys(("rows", "create", "update", "unchanged", "conflict", "duplicate", "invalid", "created", "updated"), 0), **over}


def _job(status, kind="check", **over):
    return {"id": JOB, "project_id": P1, "kind": kind, "status": status, "headers": {}, "mapping_report": REPORT, "error_code": None,
            "error": None, "summary": _summary(create=2, created=2), **over}


def _view(name, columns, values=None, user=OTHER, kind="case_import_mapping"):
    return {"id": P1, "user_id": user, "name": name, "filters": {"kind": kind, "columns": columns, "values": values or {}}}


def _mapping(content: bytes):
    """The ``mapping`` field of a multipart body, decoded; None when the request has none."""
    found = re.search(rb'name="mapping"\r\n(?:[^\r\n]+\r\n)*\r\n(.*?)\r\n--', content, re.S)
    return json.loads(found.group(1)) if found else None


@pytest.fixture
def server(monkeypatch):
    state = {"sent": [], "views": [], "direct": None, "jobs": [_job("checked"), _job("succeeded", "import")], "headers": {}, "asked": []}

    def answer(request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if path == "/api/v1/projects":
            return httpx.Response(200, json=[{"id": P1, "name": "Payment Service"}])
        if path == "/api/v1/auth/me":
            return httpx.Response(200, json={"id": ME})
        if path == "/api/v1/saved-views":
            state["asked"].append(dict(request.url.params))
            return httpx.Response(200, json=state["views"])
        if (method, path) == ("POST", DIRECT):
            state["sent"].append(_mapping(request.content))
            if state["direct"]:
                return httpx.Response(422, json={"detail": state["direct"]})
            dry = request.url.params["dry_run"] == "true"
            return httpx.Response(200, json={"dry_run": dry, "summary": _summary(create=2, created=0 if dry else 2), "rows": state.get("rows") or [],
                                             "headers": state["headers"], "mapping_report": state.get("report"), **state.get("answer", {})})
        if (method, path) == ("POST", JOBS):
            state["sent"].append(_mapping(request.content))
            return httpx.Response(202, json=state["jobs"].pop(0))
        if path.endswith("/rows"):
            return httpx.Response(200, json={"rows": [], "next_after": None})
        assert (method, path) == ("POST", f"{JOBS}/{JOB}/apply")
        return httpx.Response(202, json=state["jobs"].pop(0))

    async def _no_sleep(_seconds):
        raise AssertionError("nothing to wait for")

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer), **kw))
    monkeypatch.setattr(client, "get_profile", lambda _name=None: {"url": "http://localhost:8000", "auth_type": "api_key", "api_key": "k"})
    monkeypatch.setattr(cases, "_sleep", _no_sleep)
    return state


@pytest.fixture
def run(tmp_path):
    sheet = tmp_path / "cases.csv"
    sheet.write_text("Case name,Priority,Reviewer\nRefund,Must have,Ann\n", encoding="utf-8")

    def _run(*args):
        result = CliRunner().invoke(app, ["cases", "import", str(sheet), "-p", P1, *args])
        return result.exit_code, " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())
    return _run


OPTIONS = ("--map", "Case name=Title", "--map", "Reviewer=", "--map-value", "priority:Must have=high")
SENT = {"columns": {"Case name": "Title", "Reviewer": None}, "values": {"Priority": {"Must have": "high"}}}


def test_the_options_are_the_mapping_of_the_check_and_of_the_import(server, run):
    code, said = run(*OPTIONS)
    assert code == 0, said
    assert server["sent"] == [SENT, SENT]


def test_a_background_import_sends_it_with_the_file(server, run):
    code, said = run("--background", *OPTIONS)
    assert code == 0 and "2 cases added" in said
    assert server["sent"] == [SENT]


def test_an_import_without_a_mapping_sends_none(server, run):
    assert run()[0] == 0
    assert server["sent"] == [None, None] and server["asked"] == []


@pytest.mark.parametrize(("option", "value", "mapping"), [
    ("--map", "a=b=Title", {"columns": {"a=b": "Title"}, "values": {}}),
    ("--map-value", "Type:Check: UI=e2e", {"columns": {}, "values": {"Type": {"Check: UI": "e2e"}}}),
])
def test_a_name_may_hold_the_signs_that_separate(server, run, option, value, mapping):
    assert run(option, value)[0] == 0
    assert server["sent"][0] == mapping


@pytest.mark.parametrize(("option", "value"), [
    ("--map", "Title"), ("--map", "=Title"), ("--map-value", "Must have=high"), ("--map-value", "Severity:Bad=major"),
    ("--map-value", "Priority:Must have="), ("--map-value", "Priority:=high"),
])
def test_an_option_that_is_not_written_right_says_how(server, run, option, value):
    code, said = run(option, value)
    assert code == 2 and f"{option} '{value}': write it as" in said
    assert server["sent"] == []


def test_a_saved_mapping_is_used_by_its_name_and_the_options_win(server, run):
    server["views"] = [
        _view("Old tool", {"Summary": "Title", "case  NAME": "Description", "Area": "Suite"}, {"Priority": {"Must have": "critical", "Later": "low"}}),
        _view("Old tool", {}, kind="test_case_view"), _view("Another", {"Name": "Title"}),
    ]
    code, said = run("--mapping", "old TOOL", *OPTIONS)
    assert code == 0, said
    assert server["asked"] == [{"project_id": P1, "page": "test_management"}]
    assert server["sent"][0] == {
        "columns": {"Area": "Suite", "Case name": "Title", "Reviewer": None},
        "values": {"Priority": {"Must have": "high", "Later": "low"}},
    }


def test_a_name_two_people_used_is_the_callers_own(server, run):
    server["views"] = [_view("Tool", {"A": "Title"}), _view("Tool", {"B": "Title"}, user=ME)]
    assert run("--mapping", "Tool")[0] == 0
    assert server["sent"][0]["columns"] == {"B": "Title"}
    server["views"] = [_view("Tool", {"A": "Title"}), _view("tool", {"B": "Title"})]
    code, said = run("--mapping", "Tool")
    assert code == 2 and "more than one saved import mapping named 'Tool'" in said


@pytest.mark.parametrize(("views", "hint"), [
    ([_view("Zephyr", {"A": "Title"}), _view("Old tool", {"A": "Title"})], "It has: Old tool, Zephyr."),
    ([_view("Smoke", {}, kind="test_case_view")], "Save one on the Test cases page, under Import."),
])
def test_a_saved_mapping_that_is_not_there(server, run, views, hint):
    server["views"] = views
    code, said = run("--mapping", "Nope")
    assert code == 5 and f"The project has no saved import mapping named 'Nope'. {hint}" in said
    assert server["sent"] == []


HINT = f"{NO_TITLE} Its other columns: Case name, Reviewer. Say which one is the title, for example --map \"Case name=Title\"."


def test_a_file_without_a_title_column_says_what_to_write(server, run):
    server["direct"] = {"code": "import_no_title_column", "message": NO_TITLE, "mapping_report": REPORT}
    code, said = run()
    assert code == 2 and HINT in said
    server["jobs"] = [_job("failed", error_code="import_no_title_column", error=NO_TITLE)]
    code, said = run("--background")
    assert code == 2 and HINT in said
    server["direct"]["mapping_report"] = {"columns": []}
    code, said = run()
    assert code == 2 and NO_TITLE in said and "Its other columns" not in said


def test_columns_nothing_was_read_from_are_named(server, run):
    server["headers"] = {"unknown": ["Reviewer"]}
    assert 'This column is not imported: Reviewer. --map "Reviewer=..." imports one as a TestLookup column.' in run()[1]
    server["headers"] = {"unknown": [f"Column {n}" for n in range(1, 24)]}
    said = run("--dry-run")[1]
    assert "These columns are not imported: Column 1, " in said and "Column 20 and 3 more." in said
    code, said = run("-o", "json")
    assert code == 0 and "not imported" not in said


TESTRAIL = {"targets": ["Title"], "values": [], "columns": [
    {"name": "TestRail ID", "state": "read", "reads_as": "External Ref"}, {"name": "Title", "state": "read", "reads_as": "Title"},
    {"name": "Section", "state": "read", "reads_as": "Folder path"}, {"name": "priority", "state": "read", "reads_as": "Priority"},
    {"name": "Assigned To", "state": "mapped", "reads_as": "Owner"}, {"name": "Estimate", "state": "unknown", "reads_as": None},
    {"name": "Steps", "state": "read", "reads_as": "Steps JSON"},
]}


def test_the_columns_of_a_testrail_export_say_what_they_were_read_as(server, run, tmp_path):
    server["report"], server["headers"] = TESTRAIL, {"unknown": ["Estimate"]}
    export = tmp_path / "master.xml"
    export.write_text("<suite><sections/></suite>", encoding="utf-8")
    result = CliRunner().invoke(app, ["cases", "import", str(export), "-p", P1, "--map", "Assigned To=Owner"])
    said = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())
    assert result.exit_code == 0, said
    # Not the column that is read by its own name, whatever its capitals, and not the one the caller mapped.
    assert "Read: TestRail ID as External Ref, Section as Folder path, Steps as Steps JSON." in said
    assert said.count("Read: ") == 1                              # once, though the file is checked and then imported
    assert "This column is not imported: Estimate." in said


def test_a_spreadsheet_read_by_its_own_names_says_nothing_about_them(server, run):
    server["report"] = REPORT
    code, said = run()
    assert code == 0 and "Read: " not in said and "The file is an export" not in said and "Read values" not in said
    server["report"] = TESTRAIL
    code, said = run("-o", "json")
    assert code == 0 and "Read: TestRail ID" not in said


ZEPHYR = {"tool": "Zephyr Scale", "targets": ["Title"], "columns": [
    {"name": "Key", "state": "read", "reads_as": "External Ref"}, {"name": "Name", "state": "read", "reads_as": "Title"},
    {"name": "Priority", "state": "read", "reads_as": "Priority"}, {"name": "Owner (Zephyr Scale)", "state": "unknown", "reads_as": None},
], "values": [
    {"column": "Priority", "value": "High", "rows": 1, "mapped": False, "reads_as": "high"},
    {"column": "Priority", "value": "Normal", "rows": 2, "mapped": False, "reads_as": "medium"},
    {"column": "Priority", "value": "Blocker", "rows": 1, "mapped": False, "reads_as": None},
    {"column": "Priority", "value": "Minor", "rows": 1, "mapped": True, "reads_as": "low"},
    {"column": "Type", "value": "Smoke & Sanity", "rows": 1, "mapped": False, "reads_as": "smoke and sanity"},
]}


def test_a_zephyr_scale_export_says_whose_it_is_and_which_priority_was_read_as_another_word(server, tmp_path):
    server["report"], server["headers"] = ZEPHYR, {"unknown": ["Owner (Zephyr Scale)"]}
    export = tmp_path / "atm-exporter.xml"
    export.write_text("<project><testCases/></project>", encoding="utf-8")
    result = CliRunner().invoke(app, ["cases", "import", str(export), "-p", P1])
    said = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())
    assert result.exit_code == 0, said
    assert "The file is an export of Zephyr Scale: each of its cases is one row." in said
    assert "Read: Key as External Ref, Name as Title." in said
    # Only the word that was read as another one: not High, not the one nothing was made of, not a mapped one, no type.
    assert 'Read values: Normal as medium. --map-value "Priority:Normal=..." reads one as something else.' in said
    assert said.count("The file is an export") == said.count("Read values") == 1
    assert "This column is not imported: Owner (Zephyr Scale)." in said


XRAY = {"tool": "Xray", "targets": ["Title"], "columns": [
    {"name": "Key", "state": "read", "reads_as": "External Ref"}, {"name": "Summary", "state": "read", "reads_as": "Title"},
    {"name": "Priority", "state": "read", "reads_as": "Priority"}, {"name": "Test Type", "state": "read", "reads_as": "Type"},
    {"name": "Steps", "state": "read", "reads_as": "Steps JSON"}, {"name": "Assignee", "state": "unknown", "reads_as": None},
], "values": [
    {"column": "Priority", "value": "Highest", "rows": 1, "mapped": False, "reads_as": "critical"},
    {"column": "Priority", "value": "Medium", "rows": 1, "mapped": False, "reads_as": "medium"},
    {"column": "Priority", "value": "Minor", "rows": 2, "mapped": False, "reads_as": "low"},
]}


def test_an_export_of_xrays_tests_says_whose_it_is_and_what_jiras_words_were_read_as(server, tmp_path):
    server["report"] = XRAY
    server["headers"] = {"ignored": ["Status", "Issues that are not tests: 2 (Bug, Story)"], "unknown": ["Assignee"]}
    export = tmp_path / "SearchRequest.xml"
    export.write_text("<rss><channel/></rss>", encoding="utf-8")
    result = CliRunner().invoke(app, ["cases", "import", str(export), "-p", P1, "--dry-run"])
    said = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())
    assert result.exit_code == 0, said
    assert "The file is an export of Xray: each of its cases is one row." in said
    assert "Read: Key as External Ref, Summary as Title, Test Type as Type, Steps as Steps JSON." in said
    assert 'Read values: Highest as critical, Minor as low. --map-value "Priority:Highest=..." reads one as something else.' in said
    assert "This column is not imported: Assignee." in said


QTEST = {"tool": "qTest", "targets": ["Title"], "columns": [
    {"name": "Name", "state": "read", "reads_as": "Title"}, {"name": "Id", "state": "read", "reads_as": "External Ref"},
    {"name": "Priority", "state": "read", "reads_as": "Priority"}, {"name": "Test Steps", "state": "read", "reads_as": "Steps JSON"},
    {"name": "Module", "state": "read", "reads_as": "Folder path"}, {"name": "Assigned To", "state": "unknown", "reads_as": None},
], "values": [
    {"column": "Priority", "value": "Urgent", "rows": 1, "mapped": False, "reads_as": "critical"},
    {"column": "Priority", "value": "Low", "rows": 1, "mapped": False, "reads_as": "low"},
]}


def test_a_qtest_workbook_says_whose_it_is_and_names_the_sheet_and_row_of_a_case(server, tmp_path):
    """It is an .xlsx like any spreadsheet: that it is qTest's, and where each case starts, is the server's to say."""
    server["report"], server["headers"] = QTEST, {"unknown": ["Assigned To"]}
    server["answer"] = {"format": "xlsx", "mode": "upsert"}
    server["rows"] = [
        {"row": 1, "outcome": "update", "title": "Open the home page", "reasons": [], "warnings": [], "changed_fields": ["priority"],
         "changes": [{"field": "priority", "label": "Priority", "before": "medium", "after": "critical"}],
         "source_file": "MD-2 Homepage, row 2", "source_line": None},
        {"row": 2, "outcome": "invalid", "title": None, "reasons": ["Title is required."], "warnings": [],
         "source_file": "MD-3 Checkout, row 9", "source_line": None},
    ]
    workbook = tmp_path / "Test Cases.xlsx"
    workbook.write_bytes(b"PK")
    result = CliRunner().invoke(app, ["cases", "import", str(workbook), "-p", P1, "--update", "--dry-run"])
    said = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())
    assert "The file is an export of qTest: each of its cases is one row." in said
    assert "Read: Name as Title, Id as External Ref, Test Steps as Steps JSON, Module as Folder path." in said
    assert 'Read values: Urgent as critical. --map-value "Priority:Urgent=..." reads one as something else.' in said
    # A case is several rows of a sheet: it is named by where it starts there, not by its number in the file.
    assert "MD-2 Homepage, row 2 (Open the home page): Priority: medium -> critical" in said
    assert "MD-3 Checkout, row 9: Title is required." in said
    assert "Row 1" not in said and "Row 2" not in said


def test_the_tool_of_an_export_is_said_as_the_server_names_it(server, run):
    """The name is the server's: a tool this version has never heard of is still named, and a file of no tool has none."""
    server["report"] = {**TESTRAIL, "tool": "TestRail"}
    assert "The file is an export of TestRail: each of its cases is one row." in run()[1]
    server["report"] = {**TESTRAIL, "tool": "PractiTest"}
    assert "The file is an export of PractiTest: " in run()[1]
    for absent in ({**TESTRAIL, "tool": None}, {**TESTRAIL, "tool": "  "}, {**TESTRAIL, "tool": 7}, TESTRAIL):
        server["report"] = absent
        assert "The file is an export" not in run()[1]
    # The priority line is the one of a tool's export: the same values in a spreadsheet's report say nothing.
    server["report"] = {key: value for key, value in ZEPHYR.items() if key != "tool"}
    assert "Read values" not in run()[1]
