"""PR review evidence is scoped, optional, and frozen with the release decision."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.postgres import (
    ChangeRequest,
    ChangeSnapshot,
    ManagedTestCase as Case,
    Release,
    ReleaseGatePolicy,
    TestCase as Execution,
    TestRun as Run,
)
from app.services import (
    compliance_pack_service,
    rag_review_service,
    release_gate_service as gate,
)
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.integration.test_pr_draft_persistence_postgres import (
    disable_score as disable_score,
)
from tests.integration.test_pr_draft_review_postgres import reviewed as reviewed
from tests.integration.test_generated_test_files_postgres import (
    proposal as proposal,
    check as pass_checks,
)
from tests.integration.test_pr_draft_policy_postgres import approve
from tests.integration.test_pytest_bug_reports_postgres import check as repeat_failure

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.parametrize("generating", [2], indirect=True),
]
IDENTITY = "a" * 32


async def link(w, db):
    snap = await db.get(ChangeSnapshot, w.snapshot)
    change = await db.get(ChangeRequest, snap.change_request_id)
    release = Release(project_id=w.pid, name="PR release")
    db.add(release)
    await db.flush()
    run = Run(
        project_id=w.pid,
        primary_release_id=release.id,
        build_number=str(uuid4()),
        ci_repo=change.repository.upper(),
        pr_number=change.number,
        commit_hash=snap.head_sha,
        status="PASSED",
        total_tests=6,
    )
    db.add(run)
    await db.flush()
    for i in range(6):
        db.add(
            Execution(
                test_run_id=run.id,
                test_name=f"test_{i}",
                suite_name="release",
                test_fingerprint=IDENTITY if not i else f"{i:032x}",
                status="PASSED",
            )
        )
    await db.flush()
    return release, run, change


async def require_review(w, db):
    policy = ReleaseGatePolicy(
        project_id=w.pid,
        created_by=w.lead.id,
        name="PR review",
        version=1,
        is_active=True,
        is_draft=False,
        rules={
            "rules": [
                {
                    "type": "pr_draft_review",
                    "enabled": True,
                    "id": "pr",
                    "name": "Review",
                }
            ]
        },
    )
    db.add(policy)
    await db.flush()
    return policy


async def test_decision_preserves_counts_and_scopes_results(proposal):
    w = proposal
    async with w.sessions.begin() as db:
        release, run, change = await link(w, db)
        initial = await gate.evaluate_release(db, release.id)
        assert initial["verdict"] == "GO"
        signal = initial["pr_drafts"]
        assert signal["verdict"] == "NO_GO" and not signal["required"]
        (row,) = signal["changes"]
        assert row["pending"] == row["unapproved"] == row["accepted"] == 1
        assert row["change_id"] == str(change.id) and not row["passed"]

        policy = await require_review(w, db)
        blocked = await gate.evaluate_release(db, release.id, record=False)
        assert blocked["verdict"] == "NO_GO" and blocked["pr_drafts"]["required"]
        await rag_review_service.reject_case(
            db, w.saved.batch_id, w.second, "not relevant", w.lead
        )
        await approve(w, db, w.cid)
        missing = await gate.evaluate_release(db, release.id, record=False)
        assert missing["verdict"] == "NOT_EVALUATED"
        assert missing["pr_drafts"]["changes"][0]["missing"] == 1
        case = await db.get(Case, w.cid)
        case.test_fingerprint = IDENTITY
        change.merge_sha = "e" * 40
        run.commit_hash = change.merge_sha
        await db.flush()
        green = await gate.evaluate_release(db, release.id)
        assert green["verdict"] == "GO" and green["pr_drafts"]["verdict"] == "GO"
        assert green["pr_drafts"]["changes"][0]["passed"] == 1
        assert green["pr_drafts"]["changes"][0]["rejected"] == 1
        assert str(case.id) not in str(green["pr_drafts"]) and case.title not in str(
            green["pr_drafts"]
        )

        result = await db.scalar(
            select(Execution).filter_by(test_run_id=run.id, test_fingerprint=IDENTITY)
        )
        result.status = "FAILED"
        await db.flush()
        red = await gate.evaluate_release(db, release.id, record=False)
        assert red["pr_drafts"]["changes"][0]["failed"] == 1
        for field, value in [
            ("pr_number", change.number + 1),
            ("ci_repo", "other/repo"),
            ("commit_hash", "d" * 40),
        ]:
            previous = getattr(run, field)
            setattr(run, field, value)
            await db.flush()
            mismatch = (await gate.evaluate_release(db, release.id, record=False))[
                "pr_drafts"
            ]
            assert (
                mismatch["verdict"] == "NOT_EVALUATED"
                and mismatch["unmatched_runs"] == 1
            )
            setattr(run, field, previous)
        policy.is_active = False
        await db.flush()
        saved = await gate.current_gate(db, release.id)
        assert saved["pr_drafts"] == green["pr_drafts"]
        pack = await compliance_pack_service._gather_release_gate(db, release.id)
        assert pack["current"]["policy_snapshot"]["pr_drafts"] == green["pr_drafts"]
        assert any(d["policy_snapshot"]["pr_drafts"] == signal for d in pack["history"])


async def test_possible_bug_is_an_unresolved_failure(proposal, monkeypatch):
    w = proposal
    await repeat_failure(w, monkeypatch, ["passed"] * 4)
    async with w.sessions.begin() as db:
        release, _, _ = await link(w, db)
        before = await gate.evaluate_release(db, release.id, record=False)
        (row,) = before["pr_drafts"]["changes"]
        assert row["possible_bugs"] == row["failed"] == 1
    response = await w.client.post(
        w.action, json={"revision": 2, "action": "dismiss_bug"}
    )
    assert response.status_code == 200
    async with w.sessions() as db:
        after = await gate.evaluate_release(db, release.id, record=False)
        (row,) = after["pr_drafts"]["changes"]
        assert not row["possible_bugs"] and not row["failed"] and row["missing"] == 1


async def test_hidden_case_needs_sandbox_evidence(proposal):
    from app.services import hidden_pr_cases, generated_test_files

    w = proposal
    async with w.sessions.begin() as db:
        release, _, _ = await link(w, db)
        case = await db.get(Case, w.cid)
        await hidden_pr_cases.set_visibility(
            db,
            w.pid,
            w.cid,
            w.lead,
            hidden_pr_cases.Visibility(
                case_version=case.version, previous=False, hidden=True
            ),
        )
        await approve(w, db, w.cid)
        # Approval advanced the case version. Only a fresh proposal can count.
        before = await gate.evaluate_release(db, release.id, record=False)
        assert before["pr_drafts"]["changes"][0]["missing"] == 1
        fresh = await generated_test_files.propose(
            db,
            w.pid,
            w.cid,
            w.snapshot,
            **{
                **w.args,
                "case_version": case.version,
                "path": "tests/unit/test_private.py",
            },
        )
        w.file_id, w.digest = fresh.id, fresh.digest
        w.action = f"{w.api}/{w.file_id}/review"
    await pass_checks(w)
    assert (
        await w.client.post(w.action, json={"revision": 2, "action": "accept"})
    ).status_code == 200
    async with w.sessions.begin() as db:
        result = await gate.evaluate_release(db, release.id, record=False)
        (row,) = result["pr_drafts"]["changes"]
        assert row["passed"] == 1
        assert case.title not in str(result["pr_drafts"])
