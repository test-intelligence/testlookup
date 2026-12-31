"""The server works when it is given the address of the web page (issue 990).

Before: the Claude Desktop extension asked for "the TestLookup address", people
entered the address they open in a browser, and every tool answered "it is not
the TestLookup API". On Docker Compose the page is on port 3000 and the API on
port 8000.

Now, when the configured address answers with a web page, the server looks for
the API that page belongs to (``find_api.py``), checks it with the public
``/health/version`` probe, and uses it. This file starts real web servers and a
real API on this machine and holds, through the real server's tools:

* a web address that passes ``/api`` and ``/health`` on (the production web
  server): works as it is, and nothing is looked for;
* a web page whose build names another API address: that address is found from
  the page, checked and used;
* the Docker Compose layout (the page passes on ``/api`` only, the API is on
  another port of the same host): the API's port is found; where it cannot be
  reached, the tools keep working through the page and ``health_check`` says why
  it has no health;
* an API address: used as it is, and nothing is looked for;
* an address from which nothing can be worked out: one sentence says what to
  enter;
* no credential is sent by the search, a write is never repeated by the server,
  a network caller's credential never leaves the configured address, and
  ``https`` is never exchanged for ``http``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.mcpserver.exceptions import ToolError

MCP_DIR = Path(__file__).resolve().parents[1]
ROOT = MCP_DIR.parent
sys.path.insert(0, str(MCP_DIR))

import client  # noqa: E402
import find_api  # noqa: E402
import server  # noqa: E402

KEY = "qai_test_only_address_key"  # made up, and short enough that no scanner reads it as a key
PROJECT = {"id": "11111111-1111-4111-8111-111111111111", "name": "Checkout", "slug": "checkout",
           "created_at": "2026-12-01T00:00:00Z"}
#: The page as the repository ships it: ``connect-src 'self'``.
INDEX = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")


def _closed_port() -> int:
    """A port of this machine that nothing listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class _Server:
    """An HTTP server on this machine that records what it was asked and with which key."""

    def __init__(self):
        outer = self
        self.seen: list[tuple[str, str, str | None]] = []

        class Handler(BaseHTTPRequestHandler):
            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                outer.seen.append((self.command, self.path, self.headers.get("X-API-Key")))
                headers = {name.lower(): value for name, value in self.headers.items()}
                status, kind, answer = outer.answer(self.command, self.path, headers, body)
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle  # noqa: N815

            def log_message(self, *_):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.http.server_port
        self.address = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def answer(self, method: str, path: str, headers: dict, body: bytes) -> tuple[int, str, bytes]:
        raise NotImplementedError

    def asked(self, path: str | None = None) -> list[tuple[str, str, str | None]]:
        return [entry for entry in self.seen if path is None or entry[1].split("?", 1)[0] == path]

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()


def _json(status: int, body) -> tuple[int, str, bytes]:
    return status, "application/json", json.dumps(body).encode()


class Api(_Server):
    """The TestLookup API, as far as these tests ask it: the public probes, the health details and two project routes."""

    def answer(self, method, path, headers, body):
        route = path.split("?", 1)[0]
        signed_in = headers.get("x-api-key") == KEY
        if route == "/health/version":
            return _json(200, {"status": "ok", "service": "TestLookup", "version": "9.9.9", "env": "test"})
        if route == "/health/ready":
            return _json(200, {"status": "ok", "checks": {"postgres": {"status": "ok"}}})
        if not signed_in:
            return _json(401, {"detail": "Not authenticated"})
        if route == "/health/details":
            return _json(200, {"status": "ok", "version": "9.9.9", "env": "test", "checks": {"postgres": {"status": "ok"}}})
        if route == "/api/v1/projects" and method == "GET":
            return _json(200, [PROJECT])
        if route == "/api/v1/projects" and method == "POST":
            return _json(201, PROJECT | json.loads(body))
        return _json(404, {"detail": "Not Found"})


class Web(_Server):
    """A web server for the TestLookup page.

    ``passes_on``: the path prefixes it hands to ``api``, as nginx
    (``/api/``, ``/health/``) or the Vite dev server (``/api``) do. Every
    other ``GET`` is answered with the page, and any other method with the
    web server's own 405 page. ``page`` is the HTML it serves.
    """

    def __init__(self, api: Api | None = None, passes_on: tuple[str, ...] = (), page: str = INDEX):
        self.api, self.passes_on, self.page = api, passes_on, page
        super().__init__()

    def answer(self, method, path, headers, body):
        if self.api is not None and path.startswith(self.passes_on):
            request = urllib.request.Request(
                self.api.address + path, data=body or None, method=method,
                headers={name: value for name, value in headers.items() if name in ("x-api-key", "content-type")},
            )
            try:
                with urllib.request.urlopen(request, timeout=10) as passed:  # noqa: S310 - this machine only
                    return passed.status, passed.headers.get("Content-Type"), passed.read()
            except urllib.error.HTTPError as refused:
                return refused.code, refused.headers.get("Content-Type"), refused.read()
        if method != "GET":
            return 405, "text/html", b"<html><body><h1>405 Not Allowed</h1></body></html>"
        return 200, "text/html", self.page.encode()


def _built_for(api_address: str) -> str:
    """The page of a build with ``VITE_API_BASE_URL`` set: what ``frontend/src/lib/cspConnectSources.ts`` writes."""
    websocket = api_address.replace("https:", "wss:").replace("http:", "ws:")
    assert "connect-src 'self'" in INDEX
    return INDEX.replace("connect-src 'self'", f"connect-src 'self' {api_address} {websocket}")


@pytest.fixture
def servers():
    started: list[_Server] = []

    def start(kind, *args, **kwargs):
        started.append(kind(*args, **kwargs))
        return started[-1]

    yield start
    for one in started:
        one.close()


@pytest.fixture
def given(monkeypatch):
    """Configure the real server with an address and the key, as the extension does, and call its tools.

    Returns ``call(address, [(tool, arguments), ...])`` -> the text of each answer; for a tool error, its
    message without the SDK's "Error executing tool <name>: " in front.
    """
    for name, value in {"api_key": KEY, "username": "", "password": "", "mcp_read_only": False,
                        "mcp_find_api_address": True, "auth_timeout": 5.0}.items():
        monkeypatch.setattr(client.settings, name, value)
    for name, value in {"_client": None, "_auth_client": None, "_entered_api_url": None, "_address_found_how": None,
                        "_health_routes_missing": False, "_address_searched_at": None, "_stdio_access_token": None,
                        "_address_changes": 0, "_address_search": asyncio.Lock(), "_retired_clients": []}.items():
        monkeypatch.setattr(client, name, value)
    monkeypatch.setattr(client, "_request_access_token", lambda: None)
    # Nothing on this machine's real port 8000 takes part in a test.
    monkeypatch.setattr(find_api, "COMPOSE_API_PORT", _closed_port())

    def call(address: str, calls: list[tuple[str, dict]]) -> list[str]:
        monkeypatch.setattr(client.settings, "api_url", address)

        async def go():
            answers = []
            try:
                for tool, arguments in calls:
                    try:
                        result = await server.mcp.call_tool(tool, arguments)
                    except ToolError as refused:
                        answers.append(str(refused).removeprefix(f"Error executing tool {tool}: "))
                    else:
                        answers.append(result.content[0].text)
            finally:
                for http in [client._client, client._auth_client, *client._retired_clients]:
                    if http is not None and not http.is_closed:
                        await http.aclose()
                for name in ("_client", "_auth_client"):
                    monkeypatch.setattr(client, name, None)
            return answers

        return asyncio.run(go())

    return call


# ── A web address that is also an API address ────────────────────────────────


def test_a_web_address_that_passes_api_and_health_on_works_and_nothing_is_looked_for(servers, given):
    api = servers(Api)
    web = servers(Web, api, ("/api/", "/health/"))

    projects, health = given(web.address, [("list_projects", {}), ("health_check", {})])

    assert "Checkout" in projects
    assert "**Version:** 9.9.9" in health and f"**API URL:** {web.address}" in health
    assert "worked out" not in health
    assert client.settings.api_url == web.address
    assert web.asked("/") == [] and api.asked("/health/version") == [], "no search was made"


def test_an_api_address_is_used_as_it_is_and_nothing_is_looked_for(servers, given):
    api = servers(Api)

    projects, health = given(api.address, [("list_projects", {}), ("health_check", {})])

    assert "Checkout" in projects and f"**API URL:** {api.address}" in health and "worked out" not in health
    assert [path for _, path, _ in api.seen] == ["/api/v1/projects", "/health/details"]


# ── The page says where its API is ───────────────────────────────────────────


def test_a_page_built_for_an_api_at_another_address_leads_to_it(servers, given, caplog):
    api = servers(Api)
    web = servers(Web, page=_built_for(api.address))

    with caplog.at_level(logging.WARNING, logger="testlookup.mcp.client"):
        projects, health, me = given(web.address, [("list_projects", {}), ("health_check", {}), ("whoami", {})])

    # The first call already answers: the search ran and the request was sent again to the API.
    assert "Checkout" in projects
    note = f"(worked out from {web.address} in TESTLOOKUP_API_URL: the address the web page calls its API at)"
    assert f"**API URL:** {api.address} {note}" in health
    assert f"**API address:** {api.address} {note}" in me
    assert client.settings.api_url == api.address

    # One search, and it carried no key: the page was read and the probe asked without one.
    assert web.asked("/") == [("GET", "/", None)]
    assert api.asked("/health/version") == [("GET", "/health/version", None)]
    # Every request after it went to the API.
    assert [path for _, path, _ in web.seen] == ["/api/v1/projects", "/health/version", "/"]

    said = [record.getMessage() for record in caplog.records]
    assert len(said) == 1 and web.address in said[0] and api.address in said[0]
    assert "Set TESTLOOKUP_API_URL to that address" in said[0] and KEY not in said[0]


def test_two_requests_that_meet_the_page_at_once_search_once_and_both_answer(servers, given, monkeypatch):
    api = servers(Api)
    web = servers(Web, page=_built_for(api.address))
    monkeypatch.setattr(client.settings, "api_url", web.address)

    async def both():
        try:
            return await asyncio.gather(server.mcp.call_tool("list_projects", {}), server.mcp.call_tool("list_projects", {}))
        finally:
            for http in [client._client, client._auth_client, *client._retired_clients]:
                if http is not None and not http.is_closed:
                    await http.aclose()
            monkeypatch.setattr(client, "_client", None)

    first, second = asyncio.run(both())

    assert "Checkout" in first.content[0].text and "Checkout" in second.content[0].text
    assert len(web.asked("/")) == 1 and len(api.asked("/health/version")) == 1
    assert len(api.asked("/api/v1/projects")) == 2


def test_the_page_the_repository_ships_names_no_other_address_and_a_split_build_names_one():
    assert find_api.hinted_origins(INDEX) == []
    assert find_api.hinted_origins(_built_for("https://api.testlookup.example.com")) == ["https://api.testlookup.example.com"]
    # The policy in the response header is read too; WebSocket origins, 'self' and wildcards are not addresses.
    header = "default-src 'self'; connect-src 'self' wss://live.example.com https://*.example.com https://api.example.com:8443"
    assert find_api.hinted_origins("", header) == ["https://api.example.com:8443"]


# ── Docker Compose: the page on one port, the API on another ─────────────────


def test_the_compose_layout_is_found_on_the_apis_port(servers, given, monkeypatch):
    api = servers(Api)
    web = servers(Web, api, ("/api",))
    monkeypatch.setattr(find_api, "COMPOSE_API_PORT", api.port)

    projects, health = given(web.address, [("list_projects", {}), ("health_check", {})])

    # /api is passed on, so the first tool works through the page; the search starts only when the page
    # answers for the health routes, which it does not pass on.
    assert "Checkout" in projects
    assert [path for _, path, _ in web.seen] == ["/api/v1/projects", "/health/details", "/health/version", "/"]
    # The health routes are not passed on: the page answers, the API's port is found and asked again.
    assert "**Version:** 9.9.9" in health
    assert (
        f"**API URL:** {api.address} (worked out from {web.address} in TESTLOOKUP_API_URL: "
        f"port {api.port} of the same host, where Docker Compose puts the API)"
    ) in health
    assert client.settings.api_url == api.address


def test_where_the_apis_port_cannot_be_reached_the_tools_work_through_the_page_and_health_check_says_so(servers, given):
    api = servers(Api)
    web = servers(Web, api, ("/api",))

    projects, health, again = given(web.address, [("list_projects", {}), ("health_check", {}), ("list_projects", {})])

    assert "Checkout" in projects and "Checkout" in again
    assert health.startswith(
        f"The TestLookup API answers through {web.address}, but that address is the web page's: it passes /api on "
        "to the API and not /health, so there is no health to show here. The other tools work. To read the "
        "health, set TESTLOOKUP_API_URL to the API's own address."
    )
    assert client.settings.api_url == web.address
    assert "not the TestLookup API" not in health


# ── Nothing can be worked out ────────────────────────────────────────────────


def test_an_address_that_leads_to_no_api_is_answered_with_what_to_enter(servers, given):
    web = servers(Web)

    first, second = given(web.address, [("list_projects", {}), ("list_projects", {})])

    assert first == (
        f"{web.address} answered HTTP 200, but the answer was a web page, so it is not the TestLookup API. "
        "The API's address could not be worked out from it: set TESTLOOKUP_API_URL (the \"TestLookup address\" "
        "field of the Claude Desktop extension) to the address of the TestLookup API, which for Docker Compose on "
        "this computer is http://localhost:8000."
    )
    assert client.settings.api_url == web.address
    # A second call within the minute does not search again, and still says what is wrong.
    assert len(web.asked("/")) == 1
    assert "it is not the TestLookup API" in second and "Check TESTLOOKUP_API_URL" in second


def test_something_that_only_looks_like_the_probe_is_not_taken_for_the_api(servers, given):
    class Lookalike(_Server):
        def answer(self, method, path, headers, body):
            if path == "/health/version":
                return _json(200, {"status": "ok"})  # no service, no version
            return 200, "text/html", b"<html></html>"

    other = servers(Lookalike)
    web = servers(Web, page=_built_for(other.address))

    (answer,) = given(web.address, [("list_projects", {})])

    assert "could not be worked out" in answer and client.settings.api_url == web.address
    assert all(key is None for _, _, key in other.seen), "the key was never sent there"


def test_the_api_itself_answering_one_route_with_a_page_is_not_told_to_enter_another_address(servers, given):
    class ApiWithAPage(Api):
        def answer(self, method, path, headers, body):
            if path == "/api/v1/projects":
                return 200, "text/html", b"<html><body>maintenance</body></html>"
            return super().answer(method, path, headers, body)

    api = servers(ApiWithAPage)

    answer, health = given(api.address, [("list_projects", {}), ("health_check", {})])

    # The address answers the probe, so it is the API: the old advice stands and nothing is switched.
    assert "the answer was a web page" in answer and "could not be worked out" not in answer
    assert client.settings.api_url == api.address and "**Version:** 9.9.9" in health and "worked out" not in health
    assert api.asked("/health/version") == [("GET", "/health/version", None)]


def test_a_failing_web_server_is_reported_as_it_was_and_starts_no_search(servers, given):
    class Failing(_Server):
        def answer(self, method, path, headers, body):
            return 502, "text/html", b"<html><body><h1>502 Bad Gateway</h1></body></html>"

    web = servers(Failing)

    (answer,) = given(web.address, [("list_projects", {})])

    assert answer.startswith("TestLookup API returned HTTP 502") and "could not be worked out" not in answer
    assert [path for _, path, _ in web.seen] == ["/api/v1/projects"]


def test_a_web_servers_own_404_page_starts_the_search_too(servers, given):
    class NoSuchPage(_Server):
        def __init__(self, page):
            self.page = page
            super().__init__()

        def answer(self, method, path, headers, body):
            if path == "/":
                return 200, "text/html", self.page.encode()
            return 404, "text/html", b"<html><body><h1>404 Not Found</h1></body></html>"

    api = servers(Api)
    web = servers(NoSuchPage, _built_for(api.address))

    (projects,) = given(web.address, [("list_projects", {})])
    assert "Checkout" in projects and client.settings.api_url == api.address


def test_a_404_page_that_leads_nowhere_says_what_to_enter_and_keeps_the_status(servers, given):
    class NoSuchPage(_Server):
        def answer(self, method, path, headers, body):
            return 404, "text/html", b"<html><body><h1>404 Not Found</h1></body></html>"

    web = servers(NoSuchPage)

    (answer,) = given(web.address, [("list_projects", {})])

    assert answer.startswith("TestLookup API returned HTTP 404")
    assert answer.endswith(client.WHAT_TO_ENTER)
    assert "check that TESTLOOKUP_API_URL is the address" not in answer, "the old advice is not said beside the new"


def test_only_the_start_of_a_page_is_read_and_a_source_that_is_no_address_is_passed_over():
    long_page = "<html>" + " " * (find_api.PAGE_BYTES + 10) + _built_for("https://api.example.com")
    served: list[int] = []

    def web(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/":
            served.append(1)
            return httpx.Response(200, headers={"content-type": "text/html"}, text=long_page)
        return httpx.Response(404, headers={"content-type": "text/html"}, text="")

    assert asyncio.run(find_api.work_out("https://testlookup.example.com", transport=httpx.MockTransport(web))) is None
    assert served == [1]
    assert find_api.hinted_origins(_built_for("https://[not-an-address")) == []


def test_a_page_that_cannot_be_fetched_ends_the_search_quietly():
    def web(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    assert asyncio.run(find_api.work_out("http://localhost:3000", transport=httpx.MockTransport(web))) is None


def test_with_the_search_switched_off_only_the_configured_address_is_asked(servers, given, monkeypatch):
    api = servers(Api)
    web = servers(Web, page=_built_for(api.address))
    monkeypatch.setattr(client.settings, "mcp_find_api_address", False)

    (answer,) = given(web.address, [("list_projects", {})])

    assert "it is not the TestLookup API" in answer and "Check TESTLOOKUP_API_URL" in answer
    assert [path for _, path, _ in web.seen] == ["/api/v1/projects"] and api.seen == []


# ── What the search never does ───────────────────────────────────────────────


def test_a_request_that_changes_something_is_not_sent_again_by_the_server(servers, given):
    api = servers(Api)
    web = servers(Web, page=_built_for(api.address))
    create = ("create_project", {"name": "Payments", "slug": "payments"})

    first, second = given(web.address, [create, create])

    assert first == (
        f"{web.address} answered this request with a web page, so nothing was changed. The TestLookup API was "
        f"found at {api.address} and is used from now on: repeat this call."
    )
    assert "Project **" in second and "Payments" in second
    assert [(method, path) for method, path, _ in api.asked("/api/v1/projects")] == [("POST", "/api/v1/projects")]


def test_a_network_callers_credential_stays_with_the_configured_address(servers, given, monkeypatch):
    api = servers(Api)
    web = servers(Web, page=_built_for(api.address))
    monkeypatch.setattr(client, "_request_access_token", lambda: "a-callers-own-token")

    (answer,) = given(web.address, [("list_projects", {})])

    assert "it is not the TestLookup API" in answer
    assert client.settings.api_url == web.address and api.seen == [] and web.asked("/") == []


@pytest.mark.parametrize(
    ("entered", "candidate", "may"),
    [
        ("https://testlookup.example.com", "https://api.example.com", True),
        ("https://testlookup.example.com", "http://testlookup.example.com:8000", False),  # never https to http
        ("https://testlookup.example.com", "http://api.example.com", False),
        ("http://testlookup.example.com", "http://api.example.com", False),  # plain http only on the same host
        ("http://testlookup.example.com:3000", "http://testlookup.example.com:8000", True),
        ("http://localhost:3000", "http://127.0.0.1:8000", True),  # both are this machine
        ("http://localhost:3000", "https://api.example.com", True),
        ("http://localhost:3000", "ftp://localhost", False),
    ],
)
def test_which_address_a_key_entered_for_another_may_be_sent_to(entered, candidate, may):
    assert find_api.allowed(httpx.URL(entered), httpx.URL(candidate)) is may


def test_an_address_the_key_may_not_go_to_is_not_even_asked():
    asked: list[str] = []

    def web(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if request.url.host == "testlookup.example.com" and request.url.path == "/":
            return httpx.Response(200, headers={"content-type": "text/html"}, text=_built_for("http://api.example.com"))
        if request.url.host == "testlookup.example.com":
            return httpx.Response(200, headers={"content-type": "text/html"}, text=INDEX)
        return httpx.Response(200, json={"status": "ok", "service": "TestLookup", "version": "1"})

    found = asyncio.run(find_api.work_out("https://testlookup.example.com", transport=httpx.MockTransport(web)))

    assert found is None
    assert all(httpx.URL(url).host == "testlookup.example.com" for url in asked), asked
    # The same-host guess keeps https, and an http page's guess keeps http.
    assert f"https://testlookup.example.com:{find_api.COMPOSE_API_PORT}/health/version" in asked


def test_a_redirect_is_not_followed_and_does_not_count_as_the_api():
    def web(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://elsewhere.example.com/health/version"})

    assert asyncio.run(find_api.work_out("https://testlookup.example.com", transport=httpx.MockTransport(web))) is None


def test_an_address_that_cannot_be_read_is_not_searched():
    for entered in ("", "localhost:8000", "ftp://testlookup.example.com", "http://"):
        assert asyncio.run(find_api.work_out(entered, transport=httpx.MockTransport(lambda _r: httpx.Response(500)))) is None


def test_the_setting_that_switches_the_search_off_is_on_unless_set(monkeypatch):
    from config import Settings

    for name in [name for name in os.environ if name.startswith("TESTLOOKUP_")]:
        monkeypatch.delenv(name)
    assert Settings(_env_file=None).mcp_find_api_address is True
    monkeypatch.setenv("TESTLOOKUP_MCP_FIND_API_ADDRESS", "false")
    assert Settings(_env_file=None).mcp_find_api_address is False


# ── The extension, given the web address ─────────────────────────────────────


def _extension_environment(address: str, tmp_path: Path) -> dict[str, str]:
    """The variables the Claude Desktop extension starts the server with, from its manifest."""
    manifest = json.loads((ROOT / "integrations" / "assistants" / "claude-desktop" / "manifest.json").read_text(encoding="utf-8"))
    entered = {"address": address, "api_key": KEY, "read_only": "true"}
    filled = {}
    for name, value in manifest["server"]["mcp_config"]["env"].items():
        for field, text in entered.items():
            value = value.replace("${user_config.%s}" % field, text)
        filled[name] = value
    assert filled["TESTLOOKUP_API_URL"] == address and filled["TESTLOOKUP_API_KEY"] == KEY
    empty = tmp_path / "no-settings.env"
    empty.write_text("", encoding="utf-8")
    return filled | {"TESTLOOKUP_ENV_FILE": str(empty)}


@pytest.mark.parametrize("layout", ["the page names the API", "compose"])
def test_the_server_started_as_the_extension_starts_it_connects_when_given_the_web_address(servers, tmp_path, layout):
    api = servers(Api)
    if layout == "compose":
        web = servers(Web, api, ("/api",))
    else:
        web = servers(Web, page=_built_for(api.address))
    inherited = {name: value for name, value in os.environ.items() if not name.startswith(("TESTLOOKUP_", "PYTHONPATH"))}
    parameters = StdioServerParameters(
        command=sys.executable, args=["-B", str(MCP_DIR / "server.py")], cwd=str(tmp_path),
        env=inherited | _extension_environment(web.address, tmp_path),
    )

    async def use():
        async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            projects = (await session.call_tool("list_projects", {})).content[0].text
            me = (await session.call_tool("whoami", {})).content[0].text
            return projects, me

    projects, me = asyncio.run(asyncio.wait_for(use(), 60))

    assert "Checkout" in projects
    if layout == "compose":
        # The page passes /api on: the tools work through the address that was entered.
        assert f"**API address:** {web.address}" in me
    else:
        assert f"**API address:** {api.address} (worked out from {web.address} in TESTLOOKUP_API_URL" in me
    assert ("GET", "/api/v1/projects", KEY) in api.seen
