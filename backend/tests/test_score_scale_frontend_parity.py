"""Issue 992: the server's health-score bands are the web app's.

``frontend/src/components/charts/scoreScale.ts`` holds the ONE scale every page draws a
health score on (``HEALTH_SCORE_BANDS``: higher is better, edges 33 and 66;
``HEALTH_BAND_NAMES``: the three bands' names, left to right). Test management's library
health is banded on the SERVER (``test_library_vocab.HEALTH_TAGS`` /
``HEALTH_TAG_THRESHOLDS``, mirrored from ``core.score_scale``), and it used its own edges
(85 / 70): the same 80 was "Needs attention" there and "Healthy" on every other page.

Read as TEXT (no Node in the backend suite), like the other frontend-parity pins.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core import score_scale
from app.core import test_library_vocab as vocab

SCALE = Path(__file__).resolve().parents[2] / "frontend" / "src" / "components" / "charts" / "scoreScale.ts"


def _source() -> str:
    if not SCALE.exists():
        pytest.fail(f"{SCALE} is missing: the parity this test pins has nothing to read")
    return SCALE.read_text(encoding="utf-8")


def _frontend_health_bands() -> tuple[str, tuple[int, ...]]:
    match = re.search(
        r"export const HEALTH_SCORE_BANDS\b[^=]*=\s*\{\s*direction:\s*'([a-z-]+)',\s*thresholds:\s*\[([^\]]*)\]\s*\}",
        _source(),
    )
    assert match, "HEALTH_SCORE_BANDS is not declared as `{ direction: '…', thresholds: […] }` in scoreScale.ts"
    return match.group(1), tuple(int(n) for n in re.findall(r"\d+", match.group(2)))


def _frontend_band_names() -> tuple[str, ...]:
    match = re.search(r"export const HEALTH_BAND_NAMES\b[^=]*=\s*\[([^\]]*)\]", _source())
    assert match, "HEALTH_BAND_NAMES is not declared as an array literal in scoreScale.ts"
    return tuple(re.findall(r"'([^']*)'", match.group(1)))


def test_the_edges_are_the_frontends_and_higher_is_better():
    direction, thresholds = _frontend_health_bands()
    assert direction == "higher-is-better"
    assert thresholds == score_scale.HEALTH_SCORE_BAND_EDGES == (33, 66)


def test_the_band_names_are_the_frontends():
    assert _frontend_band_names() == score_scale.HEALTH_SCORE_BAND_NAMES


def test_library_health_tags_follow_the_scale():
    """Best band first on the server, left to right on the page: the same three, in reverse."""
    direction, thresholds = _frontend_health_bands()
    assert direction == "higher-is-better"
    assert vocab.HEALTH_TAG_THRESHOLDS == tuple(reversed(thresholds))
    assert vocab.HEALTH_TAGS == tuple(reversed(_frontend_band_names()))


@pytest.mark.parametrize("score", range(0, 101))
def test_every_score_gets_the_band_the_page_would_draw(score):
    """The page's rule (`scoreBandName`): the high name from the upper edge, the middle from the lower, else the low."""
    _, (lower, upper) = _frontend_health_bands()
    low, middle, high = _frontend_band_names()
    expected = high if score >= upper else middle if score >= lower else low
    assert score_scale.health_band_name(score) == expected

    from app.services.test_library_health_service import health_score

    assert health_score([{"key": "a", "weight": 1.0, "measured": True, "value": float(score)}]) == (score, expected)
