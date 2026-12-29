"""An operator can run the MCP server read-only, or switch single tools off.

Was: every tool the server has was always registered, and a write tool was
held back only by the signed-in person's role. Someone who wanted an assistant
that can read test results but never approve a quarantine, invoke an agent or
create a share link had no setting for it.

Now ``TESTLOOKUP_MCP_READ_ONLY`` refuses every changing request in the one
place they all pass through, and ``TESTLOOKUP_MCP_DISABLED_TOOLS`` keeps the
named tools from being registered.
"""
from __future__ import annotations

import ast
import asyncio
import inspect
from pathlib import Path

import pytest

import client as api
import config
import untrusted
from tools import quarantine

MCP_DIR = Path(__file__).resolve().parents[1]
WRITE_HELPERS = ("post", "patch", "put", "delete")


class _FakeServer:
    def __init__(self) -> None:
        self.tools: dict = {}

    def tool(self, *args, **kwargs):
        def register(function):
            self.tools[function.__name__] = function
            return function
        return register


@pytest.fixture
def read_only(monkeypatch):
    monkeypatch.setattr(api.settings, "mcp_read_only", True)

    def no_request():
        raise AssertionError("a request was about to be sent in read-only mode")

    monkeypatch.setattr(api, "_get_client", no_request)


def test_both_settings_are_off_by_default() -> None:
    fields = config.Settings.model_fields
    assert fields["mcp_read_only"].default is False and fields["mcp_disabled_tools"].default == ""
    assert config.disabled_tools(config.Settings(mcp_disabled_tools="")) == frozenset()
    assert config.disabled_tools(config.Settings(mcp_disabled_tools=" invoke_agent, create_share_link ,,")) == {
        "invoke_agent", "create_share_link",
    }


@pytest.mark.parametrize("helper", WRITE_HELPERS)
def test_read_only_refuses_every_changing_request_before_it_is_sent(read_only, helper) -> None:
    send = getattr(api, helper)
    with pytest.raises(api.ReadOnlyMode) as refused:
        asyncio.run(send(api.path("/api/v1/quarantine")))
    assert "read-only" in str(refused.value) and "nothing was changed" in str(refused.value)


@pytest.mark.parametrize("helper", WRITE_HELPERS)
def test_each_write_helper_checks_before_it_touches_the_connection(helper) -> None:
    lines = [line.strip() for line in inspect.getsource(getattr(api, helper)).splitlines()]
    check = f'_refuse_write_in_read_only("{helper.upper()}", path)'
    assert check in lines and lines.index(check) < lines.index("client = _get_client()")


def test_reads_and_the_one_post_that_only_reads_are_not_refused(monkeypatch) -> None:
    monkeypatch.setattr(api.settings, "mcp_read_only", True)
    api._refuse_write_in_read_only("POST", api.path("/api/v1/compliance-packs/{pack_id}/verify", pack_id="p1"))
    with pytest.raises(api.ReadOnlyMode):
        api._refuse_write_in_read_only("POST", api.path("/api/v1/compliance-packs"))
    with pytest.raises(api.ReadOnlyMode):
        api._refuse_write_in_read_only("DELETE", api.path("/api/v1/compliance-packs/{pack_id}/verify", pack_id="p1"))
    assert "_refuse_write_in_read_only" not in inspect.getsource(api.get)


def test_with_read_only_off_nothing_is_refused(monkeypatch) -> None:
    monkeypatch.setattr(api.settings, "mcp_read_only", False)
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        api._refuse_write_in_read_only(method, api.path("/api/v1/quarantine"))


def test_a_write_tool_answers_read_only_and_sends_nothing(read_only) -> None:
    server = _FakeServer()
    quarantine.register(untrusted.MarkedTools(server))

    result = asyncio.run(server.tools["propose_quarantine"](project_id="p", fingerprint="f", reason="flaky"))

    assert result["ok"] is False and result["code"] == "read_only"
    assert "read-only" in result["error"]


def test_tools_send_writes_only_through_the_guarded_helpers() -> None:
    """A tool that used the HTTP client directly would bypass read-only mode. Only sign-in does."""
    direct: list[str] = []
    for path in sorted((MCP_DIR / "tools").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and node.attr in ("_get_client", "_get_auth_client"):
                direct.append(path.name)
    assert sorted(set(direct)) == ["auth.py"]


def test_a_disabled_tool_is_not_registered_and_the_rest_are() -> None:
    server = _FakeServer()
    marked = untrusted.MarkedTools(server, disabled=frozenset({"approve_quarantine", "no_such_tool"}))

    quarantine.register(marked)

    names = set(server.tools)
    assert "approve_quarantine" not in names and "propose_quarantine" in names
    assert marked.skipped == ["approve_quarantine"]
    assert "approve_quarantine" not in marked.registered and "propose_quarantine" in marked.registered


def test_the_server_applies_the_list_and_reports_a_name_that_matches_nothing() -> None:
    source = (MCP_DIR / "server.py").read_text(encoding="utf-8")
    assert "marked_tools = MarkedTools(mcp, disabled=disabled_tools())" in source
    assert "disabled_tools() - set(marked_tools.skipped)" in source
    assert "TESTLOOKUP_MCP_DISABLED_TOOLS names no such tool" in source


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("create_project", {"name": "Checkout", "slug": "checkout"}),
        ("refresh_intelligence", {"run_id": "11111111-1111-4111-8111-111111111111"}),
        ("propose_quarantine", {"project_id": "p", "fingerprint": "f", "reason": "flaky"}),
    ],
)
def test_the_refusal_reaches_the_assistant_in_its_own_words(read_only, tool, arguments) -> None:
    """Was: a tool that lets the refusal through answered "Error executing tool create_project" and nothing more,
    because the SDK passes on only the text of its own error type. A read-only server then looked broken."""
    from mcp import Client

    import server

    async def ask() -> str:
        async with Client(server.mcp) as session:
            return (await session.call_tool(tool, arguments)).content[0].text

    answer = asyncio.run(ask())
    assert "read-only" in answer and "nothing was changed" in answer
