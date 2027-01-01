"""The role the test-case lifecycle reads is the lower of the instance role and the project role.

Before, every check in ``test_case_lifecycle_service`` read the instance role, and the routes'
own minimum in a project is TESTER: an instance QA lead who was a TESTER in a project claimed,
approved, retired and took over reviews there. The same is proved on real rows, through the
routes, in ``integration/test_review_decisions_need_the_project_role_postgres.py``.

Here the membership read is the only thing stubbed (``_project_role``, one row's role or None).
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from app.models.postgres import UserRole
from app.services import test_case_lifecycle_service as lifecycle

REVIEW_REFUSAL = (
    "This needs the QA Engineer role or higher in this project to review test cases. Your role in this project "
    "is lower; ask a project QA lead or an administrator to raise it."
)

P, OTHER = uuid.uuid4(), uuid.uuid4()


def _actor(role):
    return SimpleNamespace(id=uuid.uuid4(), role=role, full_name="A person", username="person")


def _case(status, *, project_id=P, author_id=None, reviewer_id=None):
    return SimpleNamespace(
        title="Pay by card",
        id=uuid.uuid4(), project_id=project_id, status=status, version=3,
        author_id=author_id or uuid.uuid4(), reviewer_id=reviewer_id,
        lifecycle_state_changed_at=None, approved_at=None, approved_by_id=None,
        needs_update_reason=None, deprecation_reason=None, deprecated_at=None, deprecated_by_id=None,
        archived_at=None, archived_by_id=None,
    )


@pytest.fixture(autouse=True)
def _no_requirement_links(monkeypatch):
    """The links a saved version keeps (TM-3 V5) are read from the database; these cases have none."""
    monkeypatch.setattr(lifecycle, "requirement_links_of", AsyncMock(return_value=[]))


@pytest.fixture
def member(monkeypatch):
    """Answer the membership read with one role per project; the stub records each read."""

    def as_member(roles: dict):
        read = AsyncMock(side_effect=lambda _db, _actor_id, project_id: roles.get(project_id))
        monkeypatch.setattr(lifecycle, "_project_role", read)
        return read

    return as_member


@pytest.mark.parametrize(
    ("instance", "in_project", "decides"),
    [
        ("QA_LEAD", "TESTER", "TESTER"),
        ("QA_LEAD", "QA_ENGINEER", "QA_ENGINEER"),
        ("QA_LEAD", "QA_LEAD", "QA_LEAD"),
        ("QA_LEAD", "ADMIN", "QA_LEAD"),
        ("QA_LEAD", "VIEWER", "VIEWER"),
        ("QA_ENGINEER", "QA_LEAD", "QA_ENGINEER"),
        ("QA_ENGINEER", "TESTER", "TESTER"),
        # A job role ranks as a viewer, and a stored role nobody knows is the lowest.
        ("QA_LEAD", "RELEASE_MANAGER", "VIEWER"),
        ("QA_LEAD", "no-such-role", "VIEWER"),
        ("QA_LEAD", UserRole.TESTER, "TESTER"),
        # Not a member: the caller's access guard answers for that; the instance role stays.
        ("QA_LEAD", None, "QA_LEAD"),
    ],
)
def test_the_lower_of_the_two_roles_decides(instance, in_project, decides):
    assert lifecycle._lower_role(instance, in_project) == decides


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["ADMIN", "TESTER", "VIEWER", "RELEASE_MANAGER", UserRole.ADMIN])
async def test_a_role_no_project_role_can_lower_here_is_not_looked_up(member, role):
    read = member({P: "VIEWER"})
    actor = _actor(role)

    decided = await lifecycle.load_acting_role(object(), actor, P)

    assert decided == (role.value if isinstance(role, UserRole) else role)
    read.assert_not_awaited()
    assert lifecycle._role_value(actor, _case("draft")) == decided


@pytest.mark.asyncio
async def test_the_role_is_read_once_for_each_project_and_kept_apart(member):
    read = member({P: "TESTER", OTHER: "QA_LEAD"})
    lead = _actor(UserRole.QA_LEAD)
    here, there, elsewhere = _case("draft"), _case("draft", project_id=OTHER), _case("draft", project_id=uuid.uuid4())

    # Before anything is read the instance role answers (an actor that came through no request).
    assert lifecycle._role_value(lead, here) == "QA_LEAD"
    for _ in range(3):
        assert await lifecycle.load_acting_role(object(), lead, P) == "TESTER"
        assert await lifecycle.load_acting_role(object(), lead, OTHER) == "QA_LEAD"
    assert await lifecycle.load_acting_role(object(), lead, None) == "QA_LEAD"

    assert [call.args[1:] for call in read.await_args_list] == [(lead.id, P), (lead.id, OTHER)]
    assert lifecycle._role_value(lead, here) == "TESTER"
    assert lifecycle._role_value(lead, there) == "QA_LEAD"
    # A project never asked about, and a call that names no case: the instance role.
    assert lifecycle._role_value(lead, elsewhere) == "QA_LEAD"
    assert lifecycle._role_value(lead) == "QA_LEAD"
    # Another person's answer is their own.
    assert lifecycle._role_value(_actor(UserRole.QA_LEAD), here) == "QA_LEAD"


@pytest.mark.asyncio
async def test_what_is_offered_follows_the_role_in_the_project(member, monkeypatch):
    member({P: "TESTER", OTHER: "QA_LEAD"})
    monkeypatch.setattr("app.services.feature_flags.is_enabled", AsyncMock(return_value=True))
    lead = _actor(UserRole.QA_LEAD)
    waiting_here = _case("review_requested")
    waiting_there = _case("review_requested", project_id=OTHER)
    own_here = _case("review_requested", author_id=lead.id)
    draft_here = _case("draft")

    assert await lifecycle.lifecycle_actions_for(object(), waiting_here, lead, review_required=True) == []
    assert set(await lifecycle.lifecycle_actions_for(object(), waiting_there, lead, review_required=True)) == {
        "claim_review", "withdraw_review",
    }
    # Their own request in the project where they are a tester: they may withdraw it, like any
    # author, and may not approve it.
    assert await lifecycle.lifecycle_actions_for(object(), own_here, lead, review_required=True) == [
        "withdraw_review",
    ]
    assert lifecycle.reason_required_actions_for(own_here, lead) == []
    assert await lifecycle.lifecycle_actions_for(object(), draft_here, lead, review_required=True) == [
        "request_review",
    ]
    availability = {row["action"]: row for row in lifecycle.transition_availability_for(draft_here, lead)}
    assert availability["deprecate"] == {
        "action": "deprecate", "allowed": False, "blocked_reason": "Needs the QA Lead role or higher in this project",
        "requires_reason": True,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "action", "kwargs", "code", "detail"),
    [
        ("review_requested", "claim_review", {}, 403, REVIEW_REFUSAL),
        ("review_requested", "withdraw_review", {}, 403, "Only the author or a lead may withdraw this review"),
        ("under_review", "unclaim", {}, 403, "Only the current claimant or a lead may unclaim"),
        ("under_review", "approve", {}, 403, REVIEW_REFUSAL),
        ("draft", "deprecate", {"reason": "obsolete"}, 403, lifecycle.RETIRE_REFUSAL),
        ("deprecated", "archive", {"reason": "kept"}, 403, lifecycle.RETIRE_REFUSAL),
        ("deprecated", "reinstate", {"reason": "needed"}, 403, lifecycle.RETIRE_REFUSAL),
    ],
)
async def test_an_instance_lead_who_is_a_tester_in_the_project_is_refused(
    member, monkeypatch, status, action, kwargs, code, detail,
):
    member({P: "TESTER"})
    lead = _actor(UserRole.QA_LEAD)
    case = _case(status, reviewer_id=uuid.uuid4() if status == "under_review" else None)
    review = SimpleNamespace(reviewer_id=case.reviewer_id, status="in_progress", human_notes=None, reviewed_at=None)
    monkeypatch.setattr(lifecycle, "_lock_case", AsyncMock(return_value=case))
    monkeypatch.setattr(lifecycle, "_open_review", AsyncMock(return_value=review))
    snapshot, audit = Mock(), AsyncMock()
    monkeypatch.setattr(lifecycle, "stage_test_case_snapshot", snapshot)
    monkeypatch.setattr(lifecycle, "audit_event", audit)

    with pytest.raises(HTTPException) as refusal:
        await lifecycle.transition(SimpleNamespace(info={}, add=Mock(), flush=AsyncMock()), case.id, action, lead, **kwargs)

    assert (refusal.value.status_code, refusal.value.detail) == (code, detail)
    assert (case.status, case.version) == (status, 3)
    snapshot.assert_not_called()
    audit.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_instance_lead_who_is_a_tester_in_the_project_cannot_approve_their_own_case(member, monkeypatch):
    member({P: "TESTER", OTHER: "QA_LEAD"})
    lead = _actor(UserRole.QA_LEAD)
    here = _case("review_requested", author_id=lead.id)
    there = _case("review_requested", project_id=OTHER, author_id=lead.id)
    review = SimpleNamespace(reviewer_id=None, status="pending", human_notes=None, reviewed_at=None)
    monkeypatch.setattr(lifecycle, "_open_review", AsyncMock(return_value=review))
    monkeypatch.setattr(lifecycle, "stage_test_case_snapshot", Mock())
    monkeypatch.setattr(lifecycle, "audit_event", AsyncMock())
    # Whether the project requires electronic signatures (TM-4 A5) is read from the database:
    # integration/test_test_signatures_postgres.py.
    monkeypatch.setattr(lifecycle.signatures, "signatures_required", AsyncMock(return_value=False))
    db = SimpleNamespace(info={}, add=Mock(), flush=AsyncMock())

    monkeypatch.setattr(lifecycle, "_lock_case", AsyncMock(return_value=here))
    with pytest.raises(HTTPException) as refusal:
        await lifecycle.transition(db, here.id, "approve", lead, reason="mine")
    assert refusal.value.status_code == 409
    assert refusal.value.detail["allowed_actions"] == ["withdraw_review"]
    assert here.status == "review_requested"

    # In the project where they are a lead, the same person approves their own case with a reason.
    monkeypatch.setattr(lifecycle, "_lock_case", AsyncMock(return_value=there))
    await lifecycle.transition(db, there.id, "approve", lead, reason="Checked against the requirement")
    assert (there.status, review.status, review.reviewer_id) == ("approved", "approved", lead.id)
