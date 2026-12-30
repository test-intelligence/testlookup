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


def _query_names(path: str, method: str = "GET") -> set[str]:
    from fastapi.dependencies.utils import get_flat_dependant

    from app.main import app

    for route in app.routes:
        if getattr(route, "path", None) == path and method in (getattr(route, "methods", None) or ()) \
                and getattr(route, "dependant", None):
            return {param.alias for param in get_flat_dependant(route.dependant).query_params}
    raise AssertionError(f"no {method} route serves {path}")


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
    # The audit trail's background export starts on the Audit tab; the CLI checks its file (``audit verify-export``).
    assert set(starts) == set(vocab.JOB_KINDS) - {vocab.KIND_AUDIT}
    assert {("POST", path) for path in starts.values()} <= served
    assert starts == {kind: f"{jobs}/{kind}" for kind in starts}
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


# ── TM-8 W2: the tools that write, and the two reads they need ────────────────

MCP_WRITES = REPO_ROOT / "mcp" / "tools" / "test_management_writes.py"
MCP_RUNS = REPO_ROOT / "mcp" / "tools" / "test_plan_runs.py"


@pytest.mark.parametrize(("tool", "action"), [
    ("create_draft_test_case", "case.create"), ("propose_test_case_edit", "case.update"),
    ("record_test_result", "plan_run.record_result"),
])
def test_each_mcp_write_offers_exactly_what_may_be_proposed(tool, action):
    """An argument the server does not take would be refused after the assistant wrote it; a missing one is lost."""
    from app.services.mcp_test_management_writes import FIELDS

    func = _function(MCP_WRITES, tool)
    takes = {a.arg for a in func.args.args + func.args.kwonlyargs}
    assert takes - {"approval_id"} == FIELDS[action]


def test_the_mcp_plan_tools_send_only_what_the_routes_read():
    plans = _params_literal(_function(MCP_RUNS, "list_test_plans"))
    assert plans == {"project_id", "status", "page", "size"} <= _query_names(PLANS)
    assert {"page", "size"} <= _query_names(f"{PLANS}/{{plan_id}}/runs")
    assert {"status", "search", "page", "size"} <= _query_names("/api/v1/test-management/plan-runs/{plan_run_id}/items")
    assert _query_names("/api/v1/test-management/plan-runs/{plan_run_id}") == set()


# ── TM-8 W1: the CLI commands that write ──────────────────────────────────────

CLI_WRITES = REPO_ROOT / "cli" / "testlookup_cli" / "commands" / "case_writes.py"
CLI_RUNS = REPO_ROOT / "cli" / "testlookup_cli" / "commands" / "plan_runs.py"


def test_the_cli_writes_and_leaves_alone_exactly_the_fields_of_a_case():
    """``cases get -o json`` prints the response; each field of it is either one the routes take or one that is
    known to be read-only, so an edited file can be sent back and a mistyped field is refused."""
    from app.models.schemas import ManagedTestCaseCreate, ManagedTestCaseResponse, ManagedTestCaseUpdate

    writable, read_only = (_module_constant(CLI_WRITES, name) for name in ("WRITABLE", "READ_ONLY"))
    assert set(writable) == set(ManagedTestCaseCreate.model_fields) - {"project_id"}
    assert set(writable) == set(ManagedTestCaseUpdate.model_fields) - {"expected_version", "change_summary"}
    assert set(writable) | set(read_only) == set(ManagedTestCaseResponse.model_fields)
    assert not set(writable) & set(read_only)


def _bodies(func: ast.AST) -> set[str]:
    """The keywords given to ``_options(...)``: each is a field of the request body."""
    return {kw.arg for node in ast.walk(func) if isinstance(node, ast.Call)
            and getattr(node.func, "id", "") == "_options" for kw in node.keywords}


def test_the_cli_write_options_are_fields_of_the_routes():
    from app.models.schemas import (
        ManagedTestCaseCreate,
        ManagedTestCaseUpdate,
        TestPlanRunCreate,
        TestPlanRunResultCreate,
        TestPlanRunStepOutcome,
    )

    assert "title" in _bodies(_function(CLI_WRITES, "create_case")) <= set(ManagedTestCaseCreate.model_fields)
    assert "change_summary" in _bodies(_function(CLI_WRITES, "update_case")) <= set(ManagedTestCaseUpdate.model_fields)
    assert {"name", "build", "release_id", "environment_ids"} == set(TestPlanRunCreate.model_fields)
    assert {"status", "notes", "duration_minutes", "steps"} == set(TestPlanRunResultCreate.model_fields)
    assert {"step_number", "status", "note"} == set(TestPlanRunStepOutcome.model_fields)
    source = CLI_RUNS.read_text(encoding="utf-8")
    for field in ("release_id", "environment_ids", "duration_minutes", "note"):
        assert f'"{field}"' in source


def test_the_cli_import_sends_the_query_the_route_reads():
    sent = {"project_id", "dry_run", "mode"}
    dicts = [{k.value for k in node.keys if isinstance(k, ast.Constant)}
             for node in ast.walk(_function(CLI_WRITES, "import_cases")) if isinstance(node, ast.Dict)]
    assert sent in dicts and sent <= _query_names("/api/v1/test-management/cases/import", "POST")
    from app.core.test_library_vocab import IMPORT_MODES
    assert set(IMPORT_MODES) == {"create", "upsert"}


CLI_IMPORT_JOB = REPO_ROOT / "cli" / "testlookup_cli" / "commands" / "case_import_job.py"


def test_the_cli_background_import_calls_routes_the_server_has():
    """TM-1 I3: ``cases import --background`` starts, reads, applies and cancels a job on routes the server has, reads
    the statuses, codes and fields the server writes, and switches at the server's own limit."""
    from app.core.test_library_vocab import IMPORT_MAX_BYTES, IMPORT_TOO_LARGE_CODE
    from app.main import app
    from app.routers.test_case_imports import CaseImportRead
    from app.services import test_case_import_job_vocab as vocab

    jobs = _module_constant(CLI_IMPORT_JOB, "JOBS")
    served = {(method, route.path) for route in app.routes for method in (getattr(route, "methods", None) or ())}
    one = f"{jobs}/{{import_id}}"
    assert {("POST", jobs), ("GET", one), ("GET", f"{one}/rows"), ("POST", f"{one}/apply"), ("POST", f"{one}/cancel")} <= served
    source = CLI_IMPORT_JOB.read_text(encoding="utf-8")
    for path in ("/rows", "/apply", "/cancel"):
        assert f"{path}\"" in source
    assert {"project_id", "mode", "apply_status"} == _query_names(jobs, "POST")
    assert {"limit", "after", "outcome"} == _query_names(f"{one}/rows")
    assert _module_constant(CLI_IMPORT_JOB, "ROWS_PAGE") <= vocab.ROWS_LIMIT_MAX
    assert set(_module_constant(CLI_IMPORT_JOB, "LIVE")) == set(vocab.LIVE_STATUSES)
    assert set(_module_constant(CLI_IMPORT_JOB, "FILE_ERRORS")) <= set(vocab.SENTENCES)
    assert set(_module_constant(CLI_IMPORT_JOB, "_REPORT_FIELDS")) <= set(CaseImportRead.model_fields)
    assert f'"{IMPORT_TOO_LARGE_CODE}"' in CLI_WRITES.read_text(encoding="utf-8")
    direct = next(node.value for node in ast.parse(source).body
                  if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "DIRECT_MAX_BYTES")
    assert ast.unparse(direct) == "5 * 1024 * 1024" and IMPORT_MAX_BYTES == 5 * 1024 * 1024


def test_the_cli_mapping_is_the_one_the_server_reads():
    """TM-1 I4: ``--map``, ``--map-value`` and ``--mapping`` send the form field both import routes have, in the
    server's words, and know the project's saved mappings by the kind the page saves."""
    from app.core import case_import_mapping as server
    from app.main import app

    client = REPO_ROOT / "cli" / "testlookup_cli" / "commands" / "case_import_mapping.py"
    assert _module_constant(client, "KIND") == server.MAPPING_KIND
    assert _module_constant(client, "NO_TITLE") == server.NO_TITLE_COLUMN_CODE
    assert set(_module_constant(client, "VALUE_COLUMNS").values()) == set(server.VALUE_COLUMNS)
    source = client.read_text(encoding="utf-8")
    assert '"mapping": json.dumps(' in source
    for path in ("/api/v1/test-management/cases/import", _module_constant(CLI_IMPORT_JOB, "JOBS")):
        route = next(route for route in app.routes if getattr(route, "path", "") == path and "POST" in route.methods)
        assert "mapping" in {param.alias for param in route.dependant.body_params}
    assert {"project_id", "page"} <= _query_names(_module_constant(client, "SAVED_VIEWS"))
