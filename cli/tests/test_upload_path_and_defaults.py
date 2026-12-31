"""`testlookup upload <path>`, and the values an upload finds by itself (issue 987).

* A bare path goes to `upload file` or `upload dir` by what the path is;
  `upload results.xml` used to answer "No such command 'results.xml'".
* `--project` defaults to `TESTLOOKUP_PROJECT`, then the profile's default
  project; `--build` to `TESTLOOKUP_BUILD`.
* Build, branch and commit come from the CI system's variables, else from git.
* Every value that is still missing is named in ONE message (exit 2), with
  its option and its variable, before anything is sent.
"""
from __future__ import annotations

import json
import re

import pytest
import typer
from typer.testing import CliRunner

from testlookup_cli import build_identity, commit_range, config
from testlookup_cli.app import app
from testlookup_cli.commands import upload

runner = CliRunner()
PROJECT = "33333333-3333-4333-8333-333333333333"  # an id: a project NAME is looked up first (issue 988)
OTHER = "44444444-4444-4444-8444-444444444444"
SHA = "9f2c1e7a4b6d8c0e2f4a6b8c0d2e4f6a8b0c2d4e"
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
CI_MARKERS = ("GITHUB_ACTIONS", "GITLAB_CI", "JENKINS_URL", "TF_BUILD", "CIRCLECI", "BITBUCKET_BUILD_NUMBER")
#: Every variable a CI system gives the build, branch or commit in: this suite may itself run in one.
CI_VALUES = (
    *(name for fields in build_identity._VARIABLES.values() for names in fields.values() for name in names),
    "GITHUB_REF", "GITHUB_REF_NAME", "GITHUB_REF_TYPE", "GITHUB_EVENT_NAME", "GITHUB_EVENT_PATH",
    "CI_COMMIT_TAG", "CI_COMMIT_REF_NAME",
)
OWN_VARIABLES = (
    "TESTLOOKUP_PROJECT", "TESTLOOKUP_BUILD", "TESTLOOKUP_BRANCH", "TESTLOOKUP_COMMIT", "TESTLOOKUP_PROFILE",
    "TESTLOOKUP_URL", "TESTLOOKUP_ENDPOINT", "TESTLOOKUP_API_KEY", "TESTLOOKUP_TOKEN", "TESTLOOKUP_WEB_URL",
    "TESTLOOKUP_COMMIT_RANGE",
)


def _plain(text: str) -> str:
    return " ".join(_ANSI.sub("", text).split())


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    """No CI system, no git, no saved profile, and a working directory with one report and one folder of them."""
    for name in (*CI_MARKERS, *OWN_VARIABLES, *CI_VALUES):
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "config"
    monkeypatch.setattr(config, "CONFIG_DIR", home)
    monkeypatch.setattr(config, "PROFILES_FILE", home / "profiles.json")
    monkeypatch.setattr(config, "ACTIVE_FILE", home / "active_profile")
    monkeypatch.setattr(upload, "resolve_commit_range", lambda **_kw: None)
    monkeypatch.setattr(upload, "collect_run_context", lambda **_kw: None)
    monkeypatch.setattr(build_identity, "from_git", lambda repo_path=None: {})
    work = tmp_path / "work"
    (work / "reports").mkdir(parents=True)
    (work / "results.xml").write_text("<testsuite/>")
    (work / "reports" / "a.xml").write_text("<testsuite/>")
    (work / "reports" / "b.xml").write_text("<testsuite/>")
    monkeypatch.chdir(work)


@pytest.fixture
def sent(monkeypatch):
    """Every upload is accepted; what each one was sent with is kept."""
    calls: list[dict] = []

    async def _accepted(path, **kwargs):
        calls.append({"file": path.name, **kwargs})
        return {"status": "accepted", "run_id": f"r-{path.stem}", "task_id": f"t-{path.stem}", "total_results": 0}

    monkeypatch.setattr(upload, "_upload_file", _accepted)
    return calls


def _fields(call: dict) -> tuple:
    return call["project"], call["build"], call["branch"], call["commit"]


# ── upload <path> ────────────────────────────────────────────────────────


def _group():
    return typer.main.get_command(app).commands["upload"]


@pytest.mark.parametrize("args, routed", [
    (["results.xml", "-p", "x"], ["file", "results.xml", "-p", "x"]),
    (["reports"], ["dir", "reports"]),
    (["./reports/", "--wait"], ["dir", "./reports/", "--wait"]),
    (["-p", "x", "results.xml", "--wait"], ["file", "-p", "x", "results.xml", "--wait"]),
    (["-p", "x", "-b", "7", "reports"], ["dir", "-p", "x", "-b", "7", "reports"]),
    (["file", "results.xml"], ["file", "results.xml"]),
    (["dir", "reports"], ["dir", "reports"]),
    (["change", "-p", "x"], ["change", "-p", "x"]),
    (["--help"], ["--help"]),
    ([], []),
    (["missing.xml"], ["missing.xml"]),
])
def test_a_bare_path_is_routed_by_what_the_path_is(args, routed):
    assert _group().route_bare_path(list(args)) == routed


def test_upload_path_uploads_a_file_like_upload_file(sent):
    bare = runner.invoke(app, ["upload", "results.xml", "-p", PROJECT, "-b", "42"])
    named = runner.invoke(app, ["upload", "file", "results.xml", "-p", PROJECT, "-b", "42"])
    assert bare.exit_code == named.exit_code == 0, bare.output
    assert bare.stdout == named.stdout
    assert [call["file"] for call in sent] == ["results.xml", "results.xml"]
    assert _fields(sent[0]) == _fields(sent[1]) == (PROJECT, "42", None, None)


def test_upload_path_uploads_a_directory_like_upload_dir(sent):
    bare = runner.invoke(app, ["upload", "reports", "-p", PROJECT, "-b", "42", "-o", "json"])
    named = runner.invoke(app, ["upload", "dir", "reports", "-p", PROJECT, "-b", "42", "-o", "json"])
    assert bare.exit_code == named.exit_code == 0, bare.output
    assert json.loads(bare.stdout) == json.loads(named.stdout)
    assert [call["file"] for call in sent] == ["a.xml", "b.xml", "a.xml", "b.xml"]


def test_options_may_come_before_the_path(sent):
    result = runner.invoke(app, ["upload", "-p", PROJECT, "-b", "42", "results.xml"])
    assert result.exit_code == 0, result.output
    assert _fields(sent[0]) == (PROJECT, "42", None, None)


def test_a_path_that_does_not_exist_is_said_so(sent):
    result = runner.invoke(app, ["upload", "missing.xml", "-p", PROJECT, "-b", "42"])
    shown = _plain(result.output)
    assert result.exit_code == 2
    assert "'missing.xml' is not a file or a directory here" in shown
    assert "change, dir, file" in shown, "the three subcommands are named"
    assert "No such command" not in shown
    assert sent == []


def test_the_three_subcommands_are_still_there():
    assert sorted(_group().commands) == ["change", "dir", "file"]
    for name in ("file", "dir", "change"):
        assert runner.invoke(app, ["upload", name, "--help"]).exit_code == 0


# ── the values an upload finds ───────────────────────────────────────────


GITHUB = {
    "GITHUB_ACTIONS": "true", "GITHUB_RUN_NUMBER": "512", "GITHUB_REF": "refs/heads/main",
    "GITHUB_REF_NAME": "main", "GITHUB_REF_TYPE": "branch", "GITHUB_SHA": SHA, "GITHUB_EVENT_NAME": "push",
}


@pytest.mark.parametrize("env, expected", [
    (GITHUB, {"build": ("512", "GITHUB_RUN_NUMBER"), "branch": ("main", "GITHUB_REF"), "commit": (SHA, "GITHUB_SHA")}),
    ({**GITHUB, "GITHUB_REF": "refs/tags/v1.2", "GITHUB_REF_NAME": "v1.2", "GITHUB_REF_TYPE": "tag"},
     {"build": ("512", "GITHUB_RUN_NUMBER"), "commit": (SHA, "GITHUB_SHA")}),
    ({**GITHUB, "GITHUB_HEAD_REF": "feature/pay", "GITHUB_REF": "refs/pull/7/merge", "GITHUB_EVENT_NAME": "pull_request"},
     {"build": ("512", "GITHUB_RUN_NUMBER"), "branch": ("feature/pay", "GITHUB_HEAD_REF"), "commit": (SHA, "GITHUB_SHA")}),
    ({"GITLAB_CI": "true", "CI_PIPELINE_IID": "88", "CI_PIPELINE_ID": "900100", "CI_COMMIT_BRANCH": "main",
      "CI_COMMIT_REF_NAME": "main", "CI_COMMIT_SHA": SHA},
     {"build": ("88", "CI_PIPELINE_IID"), "branch": ("main", "CI_COMMIT_BRANCH"), "commit": (SHA, "CI_COMMIT_SHA")}),
    ({"GITLAB_CI": "true", "CI_PIPELINE_ID": "900100", "CI_MERGE_REQUEST_SOURCE_BRANCH_NAME": "feature/pay",
      "CI_COMMIT_REF_NAME": "feature/pay", "CI_COMMIT_SHA": SHA},
     {"build": ("900100", "CI_PIPELINE_ID"), "branch": ("feature/pay", "CI_MERGE_REQUEST_SOURCE_BRANCH_NAME"),
      "commit": (SHA, "CI_COMMIT_SHA")}),
    ({"GITLAB_CI": "true", "CI_PIPELINE_IID": "88", "CI_COMMIT_TAG": "v1.2", "CI_COMMIT_REF_NAME": "v1.2", "CI_COMMIT_SHA": SHA},
     {"build": ("88", "CI_PIPELINE_IID"), "commit": (SHA, "CI_COMMIT_SHA")}),
    ({"JENKINS_URL": "https://jenkins.example.test/", "BUILD_NUMBER": "31", "GIT_BRANCH": "origin/release/2.5", "GIT_COMMIT": SHA},
     {"build": ("31", "BUILD_NUMBER"), "branch": ("release/2.5", "GIT_BRANCH"), "commit": (SHA, "GIT_COMMIT")}),
    ({"JENKINS_URL": "https://jenkins.example.test/", "BUILD_NUMBER": "31", "BRANCH_NAME": "PR-9", "CHANGE_BRANCH": "feature/pay"},
     {"build": ("31", "BUILD_NUMBER"), "branch": ("feature/pay", "CHANGE_BRANCH")}),
    ({"TF_BUILD": "True", "BUILD_BUILDNUMBER": "20261104.3", "BUILD_SOURCEBRANCH": "refs/heads/main", "BUILD_SOURCEVERSION": SHA},
     {"build": ("20261104.3", "BUILD_BUILDNUMBER"), "branch": ("main", "BUILD_SOURCEBRANCH"), "commit": (SHA, "BUILD_SOURCEVERSION")}),
    ({"TF_BUILD": "True", "BUILD_BUILDNUMBER": "7", "BUILD_SOURCEBRANCH": "refs/pull/5/merge",
      "SYSTEM_PULLREQUEST_SOURCEBRANCH": "refs/heads/feature/pay", "SYSTEM_PULLREQUEST_SOURCECOMMITID": SHA,
      "BUILD_SOURCEVERSION": "0" * 40},
     {"build": ("7", "BUILD_BUILDNUMBER"), "branch": ("feature/pay", "SYSTEM_PULLREQUEST_SOURCEBRANCH"),
      "commit": (SHA, "SYSTEM_PULLREQUEST_SOURCECOMMITID")}),
    ({"CIRCLECI": "true", "CIRCLE_BUILD_NUM": "1204", "CIRCLE_BRANCH": "main", "CIRCLE_SHA1": SHA},
     {"build": ("1204", "CIRCLE_BUILD_NUM"), "branch": ("main", "CIRCLE_BRANCH"), "commit": (SHA, "CIRCLE_SHA1")}),
    ({"BITBUCKET_BUILD_NUMBER": "64", "BITBUCKET_BRANCH": "main", "BITBUCKET_COMMIT": SHA},
     {"build": ("64", "BITBUCKET_BUILD_NUMBER"), "branch": ("main", "BITBUCKET_BRANCH"), "commit": (SHA, "BITBUCKET_COMMIT")}),
    ({}, {}),
    ({"BUILD_NUMBER": "31", "GIT_COMMIT": SHA}, {}),  # variables of a CI system that is not there
])
def test_build_branch_and_commit_are_read_from_the_ci_system(env, expected):
    assert build_identity.from_ci(env) == expected


def test_a_github_pull_request_reports_the_head_commit_not_the_merge_commit(tmp_path):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"head": {"sha": "b" * 40}}}))
    env = {**GITHUB, "GITHUB_EVENT_NAME": "pull_request", "GITHUB_HEAD_REF": "feature/pay",
           "GITHUB_REF": "refs/pull/7/merge", "GITHUB_EVENT_PATH": str(event)}
    assert build_identity.from_ci(env)["commit"] == ("b" * 40, "GITHUB_EVENT_PATH")
    # An event file that cannot be read leaves the variable's commit.
    assert build_identity.from_ci({**env, "GITHUB_EVENT_PATH": str(tmp_path / "gone.json")})["commit"] == (SHA, "GITHUB_SHA")


def test_git_gives_the_commit_the_branch_and_a_short_commit_as_the_build(monkeypatch):
    monkeypatch.undo()  # the real from_git, over a stand-in for git itself
    answers = {("rev-parse", "HEAD"): SHA, ("rev-parse", "--abbrev-ref", "HEAD"): "feature/pay"}
    monkeypatch.setattr(commit_range, "_git", lambda args, **_kw: answers.get(tuple(args)))
    assert build_identity.from_git() == {
        "commit": (SHA, "git"), "build": (SHA[:8], "git"), "branch": ("feature/pay", "git"),
    }
    answers[("rev-parse", "--abbrev-ref", "HEAD")] = "HEAD"  # a detached checkout names no branch
    assert build_identity.from_git() == {"commit": (SHA, "git"), "build": (SHA[:8], "git")}
    answers.clear()  # not a checkout
    assert build_identity.from_git() == {}


def test_git_is_asked_only_for_what_the_ci_system_left_out(monkeypatch):
    asked: list[int] = []

    def _git(repo_path=None):
        asked.append(1)
        return {"build": ("abcdef12", "git"), "branch": ("local", "git"), "commit": ("c" * 40, "git")}

    monkeypatch.setattr(build_identity, "from_git", _git)
    assert build_identity.detect(env=GITHUB)["branch"] == ("main", "GITHUB_REF") and asked == []
    partial = build_identity.detect(env={"GITHUB_ACTIONS": "true", "GITHUB_RUN_NUMBER": "512"})
    assert partial == {"build": ("512", "GITHUB_RUN_NUMBER"), "branch": ("local", "git"), "commit": ("c" * 40, "git")}
    assert asked == [1]
    assert build_identity.detect(("branch",), env={}) == {"branch": ("local", "git")}
    assert build_identity.detect(env={}, use_git=False) == {} and build_identity.detect((), env={}) == {}
    assert asked == [1, 1]


def test_an_upload_in_ci_needs_only_the_path(sent, monkeypatch):
    for name, value in {**GITHUB, "TESTLOOKUP_PROJECT": PROJECT}.items():
        monkeypatch.setenv(name, value)
    result = runner.invoke(app, ["upload", "results.xml", "-o", "json"])
    assert result.exit_code == 0, result.output
    assert _fields(sent[0]) == (PROJECT, "512", "main", SHA)
    assert json.loads(result.stdout)["run_id"] == "r-results", "stdout is still one document"
    assert "Using build 512 (GITHUB_RUN_NUMBER), branch main (GITHUB_REF), commit" in _plain(result.stderr)


def test_the_options_and_their_variables_win_over_what_is_detected(sent, monkeypatch):
    for name, value in {**GITHUB, "TESTLOOKUP_PROJECT": OTHER, "TESTLOOKUP_BUILD": "from-env",
                        "TESTLOOKUP_BRANCH": "env-branch"}.items():
        monkeypatch.setenv(name, value)
    result = runner.invoke(app, ["upload", "file", "results.xml"])
    assert result.exit_code == 0, result.output
    assert _fields(sent[0]) == (OTHER, "from-env", "env-branch", SHA)
    assert "Using build" not in _plain(result.stderr), "a build that was given is not announced"

    result = runner.invoke(app, ["upload", "file", "results.xml", "-p", PROJECT, "-b", "typed", "--branch", "b", "--commit", "c" * 40])
    assert result.exit_code == 0, result.output
    assert _fields(sent[1]) == (PROJECT, "typed", "b", "c" * 40)


def test_outside_ci_git_fills_in_and_no_commit_range_leaves_git_alone(sent, monkeypatch):
    asked: list[int] = []

    def _git(repo_path=None):
        asked.append(1)
        return {"build": (SHA[:8], "git"), "branch": ("feature/pay", "git"), "commit": (SHA, "git")}

    monkeypatch.setattr(build_identity, "from_git", _git)
    result = runner.invoke(app, ["upload", "results.xml", "-p", PROJECT])
    assert result.exit_code == 0, result.output
    assert _fields(sent[0]) == (PROJECT, SHA[:8], "feature/pay", SHA)
    assert f"Using build {SHA[:8]} (git)" in _plain(result.stderr)

    asked.clear()
    result = runner.invoke(app, ["upload", "results.xml", "-p", PROJECT, "-b", "42", "--no-commit-range"])
    assert result.exit_code == 0 and asked == []
    assert _fields(sent[1]) == (PROJECT, "42", None, None)

    monkeypatch.setenv("TESTLOOKUP_COMMIT_RANGE", "0")
    result = runner.invoke(app, ["upload", "results.xml", "-p", PROJECT, "-b", "42"])
    assert result.exit_code == 0 and asked == []


def test_the_profiles_default_project_is_used_when_none_is_named(sent, monkeypatch):
    config.save_profile("default", {"url": "https://testlookup.example.test", "auth_type": "api_key",
                                    "api_key": "qai_test_only", "default_project": PROJECT})
    result = runner.invoke(app, ["upload", "results.xml", "-b", "42"])
    assert result.exit_code == 0, result.output
    assert sent[0]["project"] == PROJECT

    monkeypatch.setenv("TESTLOOKUP_PROJECT", OTHER)
    assert runner.invoke(app, ["upload", "results.xml", "-b", "42"]).exit_code == 0
    assert sent[1]["project"] == OTHER, "the variable wins over the profile's default"


@pytest.mark.parametrize("argv", [["upload", "results.xml"], ["upload", "file", "results.xml"], ["upload", "dir", "reports"]])
def test_every_missing_value_is_named_in_one_message(sent, argv):
    result = runner.invoke(app, argv)
    shown = _plain(result.stderr)
    assert result.exit_code == 2
    assert shown.count("The upload needs:") == 1
    for word in ("--project / -p", "TESTLOOKUP_PROJECT", "--build / -b", "TESTLOOKUP_BUILD", "testlookup init"):
        assert word in shown, word
    assert sent == [] and result.stdout == ""


def test_only_what_is_missing_is_named(sent):
    result = runner.invoke(app, ["upload", "results.xml", "-b", "42"])
    shown = _plain(result.stderr)
    assert result.exit_code == 2 and "TESTLOOKUP_PROJECT" in shown and "TESTLOOKUP_BUILD" not in shown
    result = runner.invoke(app, ["upload", "results.xml", "-p", PROJECT])
    shown = _plain(result.stderr)
    assert result.exit_code == 2 and "TESTLOOKUP_BUILD" in shown and "TESTLOOKUP_PROJECT" not in shown


def test_upload_change_names_the_project_option_and_its_variable():
    result = runner.invoke(app, ["upload", "change"])
    assert result.exit_code == 2
    assert "--project / -p (or TESTLOOKUP_PROJECT)" in _plain(result.stderr)


def test_testlookup_project_is_the_default_of_every_project_option_that_selects_a_project():
    """Not of the two that assert one: a job's variable must not fail a verdict on another project."""
    asserting = {"ci-verdict", "release evidence"}

    def walk(command, path=()):
        yield " ".join(path), command
        for name, child in (getattr(command, "commands", None) or {}).items():
            yield from walk(child, (*path, name))

    without = set()
    for path, command in walk(typer.main.get_command(app)):
        for param in command.params:
            if param.param_type_name == "option" and "--project" in param.opts:
                names = param.envvar if isinstance(param.envvar, (list, tuple)) else [param.envvar]
                if "TESTLOOKUP_PROJECT" not in names:
                    without.add(path)
    assert without == asserting
