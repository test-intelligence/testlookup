"""Real reviewer decisions, checked revisions, case history and merge-linked defects."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, select

from app.models.postgres import (
    ChangeRequest as Change,
    ChangeSnapshot,
    Defect,
    ManagedTestCase as Case,
    TestCase as Execution,
    TestRun as Run,
)
from app.services import pr_draft_measures, rag_review_service
from app.services.test_case_lifecycle_service import transition
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.integration.test_pr_draft_persistence_postgres import (
    disable_score as disable_score,
)
from tests.integration.test_pr_draft_review_postgres import reviewed as reviewed
from tests.integration.test_generated_test_files_postgres import (
    proposal as proposal,
    check,
)
from tests.integration.test_pytest_bug_reports_postgres import check as bug

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.parametrize("generating", [2], indirect=True),
]


async def groups(db, project):
    measured = await pr_draft_measures.measure(db, project, 30)
    return {group.authorship: group for group in measured.trust}


async def test_decisions_measured_faults_and_review_history(proposal):
    w = proposal
    await check(w)
    async with w.sessions.begin() as db:
        snap = await db.get(ChangeSnapshot, w.snapshot)
        change = await db.get(Change, snap.change_request_id)
        change.authorship = "agent"
        await rag_review_service.reject_case(
            db, w.saved.batch_id, w.second, "too vague", w.lead
        )
        for action, actor in (
            ("request_review", w.tester),
            ("claim_review", w.lead),
            ("reject", w.lead),
            ("deprecate", w.lead),
        ):
            await transition(
                db,
                w.cid,
                action,
                actor,
                review_required=False,
                reason="Expected result was wrong",
            )
        result = await groups(db, w.pid)
        sample = result["agent"]
        assert (sample.accepted.count, sample.accepted.total) == (1, 2)
        assert sample.accepted.percent is None and sample.caught_faults.percent is None
        assert (
            sample.caught_faults.count,
            sample.caught_faults.total,
            sample.caught_faults.samples,
        ) == (2, 3, 1)
        assert sample.removed.count == sample.rejected_later.count == 1
        assert not result["person"].accepted.total
        assert all(not g.accepted.total for g in (await groups(db, w.other)).values())
        change.authorship = "person"
        await db.flush()
        assert (await groups(db, w.pid))["person"].accepted.count == 1
        await db.execute(delete(ChangeSnapshot).filter_by(id=w.snapshot))
        expired = (await groups(db, w.pid))["unknown"]
        assert expired.accepted.count == 1 and expired.removed.count == 1
        assert expired.caught_faults.total == 3


async def test_confirmed_reports_count_only_after_a_person_decides(
    proposal, monkeypatch
):
    w = proposal
    await bug(w, monkeypatch, ["passed"] * 4)
    async with w.sessions() as db:
        assert not (await groups(db, w.pid))["unknown"].confirmed.total
    response = await w.client.post(
        w.action, json={"revision": 2, "action": "confirm_bug"}
    )
    assert response.status_code == 200
    async with w.sessions() as db:
        sample = (await groups(db, w.pid))["unknown"]
        assert sample.confirmed.count == sample.confirmed.total == 1
        assert not sample.caught_faults.total


async def test_post_merge_only_with_prior_acceptance_and_linked_evidence(proposal):
    w = proposal
    moment = datetime.now(UTC) - timedelta(days=1)
    async with w.sessions.begin() as db:
        snap = await db.get(ChangeSnapshot, w.snapshot)
        change = await db.get(Change, snap.change_request_id)
        change.authorship = "person"
        change.state, change.merge_sha, change.closed_at = "merged", "e" * 40, moment
        run = Run(
            project_id=w.pid,
            build_number=str(uuid4()),
            status="FAILED",
            start_time=moment + timedelta(minutes=2),
            ci_repo=change.repository,
            pr_number=change.number,
            commit_hash=change.merge_sha,
        )
        db.add(run)
        await db.flush()
        execution = Execution(
            test_run_id=run.id,
            test_name="test_1",
            status="FAILED",
            test_fingerprint="a" * 32,
        )
        db.add(execution)
        await db.flush()
        db.add_all(
            [
                Defect(
                    project_id=w.pid,
                    test_case_id=execution.id,
                    resolution_status="RESOLVED" if i < 6 else "OPEN",
                    created_at=moment + timedelta(minutes=i),
                )
                for i in (-1, 5, 6)
            ]
        )
        await db.flush()
        assert not (await groups(db, w.pid))["person"].post_merge.total
        case = await db.scalar(select(Case).filter_by(id=w.cid))
        case.pr_decided_at = moment - timedelta(minutes=10)
        await db.flush()
        report = (await groups(db, w.pid))["person"]
        assert report.post_merge.count == report.post_merge.total == 1
        assert report.linked_defects == 2 and report.post_merge.percent is None
        run.commit_hash = "b" * 40
        await db.flush()
        assert not (await groups(db, w.pid))["person"].post_merge.total
