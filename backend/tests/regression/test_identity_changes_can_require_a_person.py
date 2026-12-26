"""Changes to who can sign in can be reserved for a signed-in person.

An administrator's API key could create users, change memberships, rewrite
the SSO configuration and mint SCIM tokens, so a leaked key could give itself
an account. ``IDENTITY_PLANE_REQUIRES_INTERACTIVE_SESSION`` (off by default)
refuses a request that presents an API key on every write of those routers.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.core import deps
from app.core.config import settings
from app.main import app


def _request(method: str, *, api_key: bool, bearer: bool = False) -> Request:
    headers = []
    if api_key:
        headers.append((b"x-api-key", b"qai_placeholder"))
    if bearer:
        headers.append((b"authorization", b"Bearer placeholder"))
    return Request({"type": "http", "method": method, "path": "/api/v1/users", "headers": headers})


async def test_by_default_an_api_key_is_accepted(monkeypatch):
    monkeypatch.setattr(settings, "IDENTITY_PLANE_REQUIRES_INTERACTIVE_SESSION", False)
    await deps.identity_plane_by_a_person(_request("POST", api_key=True))


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_with_the_setting_on_a_write_with_an_api_key_is_refused(monkeypatch, method):
    monkeypatch.setattr(settings, "IDENTITY_PLANE_REQUIRES_INTERACTIVE_SESSION", True)
    with pytest.raises(HTTPException) as refused:
        await deps.identity_plane_by_a_person(_request(method, api_key=True))
    assert refused.value.status_code == 403
    assert "IDENTITY_PLANE_REQUIRES_INTERACTIVE_SESSION" in refused.value.detail


async def test_a_session_and_a_read_are_unaffected(monkeypatch):
    monkeypatch.setattr(settings, "IDENTITY_PLANE_REQUIRES_INTERACTIVE_SESSION", True)
    await deps.identity_plane_by_a_person(_request("POST", api_key=False, bearer=True))
    await deps.identity_plane_by_a_person(_request("GET", api_key=True))


async def test_an_assistants_oauth_token_is_not_a_signed_in_person(monkeypatch):
    """It arrives where a session token does, and is told apart by its prefix."""
    monkeypatch.setattr(settings, "IDENTITY_PLANE_REQUIRES_INTERACTIVE_SESSION", True)
    presented = {"type": "http", "path": "/api/v1/users", "headers": [(b"authorization", b"Bearer tlat_placeholder")]}
    with pytest.raises(HTTPException) as refused:
        await deps.identity_plane_by_a_person(Request({**presented, "method": "POST"}))
    assert refused.value.status_code == 403
    await deps.identity_plane_by_a_person(Request({**presented, "method": "GET"}))


async def test_a_key_sent_beside_a_session_token_is_refused(monkeypatch):
    """The key is what authenticates the request once the token has expired."""
    monkeypatch.setattr(settings, "IDENTITY_PLANE_REQUIRES_INTERACTIVE_SESSION", True)
    with pytest.raises(HTTPException):
        await deps.identity_plane_by_a_person(_request("POST", api_key=True, bearer=True))


def _guarded(route) -> bool:
    return any(d.call is deps.identity_plane_by_a_person for d in route.dependant.dependencies)


def test_every_write_that_changes_who_can_sign_in_carries_the_rule():
    writes = {"POST", "PUT", "PATCH", "DELETE"}
    unguarded = []
    seen = 0
    for route in app.routes:
        path, methods = getattr(route, "path", ""), set(getattr(route, "methods", None) or ())
        if not methods & writes:
            continue
        # The users router (accounts and project memberships), SCIM tokens, the
        # projects of a directory group and the SSO configurations. Subject-rights routes share the /users prefix
        # but live in their own router: they move data, not access.
        in_scope = (
            getattr(route.endpoint, "__module__", "") == "app.routers.users"
            or path.startswith(("/api/v1/scim-tokens", "/api/v1/sso/scim-groups"))
            or path.startswith("/api/v1/sso/configs") and not path.endswith(("/test", "/preview-role"))
        )
        if in_scope:
            seen += 1
            if not _guarded(route):
                unguarded.append(f"{sorted(methods)} {path}")
    assert seen >= 8, "the identity routes moved: update this test's scope"
    assert not unguarded, unguarded


def test_the_scim_protocol_routes_are_not_in_scope():
    """SCIM itself is a machine protocol with its own tokens."""
    scim = [r for r in app.routes if getattr(r, "path", "").startswith("/api/v1/scim/v2")]
    assert scim and not any(_guarded(route) for route in scim)
