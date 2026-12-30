"""TM-2 E4: ``testlookup cases export --background`` exports through a server job.

Pinned: what the job is started with (the format and the export's filters in the body, the project in the
query); the command reads the job until it settles and streams the file; a selection too large for a direct
export switches to the job by itself and says so; the plain workbook is refused with the formats to use; an
export already running is waited for only when it is the same kind, format and filters; a failed job, a refused start
and a timeout each keep their exit code and leave no file.
"""
from __future__ import annotations

import re

import pytest
from typer.testing import CliRunner

from testlookup_cli import client
from testlookup_cli.app import app
from testlookup_cli.commands import cases

P1 = "11111111-1111-4111-8111-111111111111"
JOB = "22222222-2222-4222-8222-222222222222"
OTHER = "33333333-3333-4333-8333-333333333333"
JOBS = "/api/v1/test-management/case-exports"
TOO_LARGE = ("More than 10,000 cases match: a direct export holds at most 10,000. Export them in the background "
             "(Export on the Test cases page, or testlookup cases export --background), or narrow the filters.")
RUNNING = "You already have an export of this project in progress. Wait for it to finish."


def _refusal(status: int, code: str, message: str, **extra):
    exit_code = {409: 1, 422: 2, 403: 4, 404: 5}[status]
    return client.APIError(message, exit_code, status, detail={"code": code, "message": message, **extra})


def _job(status="queued", **over):
    return {"id": JOB, "project_id": P1, "kind": "cases", "format": "csv", "status": status, "row_count": None,
            "file_name": None, "error": None, **over}


@pytest.fixture
def api(monkeypatch):
    """The server: ``reads`` is what each GET of the job answers, in order (the last one repeats)."""
    state = {"calls": [], "start": _job(), "reads": [_job("running"), _job("succeeded", row_count=23456)],
             "direct": None, "sleeps": [], "clock": 0.0, "saved": []}

    async def _request(method, path, *, profile_name=None, params=None, json_body=None, **_kw):
        state["calls"].append((method, path, dict(params or {}), json_body))
        if path == "/api/v1/projects":
            return [{"id": P1, "name": "Payment Service"}]
        if method == "POST":
            if isinstance(state["start"], Exception):
                raise state["start"]
            return state["start"]
        answers = state["reads"]
        return answers.pop(0) if len(answers) > 1 else answers[0]

    async def _download(path, *, profile_name=None, params=None, timeout=60.0):
        state["calls"].append(("GET", path, dict(params or {}), None))
        if isinstance(state["direct"], Exception):
            raise state["direct"]
        return b"direct-bytes"

    async def _download_to_file(path, dest, *, profile_name=None, timeout=300.0):
        state["calls"].append(("GET", path, {}, None))
        dest.write_bytes(b"job-bytes!")
        state["saved"].append(path)
        return 10

    async def _sleep(seconds):
        # A wait that never ends fails here, not by filling the machine's memory.
        assert len(state["sleeps"]) < 1000, "the command is still waiting after 1,000 reads"
        state["sleeps"].append(seconds)
        state["clock"] += seconds

    monkeypatch.setattr(client, "request", _request)
    monkeypatch.setattr(client, "download", _download)
    monkeypatch.setattr(client, "download_to_file", _download_to_file)
    monkeypatch.setattr(cases, "_sleep", _sleep)
    monkeypatch.setattr(cases, "_now", lambda: state["clock"])
    return state


def _run(*args):
    result = CliRunner().invoke(app, ["cases", "export", "-p", P1, *args])
    # Typer forces Rich's terminal output when GITHUB_ACTIONS is set: compare plain text on one line.
    return result, " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())


def _posts(api):
    return [(path, params, body) for method, path, params, body in api["calls"] if method == "POST"]


def test_background_starts_a_job_with_the_filters_reads_it_until_it_is_done_and_streams_the_file(api, tmp_path):
    out = tmp_path / "cases.csv"
    result, plain = _run("-o", str(out), "--background", "--status", "approved", "--status", "active",
                         "--type", "functional", "--priority", "high", "--suite", "checkout", "--search", "login",
                         "--owner", "me", "--automation", "not_automated", "--requirement", "REQ-7", "--ai-generated")
    assert result.exit_code == 0, result.output
    assert _posts(api) == [(f"{JOBS}/cases", {"project_id": P1}, {
        "format": "csv", "status": ["approved", "active"], "test_type": ["functional"], "priority": ["high"],
        "suite_name": "checkout", "search": "login", "owner": "me", "automation": "not_automated",
        "requirement": "REQ-7", "ai_generated": True,
    })]
    # Read every two seconds until it settles, then one streamed download of that job.
    assert api["sleeps"] == [2.0, 2.0]
    assert api["saved"] == [f"{JOBS}/{JOB}/download"]
    assert out.read_bytes() == b"job-bytes!"
    assert "Saved 10 bytes of test cases (csv, 23,456 cases)" in plain
    assert not any(path.endswith("/export/v2") for _m, path, _p, _b in api["calls"]), "no direct export was tried"


@pytest.mark.parametrize(("argv", "route", "fmt", "kind"), [
    (("-f", "xlsx-v2"), f"{JOBS}/cases", "xlsx-v2", "cases"),
    (("-f", "json"), f"{JOBS}/cases", "json", "cases"),
    (("--history",), f"{JOBS}/history", "csv", "history"),
    (("--history", "-f", "xlsx"), f"{JOBS}/history", "xlsx", "history"),
])
def test_each_kind_and_format_goes_to_its_own_route(api, tmp_path, argv, route, fmt, kind):
    api["start"] = _job(kind=kind, format=fmt)
    api["reads"] = [_job("succeeded", kind=kind, format=fmt, row_count=1)]
    result, plain = _run("-o", str(tmp_path / "out.bin"), "--background", *argv)
    assert result.exit_code == 0, result.output
    assert _posts(api) == [(route, {"project_id": P1}, {"format": fmt})]
    assert f"({fmt}, 1 {'version' if kind == 'history' else 'case'})" in plain


@pytest.mark.parametrize(("argv", "sent"), [
    ((), {}),
    (("--ai-generated",), {"ai_generated": True}),
    (("--no-ai-generated",), {"ai_generated": False}),      # a filter too: the body keeps the false
])
def test_the_history_job_takes_the_suite_and_the_ai_filter(api, tmp_path, argv, sent):
    api["start"] = _job("succeeded", kind="history", row_count=2)
    result, _plain = _run("-o", str(tmp_path / "history.csv"), "--background", "--history", "--suite", "Checkout", *argv)
    assert result.exit_code == 0, result.output
    assert _posts(api) == [(f"{JOBS}/history", {"project_id": P1}, {"format": "csv", "suite_name": "Checkout", **sent})]


def test_a_selection_too_large_for_a_direct_export_switches_to_the_job_and_says_so(api, tmp_path):
    api["direct"] = _refusal(422, "export_too_large", TOO_LARGE, limit=10000)
    out = tmp_path / "cases.json"
    result, plain = _run("-o", str(out), "--status", "approved", "--suite", "checkout", "--no-ai-generated")
    assert result.exit_code == 0, result.output
    assert "too large for a direct export: exporting it in the background" in plain
    # The job exports the selection the direct export refused, not a wider one.
    filters = {"status": ["approved"], "suite_name": "checkout", "ai_generated": False}
    assert api["calls"][0] == ("GET", "/api/v1/test-management/cases/export/v2", {"project_id": P1, "format": "json", **filters}, None)
    assert _posts(api) == [(f"{JOBS}/cases", {"project_id": P1}, {"format": "json", **filters})]
    assert out.read_bytes() == b"job-bytes!"


def test_a_plain_workbook_too_large_names_the_formats_to_use_and_starts_nothing(api, tmp_path):
    api["direct"] = _refusal(422, "export_too_large", TOO_LARGE, limit=10000)
    out = tmp_path / "cases.xlsx"
    result, plain = _run("-o", str(out))
    assert result.exit_code == 2, result.output
    assert "Use --format xlsx-v2, csv or json" in plain
    assert "exporting it in the background" not in plain, "it does not say it is doing what it then refuses"
    assert _posts(api) == [] and not out.exists()


def test_background_with_the_plain_workbook_is_refused_before_any_request(api, tmp_path):
    out = tmp_path / "cases.xlsx"
    # A project NAME: resolving it would be a request.
    result = CliRunner().invoke(app, ["cases", "export", "-p", "Payment Service", "-o", str(out), "--background"])
    plain = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())
    assert result.exit_code == 2, result.output
    assert "Use --format xlsx-v2, csv or json" in plain
    assert api["calls"] == [] and not out.exists()


def test_another_refusal_of_the_direct_export_is_not_retried_in_the_background(api, tmp_path):
    api["direct"] = _refusal(422, "cell_too_long", "A test case has text that is longer than one Excel cell holds.")
    result, plain = _run("-o", str(tmp_path / "cases.csv"))
    assert result.exit_code == 2 and "longer than one Excel cell" in plain
    assert _posts(api) == []


def test_the_same_export_already_running_is_waited_for(api, tmp_path):
    api["start"] = _refusal(409, "export_running", RUNNING, job_id=OTHER)
    api["reads"] = [_job("running", id=OTHER), _job("succeeded", id=OTHER, row_count=7)]
    out = tmp_path / "cases.csv"
    result, plain = _run("-o", str(out), "--background")
    assert result.exit_code == 0, result.output
    assert "already in progress: waiting for it" in plain
    assert api["saved"] == [f"{JOBS}/{OTHER}/download"] and "7 cases" in plain


def test_a_different_export_already_running_is_not_mistaken_for_this_one(api, tmp_path):
    api["start"] = _refusal(409, "export_running", RUNNING, job_id=OTHER)
    api["reads"] = [_job("running", id=OTHER, kind="history", format="xlsx")]
    out = tmp_path / "cases.csv"
    result, plain = _run("-o", str(out), "--background")
    assert result.exit_code == 1, result.output
    assert "Another export of this project is in progress (history, xlsx)" in plain
    assert api["saved"] == [] and not out.exists()


@pytest.mark.parametrize(("argv", "running"), [
    # Everything the command sends, as the job row gives it back.
    (("--status", "draft", "--status", "approved", "--type", "functional", "--priority", "P1", "--suite", "checkout",
      "--search", "login", "--owner", "me", "--automation", "automated", "--requirement", "REQ-7", "--no-ai-generated"),
     {"status": ["draft", "approved"], "test_type": ["functional"], "priority": ["P1"], "suite_name": "checkout",
      "search": "login", "owner": "me", "automation": "automated", "requirement": "REQ-7", "ai_generated": False}),
    (("--status", "approved", "--status", "draft"), {"status": ["draft", "approved"]}),
    (("--suite", " Checkout"), {"suite_name": "checkout"}),
    (("--search", " "), {}),        # the server keeps no blank filter
])
def test_an_export_with_the_same_filters_already_running_is_waited_for(api, tmp_path, argv, running):
    api["start"] = _refusal(409, "export_running", RUNNING, job_id=OTHER)
    api["reads"] = [_job("running", id=OTHER, filters=running), _job("succeeded", id=OTHER, filters=running, row_count=7)]
    result, plain = _run("-o", str(tmp_path / "cases.csv"), "--background", *argv)
    assert result.exit_code == 0, result.output
    assert "The same export is already in progress: waiting for it" in plain
    assert api["saved"] == [f"{JOBS}/{OTHER}/download"]


@pytest.mark.parametrize(("argv", "running", "said"), [
    (("--suite", "checkout"), {"suite_name": "payments"}, "(suite_name=payments)"),
    (("--suite", "checkout"), {}, "(none)"),                          # the whole project is being exported
    ((), {"suite_name": "checkout", "status": ["draft", "approved"]}, "(suite_name=checkout, status=approved|draft)"),
    (("--ai-generated",), {"ai_generated": False}, "(ai_generated=false)"),
    (("--no-ai-generated",), {}, "(none)"),                           # False is a filter, not the same as none
    ((), {"folder": "f-1"}, "(folder=f-1)"),                          # started on the page
])
def test_an_export_with_other_filters_already_running_is_not_saved_as_this_one(api, tmp_path, argv, running, said):
    api["start"] = _refusal(409, "export_running", RUNNING, job_id=OTHER)
    api["reads"] = [_job("running", id=OTHER, filters=running), _job("succeeded", id=OTHER, filters=running, row_count=7)]
    out = tmp_path / "cases.csv"
    result, plain = _run("-o", str(out), "--background", *argv)
    assert result.exit_code == 1, result.output
    assert f"in progress with different filters {said}" in plain and "waiting for it" not in plain
    assert api["sleeps"] == [] and api["saved"] == [] and not out.exists()


def test_a_refused_start_keeps_the_servers_sentence_and_its_exit_code(api, tmp_path):
    sentence = "123,456 cases match: a background export holds at most 100,000. Narrow the filters and export each part."
    api["start"] = _refusal(422, "job_too_large", sentence, rows=123456, limit=100000)
    out = tmp_path / "cases.csv"
    result, plain = _run("-o", str(out), "--background")
    assert result.exit_code == 2 and sentence in plain
    assert api["sleeps"] == [] and not out.exists()


@pytest.mark.parametrize(("last", "said"), [
    (_job("failed", error="The export could not be stored (ConnectionError). Start it again."), "could not be stored"),
    (_job("expired"), "The export did not finish. Start it again."),
])
def test_an_export_that_does_not_succeed_exits_1_and_saves_nothing(api, tmp_path, last, said):
    api["reads"] = [last]
    out = tmp_path / "cases.csv"
    result, plain = _run("-o", str(out), "--background")
    assert result.exit_code == 1 and said in plain
    assert api["saved"] == [] and not out.exists()


def test_the_wait_ends_at_the_timeout_and_names_the_export(api, tmp_path):
    api["reads"] = [_job("running")]
    out = tmp_path / "cases.csv"
    result, plain = _run("-o", str(out), "--background", "--timeout", "5")
    assert result.exit_code == 6, result.output
    assert f"still being prepared after 5 seconds (export {JOB})" in plain
    assert "Run the same command again" in plain
    assert api["sleeps"] == [2.0, 2.0, 2.0], "read at 2, 4 and 6 seconds, then the deadline has passed"
    assert api["saved"] == [] and not out.exists()


def test_a_job_that_is_already_done_when_started_is_downloaded_without_waiting(api, tmp_path):
    api["start"] = _job("succeeded", row_count=3)
    result, _plain = _run("-o", str(tmp_path / "cases.csv"), "--background")
    assert result.exit_code == 0 and api["sleeps"] == []


def test_the_body_never_carries_the_project_and_the_paths_are_the_servers():
    assert cases.job_body("csv", {"project_id": P1, "status": ["active"], "owner": "me"}) == {
        "format": "csv", "status": ["active"], "owner": "me"}
    assert cases.JOBS == JOBS and cases.JOB_START == {"cases": f"{JOBS}/cases", "history": f"{JOBS}/history"}
