"""OAuth sign-in on the MCP server: what it tells a client, and which tokens it takes.

ChatGPT on the web and the vendors' directories accept no key and no fixed
header. They connect only to a server whose 401 says where a person signs in.
With ``TESTLOOKUP_MCP_OAUTH`` on, this server is that: an OAuth protected
resource, with TestLookup's API as the authorization server.

What these tests hold:

* off (the default) nothing changes, down to the bytes of the 401;
* on, the 401 and the metadata carry what a client needs, at both addresses clients ask at;
* a token travels to the API with this server's proof, in the format the API checks;
* a token for another server, an expired one and a revoked one are refused;
* a session token and an API key keep working beside it.

The API is a stand-in here. ``backend/tests/integration/
test_mcp_oauth_sign_in_end_to_end.py`` runs the whole sign-in against the real one.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

MCP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = MCP_DIR.parent
sys.path.insert(0, str(MCP_DIR))
sys.path.insert(0, str(MCP_DIR / "tests"))

import client  # noqa: E402
import config  # noqa: E402
import token_verifier  # noqa: E402
from test_mcp_streamable_http import INITIALIZE, JSON_HEADERS, _access_token, _in_process, _profile  # noqa: E402

RESOURCE = "http://localhost:8002/mcp"
ISSUER = "https://testlookup.example.com"
#: What the two servers share. Not a secret of anything.
SHARED = "only-for-tests-" * 3
#: Shaped like a token, and far too short to be one.
TOKEN = "tlat_fixture"
KEY = "qai_fixture"
#: Everything the stand-in API answers about a live token.
LIVE = {
    "active": True, "token_type": "Bearer", "iss": ISSUER, "aud": RESOURCE, "sub": "person-id", "username": "pat",
    "role": "VIEWER", "client_id": "https://assistant.example/client.json", "client_name": "Example Assistant",
    "scope": "project:read ai", "iat": 1_900_000_000, "exp": 2_000_000_000, "connection_id": "connection-1",
    "project_id": "project-1",
}


def _load(path: str):
    """A module of the API, loaded from its file: the MCP server's tests do not install the API."""
    file = REPO_ROOT / "backend" / "app" / path
    spec = importlib.util.spec_from_file_location("backend_" + file.stem, file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PROOF = _load("services/oauth/proof.py")
API_SETTINGS = _load("core/oauth_settings.py")


@pytest.fixture
def oauth(monkeypatch):
    """The four settings an operator makes, on a server built with them."""
    import server

    for name, value in {
        "mcp_oauth": True, "mcp_resource_url": RESOURCE, "mcp_oauth_issuer": ISSUER, "mcp_resource_secret": SHARED,
    }.items():
        monkeypatch.setattr(client.settings, name, value)
    monkeypatch.setattr(server.mcp.settings, "auth", token_verifier.build_auth_settings())
    return server


@pytest.fixture
def api(monkeypatch):
    """The stand-in API: ``answers`` maps a token to what introspection says; the rest is refused."""
    seen: list[httpx.Request] = []
    answers: dict[str, object] = {TOKEN: LIVE}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
        if request.url.path == "/api/v1/oauth/introspect":
            presented = parse_qs(request.content.decode())["token"][0]
            answer = answers.get(presented, {"active": False})
            return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)
        if request.url.path == "/api/v1/auth/me":
            who = answers.get(request.headers.get("x-api-key") or bearer)
            return httpx.Response(200, json=who) if who else httpx.Response(401, json={"detail": "invalid"})
        return httpx.Response(200, json=[{"id": "p", "name": "Checkout", "slug": "checkout",
                                          "created_at": "2026-09-05T00:00:00Z"}])

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://backend")
    monkeypatch.setattr(client, "_client", http)
    monkeypatch.setattr(client, "_auth_client", http)
    seen_and_answers = type("Api", (), {"seen": seen, "answers": answers})
    return seen_and_answers


def _call(server, *requests: tuple[str, str, dict]) -> list[httpx.Response]:
    async def exercise() -> list[httpx.Response]:
        async with _in_process(server.http_app()) as http:
            return [
                await http.request(method, path, headers={**JSON_HEADERS, **headers},
                                   json=INITIALIZE if method == "POST" else None)
                for method, path, headers in requests
            ]

    return asyncio.run(exercise())


def _bearer(value: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {value}"}


def _verify(token: str):
    return asyncio.run(token_verifier.TestLookupTokenVerifier().verify_token(token))


# ── Off ───────────────────────────────────────────────────────────────────────


def test_it_is_off_unless_the_operator_turns_it_on(monkeypatch, tmp_path):
    for name in ("OAUTH", "RESOURCE_URL", "OAUTH_ISSUER", "RESOURCE_SECRET"):
        monkeypatch.delenv(f"TESTLOOKUP_MCP_{name}", raising=False)
    monkeypatch.setenv(config.ENV_FILE_VARIABLE, str(tmp_path / "absent.env"))

    defaults = config.Settings()

    assert (defaults.mcp_oauth, defaults.mcp_resource_url, defaults.mcp_oauth_issuer, defaults.mcp_resource_secret) == (
        False, "", "", "")
    assert client.settings.mcp_oauth is False and client.is_oauth_token(TOKEN) is False
    assert config.oauth_refusals(defaults) == [], "the other three are not looked at while it is off"


def test_with_it_off_the_401_is_the_one_clients_have_always_had(api):
    """Byte for byte as the release before it answered: recorded from that server, not worked out here."""
    import server

    without, refused, *metadata = _call(
        server, ("POST", "/mcp", {}), ("POST", "/mcp", _bearer(TOKEN)),
        ("GET", server.RESOURCE_METADATA_PATH, {}), ("GET", server.RESOURCE_METADATA_PATH + "/mcp", {}),
    )

    assert without.headers["www-authenticate"] == 'Bearer realm="mcp"'
    assert refused.headers["www-authenticate"] == (
        'Bearer error="invalid_token", error_description="Authentication required"')
    for answer in (without, refused):
        assert answer.status_code == 401
        assert dict(answer.headers).keys() == {"content-type", "content-length", "www-authenticate"}
        assert answer.content == b'{"error": "invalid_token", "error_description": "Authentication required"}'
    assert [answer.status_code for answer in metadata] == [404, 404]
    # The value was checked as what it is without OAuth: a bearer token the API does not know.
    assert [(request.url.path, request.headers["authorization"]) for request in api.seen] == [
        ("/api/v1/auth/me", f"Bearer {TOKEN}")]
    assert client.RESOURCE_PROOF_HEADER not in api.seen[0].headers


# ── What a client is told ─────────────────────────────────────────────────────


def test_the_401_names_the_metadata_and_the_metadata_names_the_sign_in(oauth, api):
    refused, named, root = _call(
        oauth, ("POST", "/mcp", {}), ("GET", "/.well-known/oauth-protected-resource/mcp", {}),
        ("GET", "/.well-known/oauth-protected-resource", {}),
    )

    assert refused.status_code == 401
    challenge = refused.headers["www-authenticate"]
    assert 'resource_metadata="http://localhost:8002/.well-known/oauth-protected-resource/mcp"' in challenge
    assert named.status_code == root.status_code == 200
    assert named.json() == root.json() == {
        "resource": RESOURCE,
        # Exactly as the API states it: a client compares the two as strings, so no slash is added.
        "authorization_servers": [ISSUER],
        "scopes_supported": ["project:read", "project:write", "ai"],
        "bearer_methods_supported": ["header"],
    }


def test_the_permissions_it_names_are_the_ones_the_api_can_give():
    assert tuple(token_verifier.OAUTH_SCOPES) == API_SETTINGS.GRANTABLE_SCOPES


@pytest.mark.parametrize(
    "written", ["https://mcp.example.com/mcp", "https://MCP.Example.com/mcp/", " HTTPS://mcp.example.com/mcp "]
)
def test_both_sides_spell_an_address_the_same_way(written):
    """The API compares the address in the proof as an exact string."""
    assert config.canonical_url(written) == API_SETTINGS.canonical_resource(written) == "https://mcp.example.com/mcp"
    written_issuer = type("S", (), {"mcp_oauth_issuer": written, "PUBLIC_BASE_URL": written})
    assert config.oauth_issuer(written_issuer) == API_SETTINGS.issuer(written_issuer)


# ── The proof ─────────────────────────────────────────────────────────────────


def _proven(headers, presented: str, **changes) -> bool:
    return PROOF.proof_is_valid(
        headers.get(client.RESOURCE_PROOF_HEADER),
        **{"keys": [SHARED], "resource": headers.get(client.RESOURCE_HEADER), "presented": presented, **changes},
    )


def test_the_api_accepts_the_proof_this_server_makes(oauth):
    headers = client.resource_proof_headers(TOKEN)

    assert (client.RESOURCE_HEADER, client.RESOURCE_PROOF_HEADER) == (PROOF.RESOURCE_HEADER, PROOF.PROOF_HEADER)
    assert client.OAUTH_TOKEN_PREFIX == API_SETTINGS.ACCESS_PREFIX
    assert headers[client.RESOURCE_HEADER] == RESOURCE
    assert _proven(headers, TOKEN)
    assert SHARED not in str(headers) and TOKEN not in str(headers)
    assert not _proven(headers, TOKEN + "x")
    assert not _proven(headers, TOKEN, resource="https://elsewhere.example/mcp")
    assert not _proven(headers, TOKEN, keys=["x" * 40])
    assert not _proven(headers, TOKEN, now=time.time() + 301)


def test_every_request_made_with_a_token_carries_a_proof_for_it(oauth, api, monkeypatch):
    """The check and the tool's own call: the API refuses the token without one."""
    monkeypatch.setattr(client, "_request_access_token", lambda: TOKEN)

    assert _verify(TOKEN) is not None
    asyncio.run(client.get(client.path("/api/v1/projects")))
    asyncio.run(client.post(client.path("/api/v1/projects"), json_body={"name": "p"}, extra_headers={
        "Authorization": "Bearer smuggled", client.RESOURCE_PROOF_HEADER: "smuggled", client.RESOURCE_HEADER: "smuggled"}))

    asked, read, wrote = api.seen
    assert (asked.method, asked.url.path) == ("POST", "/api/v1/oauth/introspect")
    assert TOKEN not in str(asked.url)
    for request in api.seen:
        assert _proven(request.headers, TOKEN), request.url
        assert "x-api-key" not in request.headers
    for request in (read, wrote):
        assert request.headers["authorization"] == f"Bearer {TOKEN}"


# ── Which tokens are taken ────────────────────────────────────────────────────


def test_a_live_token_is_a_caller_with_its_person_scopes_and_expiry(oauth, api):
    accepted = _verify(TOKEN)

    assert (accepted.subject, accepted.expires_at, accepted.scopes, accepted.resource) == (
        "person-id", 2_000_000_000, ["project:read", "ai"], RESOURCE)
    assert accepted.client_id == "oauth-connection:connection-1", "a refreshed token continues the same sessions"
    assert accepted.claims == {"username": "pat", "role": "VIEWER", "credential": "oauth"}
    _verify(TOKEN)
    assert len(api.seen) == 2, "asked every time, so a disconnect applies to the next request"


@pytest.mark.parametrize(
    "answer",
    [
        {"active": False},
        {**LIVE, "active": "true"},
        {**LIVE, "exp": int(time.time()) - 1},
        {**LIVE, "exp": None},
        {**LIVE, "exp": "2000000000"},
        {**LIVE, "aud": "https://another.example/mcp"},
        {**LIVE, "aud": None},
        {**LIVE, "aud": [RESOURCE]},
        {**LIVE, "sub": ""},
        {**LIVE, "connection_id": None},
        httpx.Response(401, json={"error": "invalid_client"}),
        httpx.Response(404, json={"detail": "Not Found"}),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json=[LIVE]),
    ],
    ids=["revoked", "active is text", "expired", "no expiry", "expiry is text", "another server", "no server",
         "several servers", "no person", "no connection", "no proof accepted", "off in the API", "not JSON", "a list"],
)
def test_a_token_that_is_not_live_here_is_refused_with_a_way_to_sign_in_again(oauth, api, answer):
    """Among them the three that matter most: a token for another server, an expired one, an ended connection."""
    [accepted] = _call(oauth, ("POST", "/mcp", _bearer(TOKEN)))
    assert accepted.status_code == 200, "the same request passes with a live token, so the refusal is the answer's"

    api.answers[TOKEN] = answer
    [refused] = _call(oauth, ("POST", "/mcp", _bearer(TOKEN)))

    assert refused.status_code == 401
    assert 'error="invalid_token"' in refused.headers["www-authenticate"]
    assert "resource_metadata=" in refused.headers["www-authenticate"]


def test_an_api_that_cannot_be_reached_refuses_everyone(oauth, monkeypatch):
    def down(request):
        raise httpx.ConnectError("no route", request=request)

    monkeypatch.setattr(client, "_auth_client", httpx.AsyncClient(
        transport=httpx.MockTransport(down), base_url="http://backend"))

    assert _verify(TOKEN) is None


def test_a_wrong_set_up_is_said_in_the_log_without_the_token(oauth, api, caplog):
    api.answers[TOKEN] = httpx.Response(401, json={"error": "invalid_client"})

    with caplog.at_level("WARNING"):
        assert _verify(TOKEN) is None

    assert "MCP_OAUTH_RESOURCES" in caplog.text and RESOURCE in caplog.text
    assert TOKEN not in caplog.text and SHARED not in caplog.text


def test_a_session_token_and_an_api_key_still_work_beside_it(oauth, api, monkeypatch):
    """The SDK compares every credential's resource with this server's address, so theirs is reported as this one."""
    monkeypatch.setattr(client.settings, "mcp_api_key_auth", True)
    session = _access_token("person-id", "a-jti")
    api.answers[session] = _profile("person-id")
    api.answers[KEY] = _profile("agent-id", "AI_AGENT")

    answers = _call(oauth, *[("POST", "/mcp", _bearer(value)) for value in (session, KEY, TOKEN)])

    assert [answer.status_code for answer in answers] == [200, 200, 200]
    checked = [request for request in api.seen if request.url.path == "/api/v1/auth/me"]
    assert all(client.RESOURCE_PROOF_HEADER not in request.headers for request in checked)


def test_the_sse_endpoints_take_the_same_tokens_and_give_the_same_challenge(oauth, api):
    [refused] = _call(oauth, ("GET", "/sse", {}))

    assert refused.status_code == 401
    assert "resource_metadata=" in refused.headers["www-authenticate"]


# ── A half-made configuration ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "changes, named",
    [
        ({"mcp_resource_url": ""}, "TESTLOOKUP_MCP_RESOURCE_URL"),
        ({"mcp_resource_url": "mcp.example.com/mcp"}, "TESTLOOKUP_MCP_RESOURCE_URL"),
        ({"mcp_resource_url": "http://mcp.example.com/mcp"}, "TESTLOOKUP_MCP_RESOURCE_URL"),
        ({"mcp_resource_url": "https://a.example/mcp,https://b.example/mcp"}, "TESTLOOKUP_MCP_RESOURCE_URL"),
        ({"mcp_resource_url": "https://user@mcp.example.com/mcp"}, "TESTLOOKUP_MCP_RESOURCE_URL"),
        ({"mcp_oauth_issuer": ""}, "TESTLOOKUP_MCP_OAUTH_ISSUER"),
        ({"mcp_oauth_issuer": "http://testlookup.example.com"}, "TESTLOOKUP_MCP_OAUTH_ISSUER"),
        ({"mcp_resource_secret": ""}, "TESTLOOKUP_MCP_RESOURCE_SECRET"),
        ({"mcp_resource_secret": "x" * 31}, "TESTLOOKUP_MCP_RESOURCE_SECRET"),
    ],
)
def test_the_server_does_not_start_half_configured_and_says_what_is_missing(oauth, monkeypatch, changes, named):
    for name, value in changes.items():
        monkeypatch.setattr(client.settings, name, value)

    with pytest.raises(token_verifier.OAuthNotConfigured) as refused:
        token_verifier.build_auth_settings()

    assert named in str(refused.value)
    assert "x" * 31 not in str(refused.value), "the secret itself is not repeated"
