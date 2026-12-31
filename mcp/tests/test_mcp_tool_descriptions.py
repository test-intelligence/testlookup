"""No tool is described in one short line (issue 989).

Before: nine tools were described in under 130 characters ("Get root-cause
findings from deep investigation."), and once each parameter's text moved from
the tool's description to the parameter (the same issue), sixteen were. A line
that short does not say what comes back, when this tool is the one to call and
not the one next to it, or where the id it takes comes from, so an assistant
picks by the name alone.

Now each of those sixteen has three paragraphs: what it returns; when to use
it, naming its neighbours; where each id comes from. This file holds, for the
real server's tool list:

* no tool's description is under 130 characters;
* the sixteen have the three parts, name every id parameter they take, and
  name only tools that exist and that a session with this tool also has (its
  own toolset or ``core``);
* no description anywhere names a tool that does not exist;
* where a description names the fields of an answer, the backend returns them.
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

import pytest

MCP_DIR = Path(__file__).resolve().parents[1]
BACKEND = MCP_DIR.parent / "backend" / "app"
sys.path.insert(0, str(MCP_DIR))

import server  # noqa: E402
import toolsets  # noqa: E402
from tools import pr_drafts  # noqa: E402

#: The length the issue measured: under it a description is a name written out.
SHORTEST = 130

#: The tools that were under it, each rewritten in three parts.
THREE_PART = (
    "create_project",
    "get_activity_event",
    "get_agent",
    "get_agent_invocation",
    "get_deep_findings",
    "get_pipeline_status",
    "get_pr_draft_status",
    "get_project",
    "get_project_llm_usage",
    "get_run_details",
    "get_run_summary",
    "list_defects",
    "list_investigations",
    "list_release_gate_policies",
    "list_test_runs",
    "refresh_intelligence",
)

#: A name in backticks that reads as a tool's: a verb the catalogue uses, then words.
_VERBS = sorted({name.split("_", 1)[0] for tools in toolsets.TOOLSETS.values() for name in tools if "_" in name})
_TOOL_LIKE = re.compile(r"`((?:" + "|".join(_VERBS) + r")_[a-z_]+)`")
#: Words in backticks that start with such a verb and are not tools: a field of the quarantine policy.
_NOT_TOOLS = {"promote_after_passes"}


def _listed() -> dict:
    return {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}


@pytest.fixture(scope="module")
def listed() -> dict:
    return _listed()


def _paragraphs(description: str) -> list[str]:
    return [" ".join(part.split()) for part in re.split(r"\n\s*\n", description.strip()) if part.strip()]


def _tools_named(text: str, known: set[str]) -> set[str]:
    return {name for name in re.findall(r"`([a-z_]+)`", text) if name in known}


def test_the_whole_catalogue_is_walked(listed):
    assert set(listed) == {name for tools in toolsets.TOOLSETS.values() for name in tools}


def test_no_tool_is_described_in_under_130_characters(listed):
    short = {name: len(tool.description or "") for name, tool in listed.items() if len(tool.description or "") < SHORTEST}
    assert short == {}


@pytest.mark.parametrize("name", THREE_PART)
def test_the_description_says_what_comes_back_when_to_use_it_and_where_its_ids_come_from(listed, name):
    tool = listed[name]
    parts = _paragraphs(tool.description)
    assert len(parts) == 3, parts
    returns, when, ids = parts
    known = set(listed)

    # 1. What comes back: a statement, not an instruction, and longer than the old one-liner.
    assert not returns.startswith(("Use ", "Get ", "List ", "Read ", "Check ", "Return ")), returns
    assert len(returns) >= SHORTEST

    # 2. When to use it, and which neighbour answers the next question.
    assert when.startswith("Use it "), when
    neighbours = _tools_named(when, known) - {name}
    assert neighbours, f"{name}: the second paragraph names no other tool"

    # 3. Where each id comes from: every id parameter by name, with the tool that returns it.
    id_parameters = [parameter for parameter in tool.input_schema.get("properties", {}) if parameter.endswith("_id")]
    for parameter in id_parameters:
        assert f"`{parameter}`" in ids, f"{name}: the third paragraph does not name `{parameter}`"
    if id_parameters:
        assert _tools_named(ids, known) - {name}, f"{name}: the third paragraph names no tool an id comes from"
    else:
        assert ids.startswith("It takes no id."), ids

    # Every tool it points to is one a session that has this tool also has.
    own = toolsets.toolset_of(name)
    for other in _tools_named(tool.description, known) - {name}:
        assert toolsets.toolset_of(other) in {own, toolsets.CORE}, (
            f"{name} ({own}) points to {other} ({toolsets.toolset_of(other)}), which its session may not have"
        )


def test_the_sixteen_are_the_tools_that_were_short_and_each_is_in_a_toolset():
    assert len(THREE_PART) == len(set(THREE_PART)) == 16
    for name in THREE_PART:
        assert toolsets.toolset_of(name)


def test_no_description_names_a_tool_that_does_not_exist(listed):
    known = set(listed)
    unknown = {
        f"{name}: `{word}`"
        for name, tool in listed.items()
        for word in _TOOL_LIKE.findall(tool.description or "")
        if word not in known and word not in _NOT_TOOLS and word not in tool.input_schema.get("properties", {})
    }
    assert unknown == set()
    for old in toolsets.RENAMED:
        assert all(f"`{old}`" not in (tool.description or "") for tool in listed.values()), old


def test_a_parameters_description_names_only_tools_that_exist(listed):
    known = set(listed)
    for name, tool in listed.items():
        for parameter, schema in tool.input_schema.get("properties", {}).items():
            for word in _TOOL_LIKE.findall(schema.get("description") or ""):
                assert word in known or word in tool.input_schema["properties"], f"{name}.{parameter}: `{word}`"


# ── Where a description names the fields of an answer, the backend returns them ──


def _fields(text: str, known: set[str]) -> set[str]:
    """The words in backticks that are neither tools nor braces: the fields the text promises."""
    return {word for word in re.findall(r"`([a-z_]+)`", text) if word not in known}


def test_list_investigations_names_fields_the_api_returns(listed):
    source = (BACKEND / "services" / "agent_investigation_service.py").read_text(encoding="utf-8")
    body = source.split("def serialize_investigation_summary(", 1)[1].split("\ndef ", 1)[0]
    returned = set(re.findall(r'^\s+"([a-z_]+)":', body, re.MULTILINE))
    assert {"id", "run_id", "status", "primary_cause", "confidence"} <= returned

    promised = _fields(_paragraphs(listed["list_investigations"].description)[0], set(listed))
    assert promised and promised <= returned, promised - returned


def test_get_pr_draft_status_names_fields_the_tool_returns(listed):
    promised = _fields(_paragraphs(listed["get_pr_draft_status"].description)[0], set(listed))
    assert {"snapshot_id", "revision", "state", "draft_count"} <= promised
    assert promised <= set(pr_drafts._PROGRESS), promised - set(pr_drafts._PROGRESS)


def test_get_activity_event_promises_the_diff_only_the_single_event_route_adds(listed):
    source = (BACKEND / "services" / "activity" / "query.py").read_text(encoding="utf-8")
    one_event = source.split("async def get_event(", 1)[1].split("\ndef ", 1)[0].split("\nasync def ", 1)[0]
    assert 'payload["diff"]' in one_event
    assert source.count('"diff"') == 1, "the list rows carry a diff too: the description says they do not"
    assert "`diff`" in listed["get_activity_event"].description


def test_get_pipeline_status_names_the_status_the_api_gives_a_run_with_no_pipeline(listed):
    source = (BACKEND / "routers" / "agents.py").read_text(encoding="utf-8")
    assert '"status": "never_run"' in source
    assert "`never_run`" in listed["get_pipeline_status"].description


def test_create_project_states_the_role_and_the_refusal_the_api_has(listed):
    source = (BACKEND / "routers" / "projects.py").read_text(encoding="utf-8")
    route = source.split("async def create_project(", 1)
    assert "require_role(UserRole.QA_LEAD)" in route[0][-400:]
    assert "status_code=409" in route[1][:900]
    description = listed["create_project"].description
    assert "QA lead" in description and "slug that another project already has" in description
