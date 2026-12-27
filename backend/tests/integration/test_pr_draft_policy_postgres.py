"""Enforce PR acceptance and review across APIs, coverage, imports and plan versions."""

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.deps import get_db
from app.models.postgres import (
    ManagedTestCase as Case,
    Release,
    TestCaseRequirementLink as Requirement,
    TestPlan as Plan,
    TestPlanItem as Item,
    TestPlanRunItem as RunItem,
    TestPlanRunResult as RunResult,
)
from app.models.schemas import ManagedTestCaseUpdate, TestCaseBulkRequest as Bulk
from app.routers.test_management_cases import router
from app.routers.test_management_plan_runs import router as run_router
from app.services import feature_flags, rag_review_service as decisions
from app.services.release_gate_service import evaluate_release
from app.services.requirement_traceability_service import requirement_summary
from app.services.test_case_editing_service import apply_bulk_action
from app.services.test_case_import_service import import_cases
from app.services.test_case_lifecycle_service import transition
from app.services.test_management_service import (
    record_test_plan_execution,
    update_managed_test_case,
)
from app.services.test_plan_run_service import start_runs

from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.integration.test_pr_draft_persistence_postgres import (
    disable_score as disable_score,
)
from tests.integration.test_pr_draft_review_postgres import reviewed as reviewed

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.parametrize("generating", [2], indirect=True),
]


async def approve(w, db, cid):
    for action, actor in [
        ("request_review", w.tester),
        ("claim_review", w.lead),
        ("approve", w.lead),
    ]:
        await transition(db, cid, action, actor, review_required=False)


async def test_direct_api_and_bulk_cannot_bypass_acceptance_or_human_review(
    reviewed, monkeypatch
):
    w = reviewed
    monkeypatch.setattr(feature_flags, "is_enabled", AsyncMock(return_value=True))

    # The lifecycle route commits and reads the new status in a second transaction.
    async def request_db():
        async with w.sessions(autoflush=False) as db:
            yield db

    w.app.dependency_overrides[get_db] = request_db
    w.app.include_router(router)
    cid, other = w.saved.case_ids
    root = f"/cases/{cid}"
    r = await w.client.get(root)
    assert r.status_code == 200, r.text[:220]
    detail = r.json()
    assert (
        detail["review_required"] and "Accept this draft" in detail["pr_review_reason"]
    )
    for move in ("request_review", "activate"):
        assert move not in detail["allowed_actions"]
        r = await w.client.post(
            f"{root}/transition", json={"action": move, "expected_version": 1}
        )
        assert r.status_code == 409, r.text[:220]
    async with w.sessions.begin() as db:
        await decisions.accept_case(db, w.saved.batch_id, cid, None, w.lead)
        ordinary = Case(
            project_id=w.pid,
            title="Human case",
            author_id=w.lead.id,
            status="draft",
            ai_generated=False,
        )
        db.add(ordinary)
        await db.flush()
        results = await apply_bulk_action(
            db,
            Bulk(
                project_id=w.pid,
                case_ids=[cid, other, ordinary.id],
                action="transition",
                transition="activate",
            ),
            w.tester,
            review_required=False,
        )
        assert results.changed == 1 and results.skipped == 2
        assert ordinary.status == "active"
    detail = (await w.client.get(root)).json()
    assert (
        "request_review" in detail["allowed_actions"]
        and "activate" not in detail["allowed_actions"]
    )
    assert "human approval" in detail["pr_review_reason"]
    assert (
        await w.client.post(
            f"{root}/transition",
            json={"action": "activate", "expected_version": detail["version"]},
        )
    ).status_code == 409
    async with w.sessions.begin() as db:
        await approve(w, db, cid)
    approved = (await w.client.get(root)).json()
    assert "activate" in approved["allowed_actions"]
    activated = await w.client.post(
        f"{root}/transition",
        json={"action": "activate", "expected_version": approved["version"]},
    )
    assert activated.status_code == 200 and activated.json()["status"] == "active", (
        activated.text[:250]
    )


async def test_import_preserves_pr_marker_and_cannot_set_active(reviewed):
    w = reviewed
    cid = w.saved.case_ids[0]
    async with w.sessions.begin() as db:
        result = await import_cases(
            db,
            project_id=w.pid,
            actor=w.lead,
            file_name="updated.csv",
            content=f"ID,Version,Title,Status\n{cid},1,Edited in a file,active\n".encode(),
            dry_run=False,
            mode="upsert",
        )
        assert result["summary"]["updated"] == 1, result["rows"]
    async with w.sessions.begin() as db:
        case = await db.get(Case, cid)
        assert (
            case.status == "draft"
            and case.pr_draft_decision == "pending"
            and case.title == "Edited in a file"
        )
        with pytest.raises(HTTPException) as denied:
            await transition(db, cid, "activate", w.tester, review_required=False)
        assert denied.value.status_code == 409


async def test_plan_run_checks_the_frozen_pr_version_even_after_repinning(
    reviewed, monkeypatch
):
    w = reviewed
    cid = w.saved.case_ids[0]
    monkeypatch.setattr(feature_flags, "is_enabled", AsyncMock(return_value=True))

    async def request_db():
        async with w.sessions(autoflush=False) as db:
            yield db

    w.app.dependency_overrides[get_db] = request_db
    w.app.include_router(run_router)

    async def freeze(db):
        [run] = await start_runs(db, plan.id, w.lead)
        return (await db.scalars(select(RunItem).filter_by(run_id=run.id))).one()

    async def record(item):
        return await w.client.post(
            f"/plan-runs/{item.run_id}/items/{item.id}/results",
            json={"status": "passed"},
        )

    async with w.sessions.begin() as db:
        plan = Plan(project_id=w.pid, name="PR review")
        db.add(plan)
        await db.flush()
        pin = Item(plan_id=plan.id, test_case_id=cid, pinned_case_version=1)
        db.add(pin)
        await db.flush()
        first = await freeze(db)

    assert (await record(first)).status_code == 409
    async with w.sessions.begin() as db:
        case = await decisions.accept_case(db, w.saved.batch_id, cid, None, w.lead)
        await approve(w, db, cid)
        saved = await db.get(Item, pin.id)
        saved.pinned_case_version = case.version
        await db.flush()
        second = await freeze(db)

    assert first.case_version == 1 < second.case_version == case.version
    refused = await record(first)
    assert (
        refused.status_code == 409 and "Review this pull request case" in refused.text
    )
    accepted = await record(second)
    assert accepted.status_code == 201, accepted.text[:250]
    async with w.sessions() as db:
        assert (await db.get(RunItem, first.id)).result_count == 0
        (result,) = (
            await db.scalars(
                select(RunResult).where(
                    RunResult.run_item_id.in_([first.id, second.id])
                )
            )
        ).all()
        assert result.run_item_id == second.id and result.case_version == case.version


async def test_only_reviewed_versions_count_and_approval_does_not_create_release_evidence(
    reviewed,
):
    w = reviewed
    cid = w.saved.case_ids[0]
    async with w.sessions.begin() as db:
        release = Release(project_id=w.pid, name="PR test")
        plan = Plan(project_id=w.pid, name="Smoke")
        db.add_all([release, plan])
        await db.flush()
        item = Item(plan_id=plan.id, test_case_id=cid, pinned_case_version=1)
        db.add_all(
            [
                item,
                Requirement(
                    project_id=w.pid,
                    test_case_id=cid,
                    requirement_key="REQ-1",
                    requirement_key_norm="req-1",
                ),
            ]
        )
        await db.flush()
        baseline = await evaluate_release(db, release.id, record=False)
        assert not baseline["scorecard"]["measured"]

        async def verify_excluded():
            assert not (await requirement_summary(db, project_id=w.pid))["verified"]
            with pytest.raises(HTTPException) as denied:
                await record_test_plan_execution(
                    db, plan.id, item.id, "passed", None, None, w.tester
                )
            assert (
                denied.value.status_code == 409 and item.execution_status == "not_run"
            )
            later = await evaluate_release(db, release.id, record=False)
            assert (
                later["verdict"] == baseline["verdict"]
                and later["scorecard"] == baseline["scorecard"]
            )

        await verify_excluded()
        case = await decisions.accept_case(db, w.saved.batch_id, cid, None, w.lead)
        await verify_excluded()
        await approve(w, db, cid)
        assert (await requirement_summary(db, project_id=w.pid))["verified"] == 1
        # Even once approved, version 1 was never reviewed.
        with pytest.raises(HTTPException) as denied:
            await record_test_plan_execution(
                db, plan.id, item.id, "passed", None, None, w.tester
            )
        assert denied.value.status_code == 409
        item.pinned_case_version = case.version
        await db.flush()
        await record_test_plan_execution(
            db, plan.id, item.id, "passed", None, None, w.tester
        )
        assert item.executed_case_version == case.version
        await update_managed_test_case(
            db,
            cid,
            ManagedTestCaseUpdate(
                expected_version=case.version, expected_result="A revised result"
            ),
            w.lead,
        )
        assert case.edited_since_approval_version == case.version
        edited_pin = case.version
        assert not (await requirement_summary(db, project_id=w.pid))["verified"]
        with pytest.raises(HTTPException) as denied:
            await transition(db, cid, "activate", w.tester, review_required=False)
        assert denied.value.status_code == 409
        await approve(w, db, cid)
        item.pinned_case_version = edited_pin
        await db.flush()
        with pytest.raises(HTTPException) as denied:
            await record_test_plan_execution(
                db, plan.id, item.id, "passed", None, None, w.tester
            )
        assert denied.value.status_code == 409
