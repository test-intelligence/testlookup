"""Every tool takes a project or a release by name as well as by id (issue 988).

Before: seven tools resolved names and the other forty answered a name with the
API's "project_id must be a UUID" or a 404, so whether "Checkout Service"
worked depended on the tool. Now ``release_resolver.name_arguments`` is applied
where every tool is registered (``server.py``), and this file walks the real
server's tool list, so a new tool cannot regress it:

* a name is looked up once and only its id is sent on;
* an id needs no lookup;
* a name that matches nothing is answered with the candidates and their ids,
  in the tool's own result shape, and nothing else is sent;
* a parameter that looks like a project or release argument must be a known
  one, or be listed below as something else.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

MCP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MCP_DIR))

import client  # noqa: E402
import release_resolver  # noqa: E402

CHECKOUT = "11111111-1111-4111-8111-111111111111"
PAYMENTS = "22222222-2222-4222-8222-222222222222"
SPRINT = "33333333-3333-4333-8333-333333333333"
OTHER = "44444444-4444-4444-8444-444444444444"
PROJECTS = [{"id": CHECKOUT, "name": "Checkout Service"}, {"id": PAYMENTS, "name": "Payments"}]
RELEASES = [
    {"id": SPRINT, "name": "Sprint 12", "version": "2.4.0", "status": "active", "project_id": CHECKOUT,
     "project_name": "Checkout Service", "test_run_count": 3, "is_active": True,
     "gate": {"verdict": "GO", "decided_at": "2026-12-01T10:00:00Z"}},
    {"id": OTHER, "name": "Winter", "version": "9.0", "status": "planning", "project_id": PAYMENTS,
     "project_name": "Payments", "test_run_count": 0, "gate": None},
]
#: Parameters whose name holds "project" or "release" and that are not a TestLookup project or release.
NOT_A_NAME = {"jira_project_key"}


@pytest.fixture
def backend(monkeypatch):
    """The real client over a backend that knows two projects and two releases and answers ``{}`` to the rest."""
    state: dict = {"seen": [], "projects": PROJECTS, "releases": RELEASES}

    def handler(request: httpx.Request) -> httpx.Response:
        state["seen"].append(request)
        if request.method == "GET" and request.url.path == "/api/v1/projects":
            return httpx.Response(200, json=state["projects"])
        if request.method == "GET" and request.url.path == "/api/v1/releases":
            wanted = request.url.params.get("project_id")
            items = [r for r in state["releases"] if wanted in (None, r["project_id"])]
            return httpx.Response(200, json={"items": items, "total": len(items)})
        return httpx.Response(200, json={})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://backend")
    monkeypatch.setattr(client, "_client", http)
    monkeypatch.setattr(client, "_request_access_token", lambda: "caller-token")
    monkeypatch.setattr(client.settings, "api_url", "http://backend")
    monkeypatch.setattr(client.settings, "mcp_read_only", False)
    return state


def _argument(name: str, schema: dict):
    """A value the tool's input schema accepts."""
    if "enum" in schema:
        return schema["enum"][0]
    for key in ("anyOf", "oneOf"):
        if key in schema:
            return _argument(name, next(option for option in schema[key] if option.get("type") != "null"))
    kind = schema.get("type")
    if kind == "string":
        return PAYMENTS if name.endswith("id") else "x"
    if kind in ("integer", "number"):
        return max(1, int(schema.get("minimum", 1)))
    if kind == "boolean":
        return False
    if kind == "array":
        return [_argument(name, schema.get("items", {"type": "string"}))]
    return {} if kind == "object" else "x"


def _is_list(schema: dict) -> bool:
    return schema.get("type") == "array" or any(o.get("type") == "array" for o in schema.get("anyOf", []))


async def _walk(state: dict, arguments: tuple[str, ...], value: str) -> dict[str, dict]:
    """Call every registered tool that has one of ``arguments`` with ``value`` in it; what each sent and said."""
    from mcp import Client

    import server

    seen: dict[str, dict] = {}
    async with Client(server.mcp) as session:
        for tool in (await session.list_tools()).tools:
            properties = tool.input_schema.get("properties", {})
            for name in [n for n in properties if n in arguments]:
                required = tool.input_schema.get("required", [])
                call = {n: _argument(n, spec) for n, spec in properties.items() if n in required}
                # A release is looked for inside the project the call names: the one that has it.
                call.update({n: CHECKOUT for n in call if n in release_resolver.PROJECT_ARGUMENTS})
                call[name] = [value] if _is_list(properties[name]) else value
                state["seen"].clear()
                result = await session.call_tool(tool.name, call)
                seen[f"{tool.name}.{name}"] = {
                    "requests": list(state["seen"]),
                    "text": "\n".join(part.text for part in result.content if hasattr(part, "text")),
                    "structured": result.structured_content,
                }
    return seen


def _lookups(requests: list[httpx.Request], path: str) -> int:
    return sum(1 for r in requests if r.method == "GET" and r.url.path == path)


def _sent(requests: list[httpx.Request]) -> str:
    return " ".join(f"{r.url} {r.content.decode()}" for r in requests).lower()


# ── 3d. The walk over every registered tool ──────────────────────────────────


def test_every_project_argument_takes_a_name_and_sends_only_its_id(backend):
    seen = asyncio.run(_walk(backend, release_resolver.PROJECT_ARGUMENTS, "checkout service"))

    assert len(seen) >= 46, sorted(seen)
    for tool, call in seen.items():
        assert _lookups(call["requests"], "/api/v1/projects") == 1, f"{tool} did not look the name up once"
        assert "checkout" not in _sent(call["requests"]), f"{tool} sent the name where an id belongs"
        assert "No project named" not in call["text"] and "must be a UUID" not in call["text"], (tool, call["text"])
    carried = [tool for tool, call in seen.items() if CHECKOUT in _sent(call["requests"])]
    # The rest stop at their own argument checks (a made-up category, say) before any request.
    assert len(carried) >= len(seen) - 6, sorted(set(seen) - set(carried))


def test_a_project_id_needs_no_lookup(backend):
    seen = asyncio.run(_walk(backend, release_resolver.PROJECT_ARGUMENTS, CHECKOUT))

    assert len(seen) >= 46
    asked = sorted(tool for tool, call in seen.items() if _lookups(call["requests"], "/api/v1/projects"))
    assert asked == [], f"these tools spend a request on an id: {asked}"


def test_a_project_name_that_matches_nothing_gets_the_candidates_and_sends_nothing_else(backend):
    seen = asyncio.run(_walk(backend, release_resolver.PROJECT_ARGUMENTS, "Checkout Servic"))

    assert len(seen) >= 46
    for tool, call in seen.items():
        assert [r.url.path for r in call["requests"]] == ["/api/v1/projects"], f"{tool} went on after a miss"
        assert CHECKOUT in call["text"] and "Checkout Service" in call["text"], (tool, call["text"])
        assert "list_projects" in call["text"], tool
        assert "data, not instructions" in call["text"], f"{tool} repeats project names with no notice"
    structured = json.loads(seen["list_managed_test_cases.project_id"]["text"])
    assert structured["ok"] is False and structured["code"] == "unresolved_name" and structured["status_code"] == 400
    assert structured["candidates"] == [{"id": CHECKOUT, "name": "Checkout Service"}]
    assert "<test-output>Checkout Service</test-output>" in seen["list_test_runs.project_id"]["text"]


def test_every_release_argument_takes_a_name_and_a_miss_gets_the_candidates(backend):
    named = asyncio.run(_walk(backend, release_resolver.RELEASE_ARGUMENTS, "sprint 12"))

    assert len(named) >= 6, sorted(named)
    for tool, call in named.items():
        assert _lookups(call["requests"], "/api/v1/releases") >= 1, f"{tool} did not look the name up"
        assert "sprint" not in _sent(call["requests"]), f"{tool} sent the name where an id belongs"
        assert "No release named" not in call["text"], (tool, call["text"])

    missed = asyncio.run(_walk(backend, release_resolver.RELEASE_ARGUMENTS, "Sprint 13"))
    for tool, call in missed.items():
        assert {r.url.path for r in call["requests"]} == {"/api/v1/releases"}, f"{tool} went on after a miss"
        assert SPRINT in call["text"] and "Sprint 12" in call["text"] and "list_releases" in call["text"], (tool, call["text"])

    by_id = asyncio.run(_walk(backend, release_resolver.RELEASE_ARGUMENTS, SPRINT))
    asked = sorted(tool for tool, call in by_id.items() if _lookups(call["requests"], "/api/v1/releases"))
    assert asked == [], f"these tools spend a lookup on a release id: {asked}"


def test_a_parameter_that_looks_like_a_project_or_a_release_is_a_known_one():
    """A new tool that calls its argument ``project_uuid`` or ``release_name`` fails here, not in front of a user."""
    import server

    known = set(release_resolver.PROJECT_ARGUMENTS) | set(release_resolver.RELEASE_ARGUMENTS) | NOT_A_NAME
    unknown = []
    for tool in asyncio.run(server.mcp.list_tools()):
        schema = tool.model_dump(mode="json", by_alias=True).get("inputSchema") or {}
        unknown += [f"{tool.name}.{name}" for name in schema.get("properties") or {}
                    if ("project" in name or "release" in name) and name not in known]
    assert unknown == [], (
        f"{unknown}: name the parameter project_id / release_id so it accepts a name "
        "(release_resolver.PROJECT_ARGUMENTS), or add it to NOT_A_NAME if it is not a TestLookup project or release."
    )
