"""Build historical PR input from immutable Git objects in a full checkout."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterator

from app.services.change_source import (
    Change,
    ChangedFile,
    FetchedChange,
    ignored_source_path,
)
from app.services.github_change_source import (
    _LIST_LIMIT,
    _MAX_CONTENT,
    _MAX_FILES,
    _MAX_PATCH,
    _MAX_TOTAL,
    excluded_path,
)
from app.services.pr_draft_context import DraftContext, build_context
from tests.pr_draft_benchmark import ROOT, inputs, samples

REPOSITORY = "test-intelligence/testlookup"


def _git(*args: str) -> bytes:
    return subprocess.check_output(
        ["git", "--no-replace-objects", "--literal-pathspecs", *args],
        cwd=ROOT,
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"},
        timeout=45,
    )


def historical_input(
    number: int, data: dict, exclusions: tuple[str, ...]
) -> FetchedChange:
    """Read merge-base to PR head. Never check out or execute historical code."""
    base, head = data["base"], data["head"]
    if not all(re.fullmatch("[a-f0-9]{40}", commit) for commit in (base, head)):
        raise ValueError("Invalid benchmark commit")
    change = Change(
        provider="github",
        repository=REPOSITORY,
        number=number,
        state="open",
        title=data["title"],
        head_sha=head,
        base_sha=base,
        base_branch="main",
        url=f"https://github.com/{REPOSITORY}/pull/{number}",
        is_fork=False,
    )
    start = _git("merge-base", base, head).decode("ascii").strip()
    diff = ("diff", "--no-ext-diff", "--no-textconv", "--find-renames", "--no-color")
    names = iter(
        _git(*diff, "--name-status", "-z", start, head, "--").decode().split("\0")[:-1]
    )
    paths = []
    for status in names:
        previous = next(names) if status.startswith(("R", "C")) else None
        paths.append((next(names), previous))
    files: list[ChangedFile] = []
    slots, remaining = _MAX_FILES, _MAX_TOTAL
    for path, previous in paths[:_LIST_LIMIT]:
        sides = (previous, path) if previous else (path,)
        ignored = ignored_source_path(path) or (
            ignored_source_path(previous) if previous else None
        )
        if any(excluded_path(side, exclusions) for side in sides):
            files.append(ChangedFile(path=path, omitted="excluded"))
            continue
        if ignored or not slots or not remaining:
            files.append(ChangedFile(path=path, omitted=ignored or "limit"))
            continue
        patch = _git(*diff, "--unified=3", start, head, "--", *sides)
        if len(patch) > min(_MAX_PATCH, remaining):
            files.append(ChangedFile(path=path, omitted="limit"))
            continue
        if b"\n@@ " not in patch:
            reason = "binary" if b"Binary files " in patch else "unavailable"
            files.append(ChangedFile(path=path, omitted=reason))
            continue
        remaining -= len(patch)
        slots -= 1
        content = None
        entry = _git("ls-tree", "-z", head, "--", path)
        if entry.startswith((b"100644 blob ", b"100755 blob ")):
            oid = entry.split(b"\t", 1)[0].split()[-1].decode("ascii")
            size = int(_git("cat-file", "-s", oid))
            if size <= min(remaining, _MAX_CONTENT):
                content = _git("cat-file", "blob", oid).decode(
                    "utf-8", errors="replace"
                )
                remaining -= size
        files.append(
            ChangedFile(
                path=path, patch=patch.decode(errors="replace"), content=content
            )
        )
    return FetchedChange(
        change=change,
        description=data["description"],
        files=tuple(files),
        unlisted_files=len(paths) - len(files),
    )


def contexts(
    byte_budget: int, exclusions: tuple[str, ...] = ()
) -> Iterator[tuple[int, DraftContext]]:
    """Only explicitly selected historical fields may influence the prompt."""
    for row in samples():
        number = row["pr"]
        data = inputs(row)
        fetched = historical_input(number, data, exclusions)
        yield number, build_context(fetched, byte_budget=byte_budget)
