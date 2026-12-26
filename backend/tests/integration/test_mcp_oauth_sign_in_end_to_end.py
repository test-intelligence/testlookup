"""An MCP client that knows one address, ``/mcp``, signs a person in and calls a tool.

This is what ChatGPT and Claude do with a connector that has no stored key. The
parts are the real ones: the MCP SDK's own OAuth client, the MCP server as a
separate process started the way the image starts it, and the API with its
routes, its checks and its database rows, on a real socket.

Three things are stood in for, and only these:

* the browser. ``_approve_in_browser`` reads the address the client would open
  and sends the same two requests the consent page sends, with a session token;
* the web site that publishes the client's metadata document (``publish``);
* PostgreSQL, by the router tests' SQLite database.

No connection from ChatGPT or Claude themselves is made or claimed here.
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import select, update

if os.environ.get("CI"):
    import mcp.client.oauth  # noqa: F401 - the job installs it; missing there is a failure, not a skip
else:
    pytest.importorskip("mcp.client.oauth", reason="needs backend/requirements-mcp-test.txt")

from mcp import ClientSession  # noqa: E402
from mcp.client.oauth import AuthorizationRequiredError, InMemoryOAuthStore, OAuthApp  # noqa: E402
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.models.postgres import (  # noqa: E402
    InstanceRetentionPolicy,
    OAuthGrant,
    OAuthToken,
    ProjectRetentionPolicy,
    UserRole,
)
from tests.routers.deployed_app import deployed_app  # noqa: E402
from tests.routers.oauth_flow import (  # noqa: E402
    CALLBACK,
    CLIENT,
    OAUTH,
    SHARED,
    TABLES,
    connect,
    document,
    publish,
    turn_on,
)
from tests.routers.router_app import auth, database, make_project, make_user  # noqa: E402

MCP_DIR = Path(__file__).resolve().parents[3] / "mcp"
#: The SDK puts ``cimd`` here for a client that is identified by a document.
SDK_CALLBACK = "https://assistant.example/oauth/{issuer_hash}/callback"
INITIALIZE = {
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "raw", "version": "0"}},
}


def _listener() -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    return listener


@contextlib.asynccontextmanager
async def _api_on_a_socket():
    import uvicorn

    from app.main import app

    listener = _listener()
    listener.listen()
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
    serving = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        while not server.started:
            assert not serving.done(), serving.exception()
            await asyncio.sleep(0.01)
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(serving, timeout=10)


@contextlib.asynccontextmanager
async def _mcp_server(port: int, log: Path, **environment: str):
    """``python server.py --transport http``, the image's command, with the operator's settings."""
    inherited = {name: value for name, value in os.environ.items() if not name.startswith("TESTLOOKUP_")}
    with log.open("wb") as output:
        process = subprocess.Popen(
            [sys.executable, "server.py", "--transport", "http", "--port", str(port)],
            cwd=MCP_DIR, stdout=output, stderr=subprocess.STDOUT,
            env={**inherited, "TESTLOOKUP_ENV_FILE": str(log.with_name("absent.env")), "PYTHONUTF8": "1", **environment},
        )
        try:
            async with httpx.AsyncClient(trust_env=False) as http:
                async with asyncio.timeout(90):
                    while True:
                        assert process.poll() is None, log.read_text(encoding="utf-8", errors="replace")
                        with contextlib.suppress(httpx.TransportError):
                            if (await http.get(f"http://127.0.0.1:{port}/health/live")).status_code == 200:
                                break
                        await asyncio.sleep(0.1)
            yield
        finally:
            process.terminate()
            await asyncio.to_thread(process.wait, 20)


@pytest.fixture
async def stack(monkeypatch, fake_redis, tmp_path):
    """A running API and a running MCP server that share a secret, one person, one project."""
    reserved = _listener()
    port = reserved.getsockname()[1]
    resource, other = f"http://127.0.0.1:{port}/mcp", "http://127.0.0.1:9/mcp"
    sdk_callback = SDK_CALLBACK.replace("{issuer_hash}", "cimd")
    async with database(*TABLES, InstanceRetentionPolicy, ProjectRetentionPolicy) as sessions:
        async with deployed_app(sessions, monkeypatch, fake_redis) as api, _api_on_a_socket() as base:
            turn_on(
                monkeypatch, PUBLIC_BASE_URL=base, MCP_OAUTH_RESOURCES=f"{resource},{other}",
                MCP_OAUTH_REDIRECT_URIS=f"{CALLBACK},{sdk_callback}",
            )
            publish(monkeypatch, document(redirect_uris=[CALLBACK, sdk_callback]))
            project = await make_project(sessions, name="Checkout")
            person = await make_user(sessions, UserRole.VIEWER, project)
            reserved.close()
            async with _mcp_server(
                port, tmp_path / "mcp.log", TESTLOOKUP_API_URL=base, TESTLOOKUP_MCP_OAUTH="true",
                TESTLOOKUP_MCP_RESOURCE_URL=resource, TESTLOOKUP_MCP_OAUTH_ISSUER=base,
                TESTLOOKUP_MCP_RESOURCE_SECRET=SHARED,
            ):
                yield SimpleNamespace(
                    api=api, base=base, resource=resource, other=other, sessions=sessions, person=person,
                    project=project, log=tmp_path / "mcp.log",
                )


class _Assistant:
    """The SDK's client, and what happened in the browser it would have opened."""

    def __init__(self, stack) -> None:
        self.stack = stack
        self.opened: list[str] = []
        app = OAuthApp(
            "Example Assistant", store=InMemoryOAuthStore(), redirect_uri=SDK_CALLBACK, client_metadata_url=CLIENT,
            authorization_handler=self._approve_in_browser,
        )
        #: Everything it is told: the MCP server's address.
        self.sign_in = app.auth(stack.resource, user_id="someone")

    async def _approve_in_browser(self, sign_in, challenge) -> None:
        address = (await sign_in.start_authorization(challenge)).url
        self.opened.append(address)
        asked = {name: values[0] for name, values in parse_qs(urlsplit(address).query).items()}
        headers = auth(self.stack.person)
        shown = await self.stack.api.post(f"{OAUTH}/authorize/review", headers=headers, json=asked)
        consent = shown.json()["consent"]
        assert consent, shown.text
        answered = await self.stack.api.post(f"{OAUTH}/authorize/decision", headers=headers, json={
            **asked, "decision": "approved", "project_id": consent["projects"][0]["id"], "scopes": ["project:read"],
        })
        assert answered.status_code == 200, answered.text
        await sign_in.finish_authorization(answered.json()["redirect_to"])

    async def list_projects(self) -> str:
        async with create_mcp_http_client(auth=self.sign_in) as http:
            async with streamable_http_client(self.stack.resource, http_client=http) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    result = await session.call_tool("list_projects")
        text = "".join(getattr(block, "text", "") for block in result.content)
        assert result.is_error is not True, text
        return text


async def _status_at_mcp(stack, presented: str) -> int:
    """What the running MCP server answers to a request with this token."""
    async with httpx.AsyncClient(trust_env=False) as http:
        answer = await http.post(stack.resource, json=INITIALIZE, headers={
            "Accept": "application/json, text/event-stream", "Authorization": f"Bearer {presented}"})
    if answer.status_code == 401:
        assert "resource_metadata=" in answer.headers["www-authenticate"]
    return answer.status_code


async def test_a_client_that_knows_only_the_address_signs_in_and_reads_a_project(stack):
    assistant = _Assistant(stack)

    text = await assistant.list_projects()

    assert "Checkout" in text
    [opened] = assistant.opened
    asked = {name: values[0] for name, values in parse_qs(urlsplit(opened).query).items()}
    assert opened.startswith(f"{stack.base}/oauth/authorize?")
    assert (asked["client_id"], asked["resource"], asked["code_challenge_method"]) == (CLIENT, stack.resource, "S256")
    async with stack.sessions() as db:
        grant = (await db.execute(select(OAuthGrant))).scalar_one()
    assert (grant.user_id, grant.project_id, grant.scopes, grant.resource) == (
        stack.person.id, stack.project.id, ["project:read"], stack.resource)

    # The next session uses what is stored: nobody is asked again, also after a refresh.
    before = await assistant.sign_in.get_tokens()
    renewed = await assistant.sign_in.refresh()
    assert renewed.access_token != before.access_token
    assert "Checkout" in await assistant.list_projects()
    assert len(assistant.opened) == 1

    log = stack.log.read_text(encoding="utf-8", errors="replace")
    for value in (before.access_token, renewed.access_token, renewed.refresh_token, SHARED):
        assert value not in log


async def test_a_token_for_another_server_an_expired_one_and_an_ended_one_are_refused(stack):
    """Each beside the same request that is accepted, so the refusal is about the one thing that differs."""
    ours = await connect(stack.api, stack.person, stack.project, resource=stack.resource)
    theirs = await connect(stack.api, stack.person, stack.project, resource=stack.other)
    assert await _status_at_mcp(stack, ours["access_token"]) == 200

    # Issued by the same API, to the same person, for another MCP server.
    assert await _status_at_mcp(stack, theirs["access_token"]) == 401

    # The right server's token is of no use at the API itself.
    direct = await stack.api.get("/api/v1/projects", headers={"Authorization": f"Bearer {ours['access_token']}"})
    assert direct.status_code == 401

    async with stack.sessions() as db:
        await db.execute(update(OAuthToken).values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
        await db.commit()
    assert await _status_at_mcp(stack, ours["access_token"]) == 401


async def test_a_disconnected_assistant_is_refused_and_must_ask_again(stack):
    assistant = _Assistant(stack)
    await assistant.list_projects()
    held = await assistant.sign_in.get_tokens()
    assert await _status_at_mcp(stack, held.access_token) == 200
    [connection] = (await stack.api.get(f"{OAUTH}/grants", headers=auth(stack.person))).json()["connections"]

    ended = await stack.api.delete(f"{OAUTH}/grants/{connection['id']}", headers=auth(stack.person))

    assert ended.status_code == 204
    assert await _status_at_mcp(stack, held.access_token) == 401
    with pytest.raises(AuthorizationRequiredError):
        await assistant.sign_in.refresh()
    assert "Checkout" in await assistant.list_projects(), "the person can approve it again"
    assert len(assistant.opened) == 2


async def test_with_the_switch_off_in_the_api_no_token_works_and_no_sign_in_is_offered(stack, monkeypatch):
    tokens = await connect(stack.api, stack.person, stack.project, resource=stack.resource)
    monkeypatch.setattr(settings, "MCP_OAUTH_ENABLED", False)

    assert await _status_at_mcp(stack, tokens["access_token"]) == 401
    assert (await stack.api.get("/.well-known/oauth-authorization-server")).status_code == 404
