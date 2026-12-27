"""Shared test path and text patch policy for Fixer and generated files."""

from __future__ import annotations

import posixpath
import re
from typing import Optional

_DIFF_TARGET_RE = re.compile(r"^\+\+\+ (?:b/)?(.+?)\s*$", re.MULTILINE)
_DIFF_SOURCE_RE = re.compile(r"^--- (?:a/)?(.+?)\s*$", re.MULTILINE)


def diff_touched_paths(patch: str) -> list[str]:
    """Every repo-relative path a unified diff adds/modifies/deletes."""
    paths: set[str] = set()
    for m in _DIFF_TARGET_RE.finditer(patch or ""):
        p = m.group(1).strip()
        if p and p != "/dev/null":
            paths.add(p)
    for m in _DIFF_SOURCE_RE.finditer(patch or ""):
        p = m.group(1).strip()
        if p and p != "/dev/null":
            paths.add(p)
    return sorted(paths)


def _glob_to_regex(pattern: str) -> str:
    i, n, out = 0, len(pattern), ""
    while i < n:
        c = pattern[i]
        if c == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                if i + 2 < n and pattern[i + 2] == "/":
                    out += "(?:.*/)?"
                    i += 3
                    continue
                out += ".*"
                i += 2
                continue
            out += "[^/]*"
            i += 1
            continue
        if c == "?":
            out += "[^/]"
            i += 1
            continue
        out += re.escape(c)
        i += 1
    return "^" + out + "$"


def glob_match(path: str, pattern: str) -> bool:
    return re.match(_glob_to_regex(pattern), path) is not None


def unsafe_diff_path(path: str) -> Optional[str]:
    """Why a diff path is refused whatever the test globs say, or None when it
    is a plain repo-relative path.

    The globs are matched against the header TEXT, so the text must already be
    the path it names: ``tests/../.github/workflows/ci.yml`` matches
    ``tests/**`` as text but names a file outside ``tests/``. Refused: an
    absolute path, a ``.`` or ``..`` segment, a backslash, anything that is
    not its own ``posixpath.normpath`` (doubled or trailing slashes), and
    anything under ``.github/`` (workflow and repository automation files are
    never test code, even when a glob such as ``**/*.test.*`` matches them).
    """
    if not path:
        return "empty path"
    if "\\" in path:
        return "contains a backslash"
    if '"' in path or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in path):
        # git ends a header path at a tab and un-escapes a quoted one, so the
        # text the globs would match is not the file git would write.
        return "contains a quote or a control character"
    if path.startswith("/"):
        return "absolute path"
    segments = path.split("/")
    if "." in segments or ".." in segments:
        return "has a '.' or '..' segment"
    if posixpath.normpath(path) != path:
        return "not a normalised path"
    if segments[0].lower() == ".github":
        return "under .github/"
    return None


#: Extended-header lines ``git apply`` acts on without any ``---``/``+++`` line:
#: a rename or copy moves a file, a mode line can turn one into a symlink, and
#: a binary section writes arbitrary bytes. None of them is a text change to a
#: test file, and :func:`diff_touched_paths` cannot see the paths they name.
_HEADER_ONLY_PREFIXES = (
    "rename from ",
    "rename to ",
    "copy from ",
    "copy to ",
    "similarity index ",
    "dissimilarity index ",
    "old mode ",
    "new mode ",
    "GIT binary patch",
    "Binary files ",
)
#: The only file modes a new or deleted test file may carry (never 120000, a symlink).
_PLAIN_FILE_MODES = frozenset({"100644", "100755"})
_GIT_HEADER_RE = re.compile(r"^diff --git a/(\S+) b/(\S+)$")


def unsupported_patch_constructs(patch: str) -> list[str]:
    """What in ``patch`` the sandbox's ``git apply`` would act on but the
    test-glob check and the pull-request writer would not see. Empty when the
    patch is plain text hunks only.

    The check, the sandbox and the pull request must agree on what a patch
    changes. They read it three ways (``---``/``+++`` lines; real ``git
    apply``; a per-file hunk applier), so anything only one of them honours is
    refused here rather than interpreted: rename / copy / mode-change / binary
    sections, a ``diff --git`` header whose two paths differ, are quoted, or
    are not followed by that file's own ``---``/``+++`` pair.
    """
    problems: list[str] = []
    open_header: Optional[str] = (
        None  # a ``diff --git`` path still waiting for its ``+++`` line
    )
    sources: set[str] = set()

    def _close() -> None:
        if open_header is not None:
            problems.append(f"section without a text change: {open_header[:200]}")

    for line in (patch or "").splitlines():
        if line.startswith("diff --git"):
            _close()
            sources = set()
            m = _GIT_HEADER_RE.match(line)
            if m is None or m.group(1) != m.group(2):
                problems.append(f"unsupported diff header: {line[:200]}")
                open_header = None
            else:
                open_header = m.group(1)
            continue
        if line.startswith(_HEADER_ONLY_PREFIXES):
            problems.append(
                f"unsupported section ({line.split(' ', 2)[0].lower()}): {line[:200]}"
            )
            continue
        if line.startswith(("new file mode ", "deleted file mode ")):
            if line.rsplit(" ", 1)[-1] not in _PLAIN_FILE_MODES:
                problems.append(f"unsupported file mode: {line[:200]}")
            continue
        if open_header is None:
            continue
        if line.startswith("--- "):
            name = line[4:].strip()
            sources.add(name[2:] if name.startswith("a/") else name)
        elif line.startswith("+++ "):
            name = line[4:].strip()
            target = name[2:] if name.startswith("b/") else name
            if {target, *sources} - {open_header, "/dev/null"}:
                problems.append(f"header and file lines disagree: {open_header[:200]}")
            open_header = None
    _close()
    return problems


def patch_touches_only_test_globs(
    patch: str,
    test_globs: list[str],
) -> tuple[bool, list[str]]:
    """Return ``(all_test_code, offending_paths)``. A patch that touches ANY
    path not matching a test glob — or that touches nothing — is rejected.
    So is any path :func:`unsafe_diff_path` refuses, before the globs are
    consulted, and any patch :func:`unsupported_patch_constructs` flags (the
    offending entries then describe the construct, not a path)."""
    unsupported = unsupported_patch_constructs(patch)
    if unsupported:
        return False, unsupported
    paths = diff_touched_paths(patch)
    if not paths:
        return False, []
    offending = [
        p
        for p in paths
        if unsafe_diff_path(p) is not None
        or not any(glob_match(p, g) for g in (test_globs or []))
    ]
    return (not offending), offending
