"""Three-valued PR release decisions and explicit opt-in."""

import pytest
from fastapi import HTTPException

from app.models.schemas import PolicyDocument
from app.routers.release_gate_policies import _validate_policy_document
from app.services.pr_release_evidence import Review, enabled


@pytest.mark.parametrize(
    "decision, approved, outcome, bug, expected",
    [
        ("pending", False, None, False, "NO_GO"),
        ("accepted", False, "PASSED", False, "NO_GO"),
        ("accepted", True, "FAILED", False, "NO_GO"),
        ("accepted", True, "BROKEN", False, "NO_GO"),
        ("accepted", True, "PASSED", True, "NO_GO"),
        ("rejected", False, None, False, "NOT_EVALUATED"),
        ("accepted", True, None, False, "NOT_EVALUATED"),
        ("accepted", True, "SKIPPED", False, "NOT_EVALUATED"),
        ("accepted", True, "PASSED", False, "GO"),
    ],
)
def test_review_evidence(decision, approved, outcome, bug, expected):
    review = Review("change", 7, "f" * 40)
    review.decided(decision, approved, outcome, bug)
    assert review.verdict() == expected
    if expected != "GO":
        review.decided("accepted", True, "PASSED", False)
        if decision != "rejected":
            assert review.verdict() == expected


def test_gate_rule_is_project_only():
    config = dict(id="1", name="Review PR tests", type="pr_draft_review")
    doc = PolicyDocument.model_validate({"rules": [config]})
    _validate_policy_document(doc)
    assert enabled(doc.model_dump())
    assert not enabled({})
    assert not enabled({"rules": [dict(config, enabled=False)]})
    with pytest.raises(HTTPException) as refused:
        _validate_policy_document(doc, system=True)
    assert refused.value.status_code == 422
    doc.rules[0].params["skip_missing"] = True
    with pytest.raises(HTTPException):
        _validate_policy_document(doc)
