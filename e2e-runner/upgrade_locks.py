"""Hold an earlier build's manifest to the image names its own revision locked.

The upgrade proof (TL-DEPLOY-001) installs the build before the candidate and
upgrades it. ``release_manifest.validate_manifest`` holds a manifest to the
bundled service image names this checkout locks. A bundled image is bumped by
changing its name there, so the first candidate after a bump has an earlier
build whose manifest still carries the old name. Checked against today's names
that manifest was refused, and the proof ended BLOCKED for every such candidate.

An earlier build is now checked against the names main locked at the revision
that built it. Those names are read from Git, never run, and only for a
revision the candidate descends from. When they cannot be established the
manifest is held to today's names, as before. Nothing here widens what a
candidate may contain: the candidate is always held to today's names, and the
proof starts its data services from its own pinned images, not from a manifest.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/release"))
from release_manifest import SCHEMA_VERSION, ManifestError, locked_source_names, validate_manifest  # noqa: E402

LOCK_FILE = "scripts/release/release_manifest.py"
_SHA = re.compile(r"[0-9a-f]{40}")


def _git(*arguments):
    """A Git command's output, or ``None`` when Git or the revision is not there."""
    try:
        done = subprocess.run(["git", *arguments], cwd=ROOT, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def names_locked_at(previous_sha, candidate_sha):
    """The image names main locked at ``previous_sha``, or ``None``.

    ``None`` when the revision is not a strict ancestor of the candidate in
    this checkout, or when its names cannot be read. A revision the candidate
    does not descend from could say anything, so it is never asked.
    """
    if not (isinstance(previous_sha, str) and isinstance(candidate_sha, str)):
        return None
    if not (_SHA.fullmatch(previous_sha) and _SHA.fullmatch(candidate_sha)) or previous_sha == candidate_sha:
        return None
    if _git("merge-base", "--is-ancestor", previous_sha, candidate_sha) is None:
        return None
    shown = _git("show", f"{previous_sha}:{LOCK_FILE}")
    if shown is None:
        return None
    try:
        return locked_source_names(shown.decode("utf-8"))
    except (ManifestError, UnicodeError):
        return None


def validate_previous(manifest, candidate_sha, *, expected_source_sha=None):
    """``validate_manifest`` for the build before the candidate.

    A manifest of the complete image set is held to the names its own revision
    locked when those can be established, otherwise to today's. Every other
    rule of ``validate_manifest`` applies unchanged.
    """
    names = None
    if isinstance(manifest, Mapping) and manifest.get("schema_version") == SCHEMA_VERSION:
        names = names_locked_at(manifest.get("source_sha"), candidate_sha)
    return validate_manifest(manifest, expected_source_sha=expected_source_sha, source_names=names)
