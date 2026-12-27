"""Suppress only exact content. Similarity is a hint, never an approval."""

from itertools import combinations
from uuid import uuid4

import pytest

from app.models.postgres import ManagedTestCase as Case
from app.services.duplicate_detection_service import (
    compare_generated_case,
    compute_dup_fingerprint,
)
from tests.pr_draft_benchmark import samples


def proposed(**overrides):
    return Case(
        **{
            "id": uuid4(),
            "title": "Check the cart total",
            "objective": "Show the cart total",
            "steps": [{"action": "Pay now", "expected_result": "Cart total appears"}],
            "preconditions": "Signed in",
            "test_data": "-1",
            "expected_result": "Balance >= 0",
            "test_type": "functional",
            "status": "draft",
        }
        | overrides
    )


def test_copy_with_spacing_differences_is_exact_even_when_cached_hash_is_stale():
    assert (
        compare_generated_case(
            proposed(),
            proposed(title=" Check  the CART total ", dup_fingerprint="wrong"),
        )
        == 1
    )


@pytest.mark.parametrize(
    "different",
    [
        {"test_data": "1"},
        {"preconditions": "Signed out"},
        {"expected_result": "Balance > 0"},
        {"test_type": "integration"},
        {"title": "Check the cart total?"},
    ],
)
def test_fingerprint_alone_is_not_exact(different):
    a, b = proposed(), proposed(**different)
    assert compute_dup_fingerprint(a) == compute_dup_fingerprint(b)
    score = compare_generated_case(a, b)
    assert score is not None and 0 < score < 1


def test_characters_outside_ascii_must_not_collapse_to_one_case():
    a, b = proposed(title="合計金額"), proposed(title="送料表示")
    assert compute_dup_fingerprint(a) == compute_dup_fingerprint(b)
    assert compare_generated_case(a, b) is None
    assert compare_generated_case(a, proposed(title="合計金額")) == 1


def test_whitespace_inside_a_literal_is_significant():
    score = compare_generated_case(proposed(test_data="x  y"), proposed(test_data="x y"))
    assert score is not None and score < 1


def test_same_steps_but_unrelated_title_does_not_suggest_a_match():
    assert (
        compare_generated_case(
            proposed(), proposed(title="Authorize subscription renewal")
        )
        is None
    )


def test_similarity_is_optional_but_never_suppresses_a_case():
    assert (
        compare_generated_case(
            proposed(), proposed(test_data="0"), score_similarity=False
        )
        is None
    )
    assert compare_generated_case(proposed(), proposed(), score_similarity=False) == 1


def test_duplicate_threshold_on_controlled_variants_of_the_historical_benchmark():
    """An offline comparison fixture only. No model or tester labels."""

    def historical(row, prefix=""):
        return Case(
            id=uuid4(),
            title=prefix + row["input"]["title"],
            test_type="functional",
            objective=row["check"],
            steps=[{"action": row["check"]}],
        )

    rows = samples()
    assert len(rows) == 30
    for row in rows:
        assert compare_generated_case(historical(row), historical(row)) == 1
        close = compare_generated_case(historical(row), historical(row, "Verify "))
        assert close is not None and close < 1
    for a, b in combinations(rows, 2):
        assert compare_generated_case(historical(a), historical(b)) is None
