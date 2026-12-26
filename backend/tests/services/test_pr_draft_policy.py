"""PR review overrides project opt-out only on marked cases."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services import test_case_lifecycle_service as rules


def actions(decision, status="draft", *, edited=False):
    user = SimpleNamespace(
        id=uuid4(),
        role="QA_LEAD",
        is_active=True,
        is_service_account=False,
        is_synthetic=False,
    )
    case = SimpleNamespace(
        project_id=uuid4(),
        author_id=uuid4(),
        reviewer_id=None,
        status=status,
        pr_draft_decision=decision,
        edited_since_approval_version=5 if edited else None,
    )
    return {
        row["action"]: row
        for row in rules.transition_availability_for(case, user, review_required=False)
    }


@pytest.mark.parametrize("decision", ["pending", "rejected", "accepted"])
def test_review_is_enforced_even_if_the_project_allows_activation(decision):
    for status in ("draft", "needs_update"):
        moves = actions(decision, status)
        assert not moves["activate"]["allowed"] and moves["activate"]["blocked_reason"]
        assert actions(None, status)["activate"]["allowed"]
    assert actions(decision)["request_review"]["allowed"] == (decision == "accepted")


def test_an_edited_approval_cannot_be_activated():
    assert actions("accepted", "approved")["activate"]["allowed"]
    assert not actions("accepted", "approved", edited=True)["activate"]["allowed"]
    assert actions("accepted", "approved", edited=True)["request_review"]["allowed"]
    assert actions(None, "approved", edited=True)["activate"]["allowed"]
