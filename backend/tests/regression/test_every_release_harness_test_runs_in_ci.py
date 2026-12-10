"""Every release-harness unit test file runs in CI.

The harness's own tests (``e2e-runner/test_*.py`` and ``upgrade_test.py``) run
in one step of ``.github/workflows/ci.yml``, which passes pytest an explicit
file list. A file left out of that list is collected nowhere:
``test_runner_settle.py`` arrived with the runner's readiness settling and was
never run by CI.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.regression

REPO_ROOT = Path(__file__).resolve().parents[3]
HARNESS = REPO_ROOT / "e2e-runner"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
STEP = "- name: Verify release job and upgrade decision"


def _listed() -> set[str]:
    """The harness files the step's pytest line names."""
    if not CI_WORKFLOW.exists() or not HARNESS.is_dir():
        pytest.skip("ci.yml or e2e-runner not present in this checkout")
    text = CI_WORKFLOW.read_text(encoding="utf-8")
    assert STEP in text, f"ci.yml no longer has the step {STEP!r}"
    # The step's own lines: up to the next step of the same job.
    body = text.split(STEP, 1)[1].split("\n      - ", 1)[0]
    return set(re.findall(r"e2e-runner/[\w.-]+\.py", body))


def _test_files() -> set[str]:
    return {
        f"e2e-runner/{path.name}"
        for path in HARNESS.glob("*.py")
        if path.name.startswith("test_") or path.name.endswith("_test.py")
    }


def test_the_harness_has_test_files_to_check() -> None:
    assert len(_test_files()) >= 12


def test_every_harness_test_file_is_in_the_ci_step() -> None:
    missing = sorted(_test_files() - _listed())
    assert not missing, f"not run by CI's step {STEP!r}: {missing}"


def test_every_listed_file_exists() -> None:
    gone = sorted(path for path in _listed() if not (REPO_ROOT / path).is_file())
    assert not gone, f"ci.yml lists harness files that do not exist: {gone}"
