"""The pytest plugin says, in normal output, whether results reached TestLookup.

Before this, a run printed nothing in every case: reporting on, the project
not set (plugin off), the server down, the key rejected, a misspelt variable.
The user found out when the dashboard was empty (issue 985).

Now there is one header line and one closing line. These tests drive the
plugin's hooks in pytest's own order against the fake server (``wire``);
``test_pytest_plugin_real_run.py`` checks the same lines under a real pytest.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

import testlookup_reporter as tr
from sdk_wire import FAKE_KEY, PytestParser, run_pytest_session, write_properties

URL = "http://testlookup.test"
NOT_AFFECTED = "The test run itself was not affected."


def _configured(monkeypatch, **extra: str) -> None:
    monkeypatch.setenv("TESTLOOKUP_ENDPOINT", URL)
    monkeypatch.setenv("TESTLOOKUP_API_KEY", FAKE_KEY)
    monkeypatch.setenv("TESTLOOKUP_PROJECT", "EverGreen")
    for name, value in extra.items():
        monkeypatch.setenv(name, value)


def _refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


def _status(code: int):
    return lambda request: httpx.Response(code, json={"detail": "x"})


# ── nothing configured: nothing printed ───────────────────────────────────────

def test_a_project_with_no_testlookup_setting_sees_no_line(wire):
    run = run_pytest_session()

    assert run.lines == []
    assert run.plugin is None and wire.requests == []


def test_a_variable_of_another_testlookup_tool_is_not_a_reason_to_speak(wire, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_PROFILE", "staging")  # the CLI's
    monkeypatch.setenv("TESTLOOKUP_MCP_READ_ONLY", "1")  # the MCP server's

    assert run_pytest_session().lines == []


# ── the header line ───────────────────────────────────────────────────────────

def test_reporting_on_names_the_server_the_project_and_the_build(wire, monkeypatch):
    _configured(monkeypatch, TESTLOOKUP_BUILD="build-42")

    run = run_pytest_session()

    assert run.header == [
        f"testlookup: live reporting ON -> {URL}, project EverGreen, build build-42"
    ]


@pytest.mark.parametrize(
    "unset, reason",
    [
        ("TESTLOOKUP_PROJECT", "TESTLOOKUP_PROJECT is not set"),
        ("TESTLOOKUP_API_KEY", "TESTLOOKUP_API_KEY is not set"),
        ("TESTLOOKUP_ENDPOINT", "TESTLOOKUP_ENDPOINT is not set"),
    ],
)
def test_reporting_off_gives_the_setting_that_is_missing(wire, monkeypatch, unset, reason):
    _configured(monkeypatch)
    monkeypatch.delenv(unset)

    run = run_pytest_session()

    assert run.header == [f"testlookup: reporting OFF: {reason}"]
    assert run.summary == [], "the header said it; no second line"


def test_reporting_off_lists_every_missing_setting(wire, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_BUILD", "build-42")

    assert run_pytest_session().header == [
        "testlookup: reporting OFF: TESTLOOKUP_ENDPOINT, TESTLOOKUP_API_KEY "
        "and TESTLOOKUP_PROJECT are not set"
    ]


def test_a_config_file_or_a_flag_is_enough_to_be_told(wire):
    assert run_pytest_session(project="EverGreen").header != []
    write_properties(Path("testlookup.properties"), endpoint=URL)
    assert run_pytest_session().header == [
        "testlookup: reporting OFF: TESTLOOKUP_API_KEY and TESTLOOKUP_PROJECT are not set"
    ]


def test_with_pytest_q_the_off_line_moves_to_the_end(wire, monkeypatch):
    """pytest -q asks no plugin for a header, and CI often runs -q."""
    _configured(monkeypatch)
    monkeypatch.delenv("TESTLOOKUP_PROJECT")

    run = run_pytest_session(quiet=True)

    assert run.header == []
    assert run.summary == ["testlookup: reporting OFF: TESTLOOKUP_PROJECT is not set"]


def test_a_reporter_that_cannot_start_leaves_the_run_alone(wire, monkeypatch):
    """A CA bundle path that does not exist used to raise out of pytest_configure."""
    _configured(monkeypatch, TESTLOOKUP_CA_CERT="/no/such/ca-bundle.crt")

    run = run_pytest_session()

    assert run.plugin is None
    assert run.header == [
        "testlookup: reporting OFF: the reporter could not start (FileNotFoundError)"
    ]


# ── the closing line ──────────────────────────────────────────────────────────

def test_the_closing_line_counts_what_was_sent(wire, monkeypatch):
    _configured(monkeypatch)

    assert run_pytest_session(results=3).summary == [
        "testlookup: 3 results sent, 0 failed to send (run r-1)"
    ]
    assert run_pytest_session(results=1).summary == [
        "testlookup: 1 result sent, 0 failed to send (run r-1)"
    ]


@pytest.mark.parametrize(
    "answer, clause",
    [
        (_refuse, f"the server at {URL} is unreachable"),
        (_status(401), f"the server at {URL} rejected the API key or token (401)"),
        (_status(403), f"the server at {URL} refused the request (403)"),
        (_status(500), f"the server at {URL} answered HTTP 500"),
    ],
    ids=["unreachable", "401", "403", "500"],
)
def test_a_session_that_cannot_start_is_said_twice(wire, monkeypatch, answer, clause):
    _configured(monkeypatch)
    wire.answer = answer

    run = run_pytest_session()

    assert run.header == [f"testlookup: reporting OFF: {clause}. The tests run as normal."]
    assert run.summary == [f"testlookup: no results sent: {clause}. {NOT_AFFECTED}"]
    assert run.exitstatus == 0


def test_results_lost_during_the_run_are_counted_with_the_reason(wire, monkeypatch):
    _configured(monkeypatch)
    wire.answer = lambda request: (
        httpx.Response(403, json={"detail": "x"}) if request.url.path.endswith("/events/batch") else None
    )

    run = run_pytest_session(results=2)

    assert run.header[0].startswith("testlookup: live reporting ON -> ")
    assert run.summary == [
        "testlookup: 0 results sent, 2 failed to send (run r-1): "
        f"the server at {URL} refused the request (403). {NOT_AFFECTED}"
    ]


def test_no_line_carries_the_key_or_a_password_in_the_address(wire, monkeypatch):
    _configured(monkeypatch, TESTLOOKUP_ENDPOINT="http://ci:hunter2@testlookup.test:8443/base?k=v")
    wire.answer = _status(401)

    text = "\n".join(run_pytest_session().lines)

    assert "http://testlookup.test:8443/base" in text
    for secret in (FAKE_KEY, FAKE_KEY[-8:], "hunter2", "k=v"):
        assert secret not in text


@pytest.mark.parametrize(
    "answer, failure",
    [
        (_status(401), "rejected (401)"),
        (_status(403), "refused (403)"),
        (_status(404), "HTTP 404"),
        (lambda request: httpx.Response(503, headers={"Retry-After": "120"}), "HTTP 503"),
        (_refuse, "unreachable"),
        (lambda request: 1 / 0, "error (ZeroDivisionError)"),
    ],
    ids=["401", "403", "404", "503 past the retry budget", "transport", "anything else"],
)
def test_a_lost_batch_leaves_its_failure_class_on_the_session(monkeypatch, answer, failure):
    async def no_sleep(seconds):
        return None

    monkeypatch.setattr(tr.asyncio, "sleep", no_sleep)
    live = object.__new__(tr.LiveSession)
    live.session_id, live.session_token, live.run_id = "s-1", "st-1", "r-1"
    live._http = httpx.AsyncClient(base_url=URL, transport=httpx.MockTransport(answer))
    live._stats = {"sent": 0, "failed": 0}
    live.retry_cap_seconds = tr.PYTEST_MAX_RETRY_TOTAL_SECONDS
    assert live.last_failure is None

    asyncio.run(live._post_batch([{"event_type": "test_result", "test_name": "t", "status": "PASSED"}]))

    assert live._stats == {"sent": 0, "failed": 1}
    assert live.last_failure == failure


@pytest.mark.parametrize(
    "given, shown",
    [
        ("https://testlookup.example.com/", "https://testlookup.example.com"),
        ("http://ci:hunter2@testlookup.test:8443/base/?k=v#frag", "http://testlookup.test:8443/base"),
        ("http://[::1]:8000", "http://[::1]:8000"),
        ("localhost:8000", "localhost:8000"),
        ("ci:hunter2@testlookup.test", "(address not shown)"),
        ("", ""),
        (None, ""),
    ],
)
def test_the_address_is_shown_without_credentials(given, shown):
    assert tr._display_address(given) == shown


# ── a broken status line never breaks the run ─────────────────────────────────

def test_an_error_while_writing_the_lines_is_swallowed(wire, monkeypatch):
    _configured(monkeypatch)

    def boom(self):
        raise RuntimeError("boom")

    monkeypatch.setattr(tr._PytestStatus, "header_lines", boom)
    monkeypatch.setattr(tr._PytestStatus, "summary_lines", boom)
    monkeypatch.setattr(tr._PytestStatus, "problem", boom)

    run = run_pytest_session(strict=True)

    assert run.lines == [] and run.exitstatus == 0
    assert run.plugin._live.stats == {"sent": 1, "failed": 0}


def test_an_error_while_preparing_the_status_still_starts_the_plugin(wire, monkeypatch):
    _configured(monkeypatch)
    monkeypatch.setattr(tr, "setting_hints", lambda: 1 / 0)

    run = run_pytest_session()

    assert run.lines == [] and run.plugin._live.stats == {"sent": 1, "failed": 0}


def test_the_flag_list_matches_the_options_pytest_is_given():
    parser = PytestParser()
    tr.pytest_addoption(parser)

    assert set(tr.PYTEST_FLAGS) == set(parser.group.defaults)
