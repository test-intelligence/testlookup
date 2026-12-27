"""Job-only authors must remain harmless when called directly without a router."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.core.agent_principals import is_draft_author, load_agent_scope
from app.services import case_generation, rag_review_service as review
from app.services import test_management_service as management
from app.services import pr_draft_author as authors
from app.services.test_case_lifecycle_service import LifecycleAction, transition

pytestmark = pytest.mark.asyncio


@pytest.fixture
def author():
    return SimpleNamespace(
        id=uuid4(),
        role="AGENT",
        principal_type="agent",
        pr_draft_project_id=uuid4(),
        sponsor_user_id=uuid4(),
    )


async def test_no_implicit_api_permissions_even_with_a_sponsor(author):
    assert is_draft_author(author)
    assert not is_draft_author(
        SimpleNamespace(principal_type="agent", full_name=authors.NAME)
    )
    scope = await load_agent_scope(None, author, author.pr_draft_project_id)
    assert not scope.read and not scope.write and scope.project_id is None


@pytest.mark.parametrize("action", list(LifecycleAction))
async def test_lifecycle_is_never_a_job_permission(author, action):
    with pytest.raises(HTTPException) as exc:
        await transition(None, uuid4(), action, author, review_required=False)
    assert exc.value.status_code == 403


@pytest.mark.parametrize(
    "operation",
    [
        lambda a: review.accept_case(None, uuid4(), uuid4(), None, a),
        lambda a: review.bulk_accept(None, uuid4(), [uuid4()], a),
        lambda a: review.reject_case(None, uuid4(), uuid4(), "irrelevant", a),
        lambda a: management.create_managed_test_case(None, None, a),
        lambda a: management.update_managed_test_case(None, uuid4(), None, a),
        lambda a: management.add_test_case_comment(None, uuid4(), None, a),
    ],
)
async def test_refuses_manual_writes_and_review_before_loading_rows(author, operation):
    with pytest.raises(HTTPException) as exc:
        await operation(author)
    assert exc.value.status_code == 403


@pytest.mark.parametrize(
    "field",
    ["author_id", "project_id", "status", "assignee_id", "approved_by_id", "version"],
)
async def test_model_cannot_supply_privileged_fields(author, field):
    with pytest.raises(case_generation.AICasesNotBuilt):
        await case_generation.stage_generated_case(
            None, None, author, {"title": "x", field: "active"}
        )


async def test_labels_match_both_project_and_author(author):
    other = SimpleNamespace(
        id=uuid4(), ai_generated=True, author_id=author.id, project_id=uuid4()
    )
    row = SimpleNamespace(
        id=uuid4(),
        ai_generated=True,
        author_id=author.id,
        project_id=author.pr_draft_project_id,
    )
    db = SimpleNamespace(
        execute=AsyncMock(
            return_value=[(author.id, row.project_id, " Alex ", "login", None)]
        )
    )
    assert await authors.author_labels(db, [row, other]) == {
        row.id: "TestLookup draft tests · Sponsored by Alex"
    }
    db.execute.assert_awaited_once()
