"""Every MCP tool is published with a title and with read-only / destructive hints that are true.

The server published 80 tools with no title and no hints. The protocol's
defaults for a tool that says nothing are "not read-only, destructive, open
world", so Claude and ChatGPT asked the person to confirm ``list_projects``
like a delete, ChatGPT filed every tool under write actions, and Anthropic's
connector directory would refuse the server outright.

The hints live in one table (``tool_annotations.TOOL_HINTS``). These tests keep
the table complete and keep ``read_only`` honest: it is compared with what each
tool's code can actually send, so a tool that gains a write cannot keep a
read-only hint, and a client cannot be told a write is safe to run unasked.
"""

from __future__ import annotations

import ast
import asyncio
import sys
from pathlib import Path

import pytest

MCP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MCP_DIR))

import client  # noqa: E402
import tool_annotations  # noqa: E402
import untrusted  # noqa: E402
from tool_annotations import TOOL_HINTS  # noqa: E402

#: Tools that change no TestLookup data and are still not read-only, with the reason.
NOT_READ_ONLY_WITHOUT_A_WRITE = {
    "login": "replaces the identity every later call in the stdio process uses",
}
WRITE_METHODS = {"post", "put", "patch", "delete"}


# ── What each tool's code can send ────────────────────────────────────────────


def _modules() -> dict[str, ast.Module]:
    found = {}
    for file in sorted((MCP_DIR / "tools").glob("*.py")):
        found[f"tools.{file.stem}"] = ast.parse(file.read_text(encoding="utf-8"))
    return found


def _path_template(node: ast.AST) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in node.values)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "path" and node.args:
        return _path_template(node.args[0])
    return "?"


def _only_reads(method: str, template: str) -> bool:
    """A POST the read-only mode also lets through (``client.READ_ONLY_POSTS``)."""
    return method == "post" and any(
        template.startswith(start) and template.endswith(end) for start, end in client.READ_ONLY_POSTS
    )


class _Reach:
    """Which changing requests a tool function can reach, through helpers in ``mcp/tools``."""

    def __init__(self) -> None:
        self.modules = _modules()
        self.functions: dict[tuple[str, str], ast.AST] = {}
        self.aliases: dict[str, dict[str, str]] = {}
        for name, tree in self.modules.items():
            table: dict[str, str] = {}
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.functions.setdefault((name, node.name), node)
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        table[alias.asname or alias.name.split(".")[0]] = alias.name
                elif isinstance(node, ast.ImportFrom) and node.module:
                    for alias in node.names:
                        qualified = f"{node.module}.{alias.name}"
                        table[alias.asname or alias.name] = (
                            qualified if qualified in self.modules else f"{node.module}:{alias.name}"
                        )
            self.aliases[name] = table
        self._memo: dict[tuple[str, str], frozenset[str]] = {}

    @staticmethod
    def _own_nodes(function: ast.AST):
        stack = list(function.body)  # type: ignore[attr-defined]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(
                child for child in ast.iter_child_nodes(node)
                if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            )

    def writes(self, key: tuple[str, str], seen: tuple = ()) -> frozenset[str]:
        if key in self._memo:
            return self._memo[key]
        if key not in self.functions or key in seen:
            return frozenset()
        module = key[0]
        found: set[str] = set()
        callees: set[tuple[str, str]] = set()
        for node in self._own_nodes(self.functions[key]):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                target = self.aliases[module].get(func.value.id, func.value.id)
                if target == "client" and func.attr in WRITE_METHODS:
                    template = _path_template(node.args[0]) if node.args else "?"
                    if not _only_reads(func.attr, template):
                        found.add(f"{func.attr.upper()} {template}")
                elif target == "write_approval" and func.attr in {"authorize", "approved"}:
                    found.add(f"write_approval.{func.attr}")
                elif target in self.modules:
                    callees.add((target, func.attr))
            elif isinstance(func, ast.Name):
                imported = self.aliases[module].get(func.id, "")
                if ":" in imported:
                    callees.add(tuple(imported.split(":")))  # type: ignore[arg-type]
                callees.add((module, func.id))
            # A helper handed over as an argument (a dispatch callback) is reachable too.
            for argument in [*node.args, *(keyword.value for keyword in node.keywords)]:
                if isinstance(argument, ast.Name):
                    callees.add((module, argument.id))
        for callee in callees:
            found |= self.writes(callee, (*seen, key))
        self._memo[key] = frozenset(found)
        return self._memo[key]

    def tools(self) -> dict[str, frozenset[str]]:
        """``tool name -> the changing requests it can reach`` for every ``@mcp.tool()`` in ``mcp/tools``."""
        found: dict[str, frozenset[str]] = {}
        for module, tree in self.modules.items():
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if any(
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Attribute)
                    and decorator.func.attr == "tool"
                    for decorator in node.decorator_list
                ):
                    found[node.name] = self.writes((module, node.name))
        return found


@pytest.fixture(scope="module")
def reachable_writes() -> dict[str, frozenset[str]]:
    return _Reach().tools()


# ── The table ─────────────────────────────────────────────────────────────────


def test_the_table_has_exactly_the_tools_the_code_defines(reachable_writes):
    """A row for a tool that is gone is a hint nobody checks; a tool with no row cannot start the server."""
    assert sorted(set(reachable_writes) - set(TOOL_HINTS)) == [], "tools with no row in TOOL_HINTS"
    assert sorted(set(TOOL_HINTS) - set(reachable_writes)) == [], "rows for tools that do not exist"


def test_the_analysis_sees_the_writes_it_is_there_to_catch(reachable_writes):
    """If the walk over the tool modules broke, every tool would look read-only and the next test would pass."""
    assert "POST /api/v1/projects" in reachable_writes["create_project"]
    assert "write_approval.authorize" in reachable_writes["create_share_link"] or (
        "write_approval.approved" in reachable_writes["create_share_link"]
    )
    assert any(write.startswith("PUT ") for write in reachable_writes["assign_failure"])
    assert sum(bool(writes) for writes in reachable_writes.values()) >= 15


def test_no_tool_that_can_change_something_is_published_as_read_only(reachable_writes):
    wrong = {name: sorted(writes) for name, writes in reachable_writes.items() if writes and TOOL_HINTS[name].read_only}
    assert wrong == {}, (
        "These tools are marked read-only but can send a changing request. A client may run a read-only tool "
        f"without asking the person: {wrong}"
    )


def test_no_tool_that_only_reads_is_published_as_a_write(reachable_writes):
    """The other direction costs trust instead of safety: a read that asks for confirmation every time."""
    wrong = sorted(
        name for name, writes in reachable_writes.items()
        if not writes and not TOOL_HINTS[name].read_only and name not in NOT_READ_ONLY_WITHOUT_A_WRITE
    )
    assert wrong == []
    assert sorted(set(NOT_READ_ONLY_WITHOUT_A_WRITE) - set(TOOL_HINTS)) == []


def test_the_read_only_post_is_read_only_because_the_client_says_so(reachable_writes):
    """``verify_compliance_pack`` POSTs; it is read-only for the same reason read-only mode lets it through."""
    assert TOOL_HINTS["verify_compliance_pack"].read_only is True
    assert reachable_writes["verify_compliance_pack"] == frozenset()
    assert ("/api/v1/compliance-packs/", "/verify") in client.READ_ONLY_POSTS


def test_hints_do_not_contradict_each_other():
    for name, hints in TOOL_HINTS.items():
        if hints.read_only:
            # The protocol gives destructive and idempotent a meaning only for a tool that changes something.
            assert (hints.destructive, hints.idempotent, hints.open_world) == (False, True, False), name
    assert [name for name, hints in TOOL_HINTS.items() if hints.open_world] == ["create_share_link"]


def test_titles_and_names_fit_what_assistant_directories_accept():
    titles = [hints.title for hints in TOOL_HINTS.values()]
    assert len(set(titles)) == len(titles), "two tools share a title; a person could not tell them apart"
    for name, hints in TOOL_HINTS.items():
        assert len(name) <= tool_annotations.MAX_TOOL_NAME_LENGTH, name
        assert hints.title == hints.title.strip() and 3 <= len(hints.title) <= 60, name
        assert "\n" not in hints.title


# ── Where the table is applied ────────────────────────────────────────────────


def test_the_real_server_publishes_every_tool_with_its_row():
    import server

    published = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}

    assert set(published) == set(server.marked_tools.registered)
    for name, tool in published.items():
        hints = TOOL_HINTS[name]
        wire = tool.model_dump(mode="json", by_alias=True)
        assert wire["title"] == hints.title, name
        assert wire["annotations"] == {
            "title": hints.title,
            "readOnlyHint": hints.read_only,
            "destructiveHint": hints.destructive,
            "idempotentHint": hints.idempotent,
            "openWorldHint": hints.open_world,
        }, name


class _RecordingServer:
    def __init__(self) -> None:
        self.registered: dict[str, dict] = {}

    def tool(self, *args, **kwargs):
        def register(function):
            self.registered[kwargs.get("name") or function.__name__] = kwargs
            return function

        return register


def test_a_tool_with_no_row_cannot_be_registered():
    """A new tool fails at start-up, in the developer's hands, instead of shipping with the alarming defaults."""
    marked = untrusted.MarkedTools(_RecordingServer())
    marked.describe_with(tool_annotations.registration)

    async def brand_new_tool() -> str:
        return ""

    with pytest.raises(tool_annotations.MissingToolHints, match="brand_new_tool"):
        marked.tool()(brand_new_tool)
    assert marked.registered == []


def test_the_row_is_applied_under_the_registered_name_and_a_tools_own_title_wins():
    server = _RecordingServer()
    marked = untrusted.MarkedTools(server)
    marked.describe_with(tool_annotations.registration)

    async def anything() -> str:
        return ""

    marked.tool(name="list_projects")(anything)
    marked.tool(name="get_project", title="Project, in its own words")(anything)

    assert server.registered["list_projects"]["title"] == "List projects"
    assert server.registered["list_projects"]["annotations"].read_only_hint is True
    assert server.registered["get_project"]["title"] == "Project, in its own words"
    assert server.registered["get_project"]["annotations"].read_only_hint is True


def test_a_switched_off_tool_needs_no_row_and_is_not_registered():
    server = _RecordingServer()
    marked = untrusted.MarkedTools(server, disabled=frozenset({"not_in_the_table"}))
    marked.describe_with(tool_annotations.registration)

    async def not_in_the_table() -> str:
        return ""

    marked.tool()(not_in_the_table)

    assert server.registered == {} and marked.skipped == ["not_in_the_table"]


def test_a_tool_name_longer_than_directories_accept_is_refused(monkeypatch):
    long_name = "x" * (tool_annotations.MAX_TOOL_NAME_LENGTH + 1)
    monkeypatch.setitem(TOOL_HINTS, long_name, tool_annotations.ToolHints(title="Too long a name"))

    with pytest.raises(ValueError, match="at most 64"):
        tool_annotations.registration(long_name)
