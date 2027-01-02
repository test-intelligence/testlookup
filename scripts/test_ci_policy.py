"""TL-O06: CI's change classification and policy result.

Before this, ``ci.yml`` skipped a documentation-only pull request with
``paths-ignore``. A workflow skipped by a path filter reports nothing, so the
checks the ``main`` ruleset requires stayed "expected" and such a pull request
could never merge. ``ci.yml`` now starts for every pull request, its
``changes`` job classifies the changed paths, and its ``ci-result`` job says
whether the required jobs ended the way that classification allows
(scripts/ci_policy.py).

This file is the local trigger matrix (O06-T1): documentation-only, QA-only,
mixed, a rename that crosses the boundary, paths no rule names, and failed or
cancelled dependencies. It has four parts:

1. the path rules, against the list ci.yml really carries;
2. classification of a pull request, on scratch git repositories shaped like
   the merge commit ``actions/checkout`` checks out;
3. the verdict over job results;
4. the real ci.yml: that it is wired to the policy, and what each of its jobs
   does for each row of the matrix. Part 4 evaluates the job-level ``if:`` of
   every job with a small model of the rules GitHub documents for them. It
   proves the workflow asks for the right thing. Which check a ruleset then
   counts (O06-T2) can only be seen on GitHub and is not claimed here.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parent / "ci_policy.py"
spec = importlib.util.spec_from_file_location("ci_policy", SCRIPT)
assert spec and spec.loader
ci_policy = importlib.util.module_from_spec(spec)
# Registered before exec: ``@dataclass`` resolves annotations through
# ``sys.modules[cls.__module__]``.
sys.modules["ci_policy"] = ci_policy
spec.loader.exec_module(ci_policy)

REPO = SCRIPT.parent.parent
CI_TEXT = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
CI = yaml.safe_load(CI_TEXT)
JOBS: dict = CI["jobs"]
TRIGGERS: dict = CI.get("on") or CI[True]        # YAML 1.1 reads a bare `on` as True
RULES = ci_policy.paths_ignore_lists(CI_TEXT)

DOCS = ["README.md", "CHANGELOG.md"]
QA = ["qa/2026-09-19-01/defects/TL-1.md", "qa/run/evidence.png"]
CODE = ["backend/app/main.py"]


# ── 1. the path rules ────────────────────────────────────────────────────────

class TestThePathRules:
    def test_ci_yml_carries_one_list_and_every_pattern_has_a_scope(self):
        # One list, under ``push``. A pattern without a scope would be ignored
        # by a push and still get every job on a pull request; a scope without
        # a pattern is dead text. Either way the two places have drifted.
        assert len(RULES) == 1, RULES
        assert set(RULES[0]) == set(ci_policy.SCOPES)

    @pytest.mark.parametrize("paths,scope", [
        (["README.md"], "docs-only"),
        (["CHANGELOG.md", "SECURITY.md"], "docs-only"),
        (QA, "qa-only"),
        (["qa/x/report.json"], "qa-only"),
        (DOCS + QA, "docs-and-qa-only"),
    ])
    def test_documentation_and_qa_records_need_no_product_job(self, paths, scope):
        result = ci_policy.classify_paths(paths, RULES)
        assert (result.scope, result.full, result.outside) == (scope, False, [])

    @pytest.mark.parametrize("paths", [
        DOCS + CODE,                              # mixed
        QA + CODE,
        ["docs/reference/schemas.md"],            # generated; '*' stops at '/'
        ["frontend/README.md"],
        ["architecture/DATABASE_SCHEMA.md"],
        ["LICENSE"],                              # no rule names these
        ["Makefile"],
        ["notes.txt"],
        ["README.md.bak"],
        ["qa"],                                   # a FILE named qa
        ["QA/x.md"],                              # paths are case-sensitive
        ["docs/qa/x.md"],
        ["README.md", "x.md", "y.md", ".gitignore"],
    ])
    def test_anything_else_needs_every_job(self, paths):
        result = ci_policy.classify_paths(paths, RULES)
        assert (result.scope, result.full) == ("full", True)
        assert result.outside, "the summary must name what forced the full run"

    @pytest.mark.parametrize("path", [
        ".github/workflows/ci.yml",
        ".github/workflows/docs.yml",
        "scripts/ci_policy.py",
        "scripts/push_check.py",
        "scripts/test_ci_policy.py",
    ])
    def test_a_change_to_the_policy_itself_needs_every_job(self, path):
        assert ci_policy.classify_paths(["README.md", path], RULES).full is True

    def test_nothing_to_judge_needs_every_job(self):
        assert ci_policy.classify_paths([], RULES).full is True
        assert ci_policy.classify_paths([""], RULES).full is True

    def test_unreadable_rules_need_every_job(self):
        assert ci_policy.classify_paths(["README.md"], []).full is True

    def test_a_pattern_without_a_scope_is_not_honoured(self):
        # ``docs/**`` added to ci.yml and not to SCOPES: its files get every job.
        rules = [["docs/**", "*.md"]]
        assert ci_policy.classify_paths(["docs/guide.md"], rules).full is True
        assert ci_policy.classify_paths(["README.md"], rules).full is False

    def test_every_list_has_to_ignore_the_path(self):
        rules = [["*.md"], ["CHANGELOG.md"]]
        assert ci_policy.classify_paths(["README.md"], rules).full is True
        assert ci_policy.classify_paths(["CHANGELOG.md"], rules).full is False


# ── 2. a pull request, as actions/checkout presents it ───────────────────────

_WORKFLOW = """\
on:
  push:
    branches: [main]
    paths-ignore:
      - 'qa/**'
      - 'CHANGELOG.md'
      - '*.md'
  pull_request:
    branches: [main]
jobs: {}
"""


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
        cwd=str(repo), capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, f"git {' '.join(args)}: {proc.stderr}"
    return proc.stdout


def _write(repo: Path, name: str, text: Optional[str] = None) -> None:
    """Write a file. The default content is the file's own name, so no two
    files look like a rename of each other to git."""
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"{name}\n" if text is None else text, encoding="utf-8")


@pytest.fixture()
def base(tmp_path: Path) -> Path:
    """A repository whose ``main`` has the rule list, a doc, a QA record and code."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _write(repo, ci_policy.WORKFLOW, _WORKFLOW)
    for name in ("README.md", "CHANGELOG.md", "qa/run/a.md", "LICENSE",
                 "backend/app/x.py", "backend/app/keep.py"):
        _write(repo, name)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    return repo


def _pull_request(repo: Path, change, main_moves_on: bool = True) -> Path:
    """Commit ``change`` on a branch and leave HEAD on the merge commit GitHub
    would build for the pull request: first parent the base, second the head."""
    _git(repo, "checkout", "-q", "-b", "topic")
    change(repo)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "change")
    _git(repo, "checkout", "-q", "main")
    if main_moves_on:
        # The base branch gained an unrelated commit after the branch point.
        # It is not part of the pull request and must not be judged.
        _write(repo, "backend/app/elsewhere.py")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "main moves on")
    _git(repo, "merge", "-q", "--no-ff", "-m", "Merge topic into main", "topic")
    return repo


def _classify(repo: Path, change, **kwargs):
    return ci_policy.classify_merge_commit(_pull_request(repo, change, **kwargs))


class TestClassifyingAPullRequest:
    def test_documentation_only(self, base):
        result = _classify(base, lambda r: _write(r, "README.md", "new\n"))
        assert (result.scope, result.full, result.changed) == ("docs-only", False, ["README.md"])

    def test_qa_only(self, base):
        result = _classify(base, lambda r: _write(r, "qa/run/b.json", "{}\n"))
        assert (result.scope, result.full) == ("qa-only", False)

    def test_documentation_and_qa(self, base):
        def change(r):
            _write(r, "CHANGELOG.md", "new\n")
            _write(r, "qa/run/a.md", "new\n")
        assert _classify(base, change).scope == "docs-and-qa-only"

    def test_mixed(self, base):
        def change(r):
            _write(r, "README.md", "new\n")
            _write(r, "backend/app/x.py", "y = 1\n")
        result = _classify(base, change)
        assert (result.scope, result.full, result.outside) == ("full", True, ["backend/app/x.py"])

    def test_a_base_branch_that_moved_on_is_not_part_of_the_change(self, base):
        # elsewhere.py arrived on main, not in the pull request.
        result = _classify(base, lambda r: _write(r, "README.md", "new\n"), main_moves_on=True)
        assert result.changed == ["README.md"] and result.full is False

    def test_code_renamed_to_a_document_is_judged_under_both_names(self, base):
        # Identical content, so git's rename detection would list only x.md.
        result = _classify(base, lambda r: _git(r, "mv", "backend/app/x.py", "x.md"))
        assert result.full is True
        assert result.changed == ["backend/app/x.py", "x.md"]
        assert result.outside == ["backend/app/x.py"]

    def test_a_document_renamed_to_code_is_judged_under_both_names(self, base):
        result = _classify(base, lambda r: _git(r, "mv", "README.md", "backend/app/readme.py"))
        assert result.full is True and result.outside == ["backend/app/readme.py"]

    def test_a_document_moved_into_a_tested_folder(self, base):
        def change(r):
            (r / "docs" / "reference").mkdir(parents=True)
            _git(r, "mv", "README.md", "docs/reference/README.md")
        result = _classify(base, change)
        assert result.full is True and result.outside == ["docs/reference/README.md"]

    def test_a_deleted_code_file(self, base):
        result = _classify(base, lambda r: _git(r, "rm", "-q", "backend/app/x.py"))
        assert result.full is True and result.outside == ["backend/app/x.py"]

    def test_a_path_no_rule_names(self, base):
        def change(r):
            _write(r, "LICENSE", "new\n")
            _write(r, "notes.txt")
            _write(r, "README.md", "new\n")
        result = _classify(base, change)
        assert result.full is True and result.outside == ["LICENSE", "notes.txt"]

    def test_the_rules_are_the_base_revisions(self, base, monkeypatch):
        # A pull request adds a catch-all pattern to the list. Even if the
        # script knew that pattern, the list that judges the pull request is
        # the one already on the base branch.
        monkeypatch.setitem(ci_policy.SCOPES, "**", "docs")
        wide = _WORKFLOW.replace("      - '*.md'\n", "      - '*.md'\n      - '**'\n")

        def change(r):
            _write(r, ci_policy.WORKFLOW, wide)
            _write(r, "backend/app/x.py", "y = 1\n")
        result = _classify(base, change)
        assert result.full is True
        assert set(result.outside) == {ci_policy.WORKFLOW, "backend/app/x.py"}

    def test_a_base_without_rules_needs_every_job(self, base):
        _git(base, "rm", "-q", ci_policy.WORKFLOW)
        _git(base, "commit", "-q", "-m", "no workflow")
        result = _classify(base, lambda r: _write(r, "README.md", "new\n"), main_moves_on=False)
        assert result.full is True and "base revision" in result.reason

    def test_a_base_whose_list_is_empty_needs_every_job(self, base):
        _write(base, ci_policy.WORKFLOW, "on:\n  pull_request:\njobs: {}\n")
        _git(base, "commit", "-q", "-am", "no list")
        result = _classify(base, lambda r: _write(r, "README.md", "new\n"), main_moves_on=False)
        assert result.full is True

    def test_a_checkout_that_is_not_a_merge_commit_needs_every_job(self, base):
        _write(base, "README.md", "new\n")
        _git(base, "commit", "-q", "-am", "plain commit")
        result = ci_policy.classify_merge_commit(base)
        assert result.full is True and "not a pull request merge commit" in result.reason

    def test_a_directory_that_is_not_a_repository_needs_every_job(self, tmp_path):
        assert ci_policy.classify_merge_commit(tmp_path).full is True

    @pytest.mark.parametrize("event", ["push", "workflow_dispatch", "merge_group", "schedule", ""])
    def test_only_a_pull_request_can_be_less_than_full(self, base, event):
        # Would be docs-only as a pull request; any other event runs every job.
        _pull_request(base, lambda r: _write(r, "README.md", "new\n"))
        assert ci_policy.classify_event("pull_request", base).full is False
        assert ci_policy.classify_event(event, base).full is True


class TestTheClassifyCommand:
    def _run(self, repo: Path, tmp_path: Path, event: str = "pull_request"):
        out, summary = tmp_path / "out.txt", tmp_path / "summary.md"
        code = ci_policy.main([
            "classify", "--event", event, "--repo", str(repo),
            "--github-output", str(out), "--summary", str(summary),
        ])
        return code, out.read_text(encoding="utf-8"), summary.read_text(encoding="utf-8")

    def test_it_writes_the_two_outputs_the_workflow_reads(self, base, tmp_path):
        _pull_request(base, lambda r: _write(r, "README.md", "new\n"))
        code, out, summary = self._run(base, tmp_path)
        assert (code, out) == (0, "scope=docs-only\nfull=false\n")
        assert "`docs-only`" in summary and "`README.md`" in summary

    def test_a_mixed_change_names_what_forced_the_full_run(self, base, tmp_path, capsys):
        _pull_request(base, lambda r: (_write(r, "README.md", "n\n"), _write(r, "backend/app/x.py", "n\n")))
        code, out, summary = self._run(base, tmp_path)
        assert (code, out) == (0, "scope=full\nfull=true\n")
        assert "`backend/app/x.py`" in summary and "`README.md`" not in summary
        assert "backend/app/x.py" in capsys.readouterr().out

    def test_it_never_fails_and_never_says_skip_when_it_cannot_judge(self, tmp_path, monkeypatch):
        code, out, _ = self._run(tmp_path, tmp_path)           # not a repository
        assert (code, out) == (0, "scope=full\nfull=true\n")
        monkeypatch.setattr(ci_policy, "classify_event",
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
        (tmp_path / "out.txt").unlink()
        code, out, summary = self._run(tmp_path, tmp_path)
        assert (code, out) == (0, "scope=full\nfull=true\n")
        assert "RuntimeError" in summary

    @pytest.mark.skipif(sys.platform == "win32", reason="the file names are not valid on Windows")
    def test_a_file_name_cannot_write_a_workflow_command_or_an_output(self, base, tmp_path, capsys):
        # The runner reads a log line that starts with ``::`` as a command, and
        # a line ``name=value`` in the output file as an output.
        names = ["::error::x.md", "a\n::add-mask::b.md", "c\nfull=false\n.md"]
        _pull_request(base, lambda r: [_write(r, n) for n in names] and _write(r, "LICENSE", "n\n"))
        code, out, summary = self._run(base, tmp_path)
        assert (code, out) == (0, "scope=full\nfull=true\n")
        for line in capsys.readouterr().out.splitlines():
            assert not line.lstrip().startswith("::"), line
        assert "\n::" not in summary


# ── 3. the verdict ───────────────────────────────────────────────────────────

REQUIRED = list(ci_policy.POLICY_CHECKS)


def _needs(full: Optional[str], results: Optional[dict] = None, changes: str = "success",
           default: Optional[str] = None) -> dict:
    """A ``needs`` context: the classifier plus every required job."""
    default = default or ("success" if full != "false" else "skipped")
    outputs = {} if full is None else {"full": full, "scope": "full" if full == "true" else "docs-only"}
    needs = {ci_policy.CLASSIFIER_JOB: {"result": changes, "outputs": outputs}}
    for job in REQUIRED:
        needs[job] = {"result": (results or {}).get(job, default), "outputs": {}}
    return needs


def _findings(needs: object) -> dict:
    return {job: finding for job, _, finding in ci_policy.verdict(needs)[1] if finding}


class TestTheVerdict:
    def test_a_documentation_change_passes_with_every_required_job_skipped(self):
        assert ci_policy.verdict(_needs("false")) == (
            True,
            [(ci_policy.CLASSIFIER_JOB, "success", "")] + [(j, "skipped", "") for j in REQUIRED],
        )

    def test_a_full_change_passes_when_every_required_job_succeeded(self):
        ok, rows = ci_policy.verdict(_needs("true"))
        assert ok and [r[0] for r in rows] == [ci_policy.CLASSIFIER_JOB] + REQUIRED

    @pytest.mark.parametrize("job", REQUIRED)
    @pytest.mark.parametrize("result", ["failure", "cancelled", "skipped"])
    def test_a_full_change_fails_unless_each_required_job_succeeded(self, job, result):
        ok, _ = ci_policy.verdict(_needs("true", {job: result}))
        assert not ok and list(_findings(_needs("true", {job: result}))) == [job]

    @pytest.mark.parametrize("job", REQUIRED)
    @pytest.mark.parametrize("result", ["failure", "cancelled"])
    def test_a_documentation_change_still_fails_on_a_failed_or_cancelled_job(self, job, result):
        assert ci_policy.verdict(_needs("false", {job: result}))[0] is False

    def test_a_documentation_change_tolerates_a_job_that_ran_and_passed(self):
        assert ci_policy.verdict(_needs("false", {REQUIRED[0]: "success"}))[0] is True

    @pytest.mark.parametrize("job", REQUIRED)
    def test_a_required_job_missing_from_the_results_fails(self, job):
        for full in ("true", "false"):
            needs = _needs(full)
            del needs[job]
            assert ci_policy.verdict(needs)[0] is False
            assert "missing" in _findings(needs)[job]

    @pytest.mark.parametrize("changes", ["failure", "cancelled", "skipped"])
    def test_a_classifier_that_did_not_succeed_fails_even_if_every_job_passed(self, changes):
        needs = _needs(None, changes=changes, default="success")
        assert ci_policy.verdict(needs)[0] is False
        assert list(_findings(needs)) == [ci_policy.CLASSIFIER_JOB]

    def test_a_classifier_that_did_not_succeed_makes_a_skip_a_failure_too(self):
        # Cancelled during classification: the jobs never started and report
        # as skipped. Nothing was decided, so nothing may count as "skipped on
        # purpose".
        needs = _needs(None, changes="cancelled", default="skipped")
        assert set(_findings(needs)) == {ci_policy.CLASSIFIER_JOB, *REQUIRED}

    @pytest.mark.parametrize("outputs", [{}, {"full": ""}, {"full": "maybe"}, {"scope": "docs-only"}])
    def test_a_classifier_without_a_decision_fails(self, outputs):
        needs = _needs("false")
        needs[ci_policy.CLASSIFIER_JOB]["outputs"] = outputs
        assert ci_policy.verdict(needs)[0] is False

    def test_a_missing_classifier_fails(self):
        needs = _needs("false")
        del needs[ci_policy.CLASSIFIER_JOB]
        assert ci_policy.verdict(needs)[0] is False

    @pytest.mark.parametrize("needs", [None, [], "x", {}, {"changes": "success"}])
    def test_unreadable_results_fail(self, needs):
        assert ci_policy.verdict(needs)[0] is False

    def test_a_job_added_to_needs_is_held_to_the_same_rule(self):
        needs = _needs("true")
        needs["mcp-test"] = {"result": "failure", "outputs": {}}
        assert list(_findings(needs)) == ["mcp-test"]
        needs["mcp-test"]["result"] = "success"
        assert ci_policy.verdict(needs)[0] is True


class TestTheVerdictCommand:
    def _run(self, monkeypatch, tmp_path, value):
        summary = tmp_path / "summary.md"
        if value is None:
            monkeypatch.delenv("NEEDS", raising=False)
        else:
            monkeypatch.setenv("NEEDS", value)
        code = ci_policy.main(["verdict", "--summary", str(summary)])
        return code, summary.read_text(encoding="utf-8")

    def test_it_exits_zero_only_on_a_pass(self, monkeypatch, tmp_path, capsys):
        code, summary = self._run(monkeypatch, tmp_path, json.dumps(_needs("false")))
        assert code == 0 and "**Result:** pass" in summary and "`docs-only`" in summary
        code, summary = self._run(monkeypatch, tmp_path, json.dumps(_needs("true", {"backend-test": "failure"})))
        assert code == 1 and "**Result:** fail" in summary
        assert "FAIL backend-test: failure" in capsys.readouterr().out

    def test_the_summary_names_each_policy_check(self, monkeypatch, tmp_path):
        _, summary = self._run(monkeypatch, tmp_path, json.dumps(_needs("true")))
        for name in ci_policy.POLICY_CHECKS.values():
            assert name in summary

    @pytest.mark.parametrize("value", [None, "", "not json", "null", "[]"])
    def test_results_it_cannot_read_are_a_failure(self, monkeypatch, tmp_path, value):
        assert self._run(monkeypatch, tmp_path, value)[0] == 1


# ── 4. the real ci.yml ───────────────────────────────────────────────────────

def _needs_of(job: str) -> list[str]:
    needs = JOBS[job].get("needs") or []
    return [needs] if isinstance(needs, str) else list(needs)


def _expression(job: str) -> Optional[str]:
    """A job's ``if:`` without the ``${{ }}`` wrapper, or None."""
    value = JOBS[job].get("if")
    if value is None:
        return None
    wrapped = re.fullmatch(r"\$\{\{(.*)\}\}", str(value).strip())
    return (wrapped.group(1) if wrapped else str(value)).strip()


class TestCiYmlIsWiredToThePolicy:
    def test_a_pull_request_always_starts_the_workflow(self):
        assert not {"paths", "paths-ignore"} & set(TRIGGERS["pull_request"] or {})
        assert TRIGGERS["pull_request"]["branches"] == ["main"]

    def test_a_documentation_only_push_still_does_not(self):
        assert set(TRIGGERS["push"]["paths-ignore"]) == set(ci_policy.SCOPES)

    def test_the_classifier_runs_first_and_unconditionally(self):
        job = JOBS[ci_policy.CLASSIFIER_JOB]
        assert not {"if", "needs", "continue-on-error"} & set(job)
        assert job["outputs"] == {
            "scope": "${{ steps.classify.outputs.scope }}",
            "full": "${{ steps.classify.outputs.full }}",
        }
        checkout, classify = job["steps"]
        # The merge commit AND its parents: the base is the first parent.
        assert checkout["with"]["fetch-depth"] == 2
        assert classify["id"] == "classify"
        assert not {"if", "continue-on-error"} & set(classify)
        assert "scripts/ci_policy.py classify" in classify["run"]
        assert '--github-output "$GITHUB_OUTPUT"' in classify["run"]
        assert classify["env"] == {"EVENT_NAME": "${{ github.event_name }}"}

    def test_the_result_job_always_runs_and_sees_every_required_job(self):
        job = JOBS[ci_policy.RESULT_JOB]
        assert job["name"] == "CI — Policy result"
        assert _expression(ci_policy.RESULT_JOB) == "always()"
        assert "continue-on-error" not in job
        assert sorted(_needs_of(ci_policy.RESULT_JOB)) == sorted([ci_policy.CLASSIFIER_JOB, *REQUIRED])
        step = job["steps"][-1]
        assert not {"if", "continue-on-error"} & set(step)
        assert step["env"] == {"NEEDS": "${{ toJSON(needs) }}"}
        assert "scripts/ci_policy.py verdict" in step["run"]
        assert "||" not in step["run"] and "true" not in step["run"].split()

    @pytest.mark.parametrize("job,name", ci_policy.REQUIRED_JOBS.items())
    def test_each_required_job_keeps_the_name_the_ruleset_requires(self, job, name):
        # A renamed job reports under a new check name and the old one stays
        # "expected" on every pull request.
        assert JOBS[job]["name"] == name
        assert "continue-on-error" not in JOBS[job]
        assert "strategy" not in JOBS[job], "a matrix job reports one check per cell, under other names"

    def test_visual_job_stays_a_blocking_matrix(self):
        job = JOBS["visual-regression"]
        assert job["strategy"]["matrix"]["shard"] == [1, 2]
        assert "continue-on-error" not in job
        steps = [s for s in job["steps"] if "npm run test:visual" in s.get("run", "")]
        assert len(steps) == 1 and "continue-on-error" not in steps[0]

    def test_exploratory_regressions_run_the_candidate_and_retain_evidence(self):
        job = JOBS["e2e-regression"]
        assert "continue-on-error" not in job
        checkout = next(s for s in job["steps"] if s.get("uses", "").startswith("actions/checkout@"))
        assert "ref" not in checkout.get("with", {})
        run = next(s for s in job["steps"] if "npm run test:e2e:regression" in s.get("run", ""))
        assert "if" not in run and "continue-on-error" not in run
        assert "node --test scripts/verify-exploratory-results.test.mjs" in run["run"]
        artifact = next(s for s in job["steps"] if s.get("uses", "").startswith("actions/upload-artifact@"))
        assert artifact["if"] == "always()"
        assert "github.run_attempt" in artifact["with"]["name"]
        assert "e2e-regression" in _needs_of("build-images")

    def test_running_server_job_runs_the_folder_that_the_unit_run_leaves_out(self):
        # backend/tests/conftest.py ignores this folder, so no other job would notice if this one stopped running it.
        job = JOBS["backend-running-server"]
        assert "continue-on-error" not in job
        run = next(s for s in job["steps"] if "pytest" in s.get("run", ""))
        assert "if" not in run and "continue-on-error" not in run
        assert "-c tests/running_server/pytest.ini tests/running_server " in run["run"]
        assert "||" not in run["run"] and " -k " not in run["run"] and "--ignore" not in run["run"]
        assert run["env"]["TESTLOOKUP_TEST_SERVER"] == "http://127.0.0.1:8000"
        assert "backend-running-server" in _needs_of("build-images")

    @pytest.mark.parametrize("job", REQUIRED)
    def test_each_required_job_is_gated_by_exactly_the_policy_condition(self, job):
        assert _needs_of(job) == [ci_policy.CLASSIFIER_JOB]
        assert _expression(job) == ci_policy.GATE

    def test_no_job_can_be_skipped_by_a_failed_classifier(self):
        # A job that needs ``changes`` without replacing the implicit
        # ``success()`` is skipped when ``changes`` fails, and a skipped job
        # satisfies a required check.
        for job in JOBS:
            if _needs_of(job) == [ci_policy.CLASSIFIER_JOB]:
                assert (_expression(job) or "").startswith(ci_policy.GATE), job


# A model of how GitHub decides whether a job runs, for the expressions ci.yml
# uses and nothing more: an unknown name or function raises, so a new kind of
# condition extends this model instead of slipping past it.
_TOKEN = re.compile(r"\s*(?:(\|\||&&|==|!=|!|\(|\))|'((?:[^']|'')*)'|([A-Za-z_][\w.\-]*))")
_STATUS_FUNCTIONS = ("always", "cancelled", "success", "failure")


class _Condition:
    def __init__(self, text: str, context: dict, functions: dict) -> None:
        self.tokens: list[tuple[str, str]] = []
        position = 0
        while text[position:].strip():
            match = _TOKEN.match(text, position)
            assert match and match.end() > position, f"cannot read {text[position:]!r}"
            position = match.end()
            op, string, name = match.groups()
            self.tokens.append(("op", op) if op else ("str", string) if string is not None else ("name", name))
        self.index, self.context, self.functions = 0, context, functions

    def _peek(self, *ops: str) -> bool:
        return self.index < len(self.tokens) and self.tokens[self.index] in [("op", o) for o in ops]

    def _take(self) -> tuple[str, str]:
        token = self.tokens[self.index]
        self.index += 1
        return token

    def value(self) -> bool:
        result = self._or()
        assert self.index == len(self.tokens), "trailing tokens"
        return bool(result)

    def _or(self):
        left = self._and()
        while self._peek("||"):
            self._take()
            right = self._and()
            left = left or right
        return left

    def _and(self):
        left = self._not()
        while self._peek("&&"):
            self._take()
            right = self._not()
            left = left and right
        return left

    def _not(self):
        if self._peek("!"):
            self._take()
            return not self._not()
        left = self._atom()
        if self._peek("==", "!="):
            op = self._take()[1]
            right = self._atom()
            return (left == right) if op == "==" else (left != right)
        return left

    def _atom(self):
        kind, token = self._take()
        if (kind, token) == ("op", "("):
            inner = self._or()
            assert self._take() == ("op", ")")
            return inner
        if kind == "str":
            return token.replace("''", "'")
        assert kind == "name", token
        if self._peek("("):
            self._take()
            assert self._take() == ("op", ")"), f"{token}() takes no argument here"
            return self.functions[token]
        return self.context[token]


def _ancestors(job: str) -> set[str]:
    seen: set[str] = set()
    todo = _needs_of(job)
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            todo += _needs_of(name)
    return seen


def _simulate(event: str, ref: str, full: str, *, changes: str = "success",
              cancel: Optional[str] = None, failing: tuple = ()) -> dict[str, str]:
    """The result of every ci.yml job for one run.

    ``full`` is what the classifier writes when it succeeds. ``cancel`` is
    when the run is cancelled, if it is: ``"classifying"`` (while ``changes``
    runs) or ``"testing"`` (while the jobs that wait only for ``changes``
    run). ``failing`` names jobs that fail if they run.

    The rules modelled, as GitHub documents them: a job waits for its
    ``needs``; without a status function in its ``if:`` it runs only if the
    run is not cancelled and every job it depends on, directly or through
    another job, succeeded; with one, the expression alone decides; a job
    that does not run is ``skipped``; a job that is running when the run is
    cancelled is ``cancelled``; a job that starts after the cancellation
    because of ``always()`` runs to its end.
    """
    results: dict[str, str] = {}
    outputs = {"full": ""}
    order = sorted(JOBS, key=lambda j: len(_ancestors(j)))
    for job in order:
        ancestors = _ancestors(job)
        # Which jobs had already started when the cancellation arrived.
        wave = 0 if not ancestors else 1 if ancestors == {ci_policy.CLASSIFIER_JOB} else 2
        cancelled_before_start = cancel is not None and (
            wave == 2 or (wave == 1 and cancel == "classifying"))
        cancelled_while_running = cancel is not None and not cancelled_before_start
        if job == ci_policy.CLASSIFIER_JOB:
            results[job] = "cancelled" if cancel == "classifying" else changes
            outputs["full"] = full if results[job] == "success" else ""
            continue
        succeeded = not cancelled_before_start and all(results[a] == "success" for a in ancestors)
        expression = _expression(job)
        functions = {
            "always": True,
            "cancelled": cancelled_before_start,
            "success": succeeded,
            "failure": any(results[a] == "failure" for a in ancestors),
        }
        context = {
            "github.event_name": event,
            "github.ref": ref,
            "needs.changes.outputs.full": outputs["full"],
        }
        if expression is None:
            runs = succeeded
        else:
            runs = _Condition(expression, context, functions).value()
            if not any(f"{name}(" in expression for name in _STATUS_FUNCTIONS):
                runs = runs and succeeded
        if not runs:
            results[job] = "skipped"
        elif cancelled_while_running:
            results[job] = "cancelled"
        elif job == ci_policy.RESULT_JOB:
            needs = {
                name: {"result": results[name],
                       "outputs": outputs if name == ci_policy.CLASSIFIER_JOB and results[name] == "success" else {}}
                for name in _needs_of(job)
            }
            results[job] = "success" if ci_policy.verdict(needs)[0] else "failure"
        else:
            results[job] = "failure" if job in failing else "success"
    return results


PR = ("pull_request", "refs/pull/1/merge")
MAIN = ("push", "refs/heads/main")
POLICY_JOBS = {ci_policy.CLASSIFIER_JOB, ci_policy.RESULT_JOB}
MAIN_ONLY = {"verify-secret-scan", "build-images", "deploy-dev"}


def _full_for(paths: list[str]) -> str:
    return "true" if ci_policy.classify_paths(paths, RULES).full else "false"


class TestTheTriggerMatrix:
    """O06-T1, on the real ci.yml."""

    def test_the_model_knows_every_condition_in_ci_yml(self):
        # Evaluates each job's ``if:`` once; an expression the model cannot
        # read fails here, by name, rather than inside another test.
        assert set(_simulate(*PR, "true")) == set(JOBS)

    @pytest.mark.parametrize("paths", [DOCS, QA, DOCS + QA], ids=["docs-only", "qa-only", "docs-and-qa"])
    def test_documentation_and_qa_changes_finish_after_the_policy_jobs(self, paths):
        results = _simulate(*PR, _full_for(paths))
        assert {job for job, result in results.items() if result != "skipped"} == POLICY_JOBS
        assert results[ci_policy.RESULT_JOB] == "success"
        # Skipped, not absent: each required check REPORTS on the commit.
        assert {results[job] for job in REQUIRED} == {"skipped"}

    @pytest.mark.parametrize("paths", [
        DOCS + CODE,
        ["backend/app/x.py", "x.md"],             # a rename across the boundary
        ["LICENSE"],                              # a path no rule names
        [".github/workflows/ci.yml"],
        [],                                       # nothing to judge
    ], ids=["mixed", "cross-scope-rename", "unknown-path", "the-workflow-itself", "empty"])
    def test_any_other_pull_request_runs_what_it_ran_before(self, paths):
        results = _simulate(*PR, _full_for(paths))
        assert {job for job, result in results.items() if result == "skipped"} == MAIN_ONLY
        assert set(results.values()) == {"success", "skipped"}
        assert results["security-images"] == "success"

    @pytest.mark.parametrize("job", REQUIRED)
    def test_a_failed_required_job_fails_its_own_check_and_the_policy_result(self, job):
        results = _simulate(*PR, "true", failing=(job,))
        assert results[job] == "failure" and results[ci_policy.RESULT_JOB] == "failure"

    def test_visual_matrix_failure_blocks_the_policy_and_main_publication(self):
        for event, ref in (PR, MAIN):
            results = _simulate(event, ref, "true", failing=("visual-regression",))
            assert results["visual-regression"] == results[ci_policy.RESULT_JOB] == "failure"
            assert results["build-images"] == results["deploy-dev"] == "skipped"

    def test_exploratory_regression_failure_blocks_policy_and_publication(self):
        for event, ref in (PR, MAIN, ("push", "refs/heads/develop"), ("workflow_dispatch", "refs/heads/main")):
            results = _simulate(event, ref, "true", failing=("e2e-regression",))
            assert results["e2e-regression"] == results[ci_policy.RESULT_JOB] == "failure"
            assert results["build-images"] == results["deploy-dev"] == "skipped"

    def test_an_unrelated_job_outside_policy_keeps_its_own_verdict(self):
        results = _simulate(*PR, "true", failing=("js-sdk-test",))
        assert results["js-sdk-test"] == "failure" and results[ci_policy.RESULT_JOB] == "success"

    @pytest.mark.parametrize("changes", ["failure", "cancelled"])
    def test_a_failed_classifier_runs_every_job_and_fails_the_policy_result(self, changes):
        # Not skipped: a skipped job would satisfy its required check.
        results = _simulate(*PR, "false", changes=changes)
        assert {job for job, result in results.items() if result == "skipped"} == MAIN_ONLY
        assert {results[job] for job in REQUIRED} == {"success"}
        assert results[ci_policy.RESULT_JOB] == "failure"

    def test_a_run_cancelled_while_classifying_fails_the_policy_result(self):
        # The required jobs never start and report as skipped, which a
        # ruleset requiring them one by one reads as a pass. The policy
        # result is the check that tells this from a deliberate skip.
        results = _simulate(*PR, "true", cancel="classifying")
        assert {results[job] for job in REQUIRED} == {"skipped"}
        assert results[ci_policy.RESULT_JOB] == "failure"

    def test_a_run_cancelled_while_testing_fails_every_required_check(self):
        results = _simulate(*PR, "true", cancel="testing")
        assert {results[job] for job in REQUIRED} == {"cancelled"}
        assert results[ci_policy.RESULT_JOB] == "failure"

    def test_a_push_to_main_builds_and_deploys_as_before(self):
        results = _simulate(*MAIN, "true")
        assert results["security-images"] == "skipped"       # pull requests and manual runs only
        assert {r for job, r in results.items() if job != "security-images"} == {"success"}

    @pytest.mark.parametrize("job", ["backend-test", "docs-diagram-render", ci_policy.CLASSIFIER_JOB])
    def test_a_push_to_main_does_not_build_after_a_failure(self, job):
        kwargs = {"changes": "failure"} if job == ci_policy.CLASSIFIER_JOB else {"failing": (job,)}
        results = _simulate(*MAIN, "true", **kwargs)
        assert results["build-images"] == "skipped" and results["deploy-dev"] == "skipped"

    def test_a_push_to_develop_tests_and_does_not_build(self):
        results = _simulate("push", "refs/heads/develop", "true")
        assert {job for job, r in results.items() if r == "skipped"} == MAIN_ONLY | {"security-images"}
        assert results[ci_policy.RESULT_JOB] == "success"

    def test_a_manual_run_runs_every_job_a_pull_request_runs(self):
        results = _simulate("workflow_dispatch", "refs/heads/some-branch", "true")
        assert {job for job, r in results.items() if r == "skipped"} == MAIN_ONLY
