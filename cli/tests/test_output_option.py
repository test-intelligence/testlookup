"""One ``--output`` on every command, and the older spellings that still work (issue 996).

* ``-o`` / ``--output`` takes ``table``, ``json`` or ``yaml`` (any letter case);
  ``--json`` is the shortcut for ``-o json``; anything else is a usage error
  (exit 2) before a request is made.
* ``--format`` still selects the output format where it used to, hidden from
  help, with ONE note on stderr and the same stdout.
* On the commands that write a file, ``--out-file`` names it. ``-o <file>`` /
  ``--output <file>`` (and ``--out`` on ``reports pdf``) still name it, with
  one note on stderr and the same stdout as before.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import typer
import yaml
from typer.testing import CliRunner

from testlookup_cli import client, options
from testlookup_cli.app import app

P1 = "11111111-1111-4111-8111-111111111111"
PLAN_A = "aaaaaaaa-0000-4000-8000-00000000000a"
RUN = "22222222-2222-4222-8222-222222222222"
PLANS = "/api/v1/test-management/plans"
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _plain(text: str) -> str:
    return " ".join(_ANSI.sub("", text).split())


def _notes(result) -> list[str]:
    return [line for line in _ANSI.sub("", result.stderr).splitlines() if line.startswith("Note:")]


@pytest.fixture
def api(monkeypatch):
    calls: list[str] = []

    async def _request(method, path, *, profile_name=None, params=None, json_body=None, **_kw):
        calls.append(path)
        if path == PLANS:
            return {"items": [{"id": PLAN_A, "project_id": P1, "name": "Smoke", "status": "draft", "total_cases": 2,
                               "executed_cases": 1, "passed_cases": 1, "failed_cases": 0, "blocked_cases": 0}],
                    "total": 1, "page": 1, "size": params["size"], "pages": 1}
        raise AssertionError(path)

    async def _download(path, *, profile_name=None, params=None, timeout=60.0):
        calls.append(path)
        return b"file-bytes"

    monkeypatch.setattr(client, "request", _request)
    monkeypatch.setattr(client, "download", _download)
    return calls


def _run(*args):
    # A wide, plain terminal: help keeps a list of values on one line.
    return CliRunner().invoke(app, list(args), env={"COLUMNS": "200", "TERM": "dumb"})


# ── the format ───────────────────────────────────────────────────────────


def test_json_is_the_shortcut_for_output_json(api):
    by_option = _run("plans", "list", "-p", P1, "-o", "json")
    by_flag = _run("plans", "list", "-p", P1, "--json")
    assert by_option.exit_code == by_flag.exit_code == 0, by_option.output + by_flag.output
    assert by_flag.stdout == by_option.stdout
    assert PLAN_A in by_flag.stdout and isinstance(json.loads(by_flag.stdout), (dict, list))
    assert _notes(by_flag) == []


def test_yaml_and_any_letter_case_are_accepted(api):
    as_json = json.loads(_run("plans", "list", "-p", P1, "--output", "JSON").stdout)
    assert PLAN_A in json.dumps(as_json)
    assert yaml.safe_load(_run("plans", "list", "-p", P1, "-o", "yaml").stdout) == as_json


def test_an_unknown_format_is_a_usage_error_before_any_request(api):
    result = _run("plans", "list", "-p", P1, "-o", "xml")
    assert result.exit_code == 2
    assert "'xml' is not one of table, json, yaml." in _plain(result.stderr)
    assert api == [] and result.stdout == ""


def test_format_still_selects_the_output_format_with_one_note(api):
    old = _run("plans", "list", "-p", P1, "--format", "json")
    new = _run("plans", "list", "-p", P1, "--output", "json")
    assert old.exit_code == 0, old.output
    assert old.stdout == new.stdout, "stdout is the same under the old spelling"
    assert _notes(old) == ["Note: --format is deprecated for the output format: use --output (-o)."]
    assert _notes(new) == []


def test_format_is_hidden_from_help_and_output_lists_its_values(api):
    shown = _plain(_run("plans", "list", "--help").output)
    assert "--format" not in shown and "--output" in shown and "--json" in shown
    command = typer.main.get_command(app).commands["plans"].commands["list"]
    by_name = {param.opts[0]: param for param in command.params}
    assert by_name["--output"].metavar == "[table|json|yaml]"
    assert by_name["--format"].hidden is True


def test_json_wins_over_output_and_over_the_old_format():
    assert options.resolve_output("table", True) == "json"
    assert options.resolve_output("yaml", False) == "yaml"
    assert options.resolve_output("table", True, "yaml") == "json"


# ── the file ─────────────────────────────────────────────────────────────


def test_out_file_names_the_file_without_a_note(api, tmp_path):
    out = tmp_path / "plan.csv"
    result = _run("plans", "export", PLAN_A, "--out-file", str(out))
    assert result.exit_code == 0, result.output
    assert out.read_bytes() == b"file-bytes"
    assert _notes(result) == []
    assert f"Saved 10 bytes of plan results (csv) to {out}." in _plain(result.stdout)


@pytest.mark.parametrize("spelling", ["-o", "--output"])
def test_the_old_output_file_spelling_still_writes_the_file_with_one_note(api, tmp_path, spelling):
    out = tmp_path / "plan.csv"
    new = _run("plans", "export", PLAN_A, "--out-file", str(out))
    old = _run("plans", "export", PLAN_A, spelling, str(out))
    assert old.exit_code == 0, old.output
    assert out.read_bytes() == b"file-bytes"
    assert old.stdout == new.stdout, "stdout is the same under the old spelling"
    notes = _notes(old)
    assert len(notes) == 1 and "--out-file" in notes[0] and "deprecated" in notes[0]


def test_output_selects_the_format_of_what_a_file_command_prints(api, tmp_path):
    out = tmp_path / "plan.csv"
    result = _run("plans", "export", PLAN_A, "--out-file", str(out), "-o", "json")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"file": str(out), "bytes": 10, "format": "csv"}
    assert out.read_bytes() == b"file-bytes"


def test_a_file_command_without_a_file_names_the_option(api):
    result = _run("plans", "export", PLAN_A)
    assert result.exit_code == 2
    assert "--out-file" in _plain(result.stderr) and "say where to write the file" in _plain(result.stderr)
    assert api == []


def test_a_file_named_twice_is_refused(api, tmp_path):
    result = _run("plans", "export", PLAN_A, "--out-file", str(tmp_path / "a.csv"), "-o", str(tmp_path / "b.csv"))
    assert result.exit_code == 2
    assert "named twice" in _plain(result.stderr)
    assert api == []


def test_reports_pdf_keeps_its_default_file_and_its_old_out_option(api, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert _run("reports", "pdf", RUN).exit_code == 0
    assert (tmp_path / "report.pdf").read_bytes() == b"file-bytes"

    old = _run("reports", "pdf", RUN, "--out", "old.pdf")
    assert old.exit_code == 0, old.output
    assert (tmp_path / "old.pdf").read_bytes() == b"file-bytes"
    assert _notes(old) == ["Note: --out is deprecated: use --out-file."]
    assert "Report saved to old.pdf (10 bytes)" in _plain(old.stdout)

    short = _run("reports", "pdf", RUN, "-o", "short.pdf")
    assert (tmp_path / "short.pdf").read_bytes() == b"file-bytes" and len(_notes(short)) == 1

    structured = _run("reports", "pdf", RUN, "--out-file", "new.pdf", "--json")
    assert json.loads(structured.stdout) == {"file": "new.pdf", "bytes": 10, "run_id": RUN, "layout": "executive"}


def test_resolve_out_file_reads_a_value_that_is_no_format_as_the_file(capsys):
    parse = options._format_parser(options.FORMATS, True)
    assert parse("json") == "json" and not isinstance(parse("JSON"), options.LegacyFile)
    legacy = parse("out/report.pdf")
    assert isinstance(legacy, options.LegacyFile)

    assert options.resolve_out_file(None, legacy) == (Path("out/report.pdf"), "table")
    assert capsys.readouterr().err.count("Note:") == 1
    assert options.resolve_out_file(Path("a.zip"), "yaml") == (Path("a.zip"), "yaml")
    assert options.resolve_out_file(None, "table", required=False) == (None, "table")
    assert options.resolve_out_file(None, "table", default=Path("report.pdf")) == (Path("report.pdf"), "table")
    with pytest.raises(typer.BadParameter):
        options.resolve_out_file(None, "table")
    assert capsys.readouterr().err == ""


def test_a_strict_output_option_refuses_a_file_name():
    with pytest.raises(typer.BadParameter) as refused:
        options._format_parser(options.FORMATS, False)("report.pdf")
    assert "is not one of table, json, yaml" in refused.value.message


def test_a_fixed_list_option_shows_its_values_and_refuses_others(api):
    # Read from the command, not from rendered help: a narrow terminal wraps the list.
    command = typer.main.get_command(app).commands["tests"].commands["list"]
    status = next(param for param in command.params if "--status" in param.opts)
    assert status.metavar == "[PASSED|FAILED|BROKEN|SKIPPED|UNKNOWN]"
    result = _run("tests", "list", RUN, "--status", "green")
    assert result.exit_code == 2 and "'green' is not one of" in _plain(result.stderr)
    assert api == []
