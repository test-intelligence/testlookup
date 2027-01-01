"""What `upload file` and `upload dir` tell a CI job (issue 985).

* `upload dir -o json` / `-o yaml` print ONE document on stdout; the summary
  line goes to stderr; each entry carries its file name. Table mode draws a
  table instead of printing JSON.
* A successful `upload file` prints the run's web address when
  ``TESTLOOKUP_WEB_URL`` gives one, else the next command.
* Without `--wait` the command says on stderr that the file is queued, not read.
* With `--wait` it prints one line at the start and ends with a sentence
  ("3 tests: 2 passed, 1 failed"), never a Python dict.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml
from testlookup_cli import upload_output
from testlookup_cli.app import app
from testlookup_cli.commands import upload
from typer.testing import CliRunner

runner = CliRunner()
PROJECT = "33333333-3333-4333-8333-333333333333"  # an id: a project NAME is looked up first (issue 988)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")

RESULT = {
    "total": 3, "attempted": 3, "rejected": 0, "complete": True,
    "passed": 2, "failed": 1, "skipped": 0, "broken": 0, "unknown": 0,
}


def _plain(text: str) -> str:
    return " ".join(_ANSI.sub("", text).split())


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.setattr(upload, "resolve_commit_range", lambda **_kw: None)
    monkeypatch.setattr(upload, "collect_run_context", lambda **_kw: None)
    monkeypatch.delenv("TESTLOOKUP_WEB_URL", raising=False)


@pytest.fixture
def accepted(monkeypatch):
    """Every POST is accepted as run r-<stem>; `--wait` ends as `outcomes` says."""
    failing: set[str] = set()

    async def _accepted(path, **_kw):
        if path.name in failing:
            raise Exception("Server error (500). boom")
        return {"status": "accepted", "run_id": f"r-{path.stem}", "task_id": f"t-{path.stem}", "total_results": 0}

    outcomes: dict[str, dict] = {}

    async def _waited(task_id, profile_name=None, timeout=600.0, deadline=None):
        return outcomes.get(task_id, {"task_id": task_id, "state": "succeeded", "result": dict(RESULT)})

    monkeypatch.setattr(upload, "_upload_file", _accepted)
    monkeypatch.setattr(upload, "_wait_for_upload", _waited)
    return type("Accepted", (), {"failing": failing, "outcomes": outcomes})


def _reports(tmp_path: Path, count: int = 2) -> Path:
    directory = tmp_path / "reports"
    directory.mkdir()
    for index in range(count):
        (directory / f"r{index}.xml").write_text("<testsuite/>", encoding="utf-8")
    return directory


def _one(tmp_path: Path) -> str:
    path = tmp_path / "r.xml"
    path.write_text("<testsuite/>", encoding="utf-8")
    return str(path)


# ── 1a: upload dir ───────────────────────────────────────────────────────


def test_upload_dir_json_stdout_is_one_json_document(accepted, tmp_path):
    res = runner.invoke(app, ["upload", "dir", str(_reports(tmp_path)), "-p", PROJECT, "-b", "1", "-o", "json"])
    assert res.exit_code == 0, res.output
    entries = json.loads(res.stdout)
    assert [(e["file"], e["run_id"]) for e in entries] == [("r0.xml", "r-r0"), ("r1.xml", "r-r1")]
    assert "Uploaded 2/2 files (0 errors)" in _plain(res.stderr)
    assert "Uploaded 2/2" not in res.stdout


def test_upload_dir_yaml_stdout_is_one_yaml_document(accepted, tmp_path):
    res = runner.invoke(app, ["upload", "dir", str(_reports(tmp_path)), "-p", PROJECT, "-b", "1", "-o", "yaml"])
    assert res.exit_code == 0, res.output
    entries = yaml.safe_load(res.stdout)
    assert [e["file"] for e in entries] == ["r0.xml", "r1.xml"]
    assert "Uploaded 2/2 files (0 errors)" in _plain(res.stderr)


def test_upload_dir_json_is_an_empty_list_when_no_file_was_accepted(accepted, tmp_path):
    accepted.failing.update({"r0.xml", "r1.xml"})
    res = runner.invoke(app, ["upload", "dir", str(_reports(tmp_path)), "-p", PROJECT, "-b", "1", "-o", "json"])
    assert res.exit_code == 1, res.output
    assert json.loads(res.stdout) == []
    assert "Uploaded 0/2 files (2 errors)" in _plain(res.stderr)


def test_upload_dir_table_mode_draws_a_table_not_json(accepted, tmp_path):
    accepted.failing.add("r1.xml")
    res = runner.invoke(app, ["upload", "dir", str(_reports(tmp_path, 3)), "-p", PROJECT, "-b", "1", "--wait"])
    out = _plain(res.stdout)
    assert res.exit_code == 1, res.output
    for heading in ("File", "Run Id", "Status", "Tests"):
        assert heading in out
    assert "r0.xml" in out and "r-r0" in out and "succeeded" in out
    assert "3 tests: 2 passed, 1 failed" in out
    assert "r1.xml" in out and "not uploaded" in out
    assert '"run_id"' not in res.stdout and "{" not in res.stdout


# ── 1b: the run's address, or the next command ───────────────────────────


def test_upload_file_prints_the_next_command_when_no_web_address_is_set(accepted, tmp_path):
    res = runner.invoke(app, ["upload", "file", _one(tmp_path), "-p", PROJECT, "-b", "1"])
    assert res.exit_code == 0, res.output
    assert "testlookup runs get r-r" in _plain(res.stdout)


def test_upload_file_prints_the_runs_web_address_when_one_is_set(accepted, tmp_path, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_WEB_URL", "https://tl.example/")
    res = runner.invoke(app, ["upload", "file", _one(tmp_path), "-p", PROJECT, "-b", "1"])
    assert res.exit_code == 0, res.output
    assert "https://tl.example/runs/r-r" in _plain(res.stdout)


def test_upload_file_json_carries_the_address_inside_the_document(accepted, tmp_path, monkeypatch):
    monkeypatch.setenv("TESTLOOKUP_WEB_URL", "https://tl.example")
    res = runner.invoke(app, ["upload", "file", _one(tmp_path), "-p", PROJECT, "-b", "1", "-o", "json"])
    assert res.exit_code == 0, res.output
    body = json.loads(res.stdout)
    assert (body["run_id"], body["run_url"]) == ("r-r", "https://tl.example/runs/r-r")


@pytest.mark.parametrize("address", ["", "tl.example", "ftp://tl.example", "https://user@tl.example"])
def test_an_address_nobody_could_open_is_not_printed(accepted, tmp_path, monkeypatch, address):
    monkeypatch.setenv("TESTLOOKUP_WEB_URL", address)
    res = runner.invoke(app, ["upload", "file", _one(tmp_path), "-p", PROJECT, "-b", "1", "-o", "json"])
    assert res.exit_code == 0, res.output
    assert "run_url" not in json.loads(res.stdout)


# ── 1c: queued is not read ───────────────────────────────────────────────


@pytest.mark.parametrize("fmt", ["table", "json"])
def test_without_wait_the_command_says_the_file_is_queued_not_read(accepted, tmp_path, fmt):
    res = runner.invoke(app, ["upload", "file", _one(tmp_path), "-p", PROJECT, "-b", "1", "-o", fmt])
    assert res.exit_code == 0, res.output
    err = _plain(res.stderr)
    assert "not yet read" in err and "--wait" in err
    assert "not yet read" not in res.stdout
    if fmt == "json":
        assert json.loads(res.stdout)["run_id"] == "r-r"


def test_upload_dir_without_wait_says_so_once(accepted, tmp_path):
    res = runner.invoke(app, ["upload", "dir", str(_reports(tmp_path)), "-p", PROJECT, "-b", "1", "-o", "json"])
    assert _plain(res.stderr).count("not yet read") == 1


def test_with_wait_there_is_no_queued_notice(accepted, tmp_path):
    res = runner.invoke(app, ["upload", "file", _one(tmp_path), "-p", PROJECT, "-b", "1", "--wait"])
    assert res.exit_code == 0, res.output
    assert "not yet read" not in _plain(res.output)


# ── 1d: --wait says it is waiting, and ends with a sentence ──────────────


def test_wait_ends_with_a_sentence_not_a_python_dict(accepted, tmp_path):
    res = runner.invoke(app, ["upload", "file", _one(tmp_path), "-p", PROJECT, "-b", "1", "--wait"])
    assert res.exit_code == 0, res.output
    assert "3 tests: 2 passed, 1 failed" in _plain(res.stdout)
    assert "{'total'" not in res.output and "'passed':" not in res.output


def test_wait_prints_one_line_at_the_start_when_stderr_is_not_a_terminal(accepted, tmp_path):
    res = runner.invoke(app, ["upload", "file", _one(tmp_path), "-p", PROJECT, "-b", "1", "--wait", "-o", "json"])
    assert res.exit_code == 0, res.output
    err = _plain(res.stderr)
    assert err.count("Waiting for the server to read r.xml") == 1
    assert "\r" not in res.stderr
    assert "3 tests: 2 passed, 1 failed" in err
    assert json.loads(res.stdout)["state"] == "succeeded"


def test_a_terminal_gets_a_progress_line_for_each_poll(monkeypatch, capsys):
    monkeypatch.setattr(upload_output, "_stderr_is_terminal", lambda: True)
    with upload_output.wait_progress("r.xml") as report:
        report("parsing", 2.0)
        report("ingesting", 4.0)
    err = capsys.readouterr().err
    assert "r.xml: parsing, 2s" in err and "r.xml: ingesting, 4s" in err


def test_no_progress_line_when_stderr_is_not_a_terminal(monkeypatch, capsys):
    monkeypatch.setattr(upload_output, "_stderr_is_terminal", lambda: False)
    with upload_output.wait_progress("r.xml") as report:
        report("parsing", 2.0)
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "result, sentence",
    [
        (RESULT, "3 tests: 2 passed, 1 failed"),
        ({"total": 1, "passed": 1}, "1 test: 1 passed"),
        ({"total": 4, "passed": 1, "broken": 1, "skipped": 2}, "4 tests: 1 passed, 1 broken, 2 skipped"),
        ({"total": 2, "passed": 2, "rejected": 1}, "2 tests: 2 passed (1 more rejected by the server)"),
        ({"total": 2, "passed": 2, "names_changed": 1},
         "2 tests: 2 passed; 1 name stored with [REDACTED] in place of what looks like a credential"),
        ({"total": 9, "passed": 9, "names_changed": 5},
         "9 tests: 9 passed; 5 names stored with [REDACTED] in place of what looks like a credential"),
        ({"total": 0}, "0 tests"),
        (None, ""),
        ({"commit_range": "stored"}, ""),
    ],
)
def test_the_tests_sentence(result, sentence):
    assert upload_output.tests_sentence(result) == sentence


def test_the_wait_loop_reports_each_poll_to_the_terminal(monkeypatch, capsys):
    """The real poll loop, on a fake clock: one progress line per poll, cleared at the end."""
    import asyncio

    import httpx

    states = ["parsing", "ingesting", "succeeded"]
    clock = {"now": 0.0}

    class _Status:
        status_code = 200
        headers: dict = {}

        def __init__(self, state):
            self._state = state

        def json(self):
            return {"task_id": "t1", "state": self._state}

    class _Server:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def get(self, _url, **_kw):
            return _Status(states.pop(0))

    async def _sleep(seconds):
        clock["now"] += seconds

    monkeypatch.setattr(upload, "_sleep", _sleep)
    monkeypatch.setattr(upload, "_clock", lambda: clock["now"])
    monkeypatch.setattr(upload, "get_profile", lambda name=None: {"url": "http://tl.test"})
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_kw: _Server())
    monkeypatch.setattr(upload_output, "_stderr_is_terminal", lambda: True)

    with upload._reporting_wait("r.xml"):
        status = asyncio.run(upload._wait_for_upload("t1", timeout=30))

    assert status["state"] == "succeeded"
    assert upload._on_wait_poll is None, "the reporter is removed when the wait ends"
    err = capsys.readouterr().err
    assert "r.xml: parsing, 0s" in err and "r.xml: ingesting, 2s" in err
    assert err.endswith("\r\x1b[2K"), "the progress line is cleared, not left behind"
