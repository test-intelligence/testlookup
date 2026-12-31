"""Strict mode: a run that was meant to report and did not exits non-zero.

Off by default -- reporting never fails a run. ``--testlookup-strict``,
``TESTLOOKUP_STRICT=1``, the ``testlookup_strict`` ini option or
``testlookup.strict=true`` turn it on (issue 985). It changes only a run that
would have exited 0; a run whose tests failed keeps its own status.
"""
from __future__ import annotations

from pathlib import Path

import httpx
import pytest

import testlookup_reporter as tr
from sdk_wire import FAKE_KEY, run_pytest_session, write_properties

URL = "http://testlookup.test"
STRICT_SAYS = "Strict mode is on, so pytest exits with status 1."


def _configured(monkeypatch) -> None:
    monkeypatch.setenv("TESTLOOKUP_ENDPOINT", URL)
    monkeypatch.setenv("TESTLOOKUP_API_KEY", FAKE_KEY)
    monkeypatch.setenv("TESTLOOKUP_PROJECT", "EverGreen")


def _refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


def _lose_batches(request: httpx.Request):
    if request.url.path.endswith("/events/batch"):
        return httpx.Response(500, json={"detail": "x"})
    return None


def test_without_strict_a_lost_report_leaves_the_exit_status_alone(wire, monkeypatch):
    _configured(monkeypatch)
    wire.answer = _refuse

    run = run_pytest_session()

    assert run.exitstatus == 0
    assert STRICT_SAYS not in "\n".join(run.lines)


def test_strict_fails_a_run_whose_server_is_down(wire, monkeypatch):
    _configured(monkeypatch)
    wire.answer = _refuse

    run = run_pytest_session(strict=True)

    assert run.exitstatus == tr.STRICT_EXIT_STATUS == 1
    assert run.summary == [
        f"testlookup: no results sent: the server at {URL} is unreachable. {STRICT_SAYS}"
    ]


def test_strict_fails_a_run_that_lost_results_on_the_way(wire, monkeypatch):
    _configured(monkeypatch)
    wire.answer = _lose_batches

    run = run_pytest_session(strict=True, results=2)

    assert run.exitstatus == 1
    assert run.summary == [
        "testlookup: 0 results sent, 2 failed to send (run r-1): "
        f"the server at {URL} answered HTTP 500. {STRICT_SAYS}"
    ]


def test_strict_leaves_a_run_that_reported_alone(wire, monkeypatch):
    _configured(monkeypatch)

    run = run_pytest_session(strict=True)

    assert run.exitstatus == 0
    assert run.summary == ["testlookup: 1 result sent, 0 failed to send (run r-1)"]


@pytest.mark.parametrize("earned", [1, 2, 5], ids=["tests failed", "interrupted", "no tests"])
def test_strict_never_replaces_a_status_the_tests_earned(wire, monkeypatch, earned):
    _configured(monkeypatch)
    wire.answer = _refuse

    run = run_pytest_session(strict=True, exitstatus=earned)

    assert run.exitstatus == earned
    assert run.summary[0].endswith("The test run itself was not affected.")


def test_strict_fails_a_run_that_is_only_half_configured(wire, monkeypatch):
    """TESTLOOKUP_APIKEY for TESTLOOKUP_API_KEY: the plugin stays off, which is
    the failure strict mode is for."""
    _configured(monkeypatch)
    monkeypatch.delenv("TESTLOOKUP_API_KEY")
    monkeypatch.setenv("TESTLOOKUP_APIKEY", FAKE_KEY)

    run = run_pytest_session(strict=True)

    assert run.exitstatus == 1
    assert run.header == [
        "testlookup: reporting OFF: TESTLOOKUP_API_KEY is not set",
        "testlookup: unknown setting TESTLOOKUP_APIKEY (did you mean TESTLOOKUP_API_KEY?)",
    ]
    assert run.summary == [
        f"testlookup: reporting OFF: TESTLOOKUP_API_KEY is not set. {STRICT_SAYS}"
    ]


def test_the_ini_option_alone_keeps_an_unconfigured_machine_quiet(wire):
    """A repository sets testlookup_strict once for CI; a developer with no
    TestLookup setting at all still gets a plain, passing run."""
    run = run_pytest_session(ini={"testlookup_strict": True})

    assert run.exitstatus == 0 and run.lines == []


@pytest.mark.parametrize("source", ["flag", "env", "ini", "properties"])
def test_every_way_to_ask_for_strict_works(wire, monkeypatch, source):
    _configured(monkeypatch)
    wire.answer = _refuse
    flags, ini = {}, None
    if source == "flag":
        flags["strict"] = True
    elif source == "env":
        monkeypatch.setenv("TESTLOOKUP_STRICT", "true")
    elif source == "ini":
        ini = {"testlookup_strict": True}
    else:
        write_properties(Path("testlookup.properties"), strict="true")

    assert run_pytest_session(ini=ini, **flags).exitstatus == 1


@pytest.mark.parametrize("value", ["0", "false", "no", "off", ""])
def test_a_false_value_does_not_turn_strict_on(wire, monkeypatch, value):
    _configured(monkeypatch)
    wire.answer = _refuse
    monkeypatch.setenv("TESTLOOKUP_STRICT", value)

    assert run_pytest_session().exitstatus == 0


def test_a_config_without_the_ini_option_is_not_strict(wire, monkeypatch):
    """An older pytest wrapper may not know the ini option; that is not an error."""
    _configured(monkeypatch)
    wire.answer = _refuse
    monkeypatch.setattr(tr.logger, "debug", lambda *a, **k: None)

    class NoIni:
        pluginmanager = None

        def getoption(self, name, default=None):
            return default

    assert tr._PytestStatus._strict_requested(NoIni(), {}) is False
