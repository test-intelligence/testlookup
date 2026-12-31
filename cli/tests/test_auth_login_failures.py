"""`auth login` says why it failed (issue 983).

Every answer other than 200 read "Login failed — check username and password",
an unreachable server read "All connection attempts failed", and every failure
exited 3 (bad credentials). Now:

* a server that cannot be reached prints the message every other command
  prints and exits 1 (a timeout 6);
* a URL without http:// or https:// is named before the password is sent;
* a wrong password (401), too many attempts (429, with the wait when the
  server gives one) and a server error (5xx) read differently;
* the request id is kept, as for other commands.
"""
from __future__ import annotations

import re

import httpx
import pytest
from testlookup_cli import client, config
from testlookup_cli.app import app
from testlookup_cli.errors import EXIT_AUTH, EXIT_ERROR, EXIT_TIMEOUT, EXIT_VALIDATION
from typer.testing import CliRunner

SERVER = "https://testlookup.example.test"
PASSWORD = "ci-password-test-only"
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _plain(text: str) -> str:
    return " ".join(_ANSI.sub("", text).split())


@pytest.fixture
def cfg(monkeypatch, tmp_path):
    home = tmp_path / "testlookup"
    monkeypatch.setattr(config, "CONFIG_DIR", home)
    monkeypatch.setattr(config, "PROFILES_FILE", home / "profiles.json")
    monkeypatch.setattr(config, "ACTIVE_FILE", home / "active_profile")
    for name in ("TESTLOOKUP_PROFILE", "TESTLOOKUP_URL", "TESTLOOKUP_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return home


@pytest.fixture
def answer(monkeypatch):
    """The login endpoint answers ``state["response"]`` (an httpx.Response, or an exception to raise)."""
    state: dict = {"response": httpx.Response(200, json={"access_token": "a", "refresh_token": "r"}), "requests": []}
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        state["requests"].append(request)
        if isinstance(state["response"], Exception):
            raise state["response"]
        return state["response"]

    monkeypatch.setattr(
        client.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    return state


def _login(*extra: str):
    return CliRunner().invoke(app, ["auth", "login", "-u", "dana", "--password-stdin", *extra], input=PASSWORD + "\n")


def test_an_unreachable_server_reads_like_every_other_command_and_exits_1(cfg, answer):
    answer["response"] = httpx.ConnectError("All connection attempts failed")

    result = _login("--url", SERVER)

    assert result.exit_code == EXIT_ERROR, result.output
    err = _plain(result.stderr)
    assert f"Cannot reach the TestLookup server at {SERVER}" in err
    assert "All connection attempts failed" not in err
    assert not config.PROFILES_FILE.exists()


def test_a_login_that_times_out_exits_with_the_timeout_code(cfg, answer):
    answer["response"] = httpx.ConnectTimeout("slow")
    result = _login("--url", SERVER)
    assert result.exit_code == EXIT_TIMEOUT, result.output
    assert "timed out" in _plain(result.stderr)


@pytest.mark.parametrize("url", ["testlookup.example.test", "localhost:8000"])
def test_a_url_without_a_scheme_is_named_before_anything_is_sent(cfg, answer, url):
    result = _login("--url", url)

    assert result.exit_code == EXIT_VALIDATION, result.output
    err = _plain(result.stderr)
    assert url in err and "https://" in err and "http://" in err
    assert answer["requests"] == [], "the password must not be sent to a URL nobody can resolve"
    assert PASSWORD not in result.output


def test_a_wrong_password_says_so_and_exits_3(cfg, answer):
    answer["response"] = httpx.Response(
        401, json={"detail": "Incorrect username or password"}, headers={"X-Request-ID": "req-login-1"},
    )
    result = _login("--url", SERVER)

    assert result.exit_code == EXIT_AUTH, result.output
    err = _plain(result.stderr)
    assert "Login failed" in err and "username or password" in err
    assert "request_id=req-login-1" in err


def test_too_many_attempts_names_the_wait_and_does_not_blame_the_password(cfg, answer):
    answer["response"] = httpx.Response(429, json={"detail": "Too many login attempts"}, headers={"Retry-After": "30"})
    result = _login("--url", SERVER)

    assert result.exit_code == EXIT_ERROR, result.output
    err = _plain(result.stderr)
    assert "too many" in err.lower() and "30 seconds" in err
    assert "check username and password" not in err


def test_too_many_attempts_without_a_retry_time_still_reads_as_a_limit(cfg, answer):
    answer["response"] = httpx.Response(429, json={"detail": "Rate limit exceeded"})
    result = _login("--url", SERVER)
    assert result.exit_code == EXIT_ERROR, result.output
    assert "too many" in _plain(result.stderr).lower()


@pytest.mark.parametrize("status", [500, 502, 503])
def test_a_server_error_is_not_reported_as_a_wrong_password(cfg, answer, status):
    answer["response"] = httpx.Response(status, text="no available server", headers={"X-Request-ID": "req-5xx"})
    result = _login("--url", SERVER)

    assert result.exit_code == EXIT_ERROR, result.output
    err = _plain(result.stderr)
    assert f"HTTP {status}" in err and "server" in err.lower()
    assert "were not checked" in err
    assert "no available server" in err
    assert "request_id=req-5xx" in err
    assert not config.PROFILES_FILE.exists()


def test_the_three_refusals_read_differently(cfg, answer):
    said = set()
    for response in (
        httpx.Response(401, json={"detail": "Incorrect username or password"}),
        httpx.Response(429, json={"detail": "Too many"}),
        httpx.Response(500, json={"detail": "Internal Server Error"}),
    ):
        answer["response"] = response
        said.add(_plain(_login("--url", SERVER).stderr))
    assert len(said) == 3
