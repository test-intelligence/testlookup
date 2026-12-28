"""W34 STRAT-11: the CLI ``cases`` commands and the MCP test-management tools
send only what the Test Management routes read.

FastAPI ignores an undeclared query parameter, so a client that sends
``include_archived`` to the Excel export (which reads none) gets a file that
ignores it and exits 0 (``test_cli_and_mcp_wire_contract.py`` tells the
history; the page's Suite filter and AI drafts view were dropped the same way
until the exports read both). These compare each client's parameter names with the route's, read
from the assembled app, as ``test_execution_metrics_clients_wire.py`` does.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.regression

REPO_ROOT = Path(__file__).resolve().parents[3]
CLI_CASES = REPO_ROOT / "cli" / "testlookup_cli" / "commands" / "cases.py"
MCP_TOOLS = REPO_ROOT / "mcp" / "tools" / "test_management.py"

CASES = "/api/v1/test-management/cases"
CASE = "/api/v1/test-management/cases/{case_id}"
HISTORY = "/api/v1/test-management/cases/{case_id}/history"
EXCEL = "/api/v1/test-management/cases/export/excel"
EXPORT_V2 = "/api/v1/test-management/cases/export/v2"
HISTORY_EXPORT = "/api/v1/test-management/cases/history/export"
CLI_PLANS = REPO_ROOT / "cli" / "testlookup_cli" / "commands" / "plans.py"
PLANS = "/api/v1/test-management/plans"

#: What the command line's ``cases export`` sends: the filters its ``cases list`` sends, without include-archived
#: (an export without a status holds every status) and without paging.
EXPORT_FILTERS = {"project_id", "status", "test_type", "priority", "suite_name", "search", "owner", "automation",
                  "requirement", "ai_generated"}
LIST_FILTERS = EXPORT_FILTERS | {"include_archived", "page", "size"}
#: TM-6 L1, L3: read by the list and by every export; the command line does not offer them.
FOLDER_FILTERS = {"folder", "subfolders", "custom_field"}


def _query_names(path: str) -> set[str]:
    from fastapi.dependencies.utils import get_flat_dependant

    from app.main import app

    for route in app.routes:
        if getattr(route, "path", None) == path and "GET" in (getattr(route, "methods", None) or ()) \
                and getattr(route, "dependant", None):
            return {param.alias for param in get_flat_dependant(route.dependant).query_params}
    raise AssertionError(f"no GET route serves {path}")


def _function(path: Path, name: str) -> ast.AST:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{path.name} has no {name}")


def _dict_keys(func: ast.AST) -> set[str]:
    """Every string key a function puts in a dict literal or assigns by
    subscript (``params["suite_name"] = ...``)."""
    keys: set[str] = set()
    for node in ast.walk(func):
        if isinstance(node, ast.Dict):
            keys |= {k.value for k in node.keys if isinstance(k, ast.Constant)}
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store) \
                and isinstance(node.slice, ast.Constant):
            keys.add(node.slice.value)
    return keys


def _params_literal(func: ast.AST) -> set[str]:
    """The keys of the ``params = {...}`` the tool builds."""
    for node in ast.walk(func):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict) and any(
            isinstance(target, ast.Name) and target.id == "params" for target in node.targets
        ):
            return {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
    raise AssertionError("no params = {...} literal")


def _called_names(func: ast.AST) -> set[str]:
    return {node.func.id for node in ast.walk(func)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}


def test_the_routes_declare_what_these_tests_assume():
    assert LIST_FILTERS | FOLDER_FILTERS <= _query_names(CASES)
    excel = _query_names(EXCEL)
    assert EXPORT_FILTERS | FOLDER_FILTERS <= excel
    # Why this file exists: the export reads no include-archived.
    assert not {"include_archived", "page", "size"} & excel
    assert _query_names(CASE) == set() and _query_names(HISTORY) == set()


def test_cli_cases_list_sends_only_what_the_route_reads():
    sent = _dict_keys(_function(CLI_CASES, "list_params"))
    assert sent == LIST_FILTERS
    assert sent <= _query_names(CASES)


def test_cli_cases_export_sends_only_what_the_excel_route_reads():
    sent = _dict_keys(_function(CLI_CASES, "export_params"))
    assert sent == EXPORT_FILTERS
    assert sent <= _query_names(EXCEL), (
        f"testlookup cases export sends {sorted(sent - _query_names(EXCEL))}, which the Excel route never reads "
        "-- the filter is dropped and the workbook holds everything"
    )


def test_the_cli_commands_build_their_query_with_those_helpers():
    """A command that built its own dict would bypass the two checks above."""
    listing, export = _function(CLI_CASES, "list_cases"), _function(CLI_CASES, "export_cases")
    assert "list_params" in _called_names(listing) and "export_params" in _called_names(export)
    # TM-2: the command picks one of three routes through export_request, which adds only ``format``.
    assert "export_request" in _called_names(export)
    assert _dict_keys(_function(CLI_CASES, "export_request")) == {"format"}
    for func in (listing, export):
        for node in ast.walk(func):
            if isinstance(node, ast.Call):
                assert not any(kw.arg == "params" and isinstance(kw.value, ast.Dict) for kw in node.keywords), (
                    f"{func.name} passes its own params={{...}}"
                )
            if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
                assert getattr(node.value, "id", "") != "params", f"{func.name} adds a query key by hand"


def _module_constant(path: Path, name: str):
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{path.name} has no {name}")


@pytest.mark.parametrize(("constant", "path", "adds"), [
    ("EXPORT_EXCEL", EXCEL, set()),
    ("EXPORT_V2", EXPORT_V2, {"format"}),            # the lossless export (TM-2 E1)
    ("EXPORT_HISTORY", HISTORY_EXPORT, {"format"}),  # every saved version (TM-2 E2)
])
def test_each_route_cli_cases_export_calls_reads_what_it_sends(constant, path, adds):
    assert _module_constant(CLI_CASES, constant) == path
    reads = _query_names(path)
    assert EXPORT_FILTERS | adds <= reads, f"{path} does not read {sorted((EXPORT_FILTERS | adds) - reads)}"
    assert "include_archived" not in reads


def test_cli_cases_export_offers_the_formats_the_routes_take():
    from app.core.test_library_vocab import EXPORT_V2_FORMATS
    from app.services.test_management_data_export import DATA_EXPORT_FORMATS

    assert set(_module_constant(CLI_CASES, "EXPORT_FORMATS")) == {"xlsx", *EXPORT_V2_FORMATS}
    assert set(_module_constant(CLI_CASES, "HISTORY_FORMATS")) == set(DATA_EXPORT_FORMATS)


def test_cli_background_export_calls_the_job_routes_with_a_body_they_read():
    """TM-2 E4: ``cases export --background`` starts, reads and downloads a job on routes the server has, sends
    a body made of the export's own filters, and offers exactly the formats a job writes."""
    from app.main import app
    from app.routers.test_case_export_jobs import CaseExportJobRead, CaseExportRequest
    from app.services import test_case_export_job_vocab as vocab

    jobs = _module_constant(CLI_CASES, "JOBS")
    starts = _module_constant(CLI_CASES, "JOB_START")
    served = {(method, route.path) for route in app.routes for method in (getattr(route, "methods", None) or ())}
    assert set(starts) == set(vocab.JOB_KINDS)
    assert {("POST", path) for path in starts.values()} <= served
    assert starts == {kind: f"{jobs}/{kind}" for kind in vocab.JOB_KINDS}
    # The two GETs the command builds from JOBS: the job, then its file.
    assert {("GET", f"{jobs}/{{job_id}}"), ("GET", f"{jobs}/{{job_id}}/download")} <= served
    source = CLI_CASES.read_text(encoding="utf-8")
    assert 'f"{JOBS}/{job_id}"' in source and 'f"{JOBS}/{job_id}/download"' in source
    # The body is the format plus the export's filters without the project, which rides the query.
    assert set(CaseExportRequest.model_fields) == (EXPORT_FILTERS - {"project_id"}) | FOLDER_FILTERS | {"format"}
    assert "job_body" in _called_names(_function(CLI_CASES, "background_export"))
    # Before it waits for an export already running, the command compares these with its own.
    assert {"kind", "format", "filters"} <= set(CaseExportJobRead.model_fields)
    assert "selection" in _called_names(_function(CLI_CASES, "background_export"))
    assert tuple(_module_constant(CLI_CASES, "BACKGROUND_CASE_FORMATS")) == vocab.JOB_FORMATS["cases"]
    assert set(_module_constant(CLI_CASES, "HISTORY_FORMATS")) == set(vocab.JOB_FORMATS["history"])
    # The command's own waiting ends before the server gives up on a running job.
    assert _module_constant(CLI_CASES, "BACKGROUND_TIMEOUT_SECONDS") <= vocab.JOB_STALE_MINUTES * 60


def test_cli_plans_send_only_what_the_plan_routes_read():
    """``plans list`` sends project_id, status, page and size; ``plans export`` asks for a file the server has."""
    assert _module_constant(CLI_PLANS, "PLANS") == PLANS
    assert _dict_keys(_function(CLI_PLANS, "_plans")) == {"project_id", "page", "size", "status"} <= _query_names(PLANS)
    for fmt in _module_constant(CLI_PLANS, "EXPORT_FORMATS"):
        # The command sends none: ``run_id`` (TM-5 X8) is optional, and without it the file is the plan's as before.
        assert _query_names(f"{PLANS}/{{plan_id}}/export/{fmt}") == {"run_id"}
    assert _module_constant(CLI_PLANS, "MAX_SIZE") == 100      # the list route's ``size`` is 1-100


def test_mcp_list_managed_test_cases_takes_only_what_the_route_reads():
    func = _function(MCP_TOOLS, "list_managed_test_cases")
    args = {a.arg for a in func.args.args + func.args.kwonlyargs}
    sent = _params_literal(func)
    assert args == sent, "every argument is sent, under its own name"
    assert args <= _query_names(CASES), (
        f"list_managed_test_cases offers {sorted(args - _query_names(CASES))}, which the route never reads"
    )


def test_the_by_id_reads_send_no_query():
    for func in (_function(MCP_TOOLS, "get_managed_test_case"), _function(CLI_CASES, "get_case"),
                 _function(CLI_CASES, "case_history")):
        for node in ast.walk(func):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("get", "request"):
                assert not any(kw.arg == "params" for kw in node.keywords), (
                    f"{func.name} sends a query to a route that reads none"
                )
