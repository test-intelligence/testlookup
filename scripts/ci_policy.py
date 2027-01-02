#!/usr/bin/env python3
"""Which CI jobs a change needs, and whether the ones that ran satisfy that.

``.github/workflows/ci.yml`` used to skip a documentation-only pull request
with ``paths-ignore``. A workflow skipped that way reports nothing, so the
checks the ``main`` ruleset requires stayed "expected" forever and the pull
request could not merge. The workflow now starts for every pull request and
decides inside the run, with the two commands below.

``classify``
    Reads the paths a pull request changes and writes two outputs:
    ``full=true`` when the product and security jobs must run, ``full=false``
    when every changed path is documentation or a QA record, and ``scope``
    naming which. Anything it cannot judge is ``full=true``: an unreadable
    rule list, an empty diff, a checkout that is not a pull request merge
    commit, a path no rule names.

``verdict``
    Reads the results of the classifier and of the required jobs (the
    ``needs`` context of the calling job) and exits 0 only when they satisfy
    the classification. A failed, cancelled or absent job fails it, and so
    does a required job that was skipped while the change needed it.

Which paths are documentation or QA records is not restated here. It is the
``paths-ignore`` list that already decides whether a push to ``main`` starts
the workflow, read from ci.yml. For a pull request the list comes from the
BASE revision, so a pull request cannot widen the rule that judges it.

Standard library only: the classifier runs before any dependency is installed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parent.parent
WORKFLOW = ".github/workflows/ci.yml"

# What kind of change each ignored pattern stands for. A pattern ci.yml lists
# that has no entry here is NOT honoured: the paths it matches get every job,
# so adding a pattern is a decision made in both places and never by accident.
SCOPES = {
    "qa/**": "qa",
    "CHANGELOG.md": "docs",
    "*.md": "docs",
}

CLASSIFIER_JOB = "changes"
RESULT_JOB = "ci-result"

# The jobs the ``main`` ruleset requires from this workflow, by job id, with
# the check name the ruleset knows each by. scripts/test_ci_policy.py holds
# ci.yml to this table: a renamed job would leave its required check
# "expected" on every pull request.
REQUIRED_JOBS = {
    "quality-gate": "Quality Gates — Cross-cutting invariants",
    "backend-test": "Backend — Test & Lint",
    "postgres-integration": "Backend — PostgreSQL/Mongo integration and rollback",
    "frontend-test": "Frontend — Test & Lint",
    "security-deps": "Security — Dependency scan (Trivy fs)",
}

# The visual matrix contributes one combined result to the policy. Its
# individual shard names are not standalone ruleset checks.
POLICY_CHECKS = {
    **REQUIRED_JOBS,
    "visual-regression": "Frontend — Chart visual regression (all shards)",
    "e2e-regression": "Frontend — Exploratory defect regressions",
    "backend-running-server": "Backend — API tests on a running server",
}

# The job-level condition ci.yml puts on every job that classification may
# skip. ``!cancelled()`` replaces the implicit ``success()``, so the job still
# runs when the classifier FAILED (its output is then empty, which is not
# 'false'): a broken classifier costs a full run, never a skipped one.
GATE = "!cancelled() && needs.changes.outputs.full != 'false'"

_SHOWN = 20  # paths listed in a summary before "and N more"


# ── the rule list ────────────────────────────────────────────────────────────

def paths_ignore_lists(workflow_text: str) -> list[list[str]]:
    """Every ``paths-ignore`` list in a workflow file's text.

    Parsed by hand so nothing beyond the standard library is needed.
    """
    lines = workflow_text.splitlines()
    lists: list[list[str]] = []
    i = 0
    while i < len(lines):
        if lines[i].strip() == "paths-ignore:":
            items: list[str] = []
            i += 1
            while i < len(lines):
                m = re.match(r"^\s+-\s+['\"]?([^'\"#]+?)['\"]?\s*(#.*)?$", lines[i])
                if not m:
                    break
                items.append(m.group(1).strip())
                i += 1
            if items:
                lists.append(items)
            continue
        i += 1
    return lists


def github_glob(pattern: str) -> re.Pattern[str]:
    """GitHub Actions path-filter semantics, NOT fnmatch's.

    In a workflow filter ``*`` stops at ``/`` and only ``**`` crosses it, so
    ``'*.md'`` matches README.md at the root and not
    architecture/DATABASE_SCHEMA.md. ``fnmatch`` lets ``*`` cross ``/``, which
    would skip the jobs for nested markdown that CI tests.
    """
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


# ── classification ───────────────────────────────────────────────────────────

@dataclass
class Classification:
    scope: str                      # docs-only | qa-only | docs-and-qa-only | full
    full: bool                      # must the product and security jobs run?
    reason: str
    changed: list[str] = field(default_factory=list)
    outside: list[str] = field(default_factory=list)   # paths no rule names


def _full(reason: str, changed: Optional[list[str]] = None,
          outside: Optional[list[str]] = None) -> Classification:
    return Classification("full", True, reason, changed or [], outside or [])


def _path_scope(path: str, rule_sets: list[list[str]]) -> Optional[str]:
    """The scope of one path, or None when some rule list does not ignore it.

    Every list has to ignore the path: a workflow with one list per event runs
    for the path when any one of them lets it through.
    """
    scope: Optional[str] = None
    for rules in rule_sets:
        hit = next(
            (SCOPES[p] for p in rules if p in SCOPES and github_glob(p).match(path)),
            None,
        )
        if hit is None:
            return None
        scope = scope or hit
    return scope


def classify_paths(changed: list[str], rule_sets: list[list[str]]) -> Classification:
    """Classify a list of changed paths against the ignore lists."""
    changed = sorted({p for p in changed if p})
    if not rule_sets:
        return _full("the path rules could not be read", changed)
    if not changed:
        return _full("no changed path to judge")
    scopes: set[str] = set()
    outside: list[str] = []
    for path in changed:
        scope = _path_scope(path, rule_sets)
        if scope is None:
            outside.append(path)
        else:
            scopes.add(scope)
    if outside:
        return _full(
            f"{len(outside)} of {len(changed)} changed path(s) are outside "
            "documentation and QA records",
            changed, outside,
        )
    name = {
        frozenset({"docs"}): "docs-only",
        frozenset({"qa"}): "qa-only",
    }.get(frozenset(scopes), "docs-and-qa-only")
    return Classification(
        name, False,
        f"all {len(changed)} changed path(s) are documentation or QA records",
        changed,
    )


def _git(repo: Path, *args: str) -> tuple[int, str]:
    """Run git, returning ``(exit code, stdout)``. stderr is kept apart: a
    warning merged into a ``--name-only`` listing would read as a path."""
    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(repo),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", check=False,
        )
    except OSError:
        return 1, ""
    return proc.returncode, proc.stdout or ""


def changed_paths(repo: Path, base: str, head: str) -> Optional[list[str]]:
    """Every path that differs between two revisions, or None if git cannot say.

    ``--no-renames``: a rename is reported as the path removed AND the path
    added. With rename detection only the new name is listed, and moving
    ``backend/app/x.py`` to ``x.md`` would look like a documentation change.
    """
    code, out = _git(repo, "diff", "--no-renames", "--name-only", "-z", base, head)
    if code != 0:
        return None
    return [p for p in out.split("\0") if p]


def classify_merge_commit(repo: Path, rev: str = "HEAD") -> Classification:
    """Classify a pull request from its merge commit.

    ``actions/checkout`` checks out ``refs/pull/N/merge`` for a pull request:
    a merge commit whose first parent is the base branch and whose diff from
    that parent is what the pull request would change there. The rules are
    read from that first parent.
    """
    code, out = _git(repo, "rev-list", "--parents", "-n", "1", rev)
    parents = out.split()[1:] if code == 0 else []
    if len(parents) != 2:
        return _full(f"{rev} is not a pull request merge commit")
    base = parents[0]
    code, rules_text = _git(repo, "show", f"{base}:{WORKFLOW}")
    if code != 0:
        return _full(f"{WORKFLOW} could not be read from the base revision")
    changed = changed_paths(repo, base, rev)
    if changed is None:
        return _full("the changed paths could not be listed")
    return classify_paths(changed, paths_ignore_lists(rules_text))


def classify_event(event: str, repo: Path, merge_commit: str = "HEAD") -> Classification:
    """Classify one workflow run. Only a pull request can be less than full:
    a push that reaches the workflow already passed ``paths-ignore``, and a
    manual run asks for everything."""
    if event != "pull_request":
        return _full(f"a {event or 'non-pull-request'} run executes every job")
    return classify_merge_commit(repo, merge_commit)


# ── verdict ──────────────────────────────────────────────────────────────────

def verdict(needs: object) -> tuple[bool, list[tuple[str, str, str]]]:
    """Do the job results satisfy the classification?

    ``needs`` is the ``needs`` context of the result job: ``{job id: {"result":
    ..., "outputs": {...}}}``. Returns ``(ok, rows)`` with one ``(job, result,
    finding)`` row per job; an empty finding means the job is in order.
    """
    rows: list[tuple[str, str, str]] = []
    if not isinstance(needs, dict):
        return False, [(CLASSIFIER_JOB, "absent", "the job results could not be read")]

    def entry(job: str) -> tuple[str, dict]:
        value = needs.get(job)
        if not isinstance(value, dict):
            return "absent", {}
        outputs = value.get("outputs")
        return str(value.get("result") or "absent"), outputs if isinstance(outputs, dict) else {}

    result, outputs = entry(CLASSIFIER_JOB)
    full = outputs.get("full")
    if result != "success":
        rows.append((CLASSIFIER_JOB, result, "the change was not classified"))
        full = "true"            # judge the rest as a change that needs every job
    elif full not in ("true", "false"):
        rows.append((CLASSIFIER_JOB, result, "the classifier reported no decision"))
        full = "true"
    else:
        rows.append((CLASSIFIER_JOB, result, ""))

    allowed = ("success",) if full == "true" else ("success", "skipped")
    jobs = list(POLICY_CHECKS) + sorted(
        j for j in needs if j != CLASSIFIER_JOB and j not in POLICY_CHECKS
    )
    for job in jobs:
        result, _ = entry(job)
        if result in allowed:
            finding = ""
        elif result == "absent":
            finding = "required, and missing from the results"
        elif result == "skipped":
            finding = "skipped although the change needs it"
        else:
            finding = f"{result}, and the change needs it to succeed"
        rows.append((job, result, finding))
    return all(not finding for _, _, finding in rows), rows


# ── output ───────────────────────────────────────────────────────────────────

def _show(path: str) -> str:
    """A path made safe to print: a file may be named like a workflow command
    or contain a line break, and this text reaches the job log and summary."""
    return "".join(c if c.isprintable() and c not in "`|" else "?" for c in path)


def _append(path: Optional[str], text: str) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)


def _listing(paths: list[str]) -> list[str]:
    lines = [f"  - {_show(p)}" for p in paths[:_SHOWN]]
    if len(paths) > _SHOWN:
        lines.append(f"  - and {len(paths) - _SHOWN} more")
    return lines


def _cmd_classify(args: argparse.Namespace) -> int:
    try:
        result = classify_event(args.event, Path(args.repo), args.merge_commit)
    except Exception as exc:  # noqa: BLE001 - anything unexpected means "run everything"
        result = _full(f"the classifier failed ({type(exc).__name__})")
    decision = "run every job" if result.full else "skip the product and security jobs"
    print(f"scope: {result.scope}")
    print(f"decision: {decision}")
    print(f"reason: {result.reason}")
    listed = result.outside or result.changed
    if listed:
        print("paths outside documentation and QA records:" if result.outside
              else "changed paths:")
        print("\n".join(_listing(listed)))
    _append(args.github_output, f"scope={result.scope}\nfull={'true' if result.full else 'false'}\n")
    summary = [
        "### Change classification", "",
        f"**Scope:** `{result.scope}`  ",
        f"**Decision:** {decision}  ",
        f"**Reason:** {result.reason}", "",
    ]
    if listed:
        summary += ["Paths outside documentation and QA records:" if result.outside
                    else "Changed paths:", ""]
        summary += [f"- `{_show(p)}`" for p in listed[:_SHOWN]]
        if len(listed) > _SHOWN:
            summary.append(f"- and {len(listed) - _SHOWN} more")
        summary.append("")
    _append(args.summary, "\n".join(summary) + "\n")
    return 0


def _cmd_verdict(args: argparse.Namespace) -> int:
    raw = os.environ.get(args.needs_env, "")
    try:
        needs: object = json.loads(raw)
    except ValueError:
        needs = None
    ok, rows = verdict(needs)
    outputs = needs.get(CLASSIFIER_JOB, {}).get("outputs", {}) if (
        isinstance(needs, dict) and isinstance(needs.get(CLASSIFIER_JOB), dict)) else {}
    scope = outputs.get("scope") if isinstance(outputs, dict) else None
    scope = scope if scope in ("docs-only", "qa-only", "docs-and-qa-only", "full") else "unknown"
    print(f"scope: {scope}")
    for job, result, finding in rows:
        print(f"  {'ok  ' if not finding else 'FAIL'} {job}: {result}"
              + (f" ({finding})" if finding else ""))
    print("policy result: " + ("pass" if ok else "FAIL"))
    summary = [
        "### CI policy result", "",
        f"**Scope:** `{scope}`  ",
        f"**Result:** {'pass' if ok else 'fail'}", "",
        "| Job | Check | Result | Finding |", "| --- | --- | --- | --- |",
    ]
    for job, result, finding in rows:
        name = POLICY_CHECKS.get(job, "CI — Change classification" if job == CLASSIFIER_JOB else "")
        summary.append(f"| `{_show(job)}` | {name} | {_show(result)} | {finding or 'in order'} |")
    _append(args.summary, "\n".join(summary) + "\n")
    return 0 if ok else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    classify = sub.add_parser("classify", help="decide which jobs a change needs")
    classify.add_argument("--event", required=True, help="github.event_name")
    classify.add_argument("--merge-commit", default="HEAD",
                          help="the pull request merge commit (default: HEAD)")
    classify.add_argument("--repo", default=str(REPO), help="the checkout to read")
    classify.add_argument("--github-output", help="file to append scope= and full= to")
    classify.add_argument("--summary", help="file to append a Markdown summary to")
    classify.set_defaults(run=_cmd_classify)

    result = sub.add_parser("verdict", help="check the job results against the classification")
    result.add_argument("--needs-env", default="NEEDS",
                        help="environment variable holding toJSON(needs) (default: NEEDS)")
    result.add_argument("--summary", help="file to append a Markdown summary to")
    result.set_defaults(run=_cmd_verdict)

    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
