"""Names that read alike say what they are, and a duplicate name is one command (issue 991).

* `ai-history` and `intelligence history` are one command: `ai-history` is the
  name help shows, `intelligence history` still works and is left out of help.
* `tests`, `cases` and `reviews` keep their names; each group's help says in
  one line what it is, and points at the name it is mistaken for.
* `deep start` and `investigations start` are NOT one command: they call two
  routes that start two different things, so each says which, and names the other.
"""
from __future__ import annotations

import inspect
import re

import pytest
import typer
from typer.testing import CliRunner

from testlookup_cli import client
from testlookup_cli.app import app

RUN = "22222222-2222-4222-8222-222222222222"
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
runner = CliRunner()


def _plain(text: str) -> str:
    return " ".join(_ANSI.sub("", text).split())


def _root():
    return typer.main.get_command(app)


def _help(*path: str) -> str:
    result = runner.invoke(app, [*path, "--help"], env={"COLUMNS": "200", "TERM": "dumb"})
    assert result.exit_code == 0, result.output
    return _plain(result.output)


@pytest.fixture
def api(monkeypatch):
    calls: list[tuple[str, str]] = []

    async def _request(method, path, **_kw):
        calls.append((method, path))
        if path.endswith("/investigations"):
            return {"investigation_id": "inv-1"}
        if "deep-investigate" in path:
            return {"task_id": "task-1", "run_id": RUN, "message": "queued"}
        return {"run_id": RUN, "kind": "digest", "versions": [], "total": 0}

    monkeypatch.setattr(client, "request", _request)
    return calls


def test_ai_history_is_the_visible_name_and_intelligence_history_the_hidden_alias():
    root = _root()
    visible, alias = root.commands["ai-history"], root.commands["intelligence"].commands["history"]
    assert visible.hidden is False and alias.hidden is True
    assert inspect.unwrap(visible.callback) is inspect.unwrap(alias.callback), "one function behind both names"
    assert "history" not in _help("intelligence").split("Commands")[-1]
    assert "ai-history" in _help()


def test_the_hidden_alias_still_works_and_prints_the_same(api):
    new = runner.invoke(app, ["ai-history", RUN, "-o", "json"])
    old = runner.invoke(app, ["intelligence", "history", RUN, "-o", "json"])
    assert new.exit_code == old.exit_code == 0, new.output + old.output
    assert old.stdout == new.stdout
    assert api[0] == api[1], "the same request under both names"
    assert "testlookup ai-history" in _help("intelligence", "history"), "the alias's help shows the visible name"


def test_the_hidden_alias_names_the_visible_command_in_one_note_on_stderr(api):
    new = runner.invoke(app, ["ai-history", RUN, "-o", "json"])
    old = runner.invoke(app, ["intelligence", "history", RUN, "-o", "json"])
    assert old.exit_code == 0, old.output
    notes = [line for line in old.stderr.splitlines() if line.startswith("Note:")]
    assert notes == ["Note: `intelligence history` is another name of `ai-history`: use `testlookup ai-history`."]
    assert "Note:" not in old.stdout, "stdout stays what a script reads"
    assert "Note:" not in new.stderr, "the visible name prints no note"


@pytest.mark.parametrize("group, says, points_at", [
    ("tests", "test results inside one run", "`cases`"),
    ("cases", "authored test cases", "`tests`"),
    ("reviews", "Reviews of AI-generated reports", "not code reviews"),
])
def test_a_group_says_in_one_line_what_it_is(group, says, points_at):
    line = _root().commands[group].help
    assert says in line and points_at in line
    assert "\n" not in line.strip()
    assert says in _help(), "the line is what the root help lists"


def test_deep_start_and_investigations_start_stay_two_commands_that_name_each_other(api):
    root = _root()
    deep, investigations = root.commands["deep"], root.commands["investigations"]
    assert deep.commands["start"].hidden is False and investigations.commands["start"].hidden is False
    assert "`investigations`" in deep.help and "`deep`" in investigations.help
    assert "deep analysis" in deep.commands["start"].help
    assert "Investigator agent" in investigations.commands["start"].help

    deep_result = runner.invoke(app, ["deep", "start", RUN])
    investigations_result = runner.invoke(app, ["investigations", "start", RUN])
    assert deep_result.exit_code == 0 and investigations_result.exit_code == 0
    # Each says what it started in its own words: "investigation" is the Investigator agent's only.
    assert "Deep analysis queued" in deep_result.stdout and "nvestigation" not in deep_result.stdout
    assert "Investigation" in investigations_result.stdout
    assert "nvestigation" not in deep.commands["findings"].help
    assert api == [
        ("POST", f"/api/v1/deep-investigate/{RUN}"),
        ("POST", f"/api/v1/runs/{RUN}/investigations"),
    ], "two routes: an alias would send one of them to the wrong feature"
