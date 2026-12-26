"""Reporting thresholds are descriptive and per measure."""

import pytest

from app.services.pr_draft_trust import MIN_SAMPLE, rate


@pytest.mark.parametrize("n", [0, 1, MIN_SAMPLE - 1])
def test_small_samples_never_have_a_rate(n):
    row = rate(n, n)
    assert row.percent is None
    assert row.count == row.total == row.samples == n


def test_faults_in_a_single_revision_cannot_supply_an_entire_sample():
    assert rate(24, 30, 1).percent is None
    assert rate(24, 30, MIN_SAMPLE).percent == 80
    assert rate(0, MIN_SAMPLE).percent == 0
    assert rate(2, 15).percent == 13.3
