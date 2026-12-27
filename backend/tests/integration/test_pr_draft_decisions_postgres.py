"""The HTTP routes, decision locks, review notes, counters and feed share a transaction."""

import asyncio
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.agent_principals import PRINCIPAL_AGENT
from app.models.postgres import (
    GenerationBatch as Batch,
    GenerationChangeEvidence as Evidence,
    ManagedTestCase as Case,
    ProjectActivityEvent as Activity,
    TestCaseRequirementLink as RequirementLink,
    TestCaseReview as Review,
    TestCaseVersion as Version,
)
from app.services import rag_review_service as decisions
from app.models.schemas import ManagedTestCaseUpdate
from app.services.test_management_service import update_managed_test_case
from app.services.test_case_lifecycle_service import transition
from app.services.test_case_lifecycle_service import retire_untouched_pr_draft
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.integration.test_pr_draft_persistence_postgres import (
    disable_score as disable_score,
)
from tests.integration.test_pr_draft_review_postgres import read, reviewed as reviewed

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.parametrize("generating", [2], indirect=True),
]


def post(w, cid, action, **body):
    root = w.path.removesuffix("/preview")
    target = f"{root}/cases/{cid}" if cid else root
    return w.client.post(f"{target}/{action}", json=body)


async def feed(db, cid):
    return list(
        await db.scalars(select(Activity.event_type).filter_by(entity_id=str(cid)))
    )


async def test_rejection_is_a_category_and_optional_note_not_case_content(reviewed):
    w = reviewed
    assert not (await read(w))["can_decide"]
    w.actor = w.lead
    first, second = w.saved.case_ids
    data = await read(w)
    assert data["can_decide"] and len(data["rejection_reasons"]) == 6
    before = {c["id"]: c["description"] for c in data["cases"]}
    for body in [
        {},
        {"reason": "not useful"},
        {"reason": "other", "comment": "x" * 501},
    ]:
        assert (await post(w, first, "reject", **body)).status_code == 422
    assert (
        await post(
            w, first, "reject", reason="too vague", comment="  Missing browser  "
        )
    ).status_code == 204
    assert (await post(w, second, "reject", reason="other")).status_code == 204
    after = await read(w)
    for case in after["cases"]:
        assert case["description"] == before[case["id"]]
        assert case["disposition"] == "rejected" and case["pr_decided_at"]
        assert case["pr_rejection_reason"] == (
            "too vague" if case["id"] == str(first) else "other"
        )
    assert "Missing browser" not in str(after)
    async with w.sessions() as db:
        assert (await db.get(Batch, w.saved.batch_id)).cases_rejected == 2
        for cid, comment in [(first, "Missing browser"), (second, None)]:
            review = await db.scalar(select(Review).filter_by(test_case_id=cid))
            assert review.human_notes == comment
            assert (await feed(db, cid)).count("test_case.rejected") == 1


async def test_bulk_cannot_accept_observation_but_individual_review_can(reviewed):
    w = reviewed
    w.actor = w.lead
    first, code = map(str, w.saved.case_ids)
    cases = {c["id"]: c for c in (await read(w))["cases"]}
    assert cases[first]["bulk_eligible"] and not cases[code]["bulk_eligible"]
    result = await post(
        w, None, "accept", case_ids=[code, first, first], expected_versions={first: 1}
    )
    assert result.status_code == 200, result.text
    assert [c["id"] for c in result.json()] == [first]
    assert (await post(w, None, "accept", case_ids=[code])).json() == []
    async with w.sessions() as db:
        assert (await db.get(Batch, w.saved.batch_id)).cases_accepted == 1
        assert (await db.get(Case, w.saved.case_ids[1])).pr_draft_decision == "pending"
        events = await feed(db, first)
        assert (
            "test_case.draft_accepted" in events and "test_case.approved" not in events
        )
    assert (await post(w, code, "accept", expected_version=1)).status_code == 200
    conflict = await post(w, code, "reject", reason="other")
    assert (
        conflict.status_code == 409
        and conflict.json()["detail"]["disposition"] == "accepted"
    )


async def test_versioned_edit_and_accept_validate_owner_content_and_evidence(reviewed):
    w = reviewed
    w.actor = w.lead
    first, second = w.saved.case_ids
    for extra, status in [
        ({"expected_version": 2}, 409),
        ({"status": "active"}, 422),
        ({"priority": "invalid"}, 422),
        ({"assignee_id": str(uuid4())}, 422),
    ]:
        result = await post(
            w, first, "accept", case_edit={"expected_version": 1, **extra}
        )
        assert result.status_code == status, result.text
    async with w.sessions.begin() as db:
        assert (await db.get(Batch, w.saved.batch_id)).cases_accepted == 0
        row = await db.scalar(select(Evidence).filter_by(case_id=second, scope="case"))
        row.excerpt = "changed after generation"
        db.add(
            RequirementLink(
                project_id=w.pid,
                test_case_id=first,
                requirement_key="QA-12",
                requirement_key_norm="qa-12",
                created_by_id=w.lead.id,
            )
        )
    assert (await post(w, second, "accept")).status_code == 409
    body = dict(
        expected_version=1,
        title="Reviewed intent",
        suite_name="Smoke",
        assignee_id=str(w.tester.id),
        steps=[dict(step_number=1, action="Submit", expected_result="Received")],
        parameters=[dict(name="input", value="secret example", masked=True)],
        tags=["quick"],
        estimated_duration_minutes=4,
        automation_status="automated",
        is_automated=True,
    )
    result = await post(w, first, "accept", case_edit=body)
    assert result.status_code == 200, result.text
    async with w.sessions() as db:
        row = await db.get(Case, first)
        assert (
            row.title == body["title"]
            and row.assignee_id == w.tester.id
            and row.suite_name == "Smoke"
        )
        assert row.version == 2 and row.status == "draft" and row.steps == body["steps"]
        versions = (
            await db.scalars(
                select(Version).filter_by(test_case_id=first).order_by(Version.version)
            )
        ).all()
        assert [v.source for v in versions] == ["ai", "person"]
        assert versions[0].requirement_links == []
        assert versions[1].requirement_links == [
            {
                "requirement_key": "QA-12",
                "requirement_key_norm": "qa-12",
                "requirement_title": None,
                "link_type": "verifies",
            }
        ]
        assert (
            row.pr_decided_at >= row.created_at and row.pr_draft_decision == "accepted"
        )
    assert "secret example" not in str(await read(w))


async def test_two_reviewers_with_preloaded_rows_get_one_durable_result(reviewed):
    w = reviewed
    first, second = w.saved.case_ids
    barrier = asyncio.Barrier(2)

    async def decide(actor, accept):
        try:
            async with w.sessions.begin() as db:
                case = await db.get(Case, first)
                batch = await db.get(Batch, w.saved.batch_id)
                await barrier.wait()
                if accept:
                    await decisions.accept_case(db, batch.id, case.id, None, actor)
                else:
                    await decisions.reject_case(
                        db, batch.id, case.id, "not relevant", actor
                    )
                return case.pr_draft_decision
        except HTTPException as exc:
            assert exc.status_code == 409
            return exc.detail

    answers = await asyncio.gather(decide(w.lead, True), decide(w.admin, False))
    (winner,) = [a for a in answers if isinstance(a, str)]
    (conflict,) = [a for a in answers if isinstance(a, dict)]
    assert conflict["disposition"] == winner
    assert f"already {winner}" in conflict["message"]
    async with w.sessions.begin() as db:
        batch = await db.get(Batch, w.saved.batch_id)
        assert batch.cases_accepted + batch.cases_rejected == 1
        assert not await retire_untouched_pr_draft(db, w.pid, first, closed=False)
        assert await retire_untouched_pr_draft(db, w.pid, second, closed=False)
        events = await feed(db, second)
        assert (
            "test_case.draft_replaced" in events and "test_case.deleted" not in events
        )


async def test_every_decision_refuses_non_humans_and_insufficient_project_role(
    reviewed,
):
    w = reviewed
    cid = w.saved.case_ids[0]
    for field, value in [
        ("is_service_account", True),
        ("is_synthetic", True),
        ("principal_type", PRINCIPAL_AGENT),
        (None, None),
    ]:
        w.actor = w.lead if field else w.limited
        if field:
            previous = getattr(w.actor, field)
            setattr(w.actor, field, value)
        for target, action, body in [
            (cid, "accept", {}),
            (cid, "accept", {"case_edit": {"expected_version": 1, "title": "Changed"}}),
            (cid, "reject", {"reason": "other"}),
            (None, "accept", {"case_ids": []}),
            (None, "accept", {"case_ids": [str(cid)]}),
        ]:
            response = await post(w, target, action, **body)
            assert response.status_code == 403, response.text
        if field:
            async with w.sessions.begin() as db:
                with pytest.raises(HTTPException) as denied:
                    await update_managed_test_case(
                        db,
                        cid,
                        ManagedTestCaseUpdate(
                            title="Other route",
                            expected_version=1,
                        ),
                        w.actor,
                    )
                assert denied.value.status_code == 403
                with pytest.raises(HTTPException) as denied:
                    await transition(db, cid, "request_review", w.actor)
                assert denied.value.status_code == 403
            setattr(w.actor, field, previous)
    async with w.sessions() as db:
        assert (await db.get(Case, cid)).pr_draft_decision == "pending"
