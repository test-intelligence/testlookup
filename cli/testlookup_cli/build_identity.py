"""Build number, branch and commit for an upload that did not name them (issue 987).

``upload`` used to need ``--build`` every time and sent a branch and a commit
only when they were typed, although the CI system already says all three.
Each value is looked for in this order, and the first that has it wins:

1. the option or its ``TESTLOOKUP_*`` variable (the caller passes these in);
2. the CI system's own variables (:func:`from_ci`). The CI system is the one
   ``ci_context.detect_ci_context`` finds, so provider, repository, pull
   request, build, branch and commit all come from one decision;
3. local git (:func:`from_git`): the branch checked out, the commit at HEAD,
   and the short commit id as the build number.

Nothing here raises: a value that cannot be found is left out, and the caller
reports what is still missing.
"""
from __future__ import annotations

import json
import os
from typing import Any, Mapping, Optional

from testlookup_cli import commit_range
from testlookup_cli.ci_context import detect_ci_context

#: The source named for a value read from the checkout.
GIT = "git"
#: How many characters of the commit id make the build number outside CI.
SHORT_COMMIT = 8
#: The server's column sizes: a longer value is cut, never refused.
_CAPS = {"build": 100, "branch": 255, "commit": 64}

#: Per CI system: the variables that hold each value, the first that is set wins.
#: On a pull or merge request the branch is the source branch and, where the CI
#: system gives it, the commit is the source commit, not a temporary merge commit.
_VARIABLES: dict[str, dict[str, tuple[str, ...]]] = {
    "github_actions": {
        "build": ("GITHUB_RUN_NUMBER",),
        "branch": ("GITHUB_HEAD_REF",),          # set on pull requests only; else see _github
        "commit": ("GITHUB_SHA",),
    },
    "gitlab_ci": {
        "build": ("CI_PIPELINE_IID", "CI_PIPELINE_ID"),
        "branch": ("CI_MERGE_REQUEST_SOURCE_BRANCH_NAME", "CI_COMMIT_BRANCH"),
        "commit": ("CI_COMMIT_SHA",),
    },
    "jenkins": {
        "build": ("BUILD_NUMBER",),
        "branch": ("CHANGE_BRANCH", "BRANCH_NAME", "GIT_BRANCH"),
        "commit": ("GIT_COMMIT",),
    },
    "azure_devops": {
        "build": ("BUILD_BUILDNUMBER",),
        "branch": ("SYSTEM_PULLREQUEST_SOURCEBRANCH", "BUILD_SOURCEBRANCH"),
        "commit": ("SYSTEM_PULLREQUEST_SOURCECOMMITID", "BUILD_SOURCEVERSION"),
    },
    "circleci": {
        "build": ("CIRCLE_BUILD_NUM",),
        "branch": ("CIRCLE_BRANCH",),
        "commit": ("CIRCLE_SHA1",),
    },
    "bitbucket_pipelines": {
        "build": ("BITBUCKET_BUILD_NUMBER",),
        "branch": ("BITBUCKET_BRANCH",),
        "commit": ("BITBUCKET_COMMIT",),
    },
}


def _branch_name(ref: str) -> Optional[str]:
    """``refs/heads/feature/x`` or ``origin/feature/x`` as ``feature/x``; a tag or a pull ref is no branch."""
    for prefix in ("refs/heads/", "origin/"):
        if ref.startswith(prefix):
            return ref[len(prefix):] or None
    return None if ref.startswith("refs/") else ref


def _read_json(path: Optional[str]) -> dict[str, Any]:
    """A CI event payload as a dict; ``{}`` for anything that cannot be read."""
    if not path:
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _github(get, found: dict[str, tuple[str, str]]) -> None:
    """What GitHub Actions says outside its plain variables.

    A push has no ``GITHUB_HEAD_REF``: the branch is ``GITHUB_REF`` unless the
    ref is a tag. On a pull request ``GITHUB_SHA`` is a merge commit nobody
    pushed; the event payload names the head commit.
    """
    if "branch" not in found and get("GITHUB_REF_TYPE") != "tag":
        for variable in ("GITHUB_REF", "GITHUB_REF_NAME"):
            name = _branch_name(get(variable) or "")
            if name:
                found["branch"] = (name, variable)
                break
    if get("GITHUB_EVENT_NAME") in ("pull_request", "pull_request_target"):
        head = (_read_json(get("GITHUB_EVENT_PATH")).get("pull_request") or {}).get("head")
        sha = head.get("sha") if isinstance(head, dict) else None
        if isinstance(sha, str) and sha.strip():
            found["commit"] = (sha.strip(), "GITHUB_EVENT_PATH")


def from_ci(env: Optional[Mapping[str, str]] = None) -> dict[str, tuple[str, str]]:
    """Build number, branch and commit from the CI system's own variables.

    Returns ``{"build" | "branch" | "commit": (value, variable name)}`` with
    only the values found; the variable is named so a message can say where a
    value came from. Outside CI the result is empty.
    """
    e: Mapping[str, str] = os.environ if env is None else env

    def get(key: str) -> Optional[str]:
        value = e.get(key)
        value = str(value).strip() if value is not None else ""
        return value or None

    provider = detect_ci_context(e).get("ci_provider")
    variables = _VARIABLES.get(str(provider))
    if variables is None:
        return {}
    found: dict[str, tuple[str, str]] = {}
    for field, names in variables.items():
        for name in names:
            value = get(name)
            if value:
                found[field] = (value, name)
                break
    if provider == "github_actions":
        _github(get, found)
    if provider == "gitlab_ci" and "branch" not in found and not get("CI_COMMIT_TAG") and get("CI_COMMIT_REF_NAME"):
        found["branch"] = (get("CI_COMMIT_REF_NAME"), "CI_COMMIT_REF_NAME")
    if "branch" in found:
        name = _branch_name(found["branch"][0])
        if name:
            found["branch"] = (name, found["branch"][1])
        else:
            del found["branch"]
    return {field: (value[: _CAPS[field]], source) for field, (value, source) in found.items()}


def from_git(repo_path: Optional[str] = None) -> dict[str, tuple[str, str]]:
    """Branch, commit and a build number from the local checkout; ``{}`` outside one."""
    commit = commit_range._git(["rev-parse", "HEAD"], repo_path=repo_path)
    if not commit:
        return {}
    found = {"commit": (commit, GIT), "build": (commit[:SHORT_COMMIT], GIT)}
    branch = commit_range._git(["rev-parse", "--abbrev-ref", "HEAD"], repo_path=repo_path)
    if branch and branch != "HEAD":  # "HEAD" is a detached checkout: no branch to name
        found["branch"] = (branch, GIT)
    return found


def detect(
    wanted: tuple[str, ...] = ("build", "branch", "commit"),
    *,
    env: Optional[Mapping[str, str]] = None,
    use_git: bool = True,
    repo_path: Optional[str] = None,
) -> dict[str, tuple[str, str]]:
    """``{field: (value, where it came from)}`` for the ``wanted`` fields that could be found.

    Git is asked only when the CI variables left one of them out, so an upload
    that names everything, or runs in CI, starts no process. ``use_git`` is
    False when the caller was told to leave local git alone (``--no-commit-range``).
    """
    if not wanted:
        return {}
    found = {field: value for field, value in from_ci(env).items() if field in wanted}
    if use_git and any(field not in found for field in wanted):
        for field, value in from_git(repo_path).items():
            if field in wanted:
                found.setdefault(field, value)
    return found


def describe(found: Mapping[str, tuple[str, str]]) -> str:
    """``build 512 (GITHUB_RUN_NUMBER), branch main (GITHUB_REF)``, for the note an upload prints."""
    return ", ".join(
        f"{field} {found[field][0]} ({found[field][1]})" for field in ("build", "branch", "commit") if field in found
    )
