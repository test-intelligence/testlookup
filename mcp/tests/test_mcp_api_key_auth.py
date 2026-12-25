"""A TestLookup API key as an MCP credential.

The server took only a username and password (stdio) or a 30-minute access
token (network). A hosted assistant connector stores one long-lived value and
sends it as ``Authorization: Bearer``, so neither fitted: the password belongs
to a person, and the token is dead before the second conversation. Agent
identities, which sign in only with API keys, could not use the server at all.

What these tests hold:

* a network caller's ``qai_`` key is accepted only when the operator turned
  ``TESTLOOKUP_MCP_API_KEY_AUTH`` on, and then travels to the API in
  ``X-API-Key``, the one header the API reads a key from, for the check and for
  every call made with it;
* the key is checked against the API on every request and is never the session's name;
* stdio sends ``TESTLOOKUP_API_KEY`` in place of logging in, and never logs in behind it.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx
import pytest

MCP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = MCP_DIR.parent
sys.path.insert(0, str(MCP_DIR))

import client  # noqa: E402
import config  # noqa: E402
import token_verifier  # noqa: E402

#: Shaped like a key, and far too short to be one (the secret scan reads 30 characters as a real key).
FIXTURE_KEY = client.API_KEY_PREFIX + "fixture_only"
OWNER = {"id": "8f2c1e0a-owner", "username": "triage-agent", "role": "AI_AGENT", "is_active": True}


@pytest.fixture
def api_key_auth(monkeypatch):
    monkeypatch.setattr(client.settings, "mcp_api_key_auth", True)


@pytest.fixture
def backend(monkeypatch):
    """A fake API that records each request and accepts FIXTURE_KEY only in ``X-API-Key``."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.headers.get("x-api-key") != FIXTURE_KEY:
            return httpx.Response(401, json={"detail": "Could not validate credentials"})
        if request.url.path == "/api/v1/auth/me":
            return httpx.Response(200, json=OWNER)
        return httpx.Response(200, json=[])

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://backend")
    monkeypatch.setattr(client, "_client", http)
    monkeypatch.setattr(client, "_auth_client", http)
    return seen


def test_the_key_prefix_is_the_one_the_api_mints():
    """The server recognises a key by its prefix; if the API ever mints another, keys would be checked as tokens."""
    source = (REPO_ROOT / "backend" / "app" / "routers" / "api_keys.py").read_text(encoding="utf-8")
    assert f'raw_key = f"{client.API_KEY_PREFIX}{{secrets.token_urlsafe(' in source


def test_the_api_reads_a_key_from_the_header_the_server_sends_it_in():
    source = (REPO_ROOT / "backend" / "app" / "core" / "deps.py").read_text(encoding="utf-8")
    assert f'alias="{client.API_KEY_HEADER}"' in source


def test_api_key_sign_in_is_off_unless_the_operator_turns_it_on(monkeypatch, tmp_path):
    for name in ("TESTLOOKUP_MCP_API_KEY_AUTH", "TESTLOOKUP_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(config.ENV_FILE_VARIABLE, str(tmp_path / "absent.env"))

    defaults = config.Settings()

    assert defaults.mcp_api_key_auth is False
    assert defaults.api_key == ""
    assert client.settings.mcp_api_key_auth is False
    assert client.is_api_key(FIXTURE_KEY) is False


def test_with_it_off_a_key_is_checked_as_an_access_token_and_refused(backend):
    """Off means off: the key is not moved to ``X-API-Key``, so the API refuses it like any malformed token."""
    verified = asyncio.run(token_verifier.TestLookupTokenVerifier().verify_token(FIXTURE_KEY))

    assert verified is None
    assert [request.headers.get("authorization") for request in backend] == [f"Bearer {FIXTURE_KEY}"]
    assert all("x-api-key" not in request.headers for request in backend)


def test_with_it_on_a_key_is_checked_in_the_api_key_header_and_names_its_owner(api_key_auth, backend):
    verified = asyncio.run(token_verifier.TestLookupTokenVerifier().verify_token(FIXTURE_KEY))

    assert [(request.method, request.url.path) for request in backend] == [("GET", "/api/v1/auth/me")]
    assert backend[0].headers["x-api-key"] == FIXTURE_KEY
    # Never both: a key in the Authorization header is what the API refuses.
    assert "authorization" not in backend[0].headers

    assert verified is not None
    assert verified.token == FIXTURE_KEY
    assert verified.subject == OWNER["id"]
    assert verified.scopes == []
    # The API enforces the key's own expiry; nothing here pretends to know it.
    assert verified.expires_at is None
    assert verified.claims == {"username": "triage-agent", "role": "AI_AGENT", "credential": "api_key"}


def test_the_session_is_named_by_a_digest_and_never_by_the_key(api_key_auth, backend):
    """The SDK keeps ``client_id`` in its session table and logs it; the key must not be readable from it."""
    verifier = token_verifier.TestLookupTokenVerifier()
    first = asyncio.run(verifier.verify_token(FIXTURE_KEY))
    again = asyncio.run(verifier.verify_token(FIXTURE_KEY))

    assert first.client_id == again.client_id == token_verifier.api_key_session_id(FIXTURE_KEY)
    assert first.client_id.startswith("api-key:") and len(first.client_id) == len("api-key:") + 32
    assert FIXTURE_KEY not in first.client_id and FIXTURE_KEY[len(client.API_KEY_PREFIX):] not in first.client_id
    assert token_verifier.api_key_session_id(FIXTURE_KEY + "x") != first.client_id


def test_a_session_name_is_of_no_use_outside_the_process_that_made_it(monkeypatch):
    """A session name that reaches a log must not let anyone test a guessed key.

    The name was a plain SHA-256 of the key, so whoever read one could check
    any candidate key against it. It now mixes in a value made when the process
    starts: another process, or this server after a restart, names the same key
    differently, and a name cannot be worked out from a key alone.
    """
    assert len(token_verifier._PROCESS_NONCE) == 32
    here = token_verifier.api_key_session_id(FIXTURE_KEY)

    monkeypatch.setattr(token_verifier, "_PROCESS_NONCE", bytes(32))
    elsewhere = token_verifier.api_key_session_id(FIXTURE_KEY)
    assert elsewhere != here
    # Still one name per key inside one process, which is what a session needs.
    assert elsewhere == token_verifier.api_key_session_id(FIXTURE_KEY)

    monkeypatch.setattr(token_verifier, "_PROCESS_NONCE", bytes([1]) * 32)
    assert token_verifier.api_key_session_id(FIXTURE_KEY) not in {here, elsewhere}


def test_the_key_is_checked_on_every_request_with_no_cache(api_key_auth, backend):
    verifier = token_verifier.TestLookupTokenVerifier()
    for _ in range(3):
        asyncio.run(verifier.verify_token(FIXTURE_KEY))

    assert len(backend) == 3


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(401, json={"detail": "revoked"}),
        httpx.Response(403, json={"detail": "This API key's scopes do not include 'project:read'"}),
        httpx.Response(200, json={**OWNER, "is_active": False}),
        httpx.Response(200, json={"username": "no-id", "is_active": True}),
        httpx.Response(200, json=["not", "a", "profile"]),
        httpx.Response(200, content=b"not json"),
    ],
    ids=["revoked", "no-read-scope", "inactive-owner", "no-user-id", "not-an-object", "not-json"],
)
def test_a_key_the_api_does_not_vouch_for_is_refused(api_key_auth, monkeypatch, answer):
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: answer), base_url="http://backend")
    monkeypatch.setattr(client, "_auth_client", http)

    assert asyncio.run(token_verifier.TestLookupTokenVerifier().verify_token(FIXTURE_KEY)) is None


def test_an_unreachable_api_refuses_the_key_instead_of_letting_it_through(api_key_auth, monkeypatch):
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(unreachable), base_url="http://backend")
    monkeypatch.setattr(client, "_auth_client", http)

    assert asyncio.run(token_verifier.TestLookupTokenVerifier().verify_token(FIXTURE_KEY)) is None


def test_an_access_token_is_still_checked_as_a_token_when_keys_are_on(api_key_auth, monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(401, json={"detail": "invalid"})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://backend")
    monkeypatch.setattr(client, "_auth_client", http)

    assert asyncio.run(token_verifier.TestLookupTokenVerifier().verify_token("eyJ.not.a-key")) is None
    assert seen[0].headers["authorization"] == "Bearer eyJ.not.a-key"
    assert "x-api-key" not in seen[0].headers


def test_a_network_callers_key_is_forwarded_in_the_header_it_was_checked_in(api_key_auth, backend, monkeypatch):
    monkeypatch.setattr(client, "_request_access_token", lambda: FIXTURE_KEY)
    monkeypatch.setattr(client, "_stdio_access_token", "configured-stdio-token")

    asyncio.run(client.get(client.path("/api/v1/projects")))
    asyncio.run(client.post(client.path("/api/v1/projects"), json_body={"name": "p"}, extra_headers={
        "X-API-Key": "smuggled", "Authorization": "Bearer smuggled", "Idempotency-Key": "abc"}))

    for request in backend:
        assert request.headers["x-api-key"] == FIXTURE_KEY
        assert "authorization" not in request.headers
    assert backend[1].headers["idempotency-key"] == "abc"


def test_a_refused_network_key_is_final_and_no_login_stands_in_for_it(api_key_auth, monkeypatch):
    """A 401 on a caller's own key must not fall back to the server's configured account."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(401, json={"detail": "revoked"})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://backend")
    monkeypatch.setattr(client, "_client", http)
    monkeypatch.setattr(client, "_request_access_token", lambda: FIXTURE_KEY)
    monkeypatch.setattr(client.settings, "username", "configured-user")
    monkeypatch.setattr(client.settings, "password", "configured-value")

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(client.get(client.path("/api/v1/projects")))

    assert [(request.method, request.url.path) for request in seen] == [("GET", "/api/v1/projects")]


# ── stdio: TESTLOOKUP_API_KEY ─────────────────────────────────────────────────


@pytest.fixture
def stdio_key(monkeypatch):
    monkeypatch.setattr(client, "_request_access_token", lambda: None)
    monkeypatch.setattr(client, "_stdio_access_token", None)
    monkeypatch.setattr(client.settings, "api_key", FIXTURE_KEY)
    # Both configured: the key wins and the account is never signed in.
    monkeypatch.setattr(client.settings, "username", "configured-user")
    monkeypatch.setattr(client.settings, "password", "configured-value")


def test_stdio_sends_the_configured_key_and_never_logs_in(stdio_key, backend):
    asyncio.run(client.get(client.path("/api/v1/projects")))

    assert [(request.method, request.url.path) for request in backend] == [("GET", "/api/v1/projects")]
    assert backend[0].headers["x-api-key"] == FIXTURE_KEY
    assert "authorization" not in backend[0].headers
    assert client._stdio_access_token is None


def test_stdio_does_not_answer_a_refused_key_by_logging_in(stdio_key, monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(401, json={"detail": "expired"})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://backend")
    monkeypatch.setattr(client, "_client", http)

    for call in (
        client.get(client.path("/api/v1/projects")),
        client.post(client.path("/api/v1/projects"), json_body={}),
        client.put(client.path("/api/v1/projects"), json_body={}),
        client.patch(client.path("/api/v1/projects"), json_body={}),
        client.delete(client.path("/api/v1/projects")),
    ):
        with pytest.raises(httpx.HTTPStatusError):
            asyncio.run(call)

    assert [request.url.path for request in seen] == ["/api/v1/projects"] * 5
    assert all(request.headers["x-api-key"] == FIXTURE_KEY for request in seen)


def test_a_configured_stdio_key_is_never_a_network_callers_identity(stdio_key, backend, monkeypatch):
    """A network request uses the caller's credential even on a server that has a key of its own configured."""
    monkeypatch.setattr(client, "_request_access_token", lambda: "callers-own-token")

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(client.get(client.path("/api/v1/projects")))

    assert backend[0].headers["authorization"] == "Bearer callers-own-token"
    assert "x-api-key" not in backend[0].headers


def _registered_auth_tools() -> dict:
    from tools import auth

    class Recorder:
        def __init__(self) -> None:
            self.tools: dict = {}

        def tool(self, *args, **kwargs):
            def decorate(function):
                self.tools[function.__name__] = function
                return function

            return decorate

    recorder = Recorder()
    auth.register(recorder)
    return recorder.tools


def test_the_login_tool_says_why_it_cannot_sign_in_over_a_configured_key(stdio_key, backend):
    answer = asyncio.run(_registered_auth_tools()["login"]("someone", "their-value"))

    assert "TESTLOOKUP_API_KEY" in answer
    assert backend == []
    assert client._stdio_access_token is None


def test_health_check_says_so_when_the_configured_key_is_refused(stdio_key, monkeypatch):
    """With a key configured, a 401 means the key was refused; the public probes alone would read as healthy."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health/details":
            return httpx.Response(401, json={"detail": "expired"})
        return httpx.Response(200, json={"status": "healthy", "version": "0.0.0"})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://backend")
    monkeypatch.setattr(client, "_client", http)
    monkeypatch.setattr(client.settings, "username", "")
    monkeypatch.setattr(client.settings, "password", "")

    answer = asyncio.run(_registered_auth_tools()["health_check"]())

    assert "were not accepted (HTTP 401)" in answer


def test_a_key_sent_over_plain_http_to_another_machine_is_warned_about(stdio_key, backend, monkeypatch, caplog):
    monkeypatch.setattr(client, "_plain_http_warned", False)
    monkeypatch.setattr(client.settings, "api_url", "http://testlookup.internal.example:8000")

    with caplog.at_level("WARNING", logger="testlookup.mcp.client"):
        asyncio.run(client.get(client.path("/api/v1/projects")))

    warnings = [record.getMessage() for record in caplog.records if "plain http" in record.getMessage()]
    assert len(warnings) == 1 and "API key" in warnings[0]
    assert FIXTURE_KEY not in warnings[0]
