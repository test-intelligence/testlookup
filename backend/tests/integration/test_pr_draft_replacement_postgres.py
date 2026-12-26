"""PR replacements under real case, batch, evidence and lifecycle locks."""

import asyncio
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.postgres import (
    ChangeSnapshot,
    GenerationBatch as Batch,
    GenerationChangeEvidence as Evidence,
    ManagedTestCase as Case,
    TestCaseComment as Comment,
    TestCaseVersion as Version,
)
from app.models.schemas import (
    ManagedTestCaseUpdate,
    TestCaseCommentCreate as CommentCreate,
)
from app.routers.change_requests import router
from app.services import (
    change_snapshots as snapshots,
    github_refresh,
    pr_draft_generation as gen,
    pr_draft_persistence as store,
    rag_review_service as reviews,
    test_case_lifecycle_service as lifecycle,
    test_management_service as management,
)
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_jobs_postgres import deliver
from tests.integration.test_pr_draft_material_postgres import collect, ready as ready
from tests.integration.test_pr_draft_persistence_postgres import (
    disable_score as disable_score,
    two_cases,
)
from tests.integration.test_pr_draft_policy_postgres import approve
from tests.integration.test_pr_draft_review_postgres import read, reviewed as reviewed

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.parametrize("generating", [2], indirect=True),
]


@pytest.fixture(autouse=True)
def mount_requests(reviewed):
    reviewed.app.include_router(router)


async def start(w, head="3", *, replace=None, **updates):
    files = w.source.files
    if replace:
        item = files[0]
        files = (
            item.model_copy(
                update={
                    "patch": item.patch.replace(*replace),
                    "content": item.content.replace(*replace),
                }
            ),
        )
    info = w.source.change.model_copy(update={"head_sha": head * 40, **updates})
    w.source = w.source.model_copy(update={"change": info, "files": files})
    async with w.sessions.begin() as db:
        row = await snapshots.observe(db, w.pid, info)
        await snapshots.advance(db, w.pid, row.id, row.revision, "fetching")
        await snapshots.advance(
            db, w.pid, row.id, row.revision, "ready", fetched=w.source
        )
        w.snapshot, w.revision = row.id, row.revision
    w.context = await collect(w)
    async with w.sessions.begin() as db:
        row = await snapshots.advance(db, w.pid, w.snapshot, w.revision, "generating")
        w.revision = row.revision


async def finish(w, hook=None, *, empty=False):
    obj = (
        {"behaviours": [], "cases": [], "reason": "Already covered"}
        if empty
        else two_cases()
    )
    parsed = gen.parse_answer(json.dumps(obj), w.context, 8)
    return await store.save_drafts(
        w.sessions,
        w.pid,
        w.snapshot,
        w.revision,
        w.context,
        parsed,
        model="fixture",
        call=AsyncMock(side_effect=AssertionError),
        fetched=w.source,
        on_saved=hook,
    )


async def pending(w):
    page = await w.client.get(f"/api/v1/projects/{w.pid}/change-requests")
    assert page.status_code == 200
    return page.json()["items"][0]["draft_count"]


async def test_failed_save_rolls_back_retirement_and_identical_replacements_survive(
    reviewed,
):
    w = reviewed
    original = w.snapshot
    await start(w)
    assert not any(
        piece.kind == "case" and piece.source in {str(cid) for cid in w.saved.case_ids}
        for piece in w.context.items.values()
    )
    assert await pending(w) == 2

    async def fail(db, snapshot):
        assert snapshot.state == "drafted"
        for cid in w.saved.case_ids:
            assert (await db.get(Case, cid)).status == "deprecated"
        raise RuntimeError("simulate ledger failure")

    with pytest.raises(RuntimeError, match="ledger"):
        await finish(w, fail)
    assert await pending(w) == 2
    async with w.sessions() as db:
        assert not await db.scalar(
            select(Batch.id).filter_by(change_snapshot_id=w.snapshot)
        )
        for cid in w.saved.case_ids:
            assert (await db.get(Case, cid)).version == 1
    new = await finish(w)
    assert len(new.case_ids) == 2 and await pending(w) == 2
    prev = await read(w)
    assert prev["older_commit"] and prev["next_batch_id"] == str(new.batch_id)
    assert {c["disposition"] for c in prev["cases"]} == {"retired"}
    async with w.sessions() as db:
        for cid in w.saved.case_ids:
            case = await db.get(Case, cid)
            assert case.version == 2 and case.deprecation_reason.startswith("Replaced")
            assert await db.scalar(
                select(Version.id).filter_by(test_case_id=cid, version=2)
            )
    await start(w, "2")
    assert w.snapshot == original
    assert len((await finish(w)).case_ids) == 2
    assert await pending(w) == 2


@pytest.mark.parametrize("action", ["comment", "edit", "assign", "reject"])
async def test_same_head_retarget_preserves_human_work_in_earlier_attempt(
    reviewed, action
):
    w = reviewed
    first, second = w.saved.case_ids
    async with w.sessions.begin() as db:
        if action == "comment":
            await management.add_test_case_comment(
                db, first, CommentCreate(content="Check totals"), w.lead
            )
        elif action == "reject":
            await reviews.reject_case(db, w.saved.batch_id, first, "other", w.lead)
        else:
            fields = (
                {"assignee_id": w.tester.id}
                if action == "assign"
                else {"title": "Human changes"}
            )
            await management.update_managed_test_case(
                db, first, ManagedTestCaseUpdate(expected_version=1, **fields), w.lead
            )
    await start(w, "2", base_branch="release")
    assert not (await finish(w, empty=True)).case_ids
    prev = await read(w)
    assert prev["older_commit"]
    cases = {c["id"]: c for c in prev["cases"]}
    assert cases[str(first)]["disposition"] == (
        "rejected" if action == "reject" else "pending"
    )
    assert cases[str(second)]["disposition"] == "retired"
    assert await pending(w) == (0 if action == "reject" else 1)


@pytest.mark.parametrize("merged", [False, True])
async def test_close_reopen_and_merge_keep_distinct_semantics(reviewed, merged):
    w = reviewed
    first, second = w.saved.case_ids
    async with w.sessions.begin() as db:
        await management.add_test_case_comment(
            db, first, CommentCreate(content="Check totals"), w.tester
        )
    info = w.source.change.model_copy(
        update={
            "state": "merged" if merged else "closed",
            "closed_at": datetime.now(timezone.utc),
            "merge_sha": "d" * 40 if merged else None,
        }
    )
    for _ in range(2):
        async with w.sessions.begin() as db:
            await snapshots.observe(db, w.pid, info)
    prev = await read(w)
    assert prev["merge_url"] == (
        "https://github.com/acme/demo/commit/" + "d" * 40 if merged else None
    )
    assert await pending(w) == (2 if merged else 1)
    async with w.sessions() as db:
        case = await db.get(Case, second)
        if merged:
            assert case.status == "draft" and case.version == 1
            return
        assert (
            case.deprecation_reason == "Pull request closed without merging"
            and case.version == 2
        )
    await start(w, "2")
    assert len((await finish(w)).case_ids) == 1
    assert await pending(w) == 2


@pytest.mark.parametrize("status", ["draft", "approved", "active"])
async def test_only_changed_case_lines_flag_accepted_cases_once(reviewed, status):
    w = reviewed
    first, second = w.saved.case_ids
    async with w.sessions.begin() as db:
        for cid in w.saved.case_ids:
            await reviews.accept_case(db, w.saved.batch_id, cid, None, w.admin)
            if status != "draft":
                await approve(w, db, cid)
            if status == "active":
                await lifecycle.transition(db, cid, "activate", w.lead)
    await start(w, replace=("unrelated = 1", "unrelated = 4"))
    assert not (await finish(w)).case_ids
    assert not any(c["cited_lines_changed"] for c in (await read(w))["cases"])
    await start(w, "4", replace=("return 2", "return 8"))
    await finish(w)
    await start(w, "5")
    await finish(w)
    prev = {c["id"]: c for c in (await read(w))["cases"]}
    assert (
        prev[str(first)]["status"] == status
        and not prev[str(first)]["cited_lines_changed"]
    )
    assert prev[str(second)]["status"] == (
        "draft" if status == "draft" else "needs_update"
    )
    assert prev[str(second)]["cited_lines_changed"]
    async with w.sessions() as db:
        comments = (
            await db.scalars(select(Comment.content).filter_by(test_case_id=second))
        ).all()
        assert comments == (
            [lifecycle.PR_EVIDENCE_CHANGED] if status == "draft" else []
        )
        row = await db.scalar(
            select(Evidence).filter_by(case_id=second, scope="case", side="head")
        )
        assert "return 2" in row.excerpt and row.snapshot_id is None
        assert row.last_observed_hash and row.last_observed_hash != row.excerpt_hash


async def test_webhook_checks_citations_before_any_generation_and_keeps_pending_drafts(
    reviewed,
):
    w = reviewed
    first, second = w.saved.case_ids
    async with w.sessions.begin() as db:
        await reviews.accept_case(db, w.saved.batch_id, first, None, w.admin)
        await approve(w, db, first)
    fresh = w.source.model_copy(
        update={
            "change": w.source.change.model_copy(
                update={"head_sha": "f" * 40, "title": "Changed total"}
            )
        }
    )
    await deliver(w)
    now = datetime.now(timezone.utc)
    async with w.sessions.begin() as db:
        claim = await github_refresh._claim(db, now)
        assert claim.project_id == w.pid
    async with w.sessions.begin() as db:
        assert await github_refresh._finish(db, claim, now, fresh) == "processed"
    async with w.sessions() as db:
        assert (await db.get(Case, first)).status == "needs_update"
        assert (await db.get(Case, second)).status == "draft"
    assert await pending(w) == 1


@pytest.mark.parametrize("review_first", [False, True])
async def test_acceptance_and_replacement_serialize_on_same_batch(
    reviewed, review_first
):
    w = reviewed
    first, _ = w.saved.case_ids
    await start(w)
    locked, release, waiting = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def pause():
        locked.set()
        await release.wait()

    async def accept():
        async with w.sessions.begin() as db:
            # Simulate a case loaded by the access guard before waiting for a lock.
            preloaded = await db.get(Case, first)
            assert preloaded.status == "draft"
            waiting.set()
            await reviews.accept_case(db, w.saved.batch_id, first, None, w.lead)
            if review_first:
                await pause()

    async def after_save(db, snapshot):
        if not review_first:
            await pause()

    async def replace():
        waiting.set()
        return await finish(w, after_save)

    async with asyncio.timeout(15):
        winner = asyncio.create_task(accept() if review_first else replace())
        await locked.wait()
        waiting.clear()
        loser = asyncio.create_task(replace() if review_first else accept())
        await waiting.wait()
        await asyncio.sleep(0.05)
        assert not loser.done()
        release.set()
        await winner
        if review_first:
            assert len((await loser).case_ids) == 1
        else:
            with pytest.raises(HTTPException) as exc:
                await loser
            assert exc.value.status_code == 409
    async with w.sessions() as db:
        case = await db.get(Case, first)
        assert case.status == ("draft" if review_first else "deprecated")
        assert case.pr_draft_decision == ("accepted" if review_first else "pending")
        assert (await db.get(ChangeSnapshot, w.snapshot)).state == "drafted"
