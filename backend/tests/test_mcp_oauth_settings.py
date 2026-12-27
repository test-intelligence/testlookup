"""A half-configured OAuth sign-in refuses to start, in every environment.

``MCP_OAUTH_ENABLED`` opens a new way to get a credential. Each setting it
needs is either usable or the API says which one is not and stops; a value
that would be read as "allow more than was meant" (a pattern, a loopback
address in the list, a scope that is never offered) counts as unusable.
"""
from __future__ import annotations

import pytest

from app.core import oauth_settings
from app.core.config import Settings

#: Not a value anyone uses: 40 characters of the kind ``openssl rand -hex`` prints.
SHARED = "a1" * 20
WORKING = {
    "MCP_OAUTH_ENABLED": True,
    "PUBLIC_BASE_URL": "https://testlookup.example.com",
    "MCP_OAUTH_RESOURCES": "https://mcp.example.com/mcp",
    "MCP_OAUTH_RESOURCE_SECRET": SHARED,
    "MCP_OAUTH_CLIENT_ID_HOSTS": "chatgpt.com, claude.ai",
    "MCP_OAUTH_REDIRECT_URIS": "https://chatgpt.com/connector/oauth/abc,https://claude.ai/api/mcp/auth_callback",
}


def _settings(**changes) -> Settings:
    return Settings(_env_file=None, **{**WORKING, **changes})


def _refusals(**changes) -> list[str]:
    """What stops the start. ``main.lifespan`` raises on any entry of this list."""
    return _settings(**changes).critical_security_failures()


def test_it_is_off_by_default_and_then_nothing_about_it_is_checked():
    assert Settings(_env_file=None).MCP_OAUTH_ENABLED is False
    assert _refusals(MCP_OAUTH_ENABLED=False, MCP_OAUTH_RESOURCES="nonsense", MCP_OAUTH_RESOURCE_SECRET="") == []


def test_a_complete_configuration_starts_and_switching_it_on_alone_does_not():
    assert _refusals() == []
    # Closed when first switched on: no client and no redirect address is a valid start, and accepts nobody.
    assert _refusals(MCP_OAUTH_CLIENT_ID_HOSTS="", MCP_OAUTH_REDIRECT_URIS="") == []
    alone = Settings(_env_file=None, MCP_OAUTH_ENABLED=True, PUBLIC_BASE_URL="").critical_security_failures()
    for name in ("PUBLIC_BASE_URL", "MCP_OAUTH_RESOURCES", "MCP_OAUTH_RESOURCE_SECRET"):
        assert any(name in entry for entry in alone), (name, alone)


@pytest.mark.parametrize("name, value", [
    ("PUBLIC_BASE_URL", "http://testlookup.example.com"),
    ("PUBLIC_BASE_URL", "https://example.com/testlookup"),
    ("MCP_OAUTH_RESOURCES", ""),
    ("MCP_OAUTH_RESOURCES", "http://mcp.example.com/mcp"),
    ("MCP_OAUTH_RESOURCES", "https://mcp.example.com/mcp?team=1"),
    ("MCP_OAUTH_RESOURCES", "https://user@mcp.example.com/mcp"),
    ("MCP_OAUTH_RESOURCES", "https://*.example.com/mcp"),
    ("MCP_OAUTH_RESOURCES", "https://mcp.example.com/mcp,mcp-two/mcp"),
    ("MCP_OAUTH_RESOURCE_SECRET", ""),
    ("MCP_OAUTH_RESOURCE_SECRET", "a1" * 15),
    ("MCP_OAUTH_RESOURCE_SECRET", "change-me-generate-with-openssl-rand-hex-32"),
    ("MCP_OAUTH_RESOURCE_SECRET_PREVIOUS", "short"),
    ("MCP_OAUTH_CLIENT_ID_HOSTS", "https://chatgpt.com"),
    ("MCP_OAUTH_CLIENT_ID_HOSTS", "*.chatgpt.com"),
    ("MCP_OAUTH_CLIENT_ID_HOSTS", "chatgpt.com,com"),
    ("MCP_OAUTH_CLIENT_ID_HOSTS", "10.0.0.8"),
    ("MCP_OAUTH_REDIRECT_URIS", "http://assistant.example.com/callback"),
    ("MCP_OAUTH_REDIRECT_URIS", "http://127.0.0.1:8080/callback"),
    ("MCP_OAUTH_REDIRECT_URIS", "https://assistant.example.com/*"),
    ("MCP_OAUTH_REDIRECT_URIS", "https://assistant.example.com/callback#x"),
    ("MCP_OAUTH_REDIRECT_URIS", "cursor://callback"),
    ("MCP_OAUTH_SCOPES", ""),
    ("MCP_OAUTH_SCOPES", "project:write"),
    ("MCP_OAUTH_SCOPES", "project:read,project:admin"),
    ("MCP_OAUTH_SCOPES", "project:read,stream:write"),
    ("MCP_OAUTH_ACCESS_TOKEN_MINUTES", 0),
    ("MCP_OAUTH_ACCESS_TOKEN_MINUTES", 1441),
    ("MCP_OAUTH_REFRESH_TOKEN_DAYS", 366),
    ("MCP_OAUTH_GRANT_MAX_DAYS", 0),
])
def test_one_unusable_setting_stops_the_start_and_is_named(name, value):
    [found] = [entry for entry in _refusals(**{name: value}) if "MCP_OAUTH" in entry or name in entry]
    assert found.startswith("CRITICAL: ") and name in found


@pytest.mark.parametrize("same_as", ["JWT_SECRET_KEY", "APP_SECRET_KEY"])
def test_the_secret_the_mcp_server_holds_cannot_be_one_that_signs_or_decrypts(same_as):
    [found] = _refusals(**{same_as: SHARED})
    assert "must differ" in found
    assert SHARED not in found


def test_it_cannot_run_in_a_demo_where_everyone_is_the_same_person():
    assert any("DEMO_MODE" in entry for entry in _refusals(DEMO_MODE=True))


def test_a_refused_start_never_prints_a_secret():
    short = "b2" * 12
    for name in ("MCP_OAUTH_RESOURCE_SECRET", "MCP_OAUTH_RESOURCE_SECRET_PREVIOUS"):
        found = _refusals(**{name: short})
        assert found and short not in " ".join(found)


def test_a_local_trial_may_use_plain_http_on_this_machine_only():
    local = dict(PUBLIC_BASE_URL="http://localhost:3000", MCP_OAUTH_RESOURCES="http://127.0.0.1:8002/mcp")
    assert [entry for entry in _refusals(**local) if "MCP_OAUTH" in entry or "PUBLIC_BASE_URL" in entry] == []


@pytest.mark.asyncio
async def test_the_start_really_stops(monkeypatch):
    from app import main

    for name, value in {**WORKING, "MCP_OAUTH_RESOURCES": ""}.items():
        monkeypatch.setattr(main.settings, name, value)
    with pytest.raises(RuntimeError, match="MCP_OAUTH_RESOURCES"):
        async with main.lifespan(main.app):
            pytest.fail("the API started")


def test_whatever_is_set_no_connection_is_offered_an_administrator_scope():
    """The start refuses it; if a value ever got past that, this is what the consent page and the token use."""
    settings = _settings(MCP_OAUTH_SCOPES="project:admin,stream:write,ai,project:read,*")
    assert oauth_settings.offered_scopes(settings) == ("project:read", "ai")
