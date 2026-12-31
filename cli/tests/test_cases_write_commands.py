"""TM-8 W1: ``testlookup cases create|update|import`` write through the page's routes.

Pinned: the exact request each command sends; an update names the version it was made on and sends only what
differs; a file that ``cases get -o json`` wrote can be edited and sent back; an import checks the whole file
first and saves nothing when a row cannot be saved, unless --partial; every refusal exits non-zero with the
server's own words.
"""
from __future__ import annotations

import io
import json
import re
import zipfile

import httpx
import pytest
from typer.testing import CliRunner

from testlookup_cli import client
from testlookup_cli.app import app
from testlookup_cli.commands import case_writes

P1 = "11111111-1111-4111-8111-111111111111"
C1 = "1a2b3c4d-0000-4000-8000-000000000001"
CASES = "/api/v1/test-management/cases"
IMPORT = "/api/v1/test-management/cases/import"
STALE = "Test case changed; refresh before saving edits"
CASE = {
    "id": C1, "project_id": P1, "title": "Refund a card payment", "status": "approved", "version": 3, "priority": "high",
    "test_type": "functional", "severity": "major", "suite_name": "checkout", "tags": ["smoke"], "description": None,
    "steps": [{"step_number": 1, "action": "Open the order", "expected_result": None}], "owner": "Dana",
    "parameters": [{"name": "card", "value": None, "mode": None, "masked": True}], "folder_id": None,
}


@pytest.fixture
def server(monkeypatch):
    """The API behind the real HTTP client. ``refuse`` maps a method to (status, detail)."""
    state = {"calls": [], "refuse": {}, "imports": [], "case": dict(CASE)}

    def answer(request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if path == "/api/v1/projects":
            return httpx.Response(200, json=[{"id": P1, "name": "Payment Service"}])
        if path == IMPORT:
            state["calls"].append((method, path, dict(request.url.params), request.content))
            if "POST" in state["refuse"]:
                status, detail = state["refuse"]["POST"]
                return httpx.Response(status, json={"detail": detail})
            return httpx.Response(200, json=state["imports"].pop(0))
        body = json.loads(request.content) if request.content else None
        state["calls"].append((method, path, dict(request.url.params), body))
        if method in state["refuse"]:
            status, detail = state["refuse"][method]
            return httpx.Response(status, json={"detail": detail})
        if method == "GET" and path == CASES:
            return httpx.Response(200, json={"items": [state["case"]], "total": 1, "pages": 1})
        if method == "GET":
            return httpx.Response(200, json=state["case"])
        if method == "POST":
            return httpx.Response(201, json={**body, "id": C1, "status": "draft", "version": 1})
        return httpx.Response(200, json={**state["case"], **body, "version": state["case"]["version"] + 1})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer), **kw))
    monkeypatch.setattr(client, "get_profile", lambda _name=None: {
        "url": "http://localhost:8000", "auth_type": "api_key", "api_key": "k",
    })
    return state


def _run(*args, **kw):
    result = CliRunner().invoke(app, ["cases", *args], **kw)
    # Typer forces Rich's terminal output when GITHUB_ACTIONS is set: compare plain text on one line.
    return result, " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())


def _writes(server):
    return [(method, path, body) for method, path, _params, body in server["calls"] if method != "GET"]


def _file(tmp_path, body):
    path = tmp_path / "case.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return str(path)


# ── create ────────────────────────────────────────────────────────────────────


def test_create_sends_what_was_given_and_nothing_else(server):
    result, said = _run(
        "create", "-p", "Payment Service", "--title", "Refund", "--step", "Open the order => It opens", "--step", "Refund",
        "--priority", "P1", "--tag", "smoke", "--tag", "card", "--suite", "checkout", "--duration", "5",
    )
    assert result.exit_code == 0, said
    assert _writes(server) == [("POST", CASES, {
        "project_id": P1, "title": "Refund", "priority": "P1", "tags": ["smoke", "card"], "suite_name": "checkout",
        "estimated_duration_minutes": 5,
        "steps": [{"step_number": 1, "action": "Open the order", "expected_result": "It opens"},
                  {"step_number": 2, "action": "Refund"}],
    })]
    assert 'Created TC-1A2B3C "Refund" as a draft.' in said and C1 in said


def test_create_reads_a_file_and_the_options_win(server, tmp_path):
    path = _file(tmp_path, {"title": "From the file", "objective": "Money goes back", "description": None,
                            "steps": [{"action": "Refund"}]})
    result, said = _run("create", "-p", P1, "--file", path, "--title", "From the option", "-o", "json")
    assert result.exit_code == 0, said
    assert _writes(server) == [("POST", CASES, {
        "project_id": P1, "title": "From the option", "objective": "Money goes back",
        "steps": [{"step_number": 1, "action": "Refund"}],
    })]
    assert json.loads(result.stdout)["id"] == C1


def test_create_reads_standard_input(server):
    result, said = _run("create", "-p", P1, "--file", "-", input='{"title": "Piped in"}')
    assert result.exit_code == 0, said
    assert _writes(server)[0][2]["title"] == "Piped in"


@pytest.mark.parametrize(("content", "said_about"), [
    ("{not json", "is not JSON"), ("[]", "must hold one test case"), ('{"titel": "x"}', "titel"),
    ('{"title": "abc", "version": "three"}', "is not a number"),
])
def test_a_file_that_is_not_a_case_sends_nothing(server, tmp_path, content, said_about):
    path = tmp_path / "case.json"
    path.write_text(content, encoding="utf-8")
    result, said = _run("create", "-p", P1, "--file", str(path))
    assert result.exit_code == 2 and said_about in said, said
    assert _writes(server) == []


def test_create_without_a_title_or_with_a_missing_file_sends_nothing(server, tmp_path):
    for argv, said_about in ((("--priority", "high"), "needs a title"), (("--file", str(tmp_path / "none.json")), "Cannot read")):
        result, said = _run("create", "-p", P1, *argv)
        assert result.exit_code == 2 and said_about in said, said
    assert _writes(server) == []


def test_a_refused_field_is_named_and_what_was_sent_is_not_repeated(server):
    server["refuse"]["POST"] = (422, [
        {"type": "string_too_short", "loc": ["body", "title"], "msg": "String should have at least 3 characters", "input": "Xq"},
        {"type": "value_error", "loc": ["body", "priority"], "msg": "Value error, Use critical, high, medium or low.", "input": "soon"},
    ])
    result, said = _run("create", "-p", P1, "--title", "Xq", "--priority", "soon")
    assert result.exit_code == 2
    assert "title: String should have at least 3 characters; priority: Use critical, high, medium or low." in said
    assert "Xq" not in said and "soon" not in said and "Value error" not in said


# ── update ────────────────────────────────────────────────────────────────────


def test_update_reads_the_version_first_and_sends_only_what_differs(server):
    result, said = _run("update", "TC-1A2B3C", "-p", "Payment Service", "--priority", "low", "--suite", "checkout",
                        "--summary", "Rarely used")
    assert result.exit_code == 0, said
    assert _writes(server) == [("PATCH", f"{CASES}/{C1}", {
        "priority": "low", "expected_version": 3, "change_summary": "Rarely used",
    })]
    assert 'Saved TC-1A2B3C "Refund a card payment" as version 4.' in said


def test_a_case_that_was_read_can_be_edited_in_a_file_and_sent_back(server, tmp_path):
    """The masked value, the empty folder and everything else that is unchanged stay out of the request."""
    got = CliRunner().invoke(app, ["cases", "get", C1, "-o", "json"])
    case = json.loads(got.stdout)
    case["steps"].append({"action": "Refund", "expected_result": "The money goes back"})
    result, said = _run("update", C1, "--file", _file(tmp_path, case))
    assert result.exit_code == 0, said
    assert _writes(server) == [("PATCH", f"{CASES}/{C1}", {
        "expected_version": 3,
        "steps": [{"step_number": 1, "action": "Open the order", "expected_result": None},
                  {"step_number": 2, "action": "Refund", "expected_result": "The money goes back"}],
    })]


def test_a_file_can_empty_a_field(server, tmp_path):
    result, said = _run("update", C1, "--file", _file(tmp_path, {"suite_name": None}))
    assert result.exit_code == 0, said
    assert _writes(server) == [("PATCH", f"{CASES}/{C1}", {"suite_name": None, "expected_version": 3})]


@pytest.mark.parametrize("how", ["option", "file"])
def test_an_edit_of_an_older_version_is_refused_with_the_servers_reason(server, tmp_path, how):
    server["case"]["version"] = 4
    server["refuse"]["PATCH"] = (409, STALE)
    argv = (("--title", "New", "--expected-version", "3") if how == "option"
            else ("--file", _file(tmp_path, {**CASE, "title": "New"})))
    result, said = _run("update", C1, *argv)
    assert result.exit_code == 1 and STALE in said, said
    assert said.endswith("The case is at version 4; this edit was made on version 3.")
    assert "Server error" not in said
    assert _writes(server)[0][2]["expected_version"] == 3


def test_an_older_file_is_refused_even_when_nothing_differs_any_more(server, tmp_path):
    server["case"]["version"] = 4
    server["refuse"]["PATCH"] = (409, STALE)
    result, said = _run("update", C1, "--file", _file(tmp_path, CASE))
    assert result.exit_code == 1 and STALE in said
    assert _writes(server)[0][2]["expected_version"] == 3


def test_an_update_that_changes_nothing_sends_nothing(server, tmp_path):
    for argv in (("--priority", "high"), ("--file", _file(tmp_path, CASE))):
        result, said = _run("update", C1, *argv)
        assert result.exit_code == 0 and "Nothing to change" in said and "at version 3" in said, said
    assert _writes(server) == []
    result, said = _run("update", C1)
    assert result.exit_code == 2 and "Name what to change" in said


def test_a_newer_servers_field_is_left_alone_and_said(server, tmp_path):
    path = _file(tmp_path, {**CASE, "title": "New", "from_the_future": 1})
    result, said = _run("update", C1, "--file", path)
    assert result.exit_code == 0 and "from_the_future" in said, said
    assert _writes(server) == [("PATCH", f"{CASES}/{C1}", {"title": "New", "expected_version": 3})]


# ── import ────────────────────────────────────────────────────────────────────


def _report(dry_run, rows=(), **summary):
    counts = {"rows": 3, "create": 0, "duplicate": 0, "invalid": 0, "created": 0, "update": 0, "unchanged": 0,
              "conflict": 0, "updated": 0, **summary}
    return {"project_id": P1, "dry_run": dry_run, "summary": counts, "rows": list(rows), "new_folders": []}


BAD = {"row": 4, "outcome": "invalid", "title": "Refund", "reasons": ["Priority must be one of critical, high, medium, low."]}
CONFLICT = {"row": 5, "outcome": "conflict", "title": "Pay", "reasons": ["The case is at version 4, not 3."]}


@pytest.fixture
def sheet(tmp_path):
    path = tmp_path / "cases.csv"
    path.write_text("Title\nRefund\n", encoding="utf-8")
    return str(path)


def _imports(server):
    return [params for _m, path, params, _b in server["calls"] if path == IMPORT]


def test_import_checks_the_file_and_then_saves_it(server, sheet):
    server["imports"] = [_report(True, create=2, duplicate=1), _report(False, create=2, created=2, duplicate=1)]
    result, said = _run("import", sheet, "-p", "Payment Service")
    assert result.exit_code == 0, said
    assert _imports(server) == [
        {"project_id": P1, "dry_run": "true", "mode": "create"}, {"project_id": P1, "dry_run": "false", "mode": "create"},
    ]
    body = server["calls"][-1][3]
    assert b'filename="cases.csv"' in body and b"Title\nRefund\n" in body
    assert "cases.csv: 2 cases added, 1 already in the project." in said


def test_import_with_update_uses_the_ids_in_the_file(server, sheet):
    server["imports"] = [_report(True, create=1, update=2), _report(False, create=1, created=1, update=2, updated=2, unchanged=4)]
    result, said = _run("import", sheet, "-p", P1, "--update")
    assert result.exit_code == 0, said
    assert {params["mode"] for params in _imports(server)} == {"upsert"}
    assert "1 case added, 2 updated, 4 unchanged." in said


def test_a_row_that_cannot_be_saved_stops_the_import(server, sheet):
    server["imports"] = [_report(True, [BAD, CONFLICT], create=1, invalid=1, conflict=1)]
    result, said = _run("import", sheet, "-p", P1, "--update")
    assert result.exit_code == 2, said
    assert [params["dry_run"] for params in _imports(server)] == ["true"]
    assert "Row 4 (Refund): Priority must be one of critical, high, medium, low." in said
    assert "Row 5 (Pay): The case is at version 4, not 3." in said
    assert "Nothing was imported: 2 rows cannot be saved." in said


def test_a_feature_file_is_sent_as_it_is_and_its_scenarios_are_named_by_their_line(server, tmp_path):
    path = tmp_path / "checkout.feature"
    path.write_text("Feature: Checkout\n  Scenario:\n    Given a basket\n", encoding="utf-8")
    nameless = {"row": 2, "outcome": "invalid", "title": "", "reasons": ["The scenario needs a name (3 to 500 characters)."]}
    server["imports"] = [{**_report(True, [nameless], create=4, invalid=1), "format": "gherkin", "mapping_report": None}]
    result, said = _run("import", str(path), "-p", P1)
    assert result.exit_code == 2, said
    assert b'filename="checkout.feature"' in server["calls"][-1][3] and b"Feature: Checkout" in server["calls"][-1][3]
    assert "Line 2: The scenario needs a name (3 to 500 characters)." in said and "Row" not in said
    assert "Nothing was imported: 1 scenario cannot be saved." in said


def _sent_zip(server) -> zipfile.ZipFile:
    body = server["calls"][-1][3]
    return zipfile.ZipFile(io.BytesIO(body[body.index(b"PK\x03\x04"):body.rindex(b"PK\x05\x06") + 22]))


def test_a_folder_is_sent_as_one_zip_of_its_feature_files(server, tmp_path):
    folder = tmp_path / "features"
    files = {
        "login.feature": "Feature: Login\n", "shop/Pay.FEATURE": "Feature: Pay\n", "README.md": "x", "shop/steps.py": "x",
        "node_modules/pkg/a.feature": "x", ".git/b.feature": "x", "shop/.drafts/c.feature": "x",
    }
    for name, content in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(content, encoding="utf-8")
    # What the folder points at is not sent: a link to a file elsewhere, and a link to a folder elsewhere.
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "private.feature").write_text("not for the server", encoding="utf-8")
    (folder / "linked.feature").symlink_to(tmp_path / "elsewhere" / "private.feature")
    (folder / "linked").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    (folder / ".hidden.feature").write_text("x", encoding="utf-8")
    unread = {"row": 1, "outcome": "invalid", "title": None, "source_file": "login.feature", "source_line": None,
              "reasons": ["The feature file could not be read. Line 2: 'x' is not expected here."]}
    nameless = {"row": 3, "outcome": "invalid", "title": "", "source_file": "shop/Pay.FEATURE", "source_line": 7,
                "reasons": ["The scenario needs a name (3 to 500 characters)."]}
    server["imports"] = [{**_report(True, [unread, nameless], create=2, invalid=2), "format": "gherkin", "mapping_report": None}]
    result, said = _run("import", str(folder), "-p", P1, "--update")
    assert result.exit_code == 2, said
    assert b'filename="features.zip"' in server["calls"][-1][3] and _imports(server)[-1]["mode"] == "upsert"
    with _sent_zip(server) as sent:
        assert sent.namelist() == ["login.feature", "shop/Pay.FEATURE"]
        assert sent.read("shop/Pay.FEATURE") == b"Feature: Pay\n"
    assert "login.feature: The feature file could not be read. Line 2: 'x' is not expected here." in said
    assert "shop/Pay.FEATURE, line 7: The scenario needs a name (3 to 500 characters)." in said
    assert "Nothing was imported: 2 rows cannot be saved." in said and "Row 3" not in said
    assert not list(tmp_path.glob("**/*.zip"))                                 # the zip was never put beside the files
    assert b"not for the server" not in server["calls"][-1][3]


def test_a_folder_with_more_feature_files_than_one_import_takes_sends_nothing(server, tmp_path, monkeypatch):
    for name in ("a.feature", "b.feature"):
        (tmp_path / name).write_text("Feature: F\n" + "#" * 600, encoding="utf-8")
    (tmp_path / "notes.txt").write_text("x" * 5000, encoding="utf-8")           # not a feature file: not counted
    monkeypatch.setattr(case_writes, "FEATURES_MAX_BYTES", 1300)
    server["imports"] = [{**_report(True, [], create=0), "format": "gherkin", "mapping_report": None}]
    assert _run("import", str(tmp_path), "-p", P1, "--dry-run")[0].exit_code == 0 and len(server["calls"]) == 1
    monkeypatch.setattr(case_writes, "FEATURES_MAX_BYTES", 1200)
    result, said = _run("import", str(tmp_path), "-p", P1, "--dry-run")
    assert result.exit_code == 2 and "The feature files come to more than 20 MB together. Import them in parts." in said
    assert len(server["calls"]) == 1
    monkeypatch.setattr(case_writes, "FEATURES_MAX_BYTES", 1300)
    monkeypatch.setattr(case_writes, "FEATURES_MAX_FILES", 1)
    result, said = _run("import", str(tmp_path), "-p", P1, "--dry-run")
    assert result.exit_code == 2 and "There are more than 20,000 feature files. Import them in parts." in said
    assert len(server["calls"]) == 1
    assert (case_writes.FEATURES_MAX_BYTES, case_writes.FEATURES_MAX_FILES) == (1300, 1)


def test_a_folder_without_a_feature_file_sends_nothing(server, tmp_path):
    (tmp_path / "docs" / "node_modules").mkdir(parents=True)
    (tmp_path / "docs" / "node_modules" / "a.feature").write_text("Feature: A\n", encoding="utf-8")
    (tmp_path / "docs" / "notes.txt").write_text("x", encoding="utf-8")
    result, said = _run("import", str(tmp_path / "docs"), "-p", P1)
    assert result.exit_code == 2 and "The folder has no .feature file." in said
    assert server["calls"] == []


def test_a_zip_is_sent_as_it_is_and_a_row_of_it_says_its_file(server, tmp_path):
    path = tmp_path / "features.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("a.feature", "Feature: A\n  Scenario: One\n")
    update = {"row": 2, "outcome": "update", "title": "One", "source_file": "a.feature", "source_line": 2,
              "changed_fields": ["steps"], "changes": None}
    server["imports"] = [{**_report(True, [update], update=1), "format": "gherkin", "mapping_report": None}]
    result, said = _run("import", str(path), "-p", P1, "--update", "--dry-run")
    assert result.exit_code == 0, said
    assert server["calls"][-1][3].count(path.read_bytes()) == 1
    assert "a.feature, line 2 (One): steps" in said and "features.zip: 0 cases to add, 1 to update, 0 unchanged." in said


def test_partial_imports_the_rest_and_still_names_the_rows(server, sheet):
    server["imports"] = [_report(True, [BAD], create=2, invalid=1), _report(False, [BAD], create=2, created=2, invalid=1)]
    result, said = _run("import", sheet, "-p", P1, "--partial")
    assert result.exit_code == 0, said
    assert [params["dry_run"] for params in _imports(server)] == ["true", "false"]
    assert "Row 4 (Refund)" in said and "2 cases added" in said


def test_a_row_that_changed_during_the_import_is_not_reported_as_saved(server, sheet):
    server["imports"] = [_report(True, update=2), _report(False, [CONFLICT], update=2, updated=1, conflict=1)]
    result, said = _run("import", sheet, "-p", P1, "--update")
    assert result.exit_code == 2, said
    assert "1 updated" in said and "1 row changed while the file was being imported and was not saved." in said


def test_dry_run_saves_nothing_and_says_what_would_happen(server, sheet):
    server["imports"] = [_report(True, create=3)]
    result, said = _run("import", sheet, "-p", P1, "--dry-run")
    assert result.exit_code == 0 and "3 cases to add." in said, said
    server["imports"] = [_report(True, [BAD], create=2, invalid=1)]
    result, said = _run("import", sheet, "-p", P1, "--dry-run", "-o", "json")
    assert result.exit_code == 2 and "1 row cannot be imported." in said
    assert json.loads(result.stdout)["summary"]["invalid"] == 1
    assert {params["dry_run"] for params in _imports(server)} == {"true"}


def test_a_dry_run_says_what_each_row_would_change(server, sheet):
    rows = [
        {"row": 2, "outcome": "update", "title": "Refund", "changed_fields": ["external_ref", "objective", "priority", "steps", "tags"], "changes": [
            {"field": "priority", "label": "Priority", "before": "medium", "after": "high"},
            {"field": "steps", "label": "Steps", "steps": [{"position": 1, "kind": "added", "after": "Pay"}]},
            {"field": "tags", "label": "Tags", "before": ["smoke"], "after": ["smoke", "card"]},
            {"field": "external_ref", "label": "External ref", "before": None, "after": "testrail:C9"},
            {"field": "objective", "label": "Objective", "before": "x" * 61, "after": "y"},
        ]},
        {"row": 3, "outcome": "update", "title": "Pay", "changed_fields": ["feature_area"], "changes": None},
        {"row": 4, "outcome": "unchanged", "title": "Log in"},
    ]
    server["imports"] = [_report(True, rows, update=2, unchanged=1)]
    result, said = _run("import", sheet, "-p", P1, "--update", "--dry-run")
    assert result.exit_code == 0, said
    assert (
        "Row 2 (Refund): Priority: medium -> high; Steps; Tags: smoke -> smoke, card; External ref: nothing -> testrail:C9; Objective"
    ) in result.stdout.splitlines()
    assert "Row 3 (Pay): feature_area" in result.stdout.splitlines()
    assert "Log in" not in said and "0 cases to add, 2 to update, 1 unchanged." in said


def test_a_long_dry_run_names_the_first_rows_and_counts_the_rest(server, sheet):
    rows = [{"row": n, "outcome": "update", "title": f"Case {n}", "changed_fields": ["title"]} for n in range(2, 55)]
    server["imports"] = [_report(True, rows, update=53)]
    _result, said = _run("import", sheet, "-p", P1, "--update", "--dry-run")
    assert "Row 51 (Case 51)" in said and "Row 52 (" not in said
    assert "and 3 more rows with changes" in said


def test_apply_status_is_sent_and_shown_only_when_asked_for(server, sheet):
    rows = [{"row": 2, "outcome": "create", "title": "Refund", "new_status": "active"}, {"row": 3, "outcome": "create", "title": "Pay"}]
    server["imports"] = [_report(True, rows, create=2)] * 2 + [_report(False, create=2, created=2)]
    _result, said = _run("import", sheet, "-p", P1, "--apply-status", "--dry-run")
    assert "Row 2 (Refund): added as active" in said and "(Pay)" not in said
    result, said = _run("import", sheet, "-p", P1, "--apply-status")
    assert result.exit_code == 0, said
    assert [(params["dry_run"], params["apply_status"]) for params in _imports(server)] == [("true", "true"), ("true", "true"), ("false", "true")]


# ── refusals ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("status", "code"), [(401, 3), (403, 4), (404, 5), (422, 2), (409, 1), (500, 1)])
@pytest.mark.parametrize("command", ["create", "update", "import"])
def test_a_refusal_exits_non_zero_with_the_servers_reason(server, sheet, command, status, code):
    server["refuse"]["PATCH" if command == "update" else "POST"] = (status, "Because the server says so.")
    argv = {"create": ("-p", P1, "--title", "Refund"), "update": (C1, "--title", "Refund"), "import": (sheet, "-p", P1)}[command]
    result, said = _run(command, *argv)
    assert result.exit_code == code and "Because the server says so." in said, said
