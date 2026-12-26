"""TM-2 E3: ``testlookup plans list|export`` reads the Test Management plan routes, read-only.

Pinned: the exact route and query each command sends; a plan name resolves in its project when exactly
one plan carries it and exits 2 otherwise (naming the candidates); the export format follows ``--format``
or the file's extension; refusals keep their exit codes and leave no file.
"""
from __future__ import annotations

import json
import re

import pytest
from typer.testing import CliRunner

from testlookup_cli import client
from testlookup_cli.app import app
from testlookup_cli.commands import plans
from testlookup_cli.errors import map_http_error

P1 = "11111111-1111-4111-8111-111111111111"
PLAN_A = "aaaaaaaa-0000-4000-8000-00000000000a"
PLAN_B = "bbbbbbbb-0000-4000-8000-00000000000b"
PLAN_C = "cccccccc-0000-4000-8000-00000000000c"
PLANS = "/api/v1/test-management/plans"


def _plan(pid, name, status="in_progress"):
    return {"id": pid, "project_id": P1, "name": name, "status": status, "total_cases": 12, "executed_cases": 9,
            "passed_cases": 7, "failed_cases": 2, "blocked_cases": 0}


@pytest.fixture
def api(monkeypatch):
    state = {"calls": [], "error": None,
             "plans": [_plan(PLAN_A, "Release 4.2 smoke"), _plan(PLAN_B, "Regression", "draft"),
                       _plan(PLAN_C, "regression", "completed")]}

    async def _request(method, path, *, profile_name=None, params=None, json_body=None, **_kw):
        state["calls"].append((path, dict(params or {})))
        if path == "/api/v1/projects":
            return [{"id": P1, "name": "Payment Service"}]
        if state["error"]:
            raise map_http_error(state["error"], "refused")
        assert path == PLANS, path
        size, page = params["size"], params["page"]
        rows = [p for p in state["plans"] if not params.get("status") or p["status"] == params["status"]]
        pages = max(1, -(-len(rows) // size))
        return {"items": rows[(page - 1) * size: page * size], "total": len(rows), "page": page, "size": size,
                "pages": pages}

    async def _download(path, *, profile_name=None, params=None, timeout=60.0):
        state["calls"].append((path, dict(params or {})))
        if state["error"]:
            raise map_http_error(state["error"], "refused")
        return b"plan-results-bytes"

    monkeypatch.setattr(client, "request", _request)
    monkeypatch.setattr(client, "download", _download)
    return state


def _run(*args):
    return CliRunner().invoke(app, list(args))


def _plain(result):
    # Typer forces Rich's terminal output when GITHUB_ACTIONS is set, so compare the plain text.
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())


def _paths(api):
    return [path for path, _ in api["calls"]]


def test_list_reads_the_projects_plans(api):
    result = _run("plans", "list", "-p", "Payment Service", "-o", "json")
    assert result.exit_code == 0, result.output
    assert api["calls"][-1] == (PLANS, {"project_id": P1, "page": 1, "size": 100})
    body = json.loads(result.output)
    assert [p["id"] for p in body["items"]] == [PLAN_A, PLAN_B, PLAN_C] and body["total"] == 3
    assert body["stopped"] is False

    table = _run("plans", "list", "-p", P1, "--status", "draft")
    assert table.exit_code == 0, table.output
    assert api["calls"][-1] == (PLANS, {"project_id": P1, "page": 1, "size": 100, "status": "draft"})
    assert "Test plans (1 of 1)" in table.output      # the table wraps its cells to the terminal: read the title


def test_list_follows_every_page(api, monkeypatch):
    monkeypatch.setattr(plans, "MAX_SIZE", 2)
    body = json.loads(_run("plans", "list", "-p", P1, "-o", "json").output)
    assert [p["id"] for p in body["items"]] == [PLAN_A, PLAN_B, PLAN_C]
    assert [params["page"] for path, params in api["calls"] if path == PLANS] == [1, 2]


def test_list_says_when_it_stopped_at_the_page_cap(api, monkeypatch):
    monkeypatch.setattr(plans, "MAX_SIZE", 1)
    monkeypatch.setattr(plans, "MAX_PAGES", 2)
    result = _run("plans", "list", "-p", P1)
    assert result.exit_code == 0, result.output
    assert "2 shown of 3" in _plain(result)
    assert json.loads(_run("plans", "list", "-p", P1, "-o", "json").output)["stopped"] is True


@pytest.mark.parametrize(("name", "argv", "fmt"), [
    ("results.xlsx", (), "xlsx"),
    ("results.csv", (), "csv"),
    ("results.out", (), "xlsx"),
    ("results.out", ("--format", "CSV"), "csv"),
    ("results.csv", ("-f", "xlsx"), "xlsx"),
])
def test_export_by_id_asks_for_the_file_and_writes_it(api, tmp_path, name, argv, fmt):
    out = tmp_path / name
    result = _run("plans", "export", PLAN_A, "-o", str(out), *argv)
    assert result.exit_code == 0, result.output
    assert api["calls"] == [(f"{PLANS}/{PLAN_A}/export/{fmt}", {})], "an id needs no lookup"
    assert out.read_bytes() == b"plan-results-bytes"
    assert f"({fmt})" in result.output


def test_export_by_name_resolves_the_plan_in_its_project(api, tmp_path):
    out = tmp_path / "smoke.csv"
    result = _run("plans", "export", "release 4.2 SMOKE", "-p", "Payment Service", "-o", str(out))
    assert result.exit_code == 0, result.output
    assert _paths(api) == ["/api/v1/projects", PLANS, f"{PLANS}/{PLAN_A}/export/csv"]
    assert out.read_bytes() == b"plan-results-bytes"


@pytest.mark.parametrize(("argv", "says"), [
    (("Regression", "-p", P1), "2 plans are called 'Regression'"),
    (("Nightly", "-p", P1), "No plan named 'Nightly' in this project."),
    (("Regression",), "is not a plan id"),                           # a name with no project to look in
    ((PLAN_A, "--format", "pdf"), "Unknown export format 'pdf'. Use one of: xlsx, csv."),
])
def test_a_plan_that_cannot_be_named_is_refused_without_a_download(api, tmp_path, argv, says):
    out = tmp_path / "x.csv"
    result = _run("plans", "export", *argv, "-o", str(out))
    assert result.exit_code == 2, result.output
    assert says in _plain(result)
    assert not any("/export/" in path for path in _paths(api)) and not out.exists()


def test_two_plans_with_one_name_are_listed_with_their_ids(api, tmp_path):
    plain = _plain(_run("plans", "export", "Regression", "-p", P1, "-o", str(tmp_path / "x.csv")))
    assert PLAN_B in plain and PLAN_C in plain and "draft" in plain and "completed" in plain


def test_a_name_past_the_search_cap_says_so(api, tmp_path, monkeypatch):
    monkeypatch.setattr(plans, "MAX_SIZE", 1)
    monkeypatch.setattr(plans, "MAX_PAGES", 1)
    plain = _plain(_run("plans", "export", "regression", "-p", P1, "-o", str(tmp_path / "x.csv")))
    assert "Only the newest 1 plans were searched: pass the plan's id." in plain


@pytest.mark.parametrize(("status", "code"), [(403, 4), (404, 5), (422, 2)])
@pytest.mark.parametrize("argv", [("list", "-p", P1), ("export", PLAN_A, "-o", "x.xlsx")])
def test_refusals_keep_their_exit_codes(api, tmp_path, monkeypatch, argv, status, code):
    monkeypatch.chdir(tmp_path)
    api["error"] = status
    result = _run("plans", *argv)
    assert result.exit_code == code, result.output
    assert not (tmp_path / "x.xlsx").exists()
