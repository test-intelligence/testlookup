"""A CLI nobody configured says so, and a profile nobody made is not used (issue 983).

With no saved profile and neither ``TESTLOOKUP_URL`` nor ``TESTLOOKUP_API_KEY``
the CLI uses ``http://localhost:8000``. That still works (local development
relies on it), but it used to be silent: `projects list` said the server could
not be reached, `doctor` drew a green tick for a profile the user never made,
`auth whoami` exited 0 while not signed in, and `--profile typo` quietly meant
localhost too.
"""
from __future__ import annotations

import json
import re

import httpx
import pytest
from testlookup_cli import client, config
from testlookup_cli.app import app
from testlookup_cli.errors import EXIT_AUTH, EXIT_ERROR, EXIT_VALIDATION
from typer.testing import CliRunner

SERVER = "https://testlookup.example.test"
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
def server(monkeypatch):
    """Answers every request; ``state["down"]`` makes every request a refused connection."""
    state: dict = {"down": False, "requests": []}
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        state["requests"].append(request)
        if state["down"]:
            raise httpx.ConnectError("All connection attempts failed")
        if request.url.path == "/health/version":
            return httpx.Response(200, json={"version": "1.2.3", "build": {"revision": "abc"}})
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(200, json={"access_token": "a", "refresh_token": "r"})
        return httpx.Response(200, json=[])

    monkeypatch.setattr(
        client.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    return state


def _run(*args: str, input: str | None = None):
    return CliRunner().invoke(app, list(args), input=input)


# ── the localhost default: kept, and visible ─────────────────────────────


def test_the_default_still_reaches_localhost(cfg, server):
    result = _run("projects", "list", "-o", "json")
    assert result.exit_code == 0, result.output
    assert str(server["requests"][0].url) == "http://localhost:8000/api/v1/projects"


def test_a_connection_failure_with_nothing_configured_adds_a_setup_hint(cfg, server):
    server["down"] = True
    result = _run("projects", "list")

    assert result.exit_code == EXIT_ERROR, result.output
    err = _plain(result.stderr)
    assert "Cannot reach the TestLookup server at http://localhost:8000" in err
    assert "No server is configured" in err
    assert "TESTLOOKUP_URL" in err and "TESTLOOKUP_API_KEY" in err
    assert "testlookup auth login --url" in err
    hint = result.stderr[result.stderr.index("No server is configured"):]
    assert len(hint.strip().splitlines()) >= 2, "the setup hint is its own two lines"


def test_no_setup_hint_when_the_environment_names_the_server(cfg, server, monkeypatch):
    server["down"] = True
    monkeypatch.setenv("TESTLOOKUP_URL", SERVER)
    result = _run("projects", "list")

    assert result.exit_code == EXIT_ERROR, result.output
    err = _plain(result.stderr)
    assert f"Cannot reach the TestLookup server at {SERVER}" in err
    assert "No server is configured" not in err


def test_no_setup_hint_for_a_saved_profile(cfg, server):
    config.save_profile("default", {"url": SERVER, "auth_type": "jwt", "access_token": "a"})
    server["down"] = True
    assert "No server is configured" not in _plain(_run("projects", "list").stderr)


# ── doctor ───────────────────────────────────────────────────────────────


def _profile_check(result) -> dict:
    return next(check for check in json.loads(result.stdout)["checks"] if check["name"] == "profile")


def test_doctor_says_no_profile_is_configured_instead_of_a_green_tick(cfg, server):
    result = _run("doctor", "-o", "json")

    check = _profile_check(result)
    assert check["status"] == "warn"
    assert "no profile configured; using the default http://localhost:8000" in check["detail"]
    assert result.exit_code == 0, "a reachable local server is still not a failure"

    human = _run("doctor")
    assert "no profile configured; using the default http://localhost:8000" in _plain(human.output)


def test_doctor_keeps_the_tick_for_a_saved_profile_and_for_the_environment(cfg, server, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_URL", SERVER)
    from_env = _profile_check(_run("doctor", "-o", "json"))
    assert from_env["status"] == "ok" and SERVER in from_env["detail"]
    assert "TESTLOOKUP_URL" in from_env["detail"]

    monkeypatch.delenv("TESTLOOKUP_URL")
    config.save_profile("default", {"url": SERVER, "auth_type": "jwt", "access_token": "a"})
    saved = _profile_check(_run("doctor", "-o", "json"))
    assert saved == {"name": "profile", "status": "ok", "detail": f"'default' -> {SERVER}"}


def test_doctor_fails_on_a_profile_that_does_not_exist(cfg, server):
    config.save_profile("work", {"url": SERVER, "auth_type": "jwt", "access_token": "a"})
    result = _run("doctor", "--profile", "wrok", "-o", "json")

    assert result.exit_code == 1, result.output
    check = _profile_check(result)
    assert check["status"] == "fail"
    assert "Profile 'wrok' does not exist. Known profiles: work" in check["detail"]
    assert server["requests"] == []


# ── an unknown --profile ─────────────────────────────────────────────────


def test_an_unknown_profile_is_an_error_that_lists_the_known_ones(cfg, server):
    config.save_profile("work", {"url": SERVER, "auth_type": "jwt", "access_token": "a"})
    config.save_profile("ci", {"url": SERVER, "auth_type": "api_key", "api_key": "k"})

    result = _run("projects", "list", "--profile", "wrok")

    assert result.exit_code == EXIT_VALIDATION, result.output
    err = _plain(result.stderr)
    assert "Profile 'wrok' does not exist. Known profiles: ci, work." in err
    assert server["requests"] == [], "nothing is sent to localhost for a mistyped profile"


def test_an_unknown_profile_with_no_saved_profiles_says_how_to_make_one(cfg, server):
    result = _run("projects", "list", "--profile", "staging")
    assert result.exit_code == EXIT_VALIDATION, result.output
    err = _plain(result.stderr)
    assert "Profile 'staging' does not exist." in err
    assert "testlookup auth login --profile staging" in err


def test_an_unsaved_profile_name_still_selects_the_environment(cfg, server, monkeypatch):
    """The documented CI use: an unsaved name plus TESTLOOKUP_URL / TESTLOOKUP_API_KEY."""
    monkeypatch.setenv("TESTLOOKUP_URL", SERVER)
    monkeypatch.setenv("TESTLOOKUP_API_KEY", "qai_test_only")

    result = _run("projects", "list", "--profile", "env", "-o", "json")

    assert result.exit_code == 0, result.output
    assert str(server["requests"][0].url) == f"{SERVER}/api/v1/projects"
    assert server["requests"][0].headers["x-api-key"] == "qai_test_only"


def test_the_built_in_default_name_is_not_an_unknown_profile(cfg, server):
    assert _run("projects", "list", "--profile", "default", "-o", "json").exit_code == 0


def test_auth_login_creates_the_profile_it_is_given(cfg, server):
    result = _run(
        "auth", "login", "--profile", "staging", "--url", SERVER, "-u", "dana", "--password-stdin",
        input="ci-password-test-only\n",
    )
    assert result.exit_code == 0, result.output
    assert config.get_saved_profile("staging")["url"] == SERVER
    assert _run("projects", "list", "--profile", "staging", "-o", "json").exit_code == 0


def test_auth_login_to_a_new_profile_without_a_url_uses_the_default(cfg, server):
    result = _run("auth", "login", "--profile", "local", "-u", "dana", "--password-stdin", input="pw-test-only\n")
    assert result.exit_code == 0, result.output
    assert str(server["requests"][0].url) == "http://localhost:8000/api/v1/auth/login"


# ── auth whoami ──────────────────────────────────────────────────────────


def test_whoami_exits_non_zero_when_not_signed_in(cfg):
    result = _run("auth", "whoami", "-o", "json")

    assert result.exit_code == EXIT_AUTH, result.output
    assert json.loads(result.stdout)["authenticated"] is False, "stdout is still the one document"
    err = _plain(result.stderr)
    assert "Not signed in" in err and "TESTLOOKUP_API_KEY" in err and "testlookup auth login" in err


@pytest.mark.parametrize("saved", [
    {"url": SERVER, "auth_type": "jwt", "access_token": "a"},
    {"url": SERVER, "auth_type": "api_key", "api_key": "k"},
])
def test_whoami_exits_zero_when_signed_in(cfg, saved):
    config.save_profile("default", saved)
    result = _run("auth", "whoami", "-o", "json")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["authenticated"] is True


def test_whoami_with_the_key_in_the_environment_is_signed_in(cfg, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_API_KEY", "qai_test_only")
    assert _run("auth", "whoami").exit_code == 0


def test_whoami_refuses_a_profile_that_does_not_exist(cfg):
    result = _run("auth", "whoami", "--profile", "wrok")
    assert result.exit_code == EXIT_VALIDATION, result.output
    assert "Profile 'wrok' does not exist." in _plain(result.stderr)
