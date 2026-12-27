"""Checking what a client asks for before a person is shown anything.

The order matters. Until the client and its redirect address are known to be
good, a refusal is shown on the page and nothing is sent anywhere: redirecting
on an unchecked address would make TestLookup an open redirect. After that,
errors go back to the client in the redirect, as RFC 6749 asks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlencode, urlsplit

from app.core import oauth_settings
from app.core.config import settings
from app.models.postgres import OAuthClient
from app.services.oauth import clients
from app.services.oauth.errors import OAuthError, PageRefusal

#: A SHA-256 hash in base64url without padding: what ``S256`` produces, and nothing else.
_S256_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}", re.ASCII)


@dataclass(frozen=True)
class AuthorizationRequest:
    """The query of the authorization request, as the page received it."""

    client_id: str
    redirect_uri: str
    response_type: Optional[str] = None
    code_challenge: Optional[str] = None
    code_challenge_method: Optional[str] = None
    scope: Optional[str] = None
    resource: Optional[str] = None
    state: Optional[str] = None


@dataclass(frozen=True)
class CheckedRequest:
    """A request that may be put to the person."""

    client: OAuthClient
    redirect_uri: str
    code_challenge: str
    scopes: tuple[str, ...]
    resource: str

    @property
    def redirect_host(self) -> str:
        return urlsplit(self.redirect_uri).hostname or ""

    @property
    def redirect_is_loopback(self) -> bool:
        return clients.redirect_is_loopback(self.redirect_uri)


def require_redirect(client: OAuthClient, redirect_uri: str) -> None:
    """The first group's last check. Past it, ``redirect_uri`` may receive errors."""
    if not clients.redirect_is_allowed(client, redirect_uri):
        raise PageRefusal(
            "redirect_not_allowed",
            f"{client.name} asked to be sent the result at an address this TestLookup does not allow. "
            "Nothing was sent. An administrator can allow it.",
        )


def _resource(asked: Optional[str]) -> str:
    known = oauth_settings.resources(settings)
    if not asked:
        if len(known) == 1:
            return known[0]
        raise OAuthError("invalid_target", "Name the MCP server this sign-in is for in the resource parameter")
    wanted = oauth_settings.canonical_resource(asked)
    if wanted not in known:
        raise OAuthError("invalid_target", "TestLookup does not issue tokens for this resource")
    return wanted


def _scopes(asked: Optional[str]) -> tuple[str, ...]:
    """What was asked for and is offered here. Reading is always part of it: nothing works without it."""
    names = set((asked or "").split()) | {oauth_settings.BASE_SCOPE}
    return tuple(scope for scope in oauth_settings.offered_scopes(settings) if scope in names)


def check(client: OAuthClient, request: AuthorizationRequest) -> CheckedRequest:
    """The second group: an :class:`OAuthError` here is returned to the redirect address."""
    if request.response_type != "code":
        raise OAuthError("unsupported_response_type", "Only response_type=code is supported")
    if not request.code_challenge:
        raise OAuthError("invalid_request", "PKCE is required: send code_challenge")
    if request.code_challenge_method != "S256" or not _S256_CHALLENGE.fullmatch(request.code_challenge):
        raise OAuthError("invalid_request", "PKCE must use code_challenge_method=S256")
    return CheckedRequest(
        client=client,
        redirect_uri=request.redirect_uri,
        code_challenge=request.code_challenge,
        scopes=_scopes(request.scope),
        resource=_resource(request.resource),
    )


def answer_address(redirect_uri: str, *, state: Optional[str], **answer: str) -> str:
    """``redirect_uri`` with the answer, the caller's ``state`` and this server's name (RFC 9207)."""
    params = dict(answer)
    if state is not None:
        params["state"] = state
    params["iss"] = oauth_settings.issuer(settings)
    separator = "&" if urlsplit(redirect_uri).query else "?"
    return f"{redirect_uri}{separator}{urlencode(params)}"
