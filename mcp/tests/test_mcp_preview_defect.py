"""``preview_defect`` says what it does, and the old name is not a dead end (issue 989).

Before: the tool was called ``create_defect``. It never created a defect: its
title was "Preview defect", it was hinted read-only and its text said it "never
files". The same text said to call it with ``dry_run=True`` first while the
default was ``False``. An assistant that called it would report "I filed the
defect".

Now:

* the tool is ``preview_defect``; it has no ``dry_run`` and its title, hints and
  description say it files nothing;
* its result carries ``file_defect_url``, the page of the web app where a
  signed-in person files the defect, built from ``TESTLOOKUP_WEB_URL`` as every
  other link of this server is, or from the link in the API's own preview;
* ``create_defect`` is not in the tool list. An assistant holding an old list
  that still calls it is told the new name and that nothing was sent.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

MCP_DIR = Path(__file__).resolve().parents[1]
ROOT = MCP_DIR.parent
sys.path.insert(0, str(MCP_DIR))

import client  # noqa: E402
import config  # noqa: E402
import server  # noqa: E402
import toolsets  # noqa: E402
from tool_annotations import TOOL_HINTS  # noqa: E402

PROJECT = "11111111-1111-4111-8111-111111111111"
RUN = "22222222-2222-4222-8222-222222222222"
FINGERPRINT = "b94c0127f321daea"


@pytest.fixture
def backend(monkeypatch):
    """The real client over a fake API that knows the preview route; every request is recorded."""
    state: dict = {"seen": [], "preview": {
        "summary": "[TestLookup] test_checkout_total", "description": "Total is 0",
        "deep_link": f"https://api-says.example.test/runs/{RUN}", "existing_defect": None,
    }}

    def handler(request: httpx.Request) -> httpx.Response:
        state["seen"].append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path.endswith("/defects/jira/preview"):
            return httpx.Response(200, json=state["preview"])
        return httpx.Response(404, json={"detail": "Not Found"})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://backend")
    monkeypatch.setattr(client, "_client", http)
    monkeypatch.setattr(client, "_request_access_token", lambda: "caller-token")
    monkeypatch.setattr(client.settings, "api_url", "http://backend")
    monkeypatch.setattr(config.settings, "web_url", "")
    monkeypatch.setattr(config.settings, "mcp_oauth_issuer", "")
    return state


def _call(name: str, arguments: dict):
    from mcp import Client

    async def ask():
        async with Client(server.mcp) as session:
            return await session.call_tool(name, arguments)

    return asyncio.run(ask())


def _payload(result) -> dict:  # noqa: ANN001
    structured = result.structured_content
    if isinstance(structured, dict):
        value = structured.get("result", structured) if set(structured) == {"result"} else structured
        if isinstance(value, dict):
            return value
    return json.loads(result.content[0].text)


def _listed() -> dict:
    return {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}


# ── The name, the title and the description say what it does ─────────────────


def test_the_tool_is_named_for_what_it_does_and_the_old_name_is_not_listed():
    listed = _listed()
    assert "preview_defect" in listed and "create_defect" not in listed
    assert "create_defect" not in TOOL_HINTS, "no row may publish the misleading name again"

    tool = listed["preview_defect"]
    assert tool.title == TOOL_HINTS["preview_defect"].title == "Preview a defect (files nothing)"
    assert tool.annotations.read_only_hint is True and tool.annotations.destructive_hint is False
    assert "dry_run" not in tool.input_schema["properties"], "there is only the preview, so no switch for it"


def test_the_description_says_that_nothing_is_filed_and_where_a_person_files():
    description = " ".join(_listed()["preview_defect"].description.split())
    assert "This tool files nothing" in description
    assert "Do not tell the person a defect was filed" in description
    assert "`file_defect_url` is the TestLookup page where a signed-in person files the defect" in description
    assert "dry_run" not in description
    # A person, never the tool, is the subject of "files".
    assert "creates" not in description.lower() and "READ-ONLY from MCP" not in description


def test_the_server_instructions_use_the_new_name():
    assert "`preview_defect`" in server.mcp.instructions and "create_defect" not in server.mcp.instructions
    assert "It files nothing" in " ".join(server.mcp.instructions.split())


# ── The result: a preview and the address of the page ────────────────────────


def test_the_result_is_a_preview_with_the_page_where_a_person_files(backend, monkeypatch):
    monkeypatch.setattr(config.settings, "web_url", "https://testlookup.example.com/")

    result = _payload(_call("preview_defect", {"project_id": PROJECT, "fingerprint": FINGERPRINT, "target": "jira"}))

    assert backend["seen"] == [
        ("GET", f"/api/v1/projects/{PROJECT}/defects/jira/preview", {"fingerprint": FINGERPRINT}),
    ], "one read and nothing else"
    assert result["ok"] is True and result["filed"] is False and result["write_performed"] is False
    assert result["status"] == "pending_human_review"
    assert result["preview"]["summary"] == "[TestLookup] test_checkout_total"
    assert result["proposal"] == {"project_id": PROJECT, "fingerprint": FINGERPRINT, "target": "jira", "issue_type": "Bug"}
    # TESTLOOKUP_WEB_URL decides, as for the links in search results; the API's own link is not used then.
    assert result["file_defect_url"] == "https://testlookup.example.com/failures"
    assert result["review"]["url"] == result["file_defect_url"]
    assert "Create Jira issue" in result["how_to_file"] and "Failures" in result["how_to_file"]
    assert "Nothing was filed" in result["note"] and result["file_defect_url"] in result["note"]
    assert "dry_run" not in result and "submission_requested" not in result


def test_without_a_configured_web_address_the_link_comes_from_the_apis_own_preview(backend):
    result = _payload(_call("preview_defect", {"project_id": PROJECT, "cluster_id": "cl_001"}))

    assert backend["seen"][0][2] == {"cluster_id": "cl_001"}
    assert result["file_defect_url"] == "https://api-says.example.test/failures"


@pytest.mark.parametrize("deep_link", [None, "javascript:alert(1)", "https://user:pw@evil.example.test/runs/1", "https://x.example.test/other"])
def test_no_usable_address_gives_no_link_and_says_so(backend, deep_link):
    backend["preview"] = {"summary": "s", "deep_link": deep_link}

    result = _payload(_call("preview_defect", {"project_id": PROJECT, "fingerprint": FINGERPRINT}))

    assert result["ok"] is True and result["file_defect_url"] is None and result["review"]["url"] is None
    assert "TESTLOOKUP_WEB_URL" in result["note"] and "Failures" in result["note"]


def test_the_page_the_link_opens_is_a_route_of_the_web_app_and_has_the_named_control():
    """The address and the words in ``how_to_file`` are the web app's own (read from its source)."""
    from tools import defects

    routes = (ROOT / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert defects.FAILURES_PAGE == "/failures"
    assert "{ path: 'failures', component: FailureAnalysisPage }" in routes
    page = (ROOT / "frontend" / "src" / "pages" / "FailureAnalysisPage.tsx").read_text(encoding="utf-8")
    assert "<CreateJiraIssueModal" in page and "Create Jira issue for ${test.test_name}" in page
    nav = (ROOT / "frontend" / "src" / "components" / "layout" / "navConfig.ts").read_text(encoding="utf-8")
    assert "{ to: '/failures', label: 'Failures' }" in nav


# ── The old name ─────────────────────────────────────────────────────────────


def test_a_call_to_the_old_name_is_told_the_new_one_and_sends_nothing(backend):
    """An assistant holding a tool list from before the rename still calls ``create_defect``."""
    result = _call("create_defect", {"project_id": PROJECT, "fingerprint": FINGERPRINT, "dry_run": True})

    text = result.content[0].text
    assert result.is_error is True
    assert "`create_defect` was renamed `preview_defect`" in text
    assert "It never filed a defect" in text and "without `dry_run`" in text
    assert "Unknown tool" not in text
    assert backend["seen"] == [], "nothing is sent for a name that is not a tool"


def test_a_name_that_never_was_a_tool_keeps_the_sdks_answer(backend):
    result = _call("no_such_tool_at_all", {})

    assert result.is_error is True and "Unknown tool: no_such_tool_at_all" in result.content[0].text


def test_every_renamed_name_points_at_a_tool_that_exists_and_is_itself_gone():
    for old, new in toolsets.RENAMED.items():
        assert old not in TOOL_HINTS and new in TOOL_HINTS, (old, new)
        assert old in toolsets.RENAME_NOTES, old
