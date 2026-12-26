"""An assistant connecting to TestLookup through OAuth, for the router tests.

The routes, the service and the database rows are the real ones. What is
stood in for: the browser (a call to the two consent routes with a session
token) and the assistant's own web site (:func:`publish`).
"""
from __future__ import annotations

import base64
import hashlib
from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit

import httpx

from app.core.config import settings
from app.models.postgres import OAuthAuthorizationCode, OAuthClient, OAuthGrant, OAuthToken
from app.services.oauth import clients, proof
from tests.routers.router_app import auth

OAUTH = "/api/v1/oauth"
METADATA = "/.well-known/oauth-authorization-server"
TABLES = (OAuthClient, OAuthGrant, OAuthAuthorizationCode, OAuthToken)

ISSUER = "https://testlookup.example.com"
RESOURCE = "https://mcp.example.com/mcp"
OTHER_RESOURCE = "https://mcp-two.example.com/mcp"
HOST = "assistant.example"
CLIENT = f"https://{HOST}/oauth/client.json"
CALLBACK = f"https://{HOST}/oauth/callback"
#: What the API and the MCP server share. Not a secret of anything.
SHARED = "only-for-tests-" * 3
VERIFIER = "v" * 64


def challenge_of(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def turn_on(monkeypatch: Any, **changes: Any) -> None:
    """The settings an operator makes, with one assistant and two MCP servers. ``changes`` win."""
    for name, value in {
        "PUBLIC_BASE_URL": ISSUER,
        "MCP_OAUTH_ENABLED": True,
        "MCP_OAUTH_RESOURCES": f"{RESOURCE},{OTHER_RESOURCE}",
        "MCP_OAUTH_RESOURCE_SECRET": SHARED,
        "MCP_OAUTH_RESOURCE_SECRET_PREVIOUS": "",
        "MCP_OAUTH_CLIENT_ID_HOSTS": HOST,
        "MCP_OAUTH_REDIRECT_URIS": CALLBACK,
        "MCP_OAUTH_ALLOW_LOOPBACK_REDIRECTS": False,
        "MCP_OAUTH_SCOPES": "project:read,project:write,ai",
        **changes,
    }.items():
        monkeypatch.setattr(settings, name, value)


def document(**changes: Any) -> dict[str, Any]:
    """The client metadata document the assistant publishes at :data:`CLIENT`."""
    return {
        "client_id": CLIENT, "client_name": "Example Assistant", "redirect_uris": [CALLBACK],
        "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"], **changes,
    }


def publish(monkeypatch: Any, answer: Any = None) -> list[httpx.Request]:
    """Serve ``answer`` (a document, a response, or a function of the request) from the web. Returns the fetches."""
    fetched: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        fetched.append(request)
        found = answer(request) if callable(answer) else (answer if answer is not None else document())
        return found if isinstance(found, httpx.Response) else httpx.Response(200, json=found)

    web = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(clients, "get_public_http_client", lambda: web)
    return fetched


def request_of(**changes: Any) -> dict[str, Any]:
    """The authorization request in the browser's address. A change to ``None`` leaves the parameter out."""
    asked = {
        "response_type": "code", "client_id": CLIENT, "redirect_uri": CALLBACK, "state": "from-the-assistant",
        "code_challenge": challenge_of(VERIFIER), "code_challenge_method": "S256", "resource": RESOURCE,
        "scope": "project:read project:write ai", **changes,
    }
    return {name: value for name, value in asked.items() if value is not None}


async def review(http: httpx.AsyncClient, person: Any, **changes: Any) -> httpx.Response:
    return await http.post(f"{OAUTH}/authorize/review", headers=auth(person), json=request_of(**changes))


async def decide(
    http: httpx.AsyncClient, person: Any, project: Any, *, decision: str = "approved",
    scopes: tuple[str, ...] = ("project:read",), headers: Optional[dict[str, str]] = None,
    factor: Optional[dict[str, str]] = None, **changes: Any,
) -> httpx.Response:
    body = {**request_of(**changes), "decision": decision, "scopes": list(scopes), **(factor or {})}
    if project is not None:
        body["project_id"] = str(getattr(project, "id", project))
    return await http.post(f"{OAUTH}/authorize/decision", headers=auth(person) if headers is None else headers, json=body)


def answer_in(response: httpx.Response) -> dict[str, str]:
    """The parameters the browser takes back to the assistant."""
    assert response.status_code == 200, response.text
    address = urlsplit(response.json()["redirect_to"])
    return {name: values[0] for name, values in parse_qs(address.query, keep_blank_values=True).items()}


async def exchange(http: httpx.AsyncClient, code: Optional[str], **changes: Any) -> httpx.Response:
    form = {
        "grant_type": "authorization_code", "code": code, "client_id": CLIENT, "redirect_uri": CALLBACK,
        "code_verifier": VERIFIER, "resource": RESOURCE, **changes,
    }
    return await http.post(f"{OAUTH}/token", data={name: value for name, value in form.items() if value is not None})


async def renew(http: httpx.AsyncClient, presented: Optional[str], **changes: Any) -> httpx.Response:
    form = {"grant_type": "refresh_token", "refresh_token": presented, "client_id": CLIENT, **changes}
    return await http.post(f"{OAUTH}/token", data={name: value for name, value in form.items() if value is not None})


async def connect(
    http: httpx.AsyncClient, person: Any, project: Any, *, scopes: tuple[str, ...] = ("project:read",), **changes: Any,
) -> dict[str, Any]:
    """The whole sign-in; returns the token endpoint's answer."""
    answered = answer_in(await decide(http, person, project, scopes=scopes, **changes))
    response = await exchange(http, answered["code"], resource=changes.get("resource", RESOURCE))
    assert response.status_code == 200, response.text
    return response.json()


def through_mcp(
    presented: str, *, resource: str = RESOURCE, shared: str = SHARED, now: Optional[float] = None,
) -> dict[str, str]:
    """The headers the MCP server sends with a caller's token."""
    return {
        "Authorization": f"Bearer {presented}",
        proof.RESOURCE_HEADER: resource,
        proof.PROOF_HEADER: proof.make_proof(shared, resource, presented, now=now),
    }


async def introspect(http: httpx.AsyncClient, presented: str, **changes: Any) -> httpx.Response:
    headers = through_mcp(presented, **changes)
    headers.pop("Authorization")
    return await http.post(f"{OAUTH}/introspect", headers=headers, data={"token": presented})
