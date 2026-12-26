"""Reproduce the PR sample and export only the fields a model may see."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

FIXTURE = Path(__file__).parent / "fixtures" / "pr_drafts" / "v1.json"
ROOT = Path(__file__).resolve().parents[2]


def samples() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["samples"]


def inputs(row: dict) -> dict:
    """Use a positive list. Do not expose fix commits, regression labels or scoring keys."""
    change = row["input"]
    return {key: change[key] for key in ("base", "head", "title", "description")}


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, errors="replace").strip()


def changes_line(diff: str, line: int) -> bool:
    """Only deletions and replacements cover an old line in a zero-context diff."""
    for start, count in re.findall(r"^@@ -(\d+)(?:,(\d+))? \+", diff, flags=re.MULTILINE):
        if int(start) <= line < int(start) + int(count or 1):
            return True
    return False


def verify(row: dict) -> None:
    """Check provenance against full Git history, without fetching or changing a checkout."""
    merge = row["merge"]
    change = inputs(row)
    number = row["pr"]
    parents, subject = git("show", "-s", "--format=%P%n%s", merge).splitlines()
    if parents.split() != [change["base"], change["head"]] or not subject.startswith(
        f"Merge pull request #{number} from test-intelligence/"
    ):
        raise ValueError(f"Wrong merge or parents for PR {number}")
    if row["kind"] in {"documentation", "large"}:
        paths = git("diff", "--name-only", change["base"], merge).splitlines()
        if row["kind"] == "documentation" and not all(p.endswith(".md") for p in paths):
            raise ValueError(f"PR {number} includes non-documentation files")
        if row["kind"] == "large" and len(paths) <= 100:
            raise ValueError(f"PR {number} is too small for the large sample")
    regression = row.get("regression")
    if not regression:
        return
    fix, path, line = regression["fix"], regression["path"], regression["line_before_fix"]
    before = fix + "^"
    git("merge-base", "--is-ancestor", merge, before)
    origin = git("blame", "--porcelain", f"-L{line},{line}", before, "--", path).split()[0]
    incoming = git("rev-list", change["base"] + ".." + merge).splitlines()
    if origin not in incoming or not changes_line(git("diff", "-U0", before, fix, "--", path), line):
        raise ValueError(f"PR {number} does not introduce the selected line changed by its fix")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", action="store_true", help="Print generation inputs as JSON Lines")
    options = parser.parse_args()
    rows = samples()
    for sample in rows:
        if options.inputs:
            print(json.dumps(inputs(sample), ensure_ascii=False))
        else:
            verify(sample)
    if not options.inputs:
        print(f"Verified {len(rows)} merges and {sum('regression' in s for s in rows)} regression links.")
