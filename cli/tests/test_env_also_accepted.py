"""The reporters' variable names are also accepted by the CLI (issue 987).

A team that set ``TESTLOOKUP_ENDPOINT`` and ``TESTLOOKUP_TOKEN`` for a reporter
had to set ``TESTLOOKUP_URL`` and ``TESTLOOKUP_API_KEY`` again for the CLI.
The CLI now reads both pairs. Its own names win when both are set, and a
saved profile still wins over all four.
"""
from __future__ import annotations

import re

import httpx
import pytest
from typer.testing import CliRunner

from testlookup_cli import client, config
from testlookup_cli.app import app
from testlookup_cli.errors import EXIT_AUTH

SERVER = "https://testlookup.example.test"
OTHER = "https://other.example.test"
KEY = "qai_test_only_key_ending_Zx9Q"
TOKEN = "eyJhbGciOi.test-only-login-token.Kq7T"
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
runner = CliRunner()


def _plain(text: str) -> str:
    return " ".join(_ANSI.sub("", text).split())


@pytest.fixture(autouse=True)
def cfg(monkeypatch, tmp_path):
    home = tmp_path / "testlookup"
    monkeypatch.setattr(config, "CONFIG_DIR", home)
    monkeypatch.setattr(config, "PROFILES_FILE", home / "profiles.json")
    monkeypatch.setattr(config, "ACTIVE_FILE", home / "active_profile")
    monkeypatch.setattr(config, "_env_ignored_warned", set(), raising=False)
    for name in ("TESTLOOKUP_PROFILE", "TESTLOOKUP_URL", "TESTLOOKUP_ENDPOINT", "TESTLOOKUP_API_KEY", "TESTLOOKUP_TOKEN"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def server(monkeypatch):
    state = {"status": 200, "requests": []}

    def handler(request: httpx.Request) -> httpx.Response:
        state["requests"].append(request)
        if state["status"] != 200:
            return httpx.Response(state["status"], json={"detail": "Could not validate credentials"})
        return httpx.Response(200, json=[])

    real = httpx.AsyncClient
    monkeypatch.setattr(client.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return state


def test_endpoint_is_read_as_the_server_address(monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_ENDPOINT", SERVER)
    profile = config.get_profile()
    assert profile["url"] == SERVER and profile["source"] == config.SOURCE_ENV


def test_url_wins_over_endpoint_when_both_are_set(monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_ENDPOINT", OTHER)
    monkeypatch.setenv("TESTLOOKUP_URL", SERVER)
    assert config.get_profile()["url"] == SERVER
    assert config.env_url() == (SERVER, "TESTLOOKUP_URL")


def test_token_with_the_api_key_prefix_is_sent_as_an_api_key(server, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_ENDPOINT", SERVER)
    monkeypatch.setenv("TESTLOOKUP_TOKEN", KEY)
    profile = config.get_profile()
    assert (profile["auth_type"], profile["api_key"], profile["credential_var"]) == ("api_key", KEY, "TESTLOOKUP_TOKEN")

    assert runner.invoke(app, ["projects", "list", "-o", "json"]).exit_code == 0
    (request,) = server["requests"]
    assert request.headers["x-api-key"] == KEY and "authorization" not in request.headers
    assert str(request.url).startswith(SERVER)


def test_any_other_token_is_sent_as_a_bearer_token(server, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_URL", SERVER)
    monkeypatch.setenv("TESTLOOKUP_TOKEN", TOKEN)
    profile = config.get_profile()
    assert (profile["auth_type"], profile["api_key"], profile["access_token"]) == ("jwt", None, TOKEN)

    assert runner.invoke(app, ["projects", "list", "-o", "json"]).exit_code == 0
    (request,) = server["requests"]
    assert request.headers["authorization"] == f"Bearer {TOKEN}" and "x-api-key" not in request.headers


def test_api_key_wins_over_token_when_both_are_set(monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_API_KEY", KEY)
    monkeypatch.setenv("TESTLOOKUP_TOKEN", TOKEN)
    profile = config.get_profile()
    assert profile["api_key"] == KEY and "access_token" not in profile and "credential_var" not in profile
    assert config.env_credential() == (KEY, None, "TESTLOOKUP_API_KEY")


def test_the_cli_names_alone_give_the_profile_they_always_gave(monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_URL", SERVER)
    monkeypatch.setenv("TESTLOOKUP_API_KEY", KEY)
    assert config.get_profile() == {
        "name": "default", "url": SERVER, "auth_type": "api_key", "api_key": KEY, "source": config.SOURCE_ENV,
    }


def test_an_unsaved_profile_name_selects_the_environment_under_the_other_names_too(monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_ENDPOINT", SERVER)
    assert config.get_profile("env")["url"] == SERVER
    monkeypatch.delenv("TESTLOOKUP_ENDPOINT")
    monkeypatch.setenv("TESTLOOKUP_TOKEN", KEY)
    assert config.get_profile("env")["api_key"] == KEY
    monkeypatch.delenv("TESTLOOKUP_TOKEN")
    with pytest.raises(config.UnknownProfileError):
        config.get_profile("env")


def test_a_refused_key_from_token_names_that_variable(server, monkeypatch):
    server["status"] = 401
    monkeypatch.setenv("TESTLOOKUP_URL", SERVER)
    monkeypatch.setenv("TESTLOOKUP_TOKEN", KEY)
    result = runner.invoke(app, ["projects", "list"])
    err = _plain(result.stderr)
    assert result.exit_code == EXIT_AUTH
    assert "rejected the API key in TESTLOOKUP_TOKEN (ending in Zx9Q)" in err
    assert "set TESTLOOKUP_TOKEN to it" in err and "Admin > Account > My API keys" in err
    assert KEY not in result.output


def test_a_refused_bearer_token_from_the_environment_is_not_called_a_saved_login(server, monkeypatch):
    server["status"] = 401
    monkeypatch.setenv("TESTLOOKUP_URL", SERVER)
    monkeypatch.setenv("TESTLOOKUP_TOKEN", TOKEN)
    result = runner.invoke(app, ["projects", "list"])
    err = _plain(result.stderr)
    assert result.exit_code == EXIT_AUTH
    assert "The server rejected the token in TESTLOOKUP_TOKEN" in err
    assert "saved login session" not in err
    assert TOKEN not in result.output and TOKEN[-4:] not in result.output


def test_a_saved_profile_still_wins_and_says_which_variables_it_hides(server, monkeypatch):
    config.save_profile("default", {"url": SERVER, "auth_type": "api_key", "api_key": KEY})
    monkeypatch.setenv("TESTLOOKUP_ENDPOINT", OTHER)
    monkeypatch.setenv("TESTLOOKUP_TOKEN", TOKEN)
    result = runner.invoke(app, ["projects", "list", "-o", "json"])
    assert result.exit_code == 0, result.output
    assert str(server["requests"][0].url).startswith(SERVER)
    assert "TESTLOOKUP_ENDPOINT and TESTLOOKUP_TOKEN are set and ignored" in _plain(result.stderr)
