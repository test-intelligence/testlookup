"""The Streamable HTTP endpoint (``--transport http``): what assistant connectors connect to.

Claude's custom connectors, ChatGPT, Codex and the Claude and OpenAI APIs speak
Streamable HTTP; Codex and Claude's connector directory no longer speak SSE at
all. The server only served stdio and SSE, so none of them could be pointed at
a deployed TestLookup MCP server.

These tests hold the new endpoint to the rules the SSE one already kept: every
request carries its own credential and is checked against the API, a host that
is not on the allowlist is refused, two callers never see each other's data,
and the old SSE endpoints still answer on the same port.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
import sys
from collections import Counter
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import jwt
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

MCP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = MCP_DIR.parent
sys.path.insert(0, str(MCP_DIR))

import client  # noqa: E402

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "regression-test", "version": "0"},
    },
}
JSON_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _access_token(subject: str, jti: str) -> str:
    return jwt.encode(
        {"sub": subject, "jti": jti, "exp": 2_000_000_000, "type": "access"},
        "test-only-signing-value-that-is-at-least-32-bytes",
        algorithm="HS256",
    )


def _profile(subject: str, role: str = "VIEWER") -> dict:
    return {"id": subject, "username": subject, "role": role, "is_active": True}


@contextlib.asynccontextmanager
async def _in_process(app):
    """The app with its lifespan running (the Streamable HTTP session manager needs it)."""
    import server

    del server  # imported for its side effect of putting the tools on the app under test
    async with contextlib.AsyncExitStack() as stack:
        sent: asyncio.Queue = asyncio.Queue()
        received: asyncio.Queue = asyncio.Queue()
        await received.put({"type": "lifespan.startup"})
        lifespan = asyncio.create_task(app({"type": "lifespan", "asgi": {"version": "3.0"}}, received.get, sent.put))
        started = await asyncio.wait_for(sent.get(), timeout=10)
        assert started["type"] == "lifespan.startup.complete", started

        async def stop() -> None:
            await received.put({"type": "lifespan.shutdown"})
            await asyncio.wait_for(lifespan, timeout=10)

        stack.push_async_callback(stop)
        http = await stack.enter_async_context(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8002")
        )
        yield http


def test_the_http_endpoint_refuses_a_request_without_a_credential():
    import server

    async def exercise() -> None:
        async with _in_process(server.http_app()) as http:
            refused = await http.post(server.HTTP_PATH, json=INITIALIZE, headers=JSON_HEADERS)
        assert refused.status_code == 401
        assert refused.headers["www-authenticate"].startswith("Bearer ")

    asyncio.run(exercise())


def test_the_http_endpoint_refuses_a_credential_the_api_does_not_accept(monkeypatch):
    import server

    monkeypatch.setattr(client, "verify_bearer_token", AsyncMock(return_value=None))

    async def exercise() -> None:
        async with _in_process(server.http_app()) as http:
            refused = await http.post(
                server.HTTP_PATH, json=INITIALIZE, headers={**JSON_HEADERS, "Authorization": "Bearer not-a-token"}
            )
        assert refused.status_code == 401

    asyncio.run(exercise())


def test_the_http_endpoint_is_stateless_json_and_lists_every_tool_with_hints(monkeypatch):
    """One request, one JSON answer, no session to keep: any replica can answer, and no caller owns state."""
    import server

    token = _access_token("alice-id", "alice-jti")
    monkeypatch.setattr(client, "verify_bearer_token", AsyncMock(return_value=_profile("alice-id")))
    headers = {**JSON_HEADERS, "Authorization": f"Bearer {token}"}

    async def exercise() -> None:
        async with _in_process(server.http_app()) as http:
            initialized = await http.post(server.HTTP_PATH, json=INITIALIZE, headers=headers)
            listed = await http.post(
                server.HTTP_PATH, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=headers
            )
            stream = await http.get(server.HTTP_PATH, headers=headers)

        assert initialized.status_code == 200
        assert initialized.headers["content-type"].startswith("application/json")
        assert "mcp-session-id" not in initialized.headers
        assert initialized.json()["result"]["serverInfo"]["name"] == "TestLookup"
        # Stateless: there is no server-to-client stream to open.
        assert stream.status_code == 405

        tools = listed.json()["result"]["tools"]
        assert len(tools) == len(server.marked_tools.registered) >= 80
        for tool in tools:
            hints = tool["annotations"]
            assert tool["title"], tool["name"]
            # Every hint is stated on the wire, so no client falls back to "destructive, open world".
            assert {type(hints[key]) for key in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")} == {
                bool
            }, tool["name"]

    asyncio.run(exercise())


def test_the_http_endpoint_enforces_the_configured_host_allowlist(monkeypatch):
    import server

    token = _access_token("alice-id", "alice-jti")
    monkeypatch.setattr(client, "verify_bearer_token", AsyncMock(return_value=_profile("alice-id")))
    headers = {**JSON_HEADERS, "Authorization": f"Bearer {token}"}

    async def exercise() -> None:
        async with _in_process(server.http_app()) as http:
            accepted = await http.post(server.HTTP_PATH, json=INITIALIZE, headers=headers)
            rejected = await http.post(server.HTTP_PATH, json=INITIALIZE, headers={**headers, "Host": "evil.example"})
        assert accepted.status_code == 200
        assert rejected.status_code == 421

    asyncio.run(exercise())


def test_the_http_app_still_serves_sse_and_health_on_the_same_port(monkeypatch):
    """Moving a deployment from ``--transport sse`` to ``--transport http`` must disconnect nobody."""
    import server

    monkeypatch.setattr(client, "backend_ready", AsyncMock(return_value=True))

    async def exercise() -> None:
        async with _in_process(server.http_app()) as http:
            sse = await http.get(server.SSE_PATH)
            message = await http.post(f"{server.SSE_MESSAGE_PATH}?session_id=missing", json={})
            alive = await http.get("/health/live")
            ready = await http.get("/health/ready")
            unknown = await http.get("/no-such-path")
        # Both SSE paths are there and both still want a credential.
        assert (sse.status_code, message.status_code) == (401, 401)
        assert (alive.status_code, ready.status_code) == (200, 200)
        assert unknown.status_code == 404

    asyncio.run(exercise())


def _backend(profiles: dict[str, dict], forwarded: list[tuple[str, str]]) -> Starlette:
    """A stand-in TestLookup API that takes an access token or an API key, like the real one."""

    def credential(request: Request) -> tuple[str, str]:
        api_key = request.headers.get("x-api-key")
        if api_key:
            return "x-api-key", api_key
        return "authorization", request.headers.get("authorization", "").removeprefix("Bearer ")

    async def me(request: Request) -> JSONResponse:
        header, value = credential(request)
        profile = profiles.get(value)
        # The real API takes an API key only in X-API-Key, never as a bearer value.
        if profile is None or (value.startswith("qai_") and header != "x-api-key"):
            return JSONResponse({"detail": "invalid"}, status_code=401)
        return JSONResponse(profile)

    async def projects(request: Request) -> JSONResponse:
        header, value = credential(request)
        profile = profiles.get(value)
        if profile is None or (value.startswith("qai_") and header != "x-api-key"):
            return JSONResponse({"detail": "invalid"}, status_code=401)
        forwarded.append((header, value))
        return JSONResponse(
            [{"id": profile["id"], "name": profile["username"], "slug": profile["username"],
              "created_at": "2026-09-05T00:00:00Z"}]
        )

    return Starlette(routes=[Route("/api/v1/auth/me", me), Route("/api/v1/projects", projects)])


@contextlib.asynccontextmanager
async def _served(app, monkeypatch, backend: Starlette):
    """``app`` on a real loopback socket, with the MCP server's API client pointed at ``backend``."""
    import uvicorn

    backend_http = httpx.AsyncClient(transport=httpx.ASGITransport(app=backend), base_url="http://backend")
    monkeypatch.setattr(client, "_client", backend_http)
    monkeypatch.setattr(client, "_auth_client", backend_http)

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    runtime = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="on"))
    serve = asyncio.create_task(runtime.serve(sockets=[listener]))
    try:
        for _ in range(500):
            if runtime.started:
                break
            await asyncio.sleep(0.01)
        assert runtime.started
        yield f"http://127.0.0.1:{port}"
    finally:
        runtime.should_exit = True
        await asyncio.wait_for(serve, timeout=10)
        await backend_http.aclose()


def test_two_real_http_clients_each_read_only_with_their_own_credential(monkeypatch):
    """The SDK's own Streamable HTTP client, the real server app, the verifier, a tool call, and the API call."""
    from mcp import ClientSession
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    import server

    alice = _access_token("alice-id", "alice-jti")
    bob = _access_token("bob-id", "bob-jti")
    profiles = {alice: _profile("alice-id"), bob: _profile("bob-id", "QA_LEAD")}
    forwarded: list[tuple[str, str]] = []

    async def projects_of(base: str, credential: str) -> str:
        async with create_mcp_http_client(headers={"Authorization": f"Bearer {credential}"}) as http:
            async with streamable_http_client(f"{base}{server.HTTP_PATH}", http_client=http) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    initialized = await session.initialize()
                    assert initialized.server_info.name == "TestLookup"
                    result = await session.call_tool("list_projects")
                    assert result.is_error is not True
                    return "".join(getattr(block, "text", "") for block in result.content)

    async def exercise() -> None:
        async with _served(server.http_app(), monkeypatch, _backend(profiles, forwarded)) as base:
            alice_text, bob_text = await asyncio.gather(projects_of(base, alice), projects_of(base, bob))

        # Each caller got the project list the API gave *their* token, concurrently and on one server.
        assert "alice-id" in alice_text and "bob-id" not in alice_text
        assert "bob-id" in bob_text and "alice-id" not in bob_text
        assert Counter(forwarded) == Counter([("authorization", alice), ("authorization", bob)])

    asyncio.run(exercise())


def test_a_real_http_client_signs_in_with_an_api_key_only_where_the_operator_allows_it(monkeypatch):
    """What a hosted connector does: one stored key, sent as a bearer value, on every request."""
    from mcp import ClientSession
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    import server

    api_key = client.API_KEY_PREFIX + "connector_fixture"
    forwarded: list[tuple[str, str]] = []
    profiles = {api_key: _profile("agent-id", "AI_AGENT")}

    async def list_projects(base: str) -> str:
        async with create_mcp_http_client(headers={"Authorization": f"Bearer {api_key}"}) as http:
            async with streamable_http_client(f"{base}{server.HTTP_PATH}", http_client=http) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    result = await session.call_tool("list_projects")
                    assert result.is_error is not True
                    return "".join(getattr(block, "text", "") for block in result.content)

    async def exercise() -> None:
        async with _served(server.http_app(), monkeypatch, _backend(profiles, forwarded)) as base:
            # Off (the default): the key is refused at the door and nothing reaches a tool.
            async with httpx.AsyncClient() as raw:
                refused = await raw.post(
                    f"{base}{server.HTTP_PATH}", json=INITIALIZE,
                    headers={**JSON_HEADERS, "Authorization": f"Bearer {api_key}"},
                )
            assert refused.status_code == 401
            assert forwarded == []

            monkeypatch.setattr(client.settings, "mcp_api_key_auth", True)
            text = await list_projects(base)

        assert "agent-id" in text
        # The API saw the key where it reads keys from, and never as a bearer token.
        assert forwarded == [("x-api-key", api_key)]

    asyncio.run(exercise())


def test_a_real_sse_client_still_connects_through_the_http_app(monkeypatch):
    from mcp import ClientSession
    from mcp.client.sse import sse_client

    import server

    alice = _access_token("alice-id", "alice-jti")
    forwarded: list[tuple[str, str]] = []

    async def exercise() -> None:
        async with _served(server.http_app(), monkeypatch, _backend({alice: _profile("alice-id")}, forwarded)) as base:
            async with sse_client(f"{base}{server.SSE_PATH}", headers={"Authorization": f"Bearer {alice}"}) as streams:
                async with ClientSession(*streams) as session:
                    await session.initialize()
                    result = await session.call_tool("list_projects")
        assert result.is_error is not True
        assert forwarded == [("authorization", alice)]

    asyncio.run(exercise())


def test_run_http_serves_the_http_app_on_every_interface_without_access_logs(monkeypatch):
    """The image's command: the app that carries the transport security, and no access log (it would hold URLs)."""
    import uvicorn

    import server

    calls: list[tuple[object, dict]] = []
    built: list[object] = []
    real_http_app = server.http_app

    def http_app():
        built.append(real_http_app())
        return built[-1]

    monkeypatch.setattr(server, "http_app", http_app)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: calls.append((app, kwargs)))

    server.run_http(8123)

    assert calls == [(built[0], {"host": server.SSE_HOST, "port": 8123, "access_log": False, "log_config": None})]


def test_a_tool_call_over_http_is_labelled_http_in_telemetry():
    import server

    def request(path: str):
        return type("Request", (), {"url": type("URL", (), {"path": path})()})()

    telemetry = server.tool_observability
    assert telemetry.transport_of(None) == "stdio"
    assert telemetry.transport_of(request(server.HTTP_PATH)) == "http"
    assert telemetry.transport_of(request(server.SSE_MESSAGE_PATH)) == "sse"


def test_every_transport_label_is_allowed_by_the_collector_and_the_stderr_formatter():
    """A label the collector does not list is dropped there: the whole data point for metrics."""
    import diagnostics
    import tool_telemetry

    config = (REPO_ROOT / "infra" / "monitoring" / "otel-collector" / "config.yml").read_text(encoding="utf-8")
    allowlist = "^(" + "|".join(tool_telemetry.TRANSPORTS) + ")$"
    assert config.count(allowlist) == 3, allowlist

    for transport in tool_telemetry.TRANSPORTS:
        record = diagnostics.logging.LogRecord("testlookup.mcp", 20, __file__, 1, "tool", None, None)
        record.event_code, record.transport = "tool_execution", transport
        assert f'"transport":"{transport}"' in diagnostics.DiagnosticFormatter().format(record)


@pytest.mark.parametrize(
    ("relative", "expected"),
    [
        ("mcp/Dockerfile", 'CMD ["python", "server.py", "--transport", "http", "--port", "8002"]'),
        ("k8s/base/mcp-deployment.yaml", 'command: ["python", "server.py", "--transport", "http", "--port", "8002"]'),
    ],
)
def test_the_packaged_server_starts_the_http_transport(relative: str, expected: str):
    """The image and the Kubernetes deployment serve ``/mcp``; a connector URL works without an override."""
    assert expected in (REPO_ROOT / relative).read_text(encoding="utf-8")
