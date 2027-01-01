"""One set of flags and help on every command (issue 996).

The whole command tree is walked, so a new command cannot skip the rules:

* one ``--output/-o`` with the fixed values ``table|json|yaml`` and ``--json``
  as its shortcut (the reviewed exceptions are listed in ``NO_OUTPUT``);
* help text on every option and argument;
* at least one example in the help, and every example parses against the
  command it shows (no request is made: only the command line is read).

The walk is duck-typed like ``test_project_name_everywhere``: Typer builds on
Click in one release and on its own copy of Click in another.
"""
from __future__ import annotations

import functools
import inspect
import re
import shlex

import pytest
import typer
from testlookup_cli.app import app
from typer.testing import CliRunner

runner = CliRunner()
_ANSI = re.compile(r"\x1b\[[0-9;]*m")

#: Commands that print no data: a prompt, a confirmation line or a file, never a table.
#: Reviewed one by one; a command leaves this list when it gains something to print.
NO_OUTPUT = {
    "init": "interactive set-up; prints the next command to run",
    "auth login": "saves credentials; prints one confirmation line",
    "auth logout": "removes credentials; prints what was removed",
    "auth profiles use": "switches the active profile; prints one confirmation line",
    "auth profiles delete": "deletes a profile; prints one confirmation line",
    "upload change": "best effort by contract: one line, never a failure",
}

#: Commands whose visible ``--format`` is the format of a FILE (a report read or a file written),
#: not of what is printed. Everywhere else ``--format`` is a hidden alias of ``--output``.
FILE_FORMAT = {"upload file", "upload dir", "cases export", "plans export", "activity export"}

#: Values of ``--output`` beyond the fixed three, per command (a file format a script already asks for).
EXTRA_FORMATS = {"analytics trends": ("csv",), "analytics chart": ("csv",)}

#: Commands whose ``--output`` does not default to ``table``, with the reason.
DEFAULT_FORMAT = {"release evidence": "json"}  # it has always printed JSON: a build step reads it

#: Files and directories the examples name. They exist in the sandbox the examples are parsed in,
#: because several arguments are checked to exist before anything else happens.
SAMPLE_FILES = (
    "results.xml", "allure.json", "cases.csv", "cases.xlsx", "case.json", "mapping.json",
    "payments-settings.zip", "pack.zip", "audit-export.json", "public-key.pem", "testrail-export.xml", "zephyr-scale-export.xml",
    "xray-export.xml", "qtest-export.xlsx",
)
SAMPLE_DIRS = ("reports", "target/surefire-reports", "allure-results")


def _plain(text: str) -> str:
    return _ANSI.sub("", text)


def _is_group(command) -> bool:
    return isinstance(getattr(command, "commands", None), dict)


def _walk(command, path: tuple[str, ...] = ()):
    yield " ".join(path), command
    if _is_group(command):
        for name, child in command.commands.items():
            yield from _walk(child, (*path, name))


@functools.lru_cache(maxsize=1)
def _root():
    """The command tree, built once for the whole file."""
    return typer.main.get_command(app)


def _runs_alone(command) -> bool:
    """A group whose callback is the command (`search`, `doctor`, `health`)."""
    return _is_group(command) and bool(getattr(command, "invoke_without_command", False))


def _commands() -> dict:
    """Everything a user can run: the leaf commands and the groups that run alone."""
    return {
        path: command for path, command in _walk(_root())
        if path and (not _is_group(command) or _runs_alone(command))
    }


def _function(command):
    """The function a command runs: a hidden alias and its visible name share it."""
    return inspect.unwrap(command.callback)


def _options(command) -> list:
    return [p for p in command.params if p.param_type_name == "option"]


def _example_lines(command) -> list[str]:
    """The ``testlookup ...`` commands in a command's ``Examples:`` block."""
    epilog = getattr(command, "epilog", None) or ""
    if "Examples:" not in epilog:
        return []
    found = []
    for line in epilog.split("Examples:", 1)[1].splitlines():
        for part in line.split(" | "):
            part = part.strip()
            if part.startswith("testlookup "):
                found.append(part)
    return found


def test_the_walk_finds_the_whole_tree():
    assert len(_commands()) >= 72


# ── one --output ─────────────────────────────────────────────────────────


def test_every_command_has_one_output_option_and_the_json_shortcut():
    wrong = []
    for path, command in _commands().items():
        named_output = [p for p in _options(command) if "--output" in p.opts]
        named_json = [p for p in _options(command) if "--json" in p.opts]
        if path in NO_OUTPUT:
            if named_output or named_json:
                wrong.append(f"{path}: listed in NO_OUTPUT but has --output or --json")
            continue
        if len(named_output) != 1 or "-o" not in named_output[0].opts:
            wrong.append(f"{path}: needs exactly one --output/-o")
            continue
        expected = "[" + "|".join(("table", "json", "yaml", *EXTRA_FORMATS.get(path, ()))) + "]"
        if named_output[0].metavar != expected:
            wrong.append(f"{path}: --output shows {named_output[0].metavar!r}, not {expected}")
        if named_output[0].default != DEFAULT_FORMAT.get(path, "table"):
            wrong.append(f"{path}: --output must default to {DEFAULT_FORMAT.get(path, 'table')}")
        if len(named_json) != 1 or not named_json[0].is_flag:
            wrong.append(f"{path}: needs the --json flag")
    assert wrong == [], "\n".join(wrong)


def test_the_listed_exceptions_exist():
    assert set(NO_OUTPUT) - set(_commands()) == set()
    assert set(FILE_FORMAT) - set(_commands()) == set()
    assert set(EXTRA_FORMATS) - set(_commands()) == set()
    assert set(DEFAULT_FORMAT) - set(_commands()) == set()


def test_no_other_visible_option_is_spelled_like_the_output_format():
    """``-o`` is only ``--output``; a visible ``--format`` is only a file format."""
    wrong = []
    for path, command in _commands().items():
        for option in _options(command):
            if option.hidden or "--output" in option.opts:
                continue
            if "-o" in option.opts:
                wrong.append(f"{path}: -o is taken by {option.opts}")
            if "--format" in option.opts and path not in FILE_FORMAT:
                wrong.append(f"{path}: --format is visible; it must be a hidden alias of --output")
            if "--out" in option.opts:
                wrong.append(f"{path}: the file option is --out-file")
    assert wrong == [], "\n".join(wrong)


# ── help on every option ─────────────────────────────────────────────────


def test_every_option_and_argument_has_help_text():
    silent = []
    for path, command in _walk(_root()):
        for param in command.params:
            if not (getattr(param, "help", None) or "").strip():
                silent.append(f"{path or 'testlookup'}: {'/'.join(param.opts)}")
    assert silent == [], f"{len(silent)} without help:\n" + "\n".join(silent)


def test_every_group_says_what_it_is():
    silent = [path for path, command in _walk(_root()) if _is_group(command) and not (command.help or "").strip()]
    assert silent == []


# ── an example on every command ──────────────────────────────────────────


def test_every_command_has_an_example():
    without = sorted(path for path, command in _commands().items() if not _example_lines(command))
    assert without == [], f"{len(without)} commands without an example:\n" + "\n".join(without)


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """A directory holding the files the examples name, and no TESTLOOKUP_* variable."""
    for name in SAMPLE_FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("{}", encoding="utf-8")
    for name in SAMPLE_DIRS:
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(tmp_path)
    import os

    for name in [n for n in os.environ if n.startswith("TESTLOOKUP_")]:
        monkeypatch.delenv(name)
    return tmp_path


def _parse(example: str):
    """Parse ``example`` against the command it names; returns ``(path, context)``.

    The context is made and never invoked: types, fixed value lists, required
    options and files that must exist are all checked, and nothing runs.
    """
    tokens = shlex.split(example)
    assert tokens[0] == "testlookup"
    command, path, rest = _root(), [], tokens[1:]
    while True:
        route = getattr(command, "route_bare_path", None)
        if route is not None and rest and rest[0] not in command.commands:
            rest = route(rest)
        if _is_group(command) and rest and rest[0] in command.commands:
            path.append(rest[0])
            command, rest = command.commands[rest[0]], rest[1:]
            continue
        break
    context = command.make_context(path[-1] if path else "testlookup", list(rest))
    return " ".join(path), context


def test_every_example_parses_against_its_command(sandbox):
    failures = []
    for path, command in _commands().items():
        for example in _example_lines(command):
            try:
                parsed_path, _context = _parse(example)
            except Exception as exc:  # noqa: BLE001 - every kind of refusal is a failed example
                failures.append(f"{path}: {example}\n    {type(exc).__name__}: {getattr(exc, 'message', exc)}")
                continue
            if _is_group(_context.command) and not _runs_alone(_context.command):
                failures.append(f"{path}: {example}\n    names a group, not a command")
            # An example sits in the help of the command it runs (a hidden alias shows the visible name).
            target = _commands().get(parsed_path)
            if target is None or _function(target) is not _function(command):
                failures.append(f"{path}: {example}\n    is an example of '{parsed_path}', not of this command")
    assert failures == [], f"{len(failures)} examples do not parse:\n" + "\n".join(failures)


def test_an_example_with_a_wrong_option_is_caught(sandbox):
    """The parse is a real one: a misspelt option, a missing file and an unknown value all fail."""
    with pytest.raises(Exception, match="(?i)no such option"):
        _parse("testlookup runs list --projct Payments")
    with pytest.raises(Exception, match="(?i)not one of"):
        _parse("testlookup runs list -o csv")
    with pytest.raises(Exception, match="(?i)does not exist"):
        _parse("testlookup upload file missing.xml -p Payments -b 42")
    assert _parse("testlookup runs list -p Payments -o json")[0] == "runs list"


@pytest.mark.parametrize("path", [
    "upload file", "upload dir", "ci-verdict", "release gate", "auth login", "keys create",
    "quarantine approve", "cases import",
])
def test_the_commands_used_in_ci_show_their_example_in_help(path):
    result = runner.invoke(app, [*path.split(), "--help"], env={"COLUMNS": "200", "TERM": "dumb"})
    assert result.exit_code == 0
    shown = " ".join(_plain(result.output).split())
    assert "Examples:" in shown
    assert f"testlookup {path}" in shown


# ── the environment ──────────────────────────────────────────────────────

ENVIRONMENT_NAMES = (
    "TESTLOOKUP_URL", "TESTLOOKUP_API_KEY", "TESTLOOKUP_PROFILE", "TESTLOOKUP_WEB_URL",
    "TESTLOOKUP_PROJECT", "TESTLOOKUP_BUILD", "TESTLOOKUP_ENDPOINT", "TESTLOOKUP_TOKEN",
)


@pytest.mark.parametrize("args", [["--help"], ["auth", "--help"]])
def test_the_help_has_an_environment_section(args):
    result = runner.invoke(app, args, env={"COLUMNS": "200", "TERM": "dumb"})
    assert result.exit_code == 0
    shown = _plain(result.output)
    assert "Environment:" in shown
    section = shown.split("Environment:", 1)[1]
    missing = [name for name in ENVIRONMENT_NAMES if name not in section]
    assert missing == []
    assert "Also accepted" in section
