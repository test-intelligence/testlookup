"""Named toolsets: one setting chooses which tools a session is given (issue 989).

Before: every session was given every tool, 91 of them, before the first
question. Now ``TESTLOOKUP_MCP_TOOLSETS`` names the sets to offer (``core``,
``triage``, ``test-management``, ``admin``, or ``all``), and unset it offers
``core``: 24 read tools.

That is a breaking default, so the tests here hold the two halves together:

* the partition (every tool in exactly one set, ``core`` at most 25 tools and
  every one of them read-only);
* the way out (a call to a tool that exists but is not offered says which
  setting offers it, the server instructions list the sets, ``whoami`` lists
  the ones that are off), with read-only mode and the list of switched-off
  tools still working beside it.

The default is tested on a server started in its own process with no
``TESTLOOKUP_`` variable set; ``conftest.py`` gives every other test in this
folder a server with all four sets.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import os
import re
import subprocess
import sys
from functools import cache
from pathlib import Path

import pytest

MCP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MCP_DIR))

import parameters  # noqa: E402
import server  # noqa: E402
import toolsets  # noqa: E402
import untrusted  # noqa: E402
from tool_annotations import TOOL_HINTS  # noqa: E402

EVERY_TOOL = [tool for tools in toolsets.TOOLSETS.values() for tool in tools]

# ── The partition ────────────────────────────────────────────────────────────


def test_every_tool_is_in_exactly_one_toolset():
    assert sorted(EVERY_TOOL) == sorted(set(EVERY_TOOL)), "a tool is in two sets"
    assert set(EVERY_TOOL) == set(TOOL_HINTS), "TOOLSETS and the table of tool hints name different tools"
    assert set(EVERY_TOOL) == {tool.name for tool in asyncio.run(server.mcp.list_tools())}


def test_the_core_set_is_25_tools_or_fewer_and_is_the_default():
    assert len(toolsets.TOOLSETS[toolsets.CORE]) <= toolsets.CORE_LIMIT == 25
    assert toolsets.DEFAULT == toolsets.CORE
    assert toolsets.read("") == (("core",), ())
    assert server.settings.__class__.model_fields["mcp_toolsets"].default == ""


def test_every_core_tool_only_reads():
    """The default set is what a session gets without anybody choosing: nothing in it changes TestLookup."""
    for tool in toolsets.TOOLSETS[toolsets.CORE]:
        assert TOOL_HINTS[tool].annotations().read_only_hint is True, tool


def test_core_answers_the_questions_the_guides_ask():
    core = set(toolsets.TOOLSETS[toolsets.CORE])
    needs = {
        "who am I": {"whoami"},
        "health": {"health_check"},
        "projects": {"list_projects", "get_project"},
        "releases": {"list_releases"},
        "runs": {"list_test_runs", "get_run_details"},
        "a run's tests and one test": {"list_test_cases", "get_test_case"},
        "failures and clusters": {"get_run_intelligence", "get_failure_clusters", "get_top_failing_tests"},
        "flaky tests": {"get_flaky_tests"},
        "trends and metrics": {"get_test_trends", "get_dashboard_metrics", "get_chart_data"},
        "search and fetch": {"global_search", "search", "fetch"},
        "release readiness": {"check_release_readiness", "check_run_release_readiness"},
    }
    for question, tools in needs.items():
        assert tools <= core, f"{question}: {sorted(tools - core)} not in core"


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (lambda tools: [*tools, "brand_new_tool"], "In no set (add each to one): ['brand_new_tool']"),
        (lambda tools: [tool for tool in tools if tool != "whoami"], "not a tool of this server (remove it): ['whoami']"),
    ],
)
def test_a_tool_outside_the_partition_stops_the_server_from_starting(change, said):
    toolsets.check(EVERY_TOOL)
    with pytest.raises(toolsets.NoToolset) as refusal:
        toolsets.check(change(EVERY_TOOL))
    assert said in str(refusal.value)


def test_a_tool_in_two_sets_or_a_core_over_the_limit_stops_the_server(monkeypatch):
    real = dict(toolsets.TOOLSETS)
    monkeypatch.setattr(toolsets, "TOOLSETS", {**real, toolsets.ADMIN: (*real[toolsets.ADMIN], "whoami")})
    with pytest.raises(toolsets.NoToolset, match=r"In more than one set: \['whoami'\]"):
        toolsets.check(EVERY_TOOL)

    extra = [f"extra_{number}" for number in range(toolsets.CORE_LIMIT)]
    monkeypatch.setattr(toolsets, "TOOLSETS", {**real, toolsets.CORE: (*real[toolsets.CORE], *extra)})
    with pytest.raises(toolsets.NoToolset, match="holds 49 tools; it is the default and holds at most 25"):
        toolsets.check([*EVERY_TOOL, *extra])


def test_the_server_checks_the_partition_at_start_up():
    source = (MCP_DIR / "server.py").read_text(encoding="utf-8")
    assert "toolsets.check([*marked_tools.registered, *marked_tools.skipped, *marked_tools.not_offered])" in source
    assert "marked_tools.offer_only(toolsets.offered(LOADED_TOOLSETS))" in source
    assert "WayOut(LOADED_TOOLSETS, disabled=disabled_tools(), registered=marked_tools.registered)" in source


# ── Reading the setting ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "loaded", "unknown"),
    [
        ("", ("core",), ()),
        ("core", ("core",), ()),
        ("core,triage", ("core", "triage"), ()),
        (" Triage , CORE ", ("core", "triage"), ()),
        # ``core`` is always loaded: the other sets act on ids only its tools return.
        ("triage", ("core", "triage"), ()),
        ("test_management", ("core", "test-management"), ()),
        ("all", ("core", "triage", "test-management", "admin"), ()),
        ("core,ALL", ("core", "triage", "test-management", "admin"), ()),
        ("core,writes", ("core",), ("writes",)),
        ("everything", ("core",), ("everything",)),
    ],
)
def test_the_setting_is_read_in_any_letter_case_and_an_unknown_name_is_reported(raw, loaded, unknown):
    assert toolsets.read(raw) == (loaded, unknown)


def test_the_setting_that_adds_a_set_keeps_what_is_loaded():
    assert toolsets.setting_for(("core",), "triage") == "TESTLOOKUP_MCP_TOOLSETS=core,triage"
    assert toolsets.setting_for(("core", "admin"), "triage") == "TESTLOOKUP_MCP_TOOLSETS=core,triage,admin"


# ── Registration ─────────────────────────────────────────────────────────────


def _marked(offered):
    from mcp.server.mcpserver import MCPServer

    plain = MCPServer("t")
    marked = untrusted.MarkedTools(plain)
    marked.describe_parameters_with(parameters.described)
    marked.offer_only(offered)
    return plain, marked


def test_a_tool_outside_the_offered_sets_is_not_registered():
    plain, marked = _marked({"kept"})

    @marked.tool()
    async def kept() -> str:
        """Stays."""
        return "kept"

    @marked.tool()
    async def left_out() -> str:
        """Goes."""
        return "left out"

    assert [tool.name for tool in asyncio.run(plain.list_tools())] == ["kept"]
    assert marked.registered == ["kept"] and marked.not_offered == ["left_out"]
    assert asyncio.run(left_out()) == "left out", "the module still has its function"


def test_a_tool_that_is_left_out_is_still_checked():
    """A mistake in a tool of a set that is not loaded must not wait for somebody to load that set."""
    _, marked = _marked({"kept"})

    with pytest.raises(parameters.UndescribedParameter, match="run_id"):
        @marked.tool()
        async def left_out(run_id: str) -> str:
            """Has a parameter and says nothing about it."""
            return run_id


# ── The way out, as text ─────────────────────────────────────────────────────


def test_a_tool_of_a_set_that_is_not_loaded_is_answered_with_the_setting_that_loads_it():
    text = toolsets.way_out("propose_quarantine", ("core",))

    assert "`propose_quarantine` exists" in text and "`triage` toolset" in text
    assert "TESTLOOKUP_MCP_TOOLSETS=core,triage" in text and "TESTLOOKUP_MCP_TOOLSETS=all" in text
    assert "Loaded now: core" in text and "Nothing was sent to TestLookup" in text and "`whoami`" in text


def test_a_tool_that_is_switched_off_is_answered_with_the_list_that_names_it():
    text = toolsets.way_out("search", ("core",), disabled={"search"})

    assert "`search` is switched off" in text and "TESTLOOKUP_MCP_DISABLED_TOOLS" in text
    assert "TESTLOOKUP_MCP_TOOLSETS" not in text, "its set is loaded; changing the sets would not bring it back"


def test_a_tool_that_is_off_twice_is_told_both():
    text = toolsets.way_out("login", ("core",), disabled={"login"})

    assert "TESTLOOKUP_MCP_TOOLSETS=core,admin" in text
    assert "also named in TESTLOOKUP_MCP_DISABLED_TOOLS" in text


def test_an_offered_tool_and_an_unknown_name_get_no_way_out():
    assert toolsets.way_out("list_projects", ("core",)) is None
    assert toolsets.way_out("no_such_tool", ("core",)) is None


# ── The instructions ─────────────────────────────────────────────────────────

#: Every value the setting can come to: ``core``, with any of the other three.
OTHERS = [name for name in toolsets.TOOLSETS if name != toolsets.CORE]
COMBINATIONS = [
    (toolsets.CORE, *combination)
    for size in range(len(OTHERS) + 1)
    for combination in itertools.combinations(OTHERS, size)
]


@pytest.mark.parametrize("loaded", COMBINATIONS, ids=",".join)
def test_the_instructions_name_only_tools_that_are_listed(loaded):
    """Instructions that told the assistant to call a tool it was not given would be the dead end again."""
    text = server.instructions_for(loaded)
    named = {word for word in re.findall(r"`([a-z_]+)`", text) if word in TOOL_HINTS}

    assert named, "the instructions name tools"
    assert named <= toolsets.offered(loaded), sorted(named - toolsets.offered(loaded))


def test_the_instructions_list_the_sets_and_how_to_load_another():
    text = server.instructions_for(("core",))

    for name, tools in toolsets.TOOLSETS.items():
        state = "loaded" if name == "core" else "not loaded"
        assert f"- `{name}` ({state}, {len(tools)} tools): {toolsets.SUMMARIES[name]}." in text
    assert "Loaded now: core." in text
    assert "TESTLOOKUP_MCP_TOOLSETS=core,triage" in text and "TESTLOOKUP_MCP_TOOLSETS=all" in text
    assert "`whoami` shows what is loaded and what is switched off" in text


def test_with_every_set_loaded_the_instructions_do_not_tell_anyone_to_change_the_setting():
    text = server.instructions_for(tuple(toolsets.TOOLSETS))

    assert "Loaded now: core, triage, test-management, admin." in text
    assert "not loaded" not in text and "TESTLOOKUP_MCP_TOOLSETS=" not in text


def test_the_core_instructions_do_not_describe_writes_it_does_not_offer():
    assert "needs_approval" not in server.instructions_for(("core",))
    assert "needs_approval" in server.instructions_for(("core", "triage"))


def test_the_paragraph_four_tools_repeated_is_said_once_in_the_instructions():
    """Four analytics tools each carried the same 480 characters on why their numbers are project-wide."""
    tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
    four = ("get_flaky_tests", "get_failure_categories", "get_top_failing_tests", "get_coverage_report")

    assert server.mcp.instructions.count("will legitimately differ") == 1
    for name in four:
        description = " ".join(tools[name].description.split())
        assert "legitimately differ" not in description
        # What stays is one sentence: the scope, and the tool that can be narrowed.
        assert "Scope: the whole project." in description and "`get_chart_data`" in description
        assert '"Analytics scope" in the server instructions' in description


# ── The default, on a server of its own ──────────────────────────────────────

_SESSION = """
import asyncio, json, logging, sys
sys.path.insert(0, sys.argv[1])

class Warnings(logging.Handler):
    said = []
    def emit(self, record):
        self.said.append(record.getMessage())

logging.getLogger("testlookup.mcp").addHandler(Warnings(level=logging.WARNING))
import server
from mcp import Client

async def main():
    async with Client(server.mcp) as session:
        out = {"tools": [tool.name for tool in (await session.list_tools()).tools],
               "instructions": server.mcp.instructions, "calls": {}, "warnings": Warnings.said}
        for name, arguments in json.loads(sys.argv[2]):
            result = await session.call_tool(name, arguments)
            out["calls"][name] = {
                "is_error": bool(result.is_error),
                "text": "\\n".join(block.text for block in result.content if block.type == "text"),
            }
    print("RESULT" + json.dumps(out))

asyncio.run(main())
"""
#: An address nothing listens on: a tool that did send a request would say that nothing answered.
NOWHERE = "http://127.0.0.1:9"
PROJECT = "11111111-1111-4111-8111-111111111111"
CALLS = (
    ("propose_quarantine", {"project_id": PROJECT, "fingerprint": "f", "reason": "flaky"}),
    ("create_defect", {"project_id": PROJECT, "fingerprint": "f"}),
    ("invoke_agent", {}),
    ("search", {"query": "checkout"}),
    ("login", {"username": "u", "password": "p"}),
    ("no_such_tool", {}),
    ("whoami", {}),
)


@cache
def _started(**settings: str) -> dict:
    """A server started in its own process with only these ``TESTLOOKUP_`` variables, asked ``CALLS``."""
    inherited = {name: value for name, value in os.environ.items() if not name.startswith("TESTLOOKUP_")}
    environment = inherited | {"TESTLOOKUP_API_URL": NOWHERE} | {f"TESTLOOKUP_{name}": value for name, value in settings.items()}
    done = subprocess.run(
        [sys.executable, "-B", "-c", _SESSION, str(MCP_DIR), json.dumps(CALLS)],
        capture_output=True, text=True, timeout=120, env=environment, cwd=str(MCP_DIR.parent),
    )
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.split("RESULT", 1)[1])


def test_with_nothing_set_the_server_offers_the_core_set():
    default = _started()

    assert sorted(default["tools"]) == sorted(toolsets.TOOLSETS[toolsets.CORE])
    assert len(default["tools"]) <= 25
    assert "Loaded now: core." in default["instructions"]
    assert default["warnings"] == []


def test_by_default_a_call_to_a_tool_of_another_set_says_how_to_get_it():
    call = _started()["calls"]["propose_quarantine"]

    assert call["is_error"] is True
    assert "`triage` toolset" in call["text"] and "TESTLOOKUP_MCP_TOOLSETS=core,triage" in call["text"]
    assert "TESTLOOKUP_MCP_TOOLSETS=all" in call["text"] and "Nothing was sent to TestLookup" in call["text"]
    assert "Unknown tool" not in call["text"]


def test_by_default_the_old_name_of_a_renamed_tool_says_both_the_new_name_and_its_set():
    call = _started()["calls"]["create_defect"]

    assert call["is_error"] is True
    assert "`create_defect` was renamed `preview_defect`" in call["text"]
    assert "TESTLOOKUP_MCP_TOOLSETS=core,triage" in call["text"]


def test_a_name_that_is_no_tool_at_all_keeps_the_plain_answer():
    call = _started()["calls"]["no_such_tool"]

    assert call["is_error"] is True and call["text"] == "Unknown tool: no_such_tool"


def test_by_default_whoami_lists_the_sets_that_are_off_and_the_setting_for_each():
    call = _started()["calls"]["whoami"]

    assert call["is_error"] is False
    assert "**Toolsets loaded:** `core` (24 tools)" in call["text"]
    for name in ("triage", "test-management", "admin"):
        assert f"To load it: TESTLOOKUP_MCP_TOOLSETS=core,{name}" in call["text"]
    assert "TESTLOOKUP_MCP_TOOLSETS=all loads every tool" in call["text"]


def test_two_sets_load_two_sets_and_point_at_the_third():
    two = _started(MCP_TOOLSETS="Core, Triage")

    assert sorted(two["tools"]) == sorted(toolsets.offered(("core", "triage")))
    assert not two["calls"]["propose_quarantine"]["text"].startswith("`propose_quarantine` exists"), "it is loaded now"
    assert "TESTLOOKUP_MCP_TOOLSETS=core,triage,admin" in two["calls"]["invoke_agent"]["text"]


def test_all_loads_every_tool():
    everything = _started(MCP_TOOLSETS="all")

    assert sorted(everything["tools"]) == sorted(TOOL_HINTS)
    assert "**Toolsets not loaded:** none" in everything["calls"]["whoami"]["text"]


def test_a_name_that_is_no_toolset_is_reported_and_the_default_is_served():
    wrong = _started(MCP_TOOLSETS="everything")

    assert sorted(wrong["tools"]) == sorted(toolsets.TOOLSETS[toolsets.CORE])
    assert wrong["warnings"] == [
        "TESTLOOKUP_MCP_TOOLSETS names no such toolset: everything. The toolsets are core, triage, "
        "test-management, admin, or all. Loaded: core"
    ]


# ── Beside read-only mode and the list of switched-off tools ─────────────────


def test_read_only_mode_still_refuses_a_write_of_a_loaded_set_before_it_is_sent():
    """The three settings are independent: the set is loaded and listed, and the write is refused."""
    read_only = _started(MCP_TOOLSETS="core,triage", MCP_READ_ONLY="true")
    call = read_only["calls"]["propose_quarantine"]

    assert "propose_quarantine" in read_only["tools"], "read-only mode does not hide a tool"
    assert json.loads(call["text"])["code"] == "read_only" and "read-only" in call["text"]
    assert "127.0.0.1:9" not in call["text"], "nothing was sent: an attempt would say that nothing answered there"
    assert "**Read-only mode:** on." in read_only["calls"]["whoami"]["text"]


def test_the_extensions_list_of_switched_off_tools_still_works_with_the_default_set():
    """The Claude Desktop extension starts the server with exactly this list and no toolsets setting."""
    extension = _started(MCP_DISABLED_TOOLS="login,search,fetch")

    assert sorted(extension["tools"]) == sorted(set(toolsets.TOOLSETS[toolsets.CORE]) - {"search", "fetch"})
    # ``login`` is in a set that is not loaded. It is still a tool of this server, so the list is not "misspelt".
    assert extension["warnings"] == []
    assert "`search` is switched off on this server: TESTLOOKUP_MCP_DISABLED_TOOLS names it" in extension["calls"]["search"]["text"]
    assert "also named in TESTLOOKUP_MCP_DISABLED_TOOLS" in extension["calls"]["login"]["text"]
    whoami = extension["calls"]["whoami"]["text"]
    assert "**Tools switched off:** `fetch`, `login`, `search` (TESTLOOKUP_MCP_DISABLED_TOOLS)" in whoami


def test_a_misspelt_name_in_the_list_of_switched_off_tools_is_still_reported():
    misspelt = _started(MCP_DISABLED_TOOLS="serach")

    assert misspelt["warnings"] == ["TESTLOOKUP_MCP_DISABLED_TOOLS names no such tool: serach"]


# ── What the default saves ───────────────────────────────────────────────────


def test_the_default_tool_list_is_a_fraction_of_the_whole():
    def size(tools) -> int:
        return sum(len(json.dumps(tool.model_dump(mode="json", by_alias=True, exclude_none=True))) for tool in tools)

    everything = asyncio.run(server.mcp.list_tools())
    core = [tool for tool in everything if tool.name in toolsets.TOOLSETS[toolsets.CORE]]

    assert len(everything) == 92 and len(core) == 24
    assert size(core) < 0.4 * size(everything), (size(core), size(everything))
    assert len(server.instructions_for(("core",))) < 0.6 * len(server.instructions_for(tuple(toolsets.TOOLSETS)))


# ── The README says the same ─────────────────────────────────────────────────


def test_the_readme_lists_each_set_with_its_tools_and_the_way_back_to_every_tool():
    readme = (MCP_DIR / "README.md").read_text(encoding="utf-8")

    for name, tools in toolsets.TOOLSETS.items():
        row = next(line for line in readme.splitlines() if line.startswith(f"| `{name}` | {len(tools)} |"))
        assert re.findall(r"`([a-z_]+)`", row.split("|")[4]) == list(tools), name
    assert "**Left unset, only `core` is loaded**: 24 read-only tools." in readme
    assert "Set `TESTLOOKUP_MCP_TOOLSETS=all` to keep what you had." in readme
    assert "| `TESTLOOKUP_MCP_TOOLSETS` | (empty: `core`) |" in readme
