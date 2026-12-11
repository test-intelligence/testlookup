"""The README keeps a run's recommendation and a release's gate apart.

The README said "Each run or release gets a GO, CONDITIONAL_GO or NO_GO
recommendation", and its feature list and comparison table repeated it as
"per run or release". That is wrong for a release. ``docs/product/behavior.md``
has the two levels:

* a **run** gets a recommendation: ``GO``, ``CONDITIONAL_GO`` or ``NO_GO``;
* a **release** gets a gate verdict: ``GO``, ``NO_GO`` or ``NOT_EVALUATED``.
  The release and phase gates never produce ``CONDITIONAL_GO``.

The in-app guide (``frontend/src/content/guide/releases.md``) says the same:
"A release's gate has no Conditional Go". A reader who plans a release process
around a conditional release verdict is planning around something the product
does not produce, so the front page must not promise it.

This pins the corrected wording, and it reads the behaviour page too: if the
product ever gives a release a conditional verdict, the failure here says to
change both pages together.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.regression

REPO_ROOT = Path(__file__).resolve().parents[3]

#: The old claim, in either order: one sentence that gives "a run or release"
#: the run's three values.
RUN_OR_RELEASE = re.compile(
    r"\b(?:run|build) or (?:a |each )?release\b|\brelease or (?:a |each )?(?:run|build)\b",
    re.IGNORECASE,
)


@pytest.fixture(autouse=True)
def _needs_the_checkout() -> None:
    if not (REPO_ROOT / "README.md").is_file():
        pytest.skip("runs from a full checkout (README.md is not in this image)")


def _lines(relative: str) -> list[str]:
    return (REPO_ROOT / relative).read_text(encoding="utf-8").splitlines()


def test_no_readme_line_gives_a_release_the_runs_three_values() -> None:
    found = [
        f"README.md:{number}: {line.strip()[:140]}"
        for number, line in enumerate(_lines("README.md"), start=1)
        if "CONDITIONAL_GO" in line and RUN_OR_RELEASE.search(line)
    ]
    assert found == []


def test_the_readme_names_both_levels() -> None:
    readme = "\n".join(_lines("README.md"))
    assert "CONDITIONAL_GO" in readme, "the run's recommendation is not described"
    assert "Not evaluated" in readme, "the release gate's third outcome is not described"


def test_the_behaviour_page_still_has_the_two_levels() -> None:
    rows = {
        cells[0]: cells[1]
        for cells in (
            [cell.strip() for cell in line.strip().strip("|").split("|")]
            for line in _lines("docs/product/behavior.md")
            if line.startswith("|")
        )
        if len(cells) >= 2
    }
    release = rows["Release-level decision"]
    run = rows["Run-level recommendation"]
    assert "`NOT_EVALUATED`" in release
    assert "never produce `CONDITIONAL_GO`" in release, (
        "the release gate's outcomes changed: update README.md and this test together"
    )
    assert "`CONDITIONAL_GO`" in run


def test_the_scan_catches_the_old_wording() -> None:
    for old in (
        "Each run or release gets a GO, CONDITIONAL_GO or NO_GO recommendation",
        "a GO / CONDITIONAL_GO / NO_GO recommendation per run or release",
        "Every release or run is given GO, CONDITIONAL_GO or NO_GO",
    ):
        assert RUN_OR_RELEASE.search(old), old
    for fine in (
        "Each run gets a GO, CONDITIONAL_GO or NO_GO recommendation and each release a Go or No-Go gate verdict",
        "A GO / CONDITIONAL_GO / NO_GO recommendation per run and a Go / No-Go gate per release",
    ):
        assert not RUN_OR_RELEASE.search(fine), fine
