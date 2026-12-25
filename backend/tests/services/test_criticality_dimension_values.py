"""The seven release-risk dimensions, pinned by value.

The existing tests check bounds and directions, so changing the denominator
(analysed failures) or a weight went unnoticed. Inputs are 0-100 scores and
percentages, as the pipeline sends them. Expected values are worked by hand.
"""
import pytest

from app.models.postgres import FailureCategory
from app.services.criticality_service import compute_dimension_scores

INFRA, BUG = FailureCategory.INFRASTRUCTURE, FailureCategory.PRODUCT_BUG


def _analysis(category, confidence, flaky=False):
    return {"failure_category": category, "confidence_score": confidence, "is_flaky": flaky}


def _scores(**over):
    args = dict(
        analyses={
            "a": _analysis(BUG, 90), "b": _analysis(INFRA, 70),
            "c": _analysis("UNKNOWN", 40, flaky=True), "d": _analysis("UNKNOWN", 60),
        },
        anomalies=[{"severity": "HIGH"}, {"severity": "LOW"}],
        pass_rate=60.0, is_regression=False, regression_tests=["a"],
        failure_clusters=[{"size": 4}, {"size": 3}, {}], open_defects=0,
    )
    return compute_dimension_scores(**{**args, **over})


def test_each_dimension_is_a_share_of_the_analysed_failures():
    assert _scores() == {
        "user_impact": 20.0,          # 1 of 4 is a product bug x 80
        "env_sensitivity": 25.0,      # 1 of 4 is infrastructure x 60, one HIGH anomaly x 10
        "reproducibility": 30.0,      # 3 of 4 not flaky x 40% failing
        "regression_likely": 15.0,    # one new regression x 15
        "hist_recurrence": 60.0,      # 3 of 4 are not new x 80
        "blast_radius": 36.0,         # one cluster above 3 tests x 20, 40% failing x 40
        "diagnosis_conf": 35.0,       # 100 - mean confidence 65
    }


def test_a_flaky_product_bug_weighs_less_than_a_steady_one():
    steady = _scores(analyses={"a": _analysis(BUG, 90)})["user_impact"]
    flaky = _scores(analyses={"a": _analysis(BUG, 90, flaky=True)})["user_impact"]
    assert steady == 80.0 and 0 < flaky < steady


def test_a_regression_adds_fifty_and_the_scale_stops_at_a_hundred():
    assert _scores(is_regression=True)["regression_likely"] == 65.0
    assert _scores(regression_tests=[str(i) for i in range(7)])["regression_likely"] == 100.0


@pytest.mark.parametrize("dimension,expected", [("user_impact", 0.0), ("hist_recurrence", 0.0), ("diagnosis_conf", 100.0)])
def test_nothing_analysed_is_uncertain_not_safe(dimension, expected):
    assert _scores(analyses={}, regression_tests=[])[dimension] == expected
