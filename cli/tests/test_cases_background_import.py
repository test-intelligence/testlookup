"""TM-1 I3: ``testlookup cases import`` of a file too large for a direct import goes through a server job.

Pinned: the switch happens by itself when the server says the file is too large, without a second upload when the
file is over the direct size, and at once with ``--background``; the check is applied only when every row can be saved
or ``--partial`` is given, and thrown away otherwise; the counts come from the summary, not from the rows that were
read; a failed check, a stopped import, a refused start and a timeout each keep their exit code.
"""
from __future__ import annotations

import json
import re

import httpx
import pytest
from typer.testing import CliRunner

from testlookup_cli import client
from testlookup_cli.app import app
from testlookup_cli.commands import case_import_job, cases

P1 = "11111111-1111-4111-8111-111111111111"
JOB = "22222222-2222-4222-8222-222222222222"
JOBS = "/api/v1/test-management/case-imports"
DIRECT = "/api/v1/test-management/cases/import"
ZERO = dict.fromkeys(("rows", "create", "update", "unchanged", "conflict", "duplicate", "invalid", "created", "updated", "skipped"), 0)


def _job(status, kind="check", **over):
    summary = {**ZERO, "rows": 12000, **over.pop("summary", {})}
    return {"id": JOB, "project_id": P1, "kind": kind, "status": status, "file_name": "cases.csv", "format": "csv", "mode": "create",
            "apply_status": False, "headers": {}, "new_folders": [], "new_folders_count": 0, "error_code": None, "error": None,
            "summary": summary, **over}


CHECKED = _job("checked", summary={"create": 12000})
DONE = _job("succeeded", "import", summary={"create": 0, "created": 12000})


@pytest.fixture
def server(monkeypatch):
    """The API behind the real HTTP client. ``jobs``: what the reads of the job answer, in order (the last repeats)."""
    state = {"calls": [], "jobs": [_job("running"), CHECKED], "after_apply": [_job("running", "import"), DONE], "rows": [],
             "start": None, "direct": (422, {"code": "import_too_large", "message": "The file has more than 2,000 rows."}),
             "clock": 0.0, "sleeps": 0}

    def answer(request: httpx.Request) -> httpx.Response:
        path, method, params = request.url.path, request.method, dict(request.url.params)
        if path == "/api/v1/projects":
            return httpx.Response(200, json=[{"id": P1, "name": "Payment Service"}])
        state["calls"].append((method, path, params))
        if path == DIRECT:
            status, detail = state["direct"]
            return httpx.Response(status, json={"detail": detail})
        if (method, path) == ("POST", JOBS):
            assert b'filename="cases.csv"' in request.content
            return state["start"] or httpx.Response(202, json=_job("queued"))
        if path == f"{JOBS}/{JOB}/rows":
            after, wanted = int(params["after"]), params.get("outcome")
            left = [row for row in state["rows"] if row["row"] > after and wanted in (None, row["outcome"])]
            page = left[: int(params["limit"])]
            return httpx.Response(200, json={"rows": page, "next_after": page[-1]["row"] if len(left) > len(page) else None})
        if path == f"{JOBS}/{JOB}/apply":
            state["jobs"] = list(state["after_apply"])
            return httpx.Response(202, json=_job("queued", "import"))
        if path == f"{JOBS}/{JOB}/cancel":
            return httpx.Response(200, json=_job("cancelled"))
        assert (method, path) == ("GET", f"{JOBS}/{JOB}")
        return httpx.Response(200, json=state["jobs"].pop(0) if len(state["jobs"]) > 1 else state["jobs"][0])

    async def _sleep(seconds):
        state["sleeps"] += 1
        assert state["sleeps"] < 1000, "the command is still waiting after 1,000 reads"
        state["clock"] += seconds

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer), **kw))
    monkeypatch.setattr(client, "get_profile", lambda _name=None: {"url": "http://localhost:8000", "auth_type": "api_key", "api_key": "k"})
    monkeypatch.setattr(cases, "_sleep", _sleep)
    monkeypatch.setattr(cases, "_now", lambda: state["clock"])
    return state


@pytest.fixture
def sheet(tmp_path):
    path = tmp_path / "cases.csv"
    path.write_bytes(b"Title\nRefund\n")
    return str(path)


def _run(*args):
    result = CliRunner().invoke(app, ["cases", "import", *args, "-p", P1])
    return result, " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())


def _posts(server):
    return [(path.removeprefix("/api/v1/test-management"), params) for method, path, params in server["calls"] if method == "POST"]


def _row(n, outcome="invalid", **over):
    return {"row": n, "outcome": outcome, "title": f"Case {n}", "reasons": ["Automated must be Yes or No."] if outcome == "invalid" else [],
            "warnings": [], **over}


def test_a_file_the_server_finds_too_large_is_imported_in_the_background(server, sheet):
    result, said = _run(sheet, "--update", "--apply-status")
    assert result.exit_code == 0, said
    asked = {"project_id": P1, "mode": "upsert", "apply_status": "true"}
    assert _posts(server) == [("/cases/import", {**asked, "dry_run": "true"}), ("/case-imports", asked), (f"/case-imports/{JOB}/apply", {})]
    assert "too large for a direct import: importing it in the background." in said
    assert "cases.csv: 12,000 cases added, 0 updated, 0 unchanged." in said


@pytest.mark.parametrize("how", ["option", "size"])
def test_the_file_is_sent_once_when_it_goes_to_the_background_anyway(server, sheet, monkeypatch, how):
    if how == "size":
        monkeypatch.setattr("testlookup_cli.commands.case_writes.DIRECT_MAX_BYTES", 5)
    result, said = _run(sheet, *(["--background"] if how == "option" else []))
    assert result.exit_code == 0, said
    assert [path for path, _ in _posts(server)] == ["/case-imports", f"/case-imports/{JOB}/apply"]
    assert ("too large" in said) is (how == "size")


def test_another_refusal_of_the_direct_import_does_not_start_a_job(server, sheet):
    server["direct"] = (422, {"code": "validation", "message": "mode must be create or upsert."})
    result, said = _run(sheet)
    assert result.exit_code == 2 and "mode must be create or upsert." in said
    assert [path for path, _ in _posts(server)] == ["/cases/import"]


def test_a_row_that_cannot_be_saved_stops_the_import_and_the_check_is_thrown_away(server, sheet):
    server["rows"] = [_row(n) for n in range(2, 82)]
    server["jobs"] = [_job("checked", summary={"create": 11920, "invalid": 80})]
    result, said = _run(sheet, "--background")
    assert result.exit_code == 2, said
    assert [path for path, _ in _posts(server)] == ["/case-imports", f"/case-imports/{JOB}/cancel"]
    # 51 rows were read, 50 are named, and the rest is counted from the summary.
    assert "Row 51 (Case 51): Automated must be Yes or No." in said and "Row 52 " not in said
    assert "and 30 more rows" in said
    assert "Nothing was imported: 80 rows cannot be saved." in said


def test_partial_imports_the_rest(server, sheet):
    server["rows"] = [_row(9)]
    server["jobs"] = [_job("checked", summary={"create": 11999, "invalid": 1})]
    server["after_apply"] = [_job("succeeded", "import", summary={"created": 11999, "invalid": 1})]
    result, said = _run(sheet, "--background", "--partial")
    assert result.exit_code == 0, said
    assert "Row 9 (Case 9)" in said and "11,999 cases added." in said


def test_a_dry_run_applies_nothing_and_names_the_changes(server, sheet):
    changes = [{"field": "priority", "label": "Priority", "before": "medium", "after": "high"}]
    server["rows"] = [_row(n, "update", changes=changes, changed_fields=["priority"]) for n in range(2, 62)]
    server["jobs"] = [_job("checked", summary={"update": 60})]
    result, said = _run(sheet, "--background", "--update", "--dry-run")
    assert result.exit_code == 0, said
    assert [path for path, _ in _posts(server)] == ["/case-imports", f"/case-imports/{JOB}/cancel"]
    assert "Row 2 (Case 2): Priority: medium -> high" in said
    assert "and more rows with changes: -o json lists every one." in said
    assert "0 cases to add, 60 to update, 0 unchanged." in said


def test_json_holds_every_row_of_every_page(server, sheet, monkeypatch):
    monkeypatch.setattr(case_import_job, "ROWS_PAGE", 7)
    server["rows"] = [_row(n, "created", case_id=JOB) for n in range(2, 25)]
    result, said = _run(sheet, "--background", "-o", "json")
    assert result.exit_code == 0, said
    report = json.loads(result.stdout)
    assert [row["row"] for row in report["rows"]] == list(range(2, 25))
    assert (report["dry_run"], report["background"], report["import_id"]) == (False, True, JOB)
    assert report["summary"]["created"] == 12000


@pytest.mark.parametrize(("code", "exit_code"), [("too_many_rows", 2), ("file_refused", 2), ("job_error", 1), ("requester_gone", 1)])
def test_a_check_that_fails_says_why(server, sheet, code, exit_code):
    server["jobs"] = [_job("failed", error_code=code, error="The reason the server gives.")]
    result, said = _run(sheet, "--background")
    assert result.exit_code == exit_code and "The reason the server gives." in said
    assert [path for path, _ in _posts(server)] == ["/case-imports"]


@pytest.mark.parametrize(("status", "said_first"), [("cancelled", "The import was cancelled. "), ("failed", "")])
def test_an_import_that_stopped_is_not_a_success(server, sheet, status, said_first):
    server["after_apply"] = [_job(status, "import", error="The 4,000 test cases already imported stay as they are.")]
    result, said = _run(sheet, "--background")
    assert result.exit_code == 1
    assert f"{said_first}The 4,000 test cases already imported stay as they are." in said


@pytest.mark.parametrize(("status", "code", "exit_code"), [(409, "import_running", 1), (413, "file_too_large", 1), (403, "forbidden", 4)])
def test_a_refused_start_keeps_the_servers_reason(server, sheet, status, code, exit_code):
    server["start"] = httpx.Response(status, json={"detail": {"code": code, "message": "The server's sentence."}})
    result, said = _run(sheet, "--background")
    assert result.exit_code == exit_code and "The server's sentence." in said


def test_a_check_that_takes_too_long_is_thrown_away(server, sheet):
    server["jobs"] = [_job("running")]
    result, said = _run(sheet, "--background", "--timeout", "30")
    assert result.exit_code == 6, said
    assert "still being checked after 30 seconds, so nothing was imported." in said
    assert [path for path, _ in _posts(server)] == ["/case-imports", f"/case-imports/{JOB}/cancel"]


def test_an_import_that_takes_too_long_goes_on(server, sheet):
    server["after_apply"] = [_job("running", "import")]
    result, said = _run(sheet, "--background", "--timeout", "30")
    assert result.exit_code == 6, said
    assert f"(import {JOB}). It goes on without this command" in said
    assert [path for path, _ in _posts(server)] == ["/case-imports", f"/case-imports/{JOB}/apply"]
