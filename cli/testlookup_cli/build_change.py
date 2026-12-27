"""Build a bounded, head-pinned change report without running code from the tree."""

import os
import re
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path
from threading import Timer
from time import monotonic

from testlookup_cli.ci_context import resolve_ci_context
from testlookup_cli.commit_range import (
    _candidate_refs,
    _read_event_payload,
    _safe_ref,
    detect_ci_base_ref,
)

MAX_FILES = 40
MAX_MANIFEST = 3000
MAX_PATCH = 64 * 1024
MAX_BLOB = 128 * 1024
MAX_BYTES = 1024 * 1024

# A job can inherit variables from another runner. Use one provider for
# the target branch, revisions and title as well as the repository and PR.
_CHANGE_ENV_PREFIXES = {
    "github_actions": ("GITHUB_",),
    "gitlab_ci": ("GITLAB_", "CI_"),
    "jenkins": ("JENKINS_", "CHANGE_", "GIT_"),
    "azure_devops": ("TF_", "SYSTEM_"),
    "bitbucket_pipelines": ("BITBUCKET_",),
}


class CannotCollect(Exception):
    """Only constant messages may be printed in CI."""


class TooLarge(Exception):
    pass


def _git(root: Path, deadline: float, limit: int, *args: str) -> bytes:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise CannotCollect("Local Git collection timed out.")
    # Local objects only. Neither remote fetches nor custom filters are needed.
    env = {k: v for k, v in os.environ.items() if not k.startswith("TESTLOOKUP_")}
    env.update(
        GIT_ALLOW_PROTOCOL="",
        GIT_NO_LAZY_FETCH="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_REPLACE_OBJECTS="1",
    )
    with subprocess.Popen(
        ["git", "--no-pager", "--literal-pathspecs", *args],
        cwd=root,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:
        timer = Timer(min(5.0, remaining), proc.kill)
        timer.start()
        try:
            assert proc.stdout is not None
            result = proc.stdout.read(limit + 1)
            if len(result) > limit:
                proc.kill()
                raise TooLarge
            if proc.wait():
                raise CannotCollect(
                    "Git history is unavailable. Fetch both revisions in the build."
                )
            return result
        finally:
            timer.cancel()


def _commit(root: Path, deadline: float, ref: str) -> str:
    for candidate in _candidate_refs(ref):
        try:
            sha = (
                _git(
                    root,
                    deadline,
                    128,
                    "rev-parse",
                    "--verify",
                    "--quiet",
                    "--end-of-options",
                    f"{candidate}^{{commit}}",
                )
                .decode()
                .strip()
            )
        except CannotCollect:
            continue
        if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha):
            return sha
    raise CannotCollect(
        "Git history is unavailable. Fetch both revisions in the build."
    )


def _ignore(path: str, excludes: tuple[str, ...]) -> str | None:
    parts = path.casefold().split("/")
    name = parts[-1]
    if (
        name.startswith(".env")
        or name.endswith((".pem", ".key", ".p12", ".pfx"))
        or name in {"id_rsa", "id_ed25519", ".npmrc", ".netrc"}
        or any(fnmatchcase(path, pattern) for pattern in excludes)
    ):
        return "excluded"
    if name.endswith((".lock", ".lockb", ".lock.json")) or name in {
        "package-lock.json",
        "npm-shrinkwrap.json",
        "pnpm-lock.yaml",
        "go.sum",
        "requirements-lock.txt",
        "requirements-ragas-lock.txt",
        "gradle.lockfile",
    }:
        return "lockfile"
    if (
        set(parts[:-1])
        & {"node_modules", "dist", "generated", "__generated__", "vendor"}
        or name.endswith(
            (".map", ".min.js", ".min.css", ".g.dart", ".pb.go", "_pb2.py")
        )
        or ".generated." in name
    ):
        return "generated"
    return None


def _files(
    root: Path, deadline: float, base: str, head: str, excludes: tuple[str, ...]
) -> tuple[list, int]:
    flags = ("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color")
    raw = _git(
        root,
        deadline,
        4 * MAX_BYTES,
        *flags,
        "--raw",
        "-z",
        "--no-abbrev",
        base,
        head,
        "--",
    )
    entries = iter(raw.rstrip(b"\0").split(b"\0") if raw else ())
    files: list[dict] = []
    unlisted = 0
    remaining = MAX_BYTES
    slots = MAX_FILES
    for header in entries:
        name = next(entries)
        path = name.decode("utf-8", "replace")
        if (
            len(files) >= MAX_MANIFEST
            or not path.isprintable()
            or len(path) > 1024
            or "\\" in path
            or path.encode() != name
        ):
            unlisted += 1
            continue
        old_mode, new_mode, _, oid, status = header.decode("ascii").split()
        item: dict = {"path": path}
        files.append(item)
        reason = _ignore(path, excludes)
        if reason:
            item["omitted"] = reason
            continue
        if any(
            mode not in {"000000", "100644", "100755"}
            for mode in (old_mode[1:], new_mode)
        ):
            item["omitted"] = "unavailable"
            continue
        if not slots or not remaining or monotonic() >= deadline:
            item["omitted"] = "limit"
            continue
        slots -= 1
        try:
            content = (
                b""
                if status == "D"
                else _git(
                    root, deadline, min(MAX_BLOB, remaining), "cat-file", "blob", oid
                )
            )
            if b"\0" in content:
                item["omitted"] = "binary"
                continue
            patch = _git(
                root,
                deadline,
                MAX_PATCH + 8192,
                *flags,
                "--unified=3",
                base,
                head,
                "--",
                path,
            )
            start = patch.find(b"\n@@ ")
            if start < 0:
                item["omitted"] = (
                    "binary" if b"Binary files " in patch else "unavailable"
                )
                continue
            patch = patch[start + 1 :]
            size = len(content) + len(patch)
            if size > remaining or len(patch) > MAX_PATCH:
                raise TooLarge
            item.update(
                patch=patch.decode(),
                content=None if status == "D" else content.decode(),
            )
            remaining -= size
        except TooLarge:
            item["omitted"] = "limit"
        except CannotCollect:
            item["omitted"] = "unavailable"
        except UnicodeDecodeError:
            item["omitted"] = "binary"
    return files, unlisted


def collect(
    root: Path,
    *,
    repository: str | None,
    number: int | None,
    base: str | None,
    head: str | None,
    title: str | None,
    excludes: tuple[str, ...],
) -> dict:
    info = resolve_ci_context({"ci_repo": repository, "pr_number": number})
    prefixes = _CHANGE_ENV_PREFIXES.get(info.get("ci_provider", ""), ())
    env = {k: v for k, v in os.environ.items() if k.startswith(prefixes)}
    pr = {}
    if info.get("ci_provider") == "github_actions":
        pr = _read_event_payload(env.get("GITHUB_EVENT_PATH")).get("pull_request") or {}
    number = info.get("pr_number") or pr.get("number")
    if not info.get("ci_repo") or not number:
        raise CannotCollect("Specify --repo and --pr or use a pull request build.")
    target = (
        env.get("GITHUB_BASE_REF")
        or env.get("CI_MERGE_REQUEST_TARGET_BRANCH_NAME")
        or env.get("CHANGE_TARGET")
        or env.get("BITBUCKET_PR_DESTINATION_BRANCH")
        or env.get("SYSTEM_PULLREQUEST_TARGETBRANCH")
    )
    base_ref = _safe_ref(base or detect_ci_base_ref(env) or target)
    head_ref = _safe_ref(
        head
        or (pr.get("head") or {}).get("sha")
        or env.get("CI_MERGE_REQUEST_SOURCE_BRANCH_SHA")
        or env.get("SYSTEM_PULLREQUEST_SOURCECOMMITID")
        or env.get("BITBUCKET_COMMIT")
        or "HEAD"
    )
    if not base_ref or not head_ref:
        raise CannotCollect("Specify --base and --head for the revisions under review.")
    deadline = monotonic() + 20
    first = _commit(root, deadline, base_ref)
    last = _commit(root, deadline, head_ref)
    root = Path(
        os.fsdecode(
            _git(root, deadline, 8192, "rev-parse", "--show-toplevel").removesuffix(
                b"\n"
            )
        )
    )
    ancestor = _git(root, deadline, 128, "merge-base", first, last).decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", ancestor):
        raise CannotCollect("No common ancestor is available.")
    files, unlisted = _files(root, deadline, ancestor, last, excludes)
    return {
        "repository": info["ci_repo"],
        "number": number,
        "title": (
            title
            or pr.get("title")
            or env.get("CI_MERGE_REQUEST_TITLE")
            or env.get("CHANGE_TITLE")
            or f"Pull request #{number}"
        )[:512],
        "base_branch": target or base_ref,
        "base_sha": ancestor,
        "head_sha": last,
        "files": files,
        "unlisted_files": unlisted,
    }
