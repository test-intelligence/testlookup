"""The one scale of every 0 to 100 health score (issue 992).

A health score is "higher is better" and has three bands with the same two edges on
every page: under 33 is the low band, 33 to 65 the middle, 66 and up the good one. The
web app draws them from ``frontend/src/components/charts/scoreScale.ts``
(``HEALTH_SCORE_BANDS`` and ``HEALTH_BAND_NAMES``); a score the SERVER puts in a band
(Test management's library health) reads its edges and its words from here, and
``tests/test_score_scale_frontend_parity.py`` fails when the two files disagree.

Nothing here changes how a score is computed.
"""
from __future__ import annotations

#: Where the middle band and the good band start. Left to right on the scale.
HEALTH_SCORE_BAND_EDGES: tuple[int, int] = (33, 66)

#: The three bands' names, left to right on the scale: the low band first.
HEALTH_SCORE_BAND_NAMES: tuple[str, str, str] = ("Blocked", "At risk", "Healthy")


def health_band_name(score: float) -> str:
    """The name of the band a health score is in: "Healthy" from 66, "At risk" from 33, else "Blocked"."""
    middle_from, good_from = HEALTH_SCORE_BAND_EDGES
    low, middle, good = HEALTH_SCORE_BAND_NAMES
    return good if score >= good_from else middle if score >= middle_from else low
