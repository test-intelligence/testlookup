"""Every command that takes a project accepts its name as well as its id (issue 988).

`upload file`, `upload dir`, `upload change`, `runs list`, `search`,
`projects get`, `reviews list` and `ci-verdict` took only the id; a name came
back as the server's raw validation list. They now use the name lookup the
`release`, `cases`, `plans`, ... groups already had.

Two guards against the next command forgetting:

* the Typer tree is walked and every ``--project`` option's help must say
  "id or name";
* every command the walk finds must be listed below, either with a test that
  runs it with a name or as one that already resolved names before this change.
"""
from __future__ import annotations

import json
import re
import uuid

import pytest
import typer
from testlookup_cli import client, release_resolver
from testlookup_cli.app import app
from testlookup_cli.commands import ci_verdict, upload
from testlookup_cli.errors import EXIT_NOT_FOUND, CLIError
from typer.testing import CliRunner

PID = "5a8f1d3e-6f0b-4c53-9a39-0d1a3d2b7f10"
OTHER = "9c2b7f10-1c1d-4c53-9a39-0d1a3d2b7f11"
RUN = "22222222-2222-4222-8222-222222222222"
PROJECTS = [{"id": PID, "name": "Payments"}, {"id": OTHER, "name": "Checkout Service"}]
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_ID_OR_NAME = re.compile(r"\bid or (a )?name\b", re.IGNORECASE)
NOT_FOUND = "Project 'Paymnts' not found. Run 'testlookup projects list'."

#: Commands with ``--project`` that resolved a name before issue 988 (their own tests cover it).
ALREADY_RESOLVED = {
    "activity list", "activity show", "activity export",
    "release gate", "release evidence", "release list",
    "analytics trends", "analytics execution", "analytics chart",
    "compliance-pack list", "compliance-pack generate", "compliance-pack download",
    "cases list", "cases get", "cases history", "cases export", "cases create", "cases update", "cases import",
    "plans list", "plans export", "plans run create", "results record",
    "quarantine list", "defects jira preview", "defects jira create", "investigations list",
}
#: Commands with ``--project`` that this file runs with a name.
RUN_WITH_A_NAME = {"upload file", "upload dir", "upload change", "runs list", "search", "ci-verdict"}
#: ``init`` matches a name against the project list it has just read (test_init_command.py runs it with one).
OWN_LOOKUP = {"init"}


def _plain(text: str) -> str:
    return " ".join(_ANSI.sub("", text).split())


def _walk(command, path: tuple[str, ...] = ()):
    """Every command and group of the tree as ``("upload file", command)``.

    Duck-typed (a group has ``commands``; a parameter says ``option`` or
    ``argument``): Typer builds on Click in one release and on its own copy of
    Click in another, so ``isinstance`` against ``click`` finds nothing there.
    """
    # A group is yielded too: `search` is a group whose callback is the command.
    yield " ".join(path), command
    children = getattr(command, "commands", None)
    for name, child in (children.items() if isinstance(children, dict) else ()):
        yield from _walk(child, (*path, name))


def _project_options() -> dict:
    found = {}
    for path, command in _walk(typer.main.get_command(app)):
        for param in command.params:
            if param.param_type_name == "option" and "--project" in param.opts:
                found[path] = param
    return found


# ── the guards ───────────────────────────────────────────────────────────


def test_every_project_option_says_id_or_name():
    options = _project_options()
    assert len(options) > 20, "the walk found too few commands to be the real tree"
    silent = sorted(path for path, option in options.items() if not _ID_OR_NAME.search(option.help or ""))
    assert silent == [], f"--project help must say 'id or name' on: {silent}"


def test_every_command_with_a_project_option_is_accounted_for():
    found = set(_project_options())
    listed = ALREADY_RESOLVED | RUN_WITH_A_NAME | OWN_LOOKUP
    assert found - listed == set(), (
        "a new command takes --project: resolve the name (release_resolver) and add it to RUN_WITH_A_NAME "
        "with a test here, or to ALREADY_RESOLVED"
    )
    assert listed - found == set(), "a listed command no longer exists or lost its --project option"


@pytest.mark.parametrize("path", ["projects get", "reviews list"])
def test_a_positional_project_says_id_or_name(path):
    command = dict(_walk(typer.main.get_command(app)))[path]
    (argument,) = [p for p in command.params if p.param_type_name == "argument"]
    assert _ID_OR_NAME.search(argument.help or ""), f"{path}: {argument.help!r}"


# ── each command, run with a name ────────────────────────────────────────


@pytest.fixture
def api(monkeypatch):
    """`client.request` answers the project list and records every call."""
    calls: list[tuple] = []

    async def _request(method, path, *, params=None, json_body=None, **_kw):
        calls.append((method, path, params, json_body))
        if path == "/api/v1/projects":
            return list(PROJECTS)
        if path == "/api/v1/search/global":
            return {"items": [], "total": 0}
        if path == "/api/v1/runs":
            return {"items": [], "total": 0}
        if path.endswith("/reviews"):
            return []
        if path.endswith("/change-requests/upload"):
            return {"snapshot_id": str(uuid.uuid4()), "included": 1, "omitted": 0}
        return {"id": PID, "name": "Payments"}

    monkeypatch.setattr(client, "request", _request)
    return calls


@pytest.fixture
def uploads(monkeypatch):
    """`upload file` / `upload dir` without git or a server: records the project each POST would carry."""
    seen: list[str] = []

    async def _accepted(path, project, **_kw):
        seen.append(project)
        return {"status": "accepted", "run_id": RUN, "task_id": "t1", "total_results": 0}

    monkeypatch.setattr(upload, "_upload_file", _accepted)
    monkeypatch.setattr(upload, "resolve_commit_range", lambda **_kw: None)
    monkeypatch.setattr(upload, "collect_run_context", lambda **_kw: None)
    return seen


def _report(tmp_path):
    directory = tmp_path / "reports"
    directory.mkdir()
    (directory / "r.xml").write_text("<testsuite/>", encoding="utf-8")
    return directory


def _run(*args: str):
    return CliRunner().invoke(app, list(args))


@pytest.mark.parametrize("name", ["Payments", "payments", " Payments "])
def test_upload_file_takes_a_project_name(api, uploads, tmp_path, name):
    result = _run("upload", "file", str(_report(tmp_path) / "r.xml"), "--project", name, "-b", "1", "-o", "json")
    assert result.exit_code == 0, result.output
    assert uploads == [PID]
    assert json.loads(result.stdout)["run_id"] == RUN


def test_upload_dir_looks_the_name_up_once_for_every_file(api, uploads, tmp_path):
    directory = _report(tmp_path)
    (directory / "s.xml").write_text("<testsuite/>", encoding="utf-8")
    result = _run("upload", "dir", str(directory), "-p", "Payments", "-b", "1", "-o", "json")
    assert result.exit_code == 0, result.output
    assert uploads == [PID, PID]
    assert [call[1] for call in api].count("/api/v1/projects") == 1


def test_a_project_id_needs_no_lookup(api, uploads, tmp_path):
    result = _run("upload", "file", str(_report(tmp_path) / "r.xml"), "-p", PID, "-b", "1")
    assert result.exit_code == 0, result.output
    assert uploads == [PID] and api == []


def test_runs_list_takes_a_project_name(api):
    result = _run("runs", "list", "--project", "Payments", "-o", "json")
    assert result.exit_code == 0, result.output
    assert api[-1][1] == "/api/v1/runs" and api[-1][2]["project_id"] == PID


def test_search_takes_a_project_name(api):
    # Options before the query: `search` is a group callback and reads them only there.
    result = _run("search", "--project", "Checkout Service", "-o", "json", "timeout")
    assert result.exit_code == 0, result.output
    assert api[-1][1] == "/api/v1/search/global" and api[-1][2]["project_id"] == OTHER


def test_projects_get_takes_a_project_name(api):
    result = _run("projects", "get", "Payments", "-o", "json")
    assert result.exit_code == 0, result.output
    assert api[-1][1] == f"/api/v1/projects/{PID}"


def test_reviews_list_takes_a_project_name(api):
    result = _run("reviews", "list", "Payments", "-o", "json")
    assert result.exit_code == 0, result.output
    assert api[-1][1] == f"/api/v1/projects/{PID}/reviews"


def test_upload_change_takes_a_project_name(api, monkeypatch, tmp_path):
    from testlookup_cli import build_change

    monkeypatch.setattr(upload, "get_profile", lambda _name=None: {"auth_type": "api_key", "api_key": "k"})
    monkeypatch.setattr(build_change, "collect", lambda *_a, **_kw: {"files": []})
    result = _run("upload", "change", "--project", "Payments", "--root", str(tmp_path))
    assert result.exit_code == 0, result.output
    assert api[-1][1] == f"/api/v1/projects/{PID}/change-requests/upload"
    assert "Build-reported snapshot" in result.output


def test_ci_verdict_takes_a_project_name(api, monkeypatch):
    seen = {}

    async def _gather(run_id, project, *_a, **_kw):
        seen["project"] = project
        return [], {"entries": []}

    monkeypatch.setattr(ci_verdict, "_gather", _gather)
    result = _run("ci-verdict", RUN, "--project", "Payments", "-o", "json")
    assert result.exit_code == 0, result.output
    assert seen["project"] == PID


# ── a name nobody has ────────────────────────────────────────────────────


@pytest.mark.parametrize("args", [
    ("runs", "list", "--project", "Paymnts"),
    ("search", "--project", "Paymnts", "timeout"),
    ("projects", "get", "Paymnts"),
    ("reviews", "list", "Paymnts"),
])
def test_an_unknown_name_is_not_found_with_the_next_step(api, args):
    result = _run(*args)
    assert result.exit_code == EXIT_NOT_FOUND, result.output
    assert NOT_FOUND in _plain(result.stderr)
    assert [call[1] for call in api] == ["/api/v1/projects"], "nothing is asked of the server with a wrong project"


@pytest.mark.parametrize("command", ["file", "dir"])
def test_an_upload_to_an_unknown_name_sends_no_file(api, uploads, tmp_path, command):
    target = _report(tmp_path)
    result = _run("upload", command, str(target / "r.xml" if command == "file" else target), "-p", "Paymnts", "-b", "1")
    assert result.exit_code == EXIT_NOT_FOUND, result.output
    assert NOT_FOUND in _plain(result.stderr)
    assert uploads == []
    assert "Closest: Payments" in _plain(result.stderr)


def test_upload_change_with_an_unknown_name_is_skipped_and_never_blocks(api, monkeypatch, tmp_path):
    monkeypatch.setattr(upload, "get_profile", lambda _name=None: {"auth_type": "api_key", "api_key": "k"})
    result = _run("upload", "change", "--project", "Paymnts", "--root", str(tmp_path))
    assert result.exit_code == 0, "a change report never fails the build"
    assert "Change upload skipped." in result.output and NOT_FOUND in _plain(result.output)


def test_ci_verdict_refuses_an_unknown_name_and_fail_open_does_not_pass_it(api):
    """ci-verdict's contract is 0 / 1 / 2: a mistyped project is 2, never a pass."""
    for extra in ((), ("--fail-open",)):
        result = _run("ci-verdict", RUN, "--project", "Paymnts", *extra)
        assert result.exit_code == 2, result.output
        assert NOT_FOUND in _plain(result.stderr)


def test_two_projects_with_one_name_are_not_guessed_between(api, monkeypatch):
    monkeypatch.setitem(PROJECTS[1], "name", "payments")
    result = _run("runs", "list", "--project", "Payments")
    assert result.exit_code != 0
    assert PID in result.stderr and OTHER in result.stderr and "Pass the id" in _plain(result.stderr)


def test_a_key_that_cannot_list_projects_is_told_to_pass_the_id(monkeypatch):
    async def _refused(*_a, **_kw):
        raise CLIError("Permission denied. API key lacks required scope: project:read", 4, 403)

    monkeypatch.setattr(client, "request", _refused)
    result = _run("runs", "list", "--project", "Payments")
    assert result.exit_code == 4, result.output
    err = _plain(result.stderr)
    assert "project:read" in err and "Pass the project id" in err


def test_the_older_groups_keep_their_message_and_exit_code(api):
    """`release`, `cases`, ... already resolved names; their miss stays exit 4, as scripts know it."""
    with pytest.raises(CLIError) as caught:
        import asyncio

        asyncio.run(release_resolver.resolve_project("Paymnts"))
    assert caught.value.exit_code == 4 and "No project named 'Paymnts'" in str(caught.value)
