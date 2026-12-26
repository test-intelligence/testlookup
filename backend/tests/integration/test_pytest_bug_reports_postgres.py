"""Exercise the exception for repeatable failures through real review and activity transactions."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update, delete

from app.core.config import settings
from app.models.postgres import (
    ChangeSnapshot,
    ChangeRequestSettings,
    Defect,
    DraftCommentDelivery,
    GenerationChangeEvidence as Citation,
    GeneratedTestFile as File,
)
from app.services import (
    pytest_check_jobs,
    pytest_workspace,
    pr_draft_comment as comments,
    pr_draft_comment_queue as queue,
    pr_draft_measures,
)
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.integration.test_pr_draft_persistence_postgres import (
    disable_score as disable_score,
)
from tests.integration.test_pr_draft_review_postgres import reviewed as reviewed
from tests.integration.test_generated_test_files_postgres import proposal as proposal

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.parametrize("generating", [2], indirect=True),
]


async def test_hidden_repeat_failure_reports_only_counts(proposal, monkeypatch):
    from app.models.postgres import ManagedTestCase
    from app.services import hidden_pr_cases
    from types import SimpleNamespace

    w = proposal
    async with w.sessions.begin() as db:
        case = await db.get(ManagedTestCase, w.cid)
        await hidden_pr_cases.set_visibility(
            db,
            w.pid,
            case.id,
            w.lead,
            hidden_pr_cases.Visibility(
                case_version=case.version, previous=False, hidden=True
            ),
        )
    await check(w, monkeypatch, ["passed"] * 4)
    async with w.sessions() as db:
        snap = await db.get(ChangeSnapshot, w.snapshot)
        work = SimpleNamespace(project=w.pid, request=snap.change_request_id, number=11)
        summary = await comments._summary(db, work, "drafted")
        assert (summary.hidden_passed, summary.hidden_failed) == (0, 1)
        body = comments.render(work, summary, "https://qa.example")
        assert "Hidden tests · 0 passed · 1 failed" in body
        assert (
            case.title not in body
            and str(w.cid) not in body
            and str(w.file_id) not in body
        )
        assert "Confirmed bugs" not in body


async def check(w, monkeypatch, base, *, allow=True):
    reader = AsyncMock()
    reader.python_tree.return_value = {"cart.py": w.source.files[0].content}
    reader.read.return_value = w.source
    monkeypatch.setattr(pytest_workspace, "_source", AsyncMock(return_value=reader))
    runner = AsyncMock()
    runner.run.side_effect = ["passed", "failed", "failed", "failed", *base]
    correction = AsyncMock()
    result = await pytest_check_jobs.evaluate_file(
        w.sessions,
        pytest_workspace.Attempt(w.pid, w.cid, w.file_id, 1),
        runner,
        started_by=w.lead,
        retry_author=correction,
    )
    correction.write.assert_not_awaited()
    assert result.repeated_failure
    if allow:
        assert reader.python_tree.await_count == 2
        reader.python_tree.assert_awaited_with("acme/demo", w.args["base_sha"])
        assert result.checks.bug
    else:
        assert reader.python_tree.await_count == 1
        assert not result.checks.bug


@pytest.mark.parametrize(
    "decision,base,expected",
    [
        ("confirm_with_defect", ["passed"] * 4, "passed"),
        ("confirm_bug", ["passed", "failed", "failed", "failed"], "failed"),
        ("dismiss_bug", ["not_checked"], "not_checked"),
        ("dismiss_bug", ["passed", "failed", "passed", "passed"], "not_checked"),
    ],
)
async def test_verified_failure_requires_human_decision_before_counts_and_comment(
    proposal, monkeypatch, decision, base, expected
):
    w = proposal
    await check(w, monkeypatch, base)
    (file,) = (await w.client.get(w.api)).json()
    assert file["state"] == "possible_bug" and file["can_review"]
    assert (
        file["intent"]["excerpt"] and file["checks"]["bug"]["base_result"] == expected
    )
    payload = {"revision": file["revision"], "action": decision}
    for fields in (
        {"action": "accept"},
        {"action": "reject"},
        {"action": "edit", "content": "assert 1"},
    ):
        assert (await w.client.post(w.action, json=payload | fields)).status_code == 409
    w.actor = w.limited
    assert (await w.client.post(w.action, json=payload)).status_code == 403
    w.actor = w.lead
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    async with w.sessions.begin() as db:
        await db.execute(
            update(ChangeRequestSettings)
            .filter_by(project_id=w.pid)
            .values(comment_enabled=True)
        )
        assert not await db.scalar(select(DraftCommentDelivery))
        totals = await pr_draft_measures.measure(db, w.pid, 30)
        assert totals.confirmed_bugs == totals.dismissed_bugs == 0
    results = await asyncio.gather(
        *(w.client.post(w.action, json=payload) for _ in range(2))
    )
    assert sorted(r.status_code for r in results) == [200, 409], [
        (r.status_code, r.text[:170]) for r in results
    ]
    response = next(r.json() for r in results if r.status_code == 200)
    confirmed = decision != "dismiss_bug"
    assert not response["can_review"]
    assert response["checks"]["bug"]["decision"] == (
        "confirmed" if confirmed else "dismissed"
    )
    async with w.sessions.begin() as db:
        defects = (await db.scalars(select(Defect).filter_by(project_id=w.pid))).all()
        assert len(defects) == int(decision == "confirm_with_defect")
        if defects:
            assert response["checks"]["bug"]["defect_id"] == str(defects[0].id)
            assert file["content"] not in defects[0].description
        from datetime import UTC, datetime, timedelta

        work = await queue.claim(db, datetime.now(UTC) + timedelta(seconds=5))
        if confirmed:
            assert work
            summary = await comments._summary(db, work, "drafted")
            body = comments.render(work, summary, "https://qa.example")
            assert "Confirmed bugs 1" in body and file["intent"]["excerpt"] not in body
            assert file["content"] not in body and file["path"] not in body
        else:
            assert not work
        await db.execute(delete(ChangeSnapshot).filter_by(id=w.snapshot))
        assert not await db.get(File, w.file_id)
        totals = await pr_draft_measures.measure(db, w.pid, 30)
        assert (totals.confirmed_bugs, totals.dismissed_bugs) == (
            int(confirmed),
            int(not confirmed),
        )
        other = await pr_draft_measures.measure(db, w.other, 30)
        assert other.confirmed_bugs == other.dismissed_bugs == 0


@pytest.mark.parametrize(
    "change",
    [{"kind": "added"}, {"excerpt_hash": None}, {"last_observed_hash": "b" * 64}],
)
async def test_unverified_or_code_only_evidence_cannot_support_a_report(
    proposal, monkeypatch, change
):
    w = proposal
    async with w.sessions.begin() as db:
        await db.execute(
            update(Citation).filter_by(case_id=w.cid, scope="case").values(**change)
        )
    await check(w, monkeypatch, [], allow=False)
    assert not (await w.client.get(w.api)).json()


async def test_erasure_withdraws_the_quote_and_blocks_late_defect_creation(
    proposal, monkeypatch
):
    w = proposal
    await check(w, monkeypatch, ["passed"] * 4)
    async with w.sessions.begin() as db:
        await db.execute(
            update(Citation)
            .filter_by(case_id=w.cid)
            .values(excerpt_hash=None, excerpt="[erased]")
        )
    (row,) = (await w.client.get(w.api)).json()
    assert row["intent"] is None and not row["can_review"]
    assert (
        await w.client.post(
            w.action, json={"revision": 2, "action": "confirm_with_defect"}
        )
    ).status_code == 409
    async with w.sessions() as db:
        assert not await db.scalar(select(Defect).filter_by(project_id=w.pid))
