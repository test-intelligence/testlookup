"""No data is distinct from a measured zero or a calculated estimate."""

import pytest
from pydantic import ValidationError

from app.services.change_request_settings import DraftOptions
from app.services.pr_draft_measures import usage_total


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({}, (None, None)),
        ({"no_calls": 0.0}, (None, None)),
        ({"reported": 0.0}, (0.0, "reported")),
        ({"estimated": 0.5, "reported": 1.0}, (1.5, "estimated")),
        ({"unknown": 0.0, "reported": 1.0}, (None, "unknown")),
        ({None: 0.0}, (None, "unknown")),
        ({"new_kind": 100.0}, (None, "unknown")),
    ],
)
def test_period_cost_requires_known_usage(values, expected):
    assert usage_total(values) == expected


@pytest.mark.parametrize("value", [-1, 101, "50", True, 0.3])
def test_project_acceptance_target_is_a_percentage(value):
    with pytest.raises(ValidationError):
        DraftOptions(acceptance_limit=value)
