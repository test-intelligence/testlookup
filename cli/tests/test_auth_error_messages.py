"""A 401 says which credential was refused and what to do about it (issue 983).

"Authentication failed. Run 'testlookup auth login' first." was printed for a
rejected API key, for no credentials at all and for an expired session. A CI
job that uses a key cannot run `auth login`, so the advice was wrong exactly
where nobody is watching. The three cases now read differently; the exit code
stays 3 and every message still starts with "Authentication failed".
"""
from __future__ import annotations

import re

import httpx
import pytest
from testlookup_cli import client, config
from testlookup_cli.app import app
from testlookup_cli.errors import EXIT_AUTH, SentCredential, map_http_error
from typer.testing import CliRunner

SERVER = "https://testlookup.example.test"
KEY = "qai_test_only_key_ending_Zx9Q"
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _plain(text: str) -> str:
    return " ".join(_ANSI.sub("", text).split())


@pytest.fixture
def cfg(monkeypatch, tmp_path):
    home = tmp_path / "testlookup"
    monkeypatch.setattr(config, "CONFIG_DIR", home)
    monkeypatch.setattr(config, "PROFILES_FILE", home / "profiles.json")
    monkeypatch.setattr(config, "ACTIVE_FILE", home / "active_profile")
    monkeypatch.setattr(config, "_env_ignored_warned", set(), raising=False)
    for name in ("TESTLOOKUP_PROFILE", "TESTLOOKUP_URL", "TESTLOOKUP_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return home


@pytest.fixture
def refusing(monkeypatch):
    """A server that answers 401 to everything (and to a token refresh)."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(401, json={"detail": "Could not validate credentials"}, headers={"X-Request-ID": "req-401"})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        client.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    return seen


def _projects_list(*extra: str):
    return CliRunner().invoke(app, ["projects", "list", *extra])


def test_a_rejected_api_key_names_the_variable_and_only_its_last_four_characters(cfg, refusing, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_URL", SERVER)
    monkeypatch.setenv("TESTLOOKUP_API_KEY", KEY)

    result = _projects_list()

    assert result.exit_code == EXIT_AUTH, result.output
    err = _plain(result.stderr)
    assert "Authentication failed" in err
    assert "TESTLOOKUP_API_KEY" in err and "rejected" in err
    assert "ending in Zx9Q" in err
    assert KEY not in result.output and KEY[:-4] not in result.output
    assert "Settings, Account, My API keys" in err
    assert "auth login" not in err, "a CI job with a key cannot log in"
    assert "Could not validate credentials" in err, "the server's reason is kept"
    assert "request_id=req-401" in err


def test_a_rejected_saved_api_key_names_the_profile(cfg, refusing):
    config.save_profile("ci", {"url": SERVER, "auth_type": "api_key", "api_key": KEY})

    result = _projects_list("--profile", "ci")

    assert result.exit_code == EXIT_AUTH, result.output
    err = _plain(result.stderr)
    assert "profile 'ci'" in err and "rejected" in err and "ending in Zx9Q" in err
    assert KEY not in result.output


def test_no_credentials_at_all_says_how_to_supply_them(cfg, refusing, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_URL", SERVER)

    result = _projects_list()

    assert result.exit_code == EXIT_AUTH, result.output
    err = _plain(result.stderr)
    assert "No credentials were sent" in err
    assert "TESTLOOKUP_API_KEY" in err and "testlookup auth login" in err
    assert "rejected" not in err


def test_an_expired_saved_session_says_to_log_in_again(cfg, refusing):
    config.save_profile("work", {"url": SERVER, "auth_type": "jwt", "access_token": "a", "refresh_token": "r"})

    result = _projects_list("--profile", "work")

    assert result.exit_code == EXIT_AUTH, result.output
    err = _plain(result.stderr)
    assert "login session" in err and "profile 'work'" in err and "expired" in err
    assert "testlookup auth login" in err and "again" in err
    assert "TESTLOOKUP_API_KEY" not in err


def test_a_short_key_is_never_echoed():
    """Four characters of an eight-character key is half of it."""
    sent = client.sent_credential({"api_key": "abcd1234", "source": "env"}, {"X-API-Key": "abcd1234"})
    assert sent == SentCredential("api_key", "TESTLOOKUP_API_KEY", "")
    assert "1234" not in str(map_http_error(401, credential=sent))


def test_the_three_messages_differ_and_keep_exit_3():
    said = {
        str(map_http_error(401, credential=SentCredential("api_key", "TESTLOOKUP_API_KEY", "Zx9Q"))),
        str(map_http_error(401, credential=SentCredential("none"))),
        str(map_http_error(401, credential=SentCredential("session", "work"))),
        str(map_http_error(401)),
    }
    assert len(said) == 4
    assert all(text.startswith("Authentication failed.") for text in said)
    assert map_http_error(401, credential=SentCredential("none")).exit_code == EXIT_AUTH


def test_a_401_without_a_known_credential_no_longer_says_only_auth_login():
    text = str(map_http_error(401, "Token revoked"))
    assert "TESTLOOKUP_API_KEY" in text and "testlookup auth login" in text
    assert "Token revoked" in text


def test_a_saved_profile_without_credentials_is_not_told_to_set_a_variable_it_ignores(cfg, refusing):
    config.save_profile("work", {"url": SERVER, "auth_type": "jwt"})

    result = _projects_list("--profile", "work")

    assert result.exit_code == EXIT_AUTH, result.output
    err = _plain(result.stderr)
    assert "No credentials were sent" in err and "profile 'work'" in err
    assert "testlookup auth login --profile work" in err
    assert "TESTLOOKUP_API_KEY" not in err
