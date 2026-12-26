"""Bearer-token verification for network MCP transports.

The TestLookup API remains the authentication authority.  The MCP server does
not mint credentials and deliberately does not cache verification: every
network request is checked against the backend so revocation and account
deactivation take effect without waiting for a local TTL.

A caller presents one of three credentials as its bearer value: a TestLookup
access token (always); when ``TESTLOOKUP_MCP_API_KEY_AUTH`` is on, a TestLookup
API key; and when ``TESTLOOKUP_MCP_OAUTH`` is on, a token an assistant obtained
by signing a person in through their browser. Hosted assistant connectors store
one long-lived value, and an access token lasts thirty minutes; a scoped,
expiring API key is the credential made for that. ChatGPT on the web and the
vendors' directories take no fixed value at all, only the sign-in.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from typing import Any

import jwt
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from pydantic import AnyHttpUrl

import client as api
from config import oauth_issuer, oauth_refusals, resource_url, settings


logger = logging.getLogger(__name__)


def _validated_claims(token: str, profile: dict[str, Any]) -> dict[str, Any] | None:
    """Read identity claims only after the backend accepted ``token``.

    Signature, expiry, token type, revocation, and active-user checks belong to
    ``/auth/me``.  Decoding without signature verification here only extracts
    the already-validated token's stable session key and expiry for the MCP
    SDK's transport-level session binding.
    """
    try:
        claims = jwt.decode(
            token,
            options={"verify_signature": False, "verify_exp": False},
            algorithms=["HS256"],
        )
    except jwt.PyJWTError:
        return None

    subject = claims.get("sub")
    jti = claims.get("jti")
    expires_at = claims.get("exp")
    if (
        not isinstance(subject, str)
        or subject != str(profile.get("id", ""))
        or not isinstance(jti, str)
        or not jti
        or not isinstance(expires_at, int)
        or claims.get("type") != "access"
    ):
        return None
    return {"subject": subject, "jti": jti, "expires_at": expires_at}


#: ``AccessToken.claims["credential"]`` of a caller that presented an API key, or signed in through OAuth.
API_KEY_CREDENTIAL = "api_key"
OAUTH_CREDENTIAL = "oauth"

#: What a connection can hold, advertised to clients. Which of them it gets is the API's decision
#: (``GRANTABLE_SCOPES`` in ``backend/app/core/oauth_settings.py``).
OAUTH_SCOPES = ["project:read", "project:write", "ai"]


#: Mixed into the name of every API key's sessions. It is made when the process
#: starts and never leaves it, so a session name read from a log or a session
#: table cannot be checked against a guessed key anywhere else.
_PROCESS_NONCE = os.urandom(32)


def api_key_session_id(api_key: str) -> str:
    """What stands for one API key wherever the SDK records "which credential".

    The SDK keeps ``client_id`` in its session table, compares it on every
    message of an SSE session, and logs it. The name is HMAC-SHA-256 with the
    API key as the HMAC key and this process's nonce as the message: the same
    for one key for as long as the process runs, which is as long as its
    sessions live, and different in every other process. The key itself is held
    nowhere but the request that carried it.

    The order matters. With the API key as the message, or under a plain
    digest, anyone holding a session name could test guessed keys against it.
    """
    return "api-key:" + hmac.new(api_key.encode("utf-8"), _PROCESS_NONCE, hashlib.sha256).hexdigest()[:32]


def _own_resource() -> str | None:
    """What a first-party credential is reported as issued for: this server, while OAuth is on.

    The SDK then compares every credential's resource with this server's
    address. A session token and an API key are valid here by definition.
    """
    return resource_url(settings) if settings.mcp_oauth else None


class TestLookupTokenVerifier:
    """Validate a caller bearer token through TestLookup's existing auth API."""

    async def verify_token(self, token: str) -> AccessToken | None:
        if api.is_api_key(token):
            return await self._verify_api_key(token)
        if api.is_oauth_token(token):
            return await self._verify_oauth_token(token)
        return await self._verify_access_token(token)

    async def _verify_oauth_token(self, token: str) -> AccessToken | None:
        found = await api.introspect_oauth_token(token)
        if not found or found.get("active") is not True:
            return None
        subject, connection, resource = found.get("sub"), found.get("connection_id"), found.get("aud")
        expires_at = found.get("exp")
        named = all(isinstance(value, str) and value for value in (subject, connection, resource))
        if not named or not isinstance(expires_at, int):
            logger.warning("The answer about an MCP OAuth token was incomplete")
            return None
        return AccessToken(
            token=token,
            # A connection owns the sessions it opens, so a refreshed token continues them. Every
            # message still carries its own token, and is checked with it.
            client_id=f"oauth-connection:{connection}",
            subject=subject,
            expires_at=expires_at,
            scopes=str(found.get("scope", "")).split(),
            # The SDK refuses the token when this is not this server's address.
            resource=resource,
            claims={
                "username": str(found.get("username", "")),
                "role": str(found.get("role", "")),
                "credential": OAUTH_CREDENTIAL,
            },
        )

    async def _verify_api_key(self, api_key: str) -> AccessToken | None:
        profile = await api.verify_api_key(api_key)
        if not profile or profile.get("is_active") is not True:
            return None
        subject = profile.get("id")
        if not isinstance(subject, str) or not subject:
            logger.warning("MCP API key passed /auth/me but the answer named no user")
            return None
        return AccessToken(
            token=api_key,
            # One key owns the sessions it opens; another key, or an access
            # token of the same user, cannot continue them.
            client_id=api_key_session_id(api_key),
            subject=subject,
            # The key's own expiry is the API's to enforce, and it is asked on every request.
            expires_at=None,
            scopes=[],
            resource=_own_resource(),
            claims={
                "username": str(profile.get("username", "")),
                "role": str(profile.get("role", "")),
                "credential": API_KEY_CREDENTIAL,
            },
        )

    async def _verify_access_token(self, token: str) -> AccessToken | None:
        profile = await api.verify_bearer_token(token)
        if not profile or profile.get("is_active") is not True:
            return None

        identity = _validated_claims(token, profile)
        if identity is None:
            logger.warning("MCP bearer token passed /auth/me but had inconsistent claims")
            return None

        return AccessToken(
            token=token,
            # The jti makes one bearer credential the owner of one SSE session.
            # A refreshed token must reconnect instead of taking over a session.
            client_id=identity["jti"],
            subject=identity["subject"],
            expires_at=identity["expires_at"],
            scopes=[],
            resource=_own_resource(),
            claims={
                "username": str(profile.get("username", "")),
                "role": str(profile.get("role", "")),
            },
        )


class OAuthNotConfigured(RuntimeError):
    """``TESTLOOKUP_MCP_OAUTH`` is on and a value it needs is missing or unusable. The server does not start."""


def build_auth_settings() -> AuthSettings:
    """What the server tells clients about signing in.

    With ``TESTLOOKUP_MCP_OAUTH`` on it is an OAuth protected resource: the 401
    names its metadata (RFC 9728), the metadata names the TestLookup API as the
    authorization server, and a token issued for another server is refused.

    With it off no metadata is advertised, and the backend is named as issuer
    only because the SDK asks for one. Clients then provide an access token
    obtained from TestLookup itself, or an API key where the operator turned
    that on.
    """
    if settings.mcp_oauth:
        refusals = oauth_refusals(settings)
        if refusals:
            raise OAuthNotConfigured("TESTLOOKUP_MCP_OAUTH is on, but " + "; ".join(refusals))
        # From strings, not AnyHttpUrl: that would add a slash to an issuer without a path, and clients
        # compare the issuer as an exact string.
        return AuthSettings.model_validate({
            "issuer_url": oauth_issuer(settings),
            "resource_server_url": resource_url(settings),
            "required_scopes": [],
            "scopes_supported": OAUTH_SCOPES,
            "validate_token_resource": True,
        })
    issuer = AnyHttpUrl(f"{settings.api_url.rstrip('/')}/api/v1/auth")
    return AuthSettings(
        issuer_url=issuer,
        resource_server_url=None,
        required_scopes=[],
    )
