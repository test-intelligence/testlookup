"""Every parameter of every tool is described, and a fixed set of values is a list (issue 989).

Before: no parameter of any tool had a ``description`` in its input schema, and
none had a list of allowed values. What a parameter meant was prose in the
tool's description, in fifteen tools not even that, and the allowed values were
prose too, in a letter case that differs by area (``FAILED`` for runs, lower
case for test management). A wrong value went to the API.

Now this file walks the input schema of every tool the real server registers:

* each parameter has a description (taken from the ``Args:`` section of the
  tool's docstring, which then leaves the tool's description);
* each parameter known to take one of a fixed set is published as an ``enum``
  (the table below; each list is held against the backend's own definition);
* a value in any letter case is accepted and reaches the API in the API's own
  case; a value outside the set is refused before anything is sent, and the
  refusal names the allowed values.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import re
import sys
from pathlib import Path

import httpx
import pytest

MCP_DIR = Path(__file__).resolve().parents[1]
ROOT = MCP_DIR.parent
BACKEND = ROOT / "backend" / "app"
sys.path.insert(0, str(MCP_DIR))

import client  # noqa: E402
import parameters  # noqa: E402
import server  # noqa: E402
from tools import analytics  # noqa: E402
from tool_annotations import TOOL_HINTS  # noqa: E402

PROJECT = "11111111-1111-4111-8111-111111111111"
RUN = "22222222-2222-4222-8222-222222222222"

#: A description shorter than this says nothing a parameter's name does not.
SHORTEST_DESCRIPTION = 12


def _listed() -> dict:
    return {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}


def _values(schema: dict) -> list | None:
    """The allowed values a property's schema publishes: its ``enum``, a nullable one's, or its items'."""
    if "enum" in schema:
        return list(schema["enum"])
    for branch in schema.get("anyOf", []):
        found = _values(branch)
        if found is not None:
            return found
    if isinstance(schema.get("items"), dict):
        return _values(schema["items"])
    return None


# ── Every parameter is described ─────────────────────────────────────────────


def test_the_whole_catalogue_is_walked():
    """These tests would pass on an empty list: the server under test offers every tool (``tests/conftest.py``)."""
    assert set(_listed()) == set(TOOL_HINTS)
    assert sum(len(tool.input_schema.get("properties", {})) for tool in _listed().values()) > 250


def test_every_parameter_of_every_tool_has_a_description():
    missing = []
    for name, tool in sorted(_listed().items()):
        for parameter, schema in tool.input_schema.get("properties", {}).items():
            text = schema.get("description")
            if not isinstance(text, str) or len(text.strip()) < SHORTEST_DESCRIPTION:
                missing.append(f"{name}.{parameter}: {text!r}")
    assert not missing, (
        f"{len(missing)} parameter(s) have no description in the published input schema. Add a line for each to "
        "the `Args:` section of the tool's docstring:\n  " + "\n  ".join(missing)
    )


def test_a_parameter_description_is_one_line_of_plain_text():
    for name, tool in _listed().items():
        for parameter, schema in tool.input_schema.get("properties", {}).items():
            text = schema["description"]
            assert "\n" not in text and "  " not in text, f"{name}.{parameter}: {text!r}"
            assert text == text.strip(), f"{name}.{parameter}"


def test_the_arguments_are_described_once_not_twice():
    """The ``Args:`` section moved to the schema; repeating it in the description doubled the tool list."""
    for name, tool in _listed().items():
        assert not re.search(r"^\s*(Args|Arguments|Parameters):\s*$", tool.description, re.MULTILINE), name
        assert tool.description.strip(), name


def test_a_docstring_line_for_a_parameter_the_tool_does_not_have_fails_registration():
    def stale(run_id: str) -> str:
        """Does something.

        Args:
            run_id: The run.
            build: Left over from an earlier signature.
        """

    with pytest.raises(parameters.UndescribedParameter, match="build"):
        parameters.described(stale)


def test_a_parameter_with_no_line_fails_registration_on_the_real_server():
    def bare(run_id: str, mode: str = "x") -> str:
        """Does something.

        Args:
            run_id: The run to read.
        """

    with pytest.raises(parameters.UndescribedParameter, match="mode"):
        parameters.described(bare)


def test_the_docstring_reader_keeps_what_follows_the_arguments():
    def tool(run_id: str, limit: int = 5) -> str:
        """First line.

        More about it.

        Args:
            run_id: The run to read
                (from `list_test_runs`).
            limit: How many rows.

        Returns:
            A table.
        """

    description, lines = parameters.read_docstring(tool.__doc__)
    assert description == "First line.\n\nMore about it.\n\nReturns:\n    A table."
    assert lines == {"run_id": "The run to read (from `list_test_runs`).", "limit": "How many rows."}


# ── Fixed sets are lists ─────────────────────────────────────────────────────

#: tool -> parameter -> the values the API takes, in the API's own letter case.
FIXED = {
    "list_test_runs": {"status": parameters.RUN_STATUSES},
    "list_test_cases": {"status": parameters.TEST_STATUSES},
    "search_tests": {"status": parameters.TEST_STATUSES},
    "get_defects": {"resolution_status": parameters.DEFECT_STATUSES},
    "list_defects": {"resolution_status": parameters.DEFECT_STATUSES},
    "list_quarantine_requests": {"status": parameters.QUARANTINE_STATUSES},
    "correct_classification": {"corrected_category": parameters.FAILURE_CATEGORIES},
    "record_fix_outcome": {"outcome": parameters.FIX_OUTCOMES},
    "preview_defect": {"target": parameters.DEFECT_TARGETS},
    "create_share_link": {"layout": parameters.SHARE_LAYOUTS},
    "get_run_summary": {"mode": parameters.SUMMARY_MODES},
    "get_pipeline_status": {"workflow_type": parameters.WORKFLOW_TYPES},
    "global_search": {"entity_types": parameters.SEARCH_ENTITY_TYPES},
    "list_agent_actions": {"view": parameters.AGENT_ACTION_VIEWS},
    "invoke_agent": {"mode": parameters.AGENT_MODES},
    "list_project_activity": {"category": parameters.ACTIVITY_CATEGORIES},
    "set_transition_policy": {"enabled_events": parameters.TRANSITION_EVENTS},
    "list_saved_views": {"page": parameters.SAVED_VIEW_PAGES},
    "get_chart_data": {
        "group_by": analytics.CHART_DIMENSIONS,
        "metric": analytics.CHART_METRICS,
        "facet_dimension": analytics.CHART_FACETS,
    },
    "list_managed_test_cases": {
        "status": parameters.CASE_STATUSES,
        "priority": parameters.CASE_PRIORITIES,
        "automation": parameters.CASE_AUTOMATION,
    },
    "create_draft_test_case": {"priority": parameters.CASE_PRIORITIES},
    "propose_test_case_edit": {"priority": parameters.CASE_PRIORITIES},
    "list_test_plans": {"status": parameters.PLAN_STATUSES},
    "get_test_plan_run": {"status": parameters.PLAN_ITEM_STATUSES},
    "record_test_result": {"status": parameters.PLAN_RESULTS},
}

#: Looks fixed, and is not: the API takes any word here, so listing some would refuse a value it accepts.
FREE_TEXT = {
    ("list_releases", "status"),                 # ``StatusWord``: the team's own release statuses
    ("list_managed_test_cases", "test_type"),    # ``case_test_type``: free lower-case text
    ("create_draft_test_case", "test_type"),
    ("create_draft_test_case", "severity"),      # ``case_severity``: open beyond the listed severities
    ("propose_test_case_edit", "test_type"),
    ("propose_test_case_edit", "severity"),
    ("preview_defect", "issue_type"),            # a Jira issue type of the customer's Jira
}


def test_a_known_fixed_set_is_published_as_an_enum():
    listed = _listed()
    for tool, fixed in FIXED.items():
        properties = listed[tool].input_schema["properties"]
        for parameter, values in fixed.items():
            assert _values(properties[parameter]) == list(values), f"{tool}.{parameter}"


def test_every_enum_the_server_publishes_is_in_the_table_above():
    """A new fixed set must be added here, where its values are held against the backend's."""
    listed = _listed()
    published = {
        (name, parameter)
        for name, tool in listed.items()
        for parameter, schema in tool.input_schema.get("properties", {}).items()
        if _values(schema) is not None
    }
    assert published == {(tool, parameter) for tool, fixed in FIXED.items() for parameter in fixed}
    for tool, parameter in FREE_TEXT:
        assert parameter in listed[tool].input_schema["properties"], f"{tool}.{parameter} is gone: drop the row"


# The backend's own definitions, read from its source (this job cannot import the backend).


def _resolve(node: ast.AST, known: dict):
    """A literal, or a tuple / list / set / dict of them, where a bare name is an earlier constant of the file."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return known[node.id]
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        out: list = []
        for element in node.elts:
            if isinstance(element, ast.Starred):
                out.extend(_resolve(element.value, known))
            else:
                out.append(_resolve(element, known))
        return out
    if isinstance(node, ast.Dict):
        return {_resolve(key, known): _resolve(value, known) for key, value in zip(node.keys, node.values)}
    if isinstance(node, ast.Call) and node.args:          # frozenset({...}) and the like
        return _resolve(node.args[0], known)
    if isinstance(node, ast.Subscript):                   # Literal["a", "b"]
        return _resolve(node.slice, known)
    raise ValueError(ast.dump(node)[:80])


def _constants(path: str, inside: str | None = None) -> dict:
    """The constants a backend file assigns at module level, or in the body of the class ``inside``."""
    tree = ast.parse((BACKEND / path).read_text(encoding="utf-8"))
    body = tree.body
    if inside:
        body = next(node for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.name == inside).body
    known: dict = {}
    for node in body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        try:
            resolved = _resolve(value, known)
        except (ValueError, KeyError):
            continue
        if isinstance(target, ast.Name):
            known[target.id] = resolved
        elif isinstance(target, ast.Tuple) and isinstance(resolved, list) and len(resolved) == len(target.elts):
            known.update({name.id: item for name, item in zip(target.elts, resolved) if isinstance(name, ast.Name)})
    return known


def _keys(path: str, name: str) -> list[str]:
    """The keys of a module-level ``name = {"key": ...}`` in a backend file, whatever its values are."""
    for node in ast.parse((BACKEND / path).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            return [key.value for key in node.value.keys]
    raise AssertionError(f"{path} has no {name}")


def _pattern(path: str, parameter: str) -> list[str]:
    """The alternatives of ``<parameter>: ... pattern="^(a|b)$"`` in a backend file."""
    source = (BACKEND / path).read_text(encoding="utf-8")
    found = re.search(rf'\b{parameter}: [^\n]*pattern="\^\(([a-z_|]+)\)\$"', source)
    assert found, f"{path}: no pattern for {parameter}"
    return found.group(1).split("|")


def _literal(path: str, parameter: str) -> list[str]:
    """The values of ``<parameter>: Literal["a", "b"]`` in a backend file."""
    source = (BACKEND / path).read_text(encoding="utf-8")
    found = re.search(rf"\b{parameter}: Literal\[([^\]]+)\]", source)
    assert found, f"{path}: no Literal for {parameter}"
    return [ast.literal_eval(part.strip()) for part in found.group(1).split(",")]


BACKENDS_OWN = {
    "run status": (parameters.RUN_STATUSES, lambda: _constants("models/postgres.py", "LaunchStatus").values()),
    "test status": (parameters.TEST_STATUSES, lambda: _constants("models/postgres.py", "TestStatus").values()),
    "failure category": (
        parameters.FAILURE_CATEGORIES, lambda: _constants("models/postgres.py", "FailureCategory").values()),
    "quarantine status": (
        parameters.QUARANTINE_STATUSES, lambda: _constants("models/postgres.py", "FlakyQuarantineStatus").values()),
    "search entity types": (
        parameters.SEARCH_ENTITY_TYPES, lambda: _constants("services/global_search_service.py")["ALL_ENTITY_TYPES"]),
    "defect target": (parameters.DEFECT_TARGETS, lambda: _pattern("models/schemas.py", "target")),
    "share layout": (parameters.SHARE_LAYOUTS, lambda: _pattern("routers/reports.py", "layout")),
    "summary mode": (parameters.SUMMARY_MODES, lambda: _constants("routers/run_intelligence.py")["SummaryMode"]),
    "workflow type": (parameters.WORKFLOW_TYPES, lambda: _pattern("routers/agents.py", "workflow_type")),
    "activity categories": (
        parameters.ACTIVITY_CATEGORIES, lambda: _constants("services/activity/events.py")["ACTIVITY_CATEGORIES"]),
    "case status": (
        parameters.CASE_STATUSES, lambda: _constants("models/postgres.py", "TestCaseLifecycleState").values()),
    "case priority": (
        parameters.CASE_PRIORITIES, lambda: _constants("core/test_library_vocab.py")["CASE_PRIORITIES"]),
    "case automation": (
        parameters.CASE_AUTOMATION, lambda: _constants("core/test_library_vocab.py")["CASE_AUTOMATION_FILTERS"]),
    "plan status": (
        parameters.PLAN_STATUSES, lambda: _constants("models/schemas.py", "TestPlanUpdate")["PLAN_STATUSES"]),
    "plan result": (
        parameters.PLAN_RESULTS, lambda: _constants("services/test_plan_run_vocab.py")["RESULT_STATUSES"]),
    "plan item status": (
        parameters.PLAN_ITEM_STATUSES, lambda: _constants("services/test_plan_run_vocab.py")["ITEM_STATUSES"]),
    "fix outcome": (parameters.FIX_OUTCOMES, lambda: _constants("services/feedback_service.py")["FIX_OUTCOMES"]),
    "agent action view": (
        parameters.AGENT_ACTION_VIEWS, lambda: _constants("services/agent_action_types.py")["QUEUE_VIEWS"]),
    "agent mode": (parameters.AGENT_MODES, lambda: _literal("routers/agent_invoke.py", "mode")),
    "transition events": (
        parameters.TRANSITION_EVENTS, lambda: _constants("models/schemas.py")["TRANSITION_EVENT_VALUES"]),
    "saved view pages": (parameters.SAVED_VIEW_PAGES, lambda: _constants("models/schemas.py")["SAVED_VIEW_PAGES"]),
    "chart metrics": (analytics.CHART_METRICS, lambda: _keys("services/chart_data_service.py", "METRICS")),
    "chart dimensions": (
        analytics.CHART_DIMENSIONS, lambda: _keys("services/chart_data_service.py", "DIMENSIONS")),
    "chart facets": (
        analytics.CHART_FACETS, lambda: _constants("services/chart_data_service.py")["FACET_DIMENSIONS"]),
}


@pytest.mark.parametrize("name", sorted(BACKENDS_OWN))
def test_the_values_are_the_backends_own(name):
    ours, theirs = BACKENDS_OWN[name]
    assert sorted(ours) == sorted(theirs())


def test_every_published_set_is_held_against_the_backend():
    held = {id(ours) for ours, _ in BACKENDS_OWN.values()} | {id(parameters.DEFECT_STATUSES)}
    for tool, fixed in FIXED.items():
        for parameter, values in fixed.items():
            assert id(values) in held, f"{tool}.{parameter}: nothing compares its values with the backend's"


def test_the_defect_statuses_are_the_ones_the_route_answers():
    # The route also answers CLOSED, for rows from before the status was renamed; it is not offered.
    route = _constants("routers/analytics.py")["_DEFECT_STATUS_FILTERS"]
    assert set(parameters.DEFECT_STATUSES) == set(route) - {"CLOSED"}


def test_the_priority_aliases_are_the_backends_own():
    assert parameters.CASE_PRIORITY_ALIASES == _constants("core/test_library_vocab.py")["PRIORITY_ALIASES"]


# ── Any letter case in, the API's case out ───────────────────────────────────


@pytest.fixture
def backend(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        # The two routes that answer a bare list; every other one here answers a page.
        bare_list = request.url.path in {"/api/v1/quarantine", "/api/v1/saved-views"}
        return httpx.Response(200, json=[] if bare_list else {"items": [], "total": 0, "pages": 1})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://backend")
    monkeypatch.setattr(client, "_client", http)
    monkeypatch.setattr(client, "_request_access_token", lambda: "caller-token")
    monkeypatch.setattr(client.settings, "api_url", "http://backend")
    return seen


def _call(name: str, arguments: dict):
    from mcp import Client

    async def ask():
        async with Client(server.mcp) as session:
            return await session.call_tool(name, arguments)

    return asyncio.run(ask())


@pytest.mark.parametrize(
    ("tool", "arguments", "parameter", "sent"),
    [
        ("list_test_runs", {"project_id": PROJECT, "status": "failed"}, "status", "FAILED"),
        ("list_test_runs", {"project_id": PROJECT, "status": " In_Progress "}, "status", "IN_PROGRESS"),
        ("list_test_cases", {"run_id": RUN, "status": "Broken"}, "status", "BROKEN"),
        ("get_defects", {"project_id": PROJECT, "resolution_status": "active"}, "resolution_status", "ACTIVE"),
        ("list_quarantine_requests", {"project_id": PROJECT, "status": "re_quarantined"}, "status_filter", "RE_QUARANTINED"),
        ("get_run_summary", {"run_id": RUN, "mode": "Developer"}, "mode", "developer"),
        ("get_pipeline_status", {"run_id": RUN, "workflow_type": "OFFLINE"}, "workflow_type", "offline"),
        ("global_search", {"query": "x", "entity_types": ["Test_Case", "DEFECT"]}, "entity_types", "test_case,defect"),
        ("global_search", {"query": "x", "entity_types": "test_run, release"}, "entity_types", "test_run,release"),
        ("list_saved_views", {"page": "Dashboard"}, "page", "dashboard"),
        ("list_test_plans", {"project_id": PROJECT, "status": "IN_PROGRESS"}, "status", "in_progress"),
        ("list_managed_test_cases", {"project_id": PROJECT, "automation": "Automated"}, "automation", "automated"),
    ],
)
def test_a_value_in_any_letter_case_reaches_the_api_in_the_apis_case(backend, tool, arguments, parameter, sent):
    result = _call(tool, arguments)

    assert not result.is_error, result.content[0].text
    assert backend, "the tool sent its request"
    assert backend[-1].url.params[parameter] == sent


def test_a_list_of_values_is_normalised_item_by_item(backend):
    result = _call("list_managed_test_cases", {"project_id": PROJECT, "status": ["DRAFT", "Approved"], "priority": ["HIGH"]})

    assert not result.is_error, result.content[0].text
    params = backend[-1].url.params
    assert params.get_list("status") == ["draft", "approved"] and params.get_list("priority") == ["high"]


@pytest.mark.parametrize(
    ("tool", "arguments", "allowed"),
    [
        ("list_test_runs", {"project_id": PROJECT, "status": "RED"}, parameters.RUN_STATUSES),
        ("list_test_plans", {"project_id": PROJECT, "status": "started"}, parameters.PLAN_STATUSES),
        ("record_fix_outcome", {"project_id": PROJECT, "fingerprint": "f", "outcome": "merged"}, parameters.FIX_OUTCOMES),
    ],
)
def test_a_value_outside_the_set_is_refused_with_the_allowed_values_and_nothing_is_sent(backend, tool, arguments, allowed):
    result = _call(tool, arguments)

    text = result.content[0].text
    assert result.is_error is True
    for value in allowed:
        assert f"'{value}'" in text, text
    assert backend == [], "a value the API would refuse is not sent to it"


def test_the_direct_call_path_normalises_too():
    """The tool functions are also called without the SDK (tests, the prompts): ``canonical`` is the one rule."""
    assert parameters.canonical(" failed ", parameters.RUN_STATUSES) == "FAILED"
    assert parameters.canonical("IN_PROGRESS", parameters.PLAN_STATUSES) == "in_progress"
    assert parameters.canonical(["Draft", "ACTIVE"], parameters.CASE_STATUSES) == ["draft", "active"]
    # A value outside the set is left as it is: the schema, or the API, refuses it with its own message.
    assert parameters.canonical("nonsense", parameters.RUN_STATUSES) == "nonsense"
    assert parameters.canonical(None, parameters.RUN_STATUSES) is None
    assert parameters.canonical(3, parameters.RUN_STATUSES) == 3


def test_no_tool_parameter_is_a_plain_literal():
    """A plain ``Literal[...]`` in a tool signature would refuse ``failed`` for ``FAILED``."""
    checked = 0
    for path in sorted((MCP_DIR / "tools").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.AsyncFunctionDef) or node.name not in TOOL_HINTS:
                continue
            for argument in node.args.args + node.args.kwonlyargs:
                checked += 1
                annotation = ast.unparse(argument.annotation) if argument.annotation else ""
                assert "Literal" not in annotation, (
                    f"{path.name}: {node.name}.{argument.arg} is a plain Literal. Use a type from parameters.py, "
                    "which accepts any letter case."
                )
    assert checked > 250
    assert "BeforeValidator" in inspect.getsource(parameters.choice)


# ── The wiring: every tool registers through the one place that reads the docstring ──


def _marked_server():
    from mcp.server.mcpserver import MCPServer

    import untrusted

    plain = MCPServer("t")
    marked = untrusted.MarkedTools(plain)
    marked.describe_parameters_with(parameters.described)
    return plain, marked


def test_registration_refuses_a_tool_with_an_undescribed_parameter():
    _, marked = _marked_server()

    with pytest.raises(parameters.UndescribedParameter, match="mode"):
        @marked.tool()
        async def bare(run_id: str, mode: str = "x") -> str:
            """Does something.

            Args:
                run_id: The run to read.
            """
            return ""


def test_registration_publishes_the_lines_as_descriptions_and_keeps_the_function_callable():
    plain, marked = _marked_server()

    @marked.tool()
    async def read_run(run_id: str, status: parameters.RunStatus | None = None) -> str:
        """Reads a run.

        Args:
            run_id: The run to read.
            status: Only results with this status.
        """
        return f"{run_id}:{status}"

    tool = asyncio.run(plain.list_tools())[0]
    properties = tool.input_schema["properties"]
    assert tool.description == "Reads a run."
    assert properties["run_id"] == {"description": "The run to read.", "type": "string"}
    assert properties["status"]["description"] == "Only results with this status."
    assert _values(properties["status"]) == list(parameters.RUN_STATUSES)
    # The module keeps the undecorated function, which the unit tests and the prompts call directly.
    assert asyncio.run(read_run("r1", "FAILED")) == "r1:FAILED"
    result = asyncio.run(plain.call_tool("read_run", {"run_id": "r1", "status": "failed"}))
    assert result.content[0].text.startswith("r1:FAILED"), "the marked result, with the value in the API's letter case"


def test_the_real_server_registers_through_it():
    source = (MCP_DIR / "server.py").read_text(encoding="utf-8")
    assert "marked_tools.describe_parameters_with(describe_parameters)" in source
    assert "from parameters import described as describe_parameters" in source
