from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services import pr_draft_decisions as rules


@pytest.mark.parametrize(
    "reason",
    [
        "not relevant",
        "wrong expected result",
        "already covered",
        "too vague",
        "not testable",
        "other",
    ],
)
def test_set_reason_is_canonical(reason):
    assert rules.rejection_reason(" " + reason.upper() + " ") == reason


@pytest.mark.parametrize("value", [None, "", "  ", "not important", "other: my notes"])
def test_comment_is_never_a_category(value):
    with pytest.raises(HTTPException) as error:
        rules.rejection_reason(value)
    assert error.value.status_code == 422


@pytest.mark.parametrize(
    "metadata",
    [None, {}, {"label": "Describes current behaviour"}, {"label": "unknown"}],
)
def test_only_explicit_intent_is_bulk_eligible(metadata):
    cid = uuid4()
    cases = {str(cid): metadata}
    batch = SimpleNamespace(generation_config={"cases": cases})
    assert not rules.bulk_eligible(batch, cid)
    cases[str(cid)] = {"label": None}
    assert rules.bulk_eligible(batch, cid)
    assert not rules.bulk_eligible(batch, uuid4())
