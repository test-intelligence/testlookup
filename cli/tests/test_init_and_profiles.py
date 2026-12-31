"""`testlookup init`, `auth profiles`, and `auth login --api-key` (issue 987).

A key user exported two variables in every shell and looked the project id up
by hand. `init` checks an address and a key against the server, lists the
projects, and saves a profile with a default project; `auth profiles` lists,
switches and deletes what is saved; `auth login --api-key` saves a key to a
profile. Pinned throughout: NO SECRET IS PRINTED, by any command, in any outcome.
"""
from __future__ import annotations

import json
import re

import httpx
import pytest
from typer.testing import CliRunner

from testlookup_cli import client, config
from testlookup_cli.app import app
from testlookup_cli.commands import auth

SERVER = "https://testlookup.example.test"
KEY = "qai_test_only_key_ending_Zx9Q"
P1 = "11111111-1111-4111-8111-111111111111"
P2 = "22222222-2222-4222-8222-222222222222"
ONE = [{"id": P1, "name": "Payments", "slug": "payments"}]
TWO = [*ONE, {"id": P2, "name": "Checkout Service", "slug": "checkout-service"}]
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
runner = CliRunner()


def _plain(text: str) -> str:
    return " ".join(_ANSI.sub("", text).split())


def _no_secret(result, *secrets: str) -> None:
    """Neither the secret nor its tail is anywhere in what the command printed."""
    for secret in secrets or (KEY,):
        for part in (secret, secret[-8:], secret[-4:]):
            assert part not in result.output, "a secret, or a part of one, was printed"


@pytest.fixture(autouse=True)
def cfg(monkeypatch, tmp_path):
    home = tmp_path / "testlookup"
    monkeypatch.setattr(config, "CONFIG_DIR", home)
    monkeypatch.setattr(config, "PROFILES_FILE", home / "profiles.json")
    monkeypatch.setattr(config, "ACTIVE_FILE", home / "active_profile")
    monkeypatch.setattr(config, "_env_ignored_warned", set(), raising=False)
    for name in ("TESTLOOKUP_PROFILE", "TESTLOOKUP_URL", "TESTLOOKUP_ENDPOINT", "TESTLOOKUP_API_KEY",
                 "TESTLOOKUP_TOKEN", "TESTLOOKUP_PROJECT"):
        monkeypatch.delenv(name, raising=False)
    return home


@pytest.fixture
def server(monkeypatch):
    """A stand-in server: answers the project list as ``state`` says and keeps every request."""
    state = {"projects": TWO, "status": 200, "requests": [], "down": False}

    def handler(request: httpx.Request) -> httpx.Response:
        state["requests"].append(request)
        if state["down"]:
            raise httpx.ConnectError("connection refused", request=request)
        if state["status"] != 200:
            return httpx.Response(state["status"], json={"detail": "refused"})
        assert request.url.path == "/api/v1/projects", request.url.path
        return httpx.Response(200, json=state["projects"])

    real = httpx.AsyncClient
    monkeypatch.setattr(client.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return state


def _saved(name: str = "default") -> dict | None:
    return config.get_saved_profile(name)


# ── init ─────────────────────────────────────────────────────────────────


def test_init_with_options_checks_the_key_and_saves_a_profile_with_a_default_project(server):
    result = runner.invoke(app, ["init", "--url", SERVER + "/", "--api-key", KEY, "--project", "payments"])
    assert result.exit_code == 0, result.output
    assert _saved() == {"url": SERVER, "auth_type": "api_key", "api_key": KEY, "default_project": P1,
                        "default_project_name": "Payments", "name": "default"}
    assert config.get_active_profile_name() == "default"
    (request,) = server["requests"]
    assert request.headers["x-api-key"] == KEY and str(request.url) == SERVER + "/api/v1/projects"
    shown = _plain(result.output)
    assert f"Connected to {SERVER}" in shown and "Payments" in shown and "Checkout Service" in shown
    assert f"Default project: Payments ({P1})" in shown
    assert "Next: testlookup upload <report file or directory>" in shown
    _no_secret(result)
    assert "--api-key puts the key on the command line" in _plain(result.stderr)


def test_init_reads_the_key_from_standard_input_without_a_warning(server):
    result = runner.invoke(app, ["init", "--url", SERVER, "--api-key", "-", "--project", P2, "--profile", "ci"], input=KEY + "\n")
    assert result.exit_code == 0, result.output
    assert _saved("ci")["api_key"] == KEY and _saved("ci")["default_project"] == P2
    assert config.get_active_profile_name() == "ci"
    assert "command line" not in _plain(result.stderr)
    _no_secret(result)


@pytest.mark.parametrize("url_var, key_var", [("TESTLOOKUP_URL", "TESTLOOKUP_API_KEY"), ("TESTLOOKUP_ENDPOINT", "TESTLOOKUP_TOKEN")])
def test_init_in_a_script_takes_everything_from_the_environment(server, monkeypatch, url_var, key_var):
    server["projects"] = ONE
    monkeypatch.setenv(url_var, SERVER)
    monkeypatch.setenv(key_var, KEY)
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0, result.output
    assert _saved()["api_key"] == KEY and _saved()["default_project"] == P1, "the only project is the default"
    _no_secret(result)


def test_init_in_a_script_names_every_missing_value_in_one_message(server):
    result = runner.invoke(app, ["init"])
    shown = _plain(result.stderr)
    assert result.exit_code == 2
    assert shown.count("init needs:") == 1
    for word in ("--url", "TESTLOOKUP_URL", "--api-key", "TESTLOOKUP_API_KEY", "Admin > Account > My API keys"):
        assert word in shown, word
    assert server["requests"] == [] and _saved() is None


def test_init_saves_nothing_when_the_server_refuses_the_key(server):
    server["status"] = 401
    result = runner.invoke(app, ["init", "--url", SERVER, "--api-key", "-"], input=KEY + "\n")
    assert result.exit_code == 3
    assert f"The server at {SERVER} rejected this API key" in _plain(result.stderr)
    assert _saved() is None and not config.ACTIVE_FILE.exists()
    _no_secret(result)


def test_init_saves_nothing_when_the_server_cannot_be_reached(server):
    server["down"] = True
    result = runner.invoke(app, ["init", "--url", SERVER, "--api-key", "-"], input=KEY + "\n")
    assert result.exit_code == 1
    assert _saved() is None
    _no_secret(result)


def test_init_with_several_projects_and_no_choice_saves_no_default_and_says_so(server):
    result = runner.invoke(app, ["init", "--url", SERVER, "--api-key", "-"], input=KEY + "\n")
    assert result.exit_code == 0, result.output
    assert "default_project" not in _saved()
    shown = _plain(result.output)
    assert "No default project was saved" in shown and "--project <name>" in shown
    assert "Next: testlookup upload <report file or directory> --project <id or name>" in shown


def test_init_refuses_a_project_that_is_not_in_the_list(server):
    result = runner.invoke(app, ["init", "--url", SERVER, "--api-key", "-", "--project", "Paymnts"], input=KEY + "\n")
    assert result.exit_code == 5
    assert "Project 'Paymnts' is not one of them" in _plain(result.stderr)
    assert _saved() is None


def test_init_with_a_key_that_may_not_list_projects_still_saves_the_profile(server):
    server["status"] = 403
    result = runner.invoke(app, ["init", "--url", SERVER, "--api-key", "-"], input=KEY + "\n")
    assert result.exit_code == 0, result.output
    assert _saved()["api_key"] == KEY and "default_project" not in _saved()
    assert "may not list projects" in _plain(result.output)


def test_init_on_a_terminal_asks_for_what_was_not_given_and_never_echoes_the_key(server, monkeypatch):
    monkeypatch.setattr(auth, "is_interactive", lambda: True)
    result = runner.invoke(app, ["init"], input=f"{SERVER}\n{KEY}\nnope\n2\n")
    assert result.exit_code == 0, result.output
    assert _saved()["url"] == SERVER and _saved()["api_key"] == KEY
    assert _saved()["default_project"] == P2, "the second project of the list was chosen by its number"
    shown = _plain(result.output)
    assert "Server address" in shown and "API key" in shown and "'nope' is not one of the projects above" in shown
    _no_secret(result)


# ── auth login --api-key ─────────────────────────────────────────────────


def test_login_with_an_api_key_checks_it_and_saves_it_to_the_profile(server):
    result = runner.invoke(app, ["auth", "login", "--url", SERVER, "--api-key", "-", "--profile", "ci"], input=KEY + "\n")
    assert result.exit_code == 0, result.output
    assert _saved("ci") == {"url": SERVER, "auth_type": "api_key", "api_key": KEY, "name": "ci"}
    assert config.get_active_profile_name() == "ci"
    assert server["requests"][0].headers["x-api-key"] == KEY
    assert "Saved the API key to profile 'ci'" in _plain(result.output)
    _no_secret(result)

    # The saved key is what the next command sends: no variable is needed.
    assert runner.invoke(app, ["projects", "list", "-o", "json"]).exit_code == 0
    assert server["requests"][-1].headers["x-api-key"] == KEY


def test_login_with_a_key_on_the_command_line_warns_and_still_prints_no_part_of_it(server):
    result = runner.invoke(app, ["auth", "login", "--url", SERVER, "--api-key", KEY])
    assert result.exit_code == 0, result.output
    assert "--api-key puts the key on the command line" in _plain(result.stderr)
    _no_secret(result)


def test_login_refuses_a_key_together_with_a_username(server):
    result = runner.invoke(app, ["auth", "login", "--url", SERVER, "--api-key", "-", "-u", "ci"], input=KEY + "\n")
    assert result.exit_code == 2 and "not both" in _plain(result.stderr)
    assert server["requests"] == [] and _saved() is None


def test_login_with_a_key_needs_to_know_the_server(server):
    result = runner.invoke(app, ["auth", "login", "--api-key", "-"], input=KEY + "\n")
    assert result.exit_code == 2
    assert "--url" in _plain(result.stderr) and "TESTLOOKUP_URL" in _plain(result.stderr)
    assert server["requests"] == [] and _saved() is None


def test_login_saves_no_key_the_server_refuses(server):
    server["status"] = 401
    result = runner.invoke(app, ["auth", "login", "--url", SERVER, "--api-key", "-"], input=KEY + "\n")
    assert result.exit_code == 3 and "rejected this API key" in _plain(result.stderr)
    assert _saved() is None
    _no_secret(result)


def test_a_new_login_to_the_same_server_keeps_the_default_project(server):
    config.save_profile("default", {"url": SERVER, "auth_type": "api_key", "api_key": "qai_old_key_0000",
                                    "default_project": P1, "default_project_name": "Payments"})
    assert runner.invoke(app, ["auth", "login", "--url", SERVER, "--api-key", "-"], input=KEY + "\n").exit_code == 0
    assert _saved()["api_key"] == KEY and _saved()["default_project"] == P1
    assert auth._kept_default_project("default", "https://another.example.test") == {}


def test_whoami_shows_the_default_project_and_takes_json(server):
    config.save_profile("default", {"url": SERVER, "auth_type": "api_key", "api_key": KEY,
                                    "default_project": P1, "default_project_name": "Payments"})
    result = runner.invoke(app, ["auth", "whoami", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"profile": "default", "url": SERVER, "auth_type": "api_key",
                                         "authenticated": True, "default_project": "Payments"}
    _no_secret(result)


# ── auth profiles ────────────────────────────────────────────────────────


@pytest.fixture
def profiles():
    config.save_profile("ci", {"url": SERVER, "auth_type": "api_key", "api_key": KEY,
                               "default_project": P1, "default_project_name": "Payments"})
    config.save_profile("me", {"url": "https://staging.example.test", "auth_type": "jwt",
                               "access_token": "access-token-secret-1234", "refresh_token": "refresh-token-secret-5678"})
    config.set_active_profile("ci")


SECRETS = (KEY, "access-token-secret-1234", "refresh-token-secret-5678")


def test_profiles_list_shows_what_is_saved_and_no_secret(profiles):
    result = runner.invoke(app, ["auth", "profiles", "list", "-o", "json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == [
        {"name": "ci", "active": True, "url": SERVER, "credentials": "api key", "default_project": "Payments"},
        {"name": "me", "active": False, "url": "https://staging.example.test", "credentials": "login", "default_project": ""},
    ]
    _no_secret(result, *SECRETS)

    table = runner.invoke(app, ["auth", "profiles", "list"], env={"COLUMNS": "200", "TERM": "dumb"})
    shown = _plain(table.output)
    assert table.exit_code == 0 and "ci" in shown and "staging.example.test" in shown and "api key" in shown
    _no_secret(table, *SECRETS)


def test_profiles_list_with_nothing_saved():
    result = runner.invoke(app, ["auth", "profiles", "list"])
    assert result.exit_code == 0 and "No profiles are saved" in _plain(result.output)
    assert json.loads(runner.invoke(app, ["auth", "profiles", "list", "--json"]).stdout) == []


def test_profiles_use_makes_a_saved_profile_the_active_one(profiles, monkeypatch):
    result = runner.invoke(app, ["auth", "profiles", "use", "me"])
    assert result.exit_code == 0, result.output
    assert config.get_active_profile_name() == "me"
    assert "Active profile: me (https://staging.example.test)" in _plain(result.output)

    monkeypatch.setenv("TESTLOOKUP_PROFILE", "ci")
    warned = runner.invoke(app, ["auth", "profiles", "use", "me"])
    assert "TESTLOOKUP_PROFILE is set to 'ci' and wins" in _plain(warned.stderr)


def test_profiles_use_refuses_a_name_that_is_not_saved(profiles):
    result = runner.invoke(app, ["auth", "profiles", "use", "prod"])
    assert result.exit_code == 2
    assert "Profile 'prod' is not saved. Saved profiles: ci, me." in _plain(result.stderr)
    assert config.get_active_profile_name() == "ci"


def test_profiles_delete_asks_first_and_removes_the_profile(profiles):
    kept = runner.invoke(app, ["auth", "profiles", "delete", "me"], input="n\n")
    assert kept.exit_code == 1 and _saved("me") is not None

    result = runner.invoke(app, ["auth", "profiles", "delete", "me", "--yes"])
    assert result.exit_code == 0, result.output
    assert _saved("me") is None and _saved("ci") is not None
    assert config.get_active_profile_name() == "ci", "another profile's deletion leaves the active one"
    assert "not ended on the server" in _plain(result.stderr)
    _no_secret(result, *SECRETS)


def test_deleting_the_active_profile_leaves_none_active_and_says_the_key_still_works(profiles):
    result = runner.invoke(app, ["auth", "profiles", "delete", "ci", "-y"])
    assert result.exit_code == 0, result.output
    assert _saved("ci") is None and config.get_active_profile_name() == "default"
    shown = _plain(result.stderr)
    assert "It was the active profile" in shown
    assert "still valid on the server" in shown and "Admin > Account > My API keys" in shown
    _no_secret(result, *SECRETS)


def test_profiles_delete_refuses_a_name_that_is_not_saved(profiles):
    result = runner.invoke(app, ["auth", "profiles", "delete", "prod", "--yes"])
    assert result.exit_code == 2 and "is not saved" in _plain(result.stderr)


def test_logout_names_the_page_where_a_key_is_revoked(profiles):
    result = runner.invoke(app, ["auth", "logout", "--profile", "ci"])
    assert result.exit_code == 0, result.output
    assert "Admin > Account > My API keys" in _plain(result.stderr)
