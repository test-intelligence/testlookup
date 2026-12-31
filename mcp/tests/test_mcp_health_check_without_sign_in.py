"""``health_check`` still answers when the MCP session has no sign-in.

``/health/details`` needs a signed-in user. A stdio session started with no
credential used to read it anonymously; the tool then reported "Backend
unreachable" for a backend that was up. On a 401 the tool now reads the two
public probes (``/health/version`` and ``/health/ready``) and reports the
version and the state of the data stores.

"Backend unreachable" is said only when nothing answered (issue 983). A
backend that answered 403, 404, 422, 429 or 5xx is reported as having
answered, with the status and its likely cause.
"""

import asyncio
import sys
from pathlib import Path

import httpx
import pytest

MCP_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(MCP_DIR))


class _FakeMCP:
    def __init__(self):
        self.tools = {}

    def tool(self):
        def _register(fn):
            self.tools[fn.__name__] = fn
            return fn

        return _register


def _status_error(code: int, **answer) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "http://backend.invalid/health/details")
    return httpx.HTTPStatusError(f"{code}", request=request, response=httpx.Response(code, request=request, **answer))


@pytest.fixture
def tool(monkeypatch):
    import client
    from tools import auth

    state = {"details": None, "public": None, "public_calls": 0}

    async def _get(path, params=None):
        assert str(path) == "/health/details"
        if isinstance(state["details"], Exception):
            raise state["details"]
        return state["details"]

    async def _public_health():
        state["public_calls"] += 1
        if isinstance(state["public"], Exception):
            raise state["public"]
        return state["public"]

    monkeypatch.setattr(client, "get", _get)
    monkeypatch.setattr(client, "public_health", _public_health)
    mcp = _FakeMCP()
    auth.register(mcp)
    state["tool"] = mcp.tools["health_check"]
    return state


def test_a_signed_in_session_reads_the_detailed_route(tool):
    tool["details"] = {"status": "healthy", "version": "9.9.9", "checks": {"postgres": {"status": "ok"}}}

    result = asyncio.run(tool["tool"]())

    assert "9.9.9" in result and "postgres: ok" in result
    assert tool["public_calls"] == 0


def test_without_a_sign_in_the_public_probes_answer(tool):
    tool["details"] = _status_error(401)
    tool["public"] = {"status": "ready", "version": "9.9.9", "checks": {"redis": {"status": "ok"}}}

    result = asyncio.run(tool["tool"]())

    assert "unreachable" not in result.lower()
    assert "9.9.9" in result and "redis: ok" in result
    assert tool["public_calls"] == 1


@pytest.mark.parametrize(
    ("code", "cause"),
    [
        (403, "may not read the health details"),
        (404, "address of the web page"),
        (422, "API version"),
        (429, "limiting requests"),
        (500, "running but failing"),
        (503, "running but failing"),
    ],
)
def test_a_backend_that_answered_with_a_refusal_is_not_called_unreachable(tool, code, cause):
    """Was: "Backend unreachable" for every one of these, though the backend had answered."""
    tool["details"] = _status_error(code)

    result = asyncio.run(tool["tool"]())

    assert "unreachable" not in result.lower()
    assert f"answered, but not with its health: HTTP {code}" in result and cause in result
    assert tool["public_calls"] == 0


def test_the_refusal_carries_the_reason_as_data_the_wait_and_the_request_id(tool):
    tool["details"] = _status_error(
        429, json={"detail": "Slow `down`"}, headers={"Retry-After": "30", "X-Request-ID": "req-7"}
    )

    result = asyncio.run(tool["tool"]())

    assert "Its reason: <test-output>Slow 'down'</test-output>" in result
    assert "Wait 30 seconds" in result and result.endswith("[request_id=req-7]")


@pytest.mark.parametrize("error", [httpx.ConnectError("refused"), httpx.ConnectTimeout(""), httpx.ReadTimeout("")])
def test_a_backend_that_did_not_answer_is_unreachable(tool, error):
    tool["details"] = error

    result = asyncio.run(tool["tool"]())

    assert result.startswith("Backend unreachable: The TestLookup API at ")
    assert "TESTLOOKUP_API_URL" in result and "not the address of the web page" in result
    assert "run `health_check`" not in result, "the tool does not send the caller back to itself"
    assert tool["public_calls"] == 0


def test_a_backend_that_is_down_is_unreachable_after_the_fallback_too(tool):
    tool["details"] = _status_error(401)
    tool["public"] = httpx.ConnectError("refused")

    assert asyncio.run(tool["tool"]()).startswith("Backend unreachable")


def test_the_configured_address_is_shown_without_its_credentials(tool, monkeypatch):
    import client

    monkeypatch.setattr(client.settings, "api_url", "https://robot:s3cret@testlookup.example:8443/api/?token=abc#frag")
    tool["details"] = {"status": "healthy", "version": "9.9.9"}

    shown = asyncio.run(tool["tool"]())
    tool["details"] = httpx.ConnectError("refused")
    down = asyncio.run(tool["tool"]())

    for result in (shown, down):
        assert "https://testlookup.example:8443/api" in result
        assert not any(secret in result for secret in ("robot", "s3cret", "token", "abc", "frag"))


def test_the_public_read_takes_a_503_body_and_sends_no_credential(monkeypatch):
    import client

    seen = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.headers.get("authorization")))
        if request.url.path == "/health/version":
            return httpx.Response(200, json={"version": "9.9.9", "status": "ok"})
        return httpx.Response(503, json={"status": "not_ready", "checks": {"mongo": {"status": "error"}}})

    fake = httpx.AsyncClient(transport=httpx.MockTransport(_handler), base_url="http://backend.invalid")
    monkeypatch.setattr(client, "_get_client", lambda: fake)

    merged = asyncio.run(client.public_health())

    assert merged["version"] == "9.9.9" and merged["status"] == "not_ready"
    assert merged["checks"] == {"mongo": {"status": "error"}}
    assert seen == [("/health/version", None), ("/health/ready", None)]
