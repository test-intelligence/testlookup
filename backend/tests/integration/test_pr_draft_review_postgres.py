"""Saved PR review across reloads, history, evidence retention and project boundaries."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.postgres import (
    ChangeSnapshot,
    GenerationBatch as Batch,
    GenerationChangeEvidence as Evidence,
    ManagedTestCase as Case,
)
from app.routers.rag_generation import router
from app.services import change_snapshots as snapshots, rag_review_service as reviews
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_duplicates_postgres import detail
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.integration.test_pr_draft_persistence_postgres import (
    disable_score as disable_score,
    save,
    two_cases,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def path(batch):
    return f"/api/v1/test-management/batches/{batch}/preview"


@pytest.fixture
async def reviewed(generating):
    w = generating
    w.app.include_router(router)
    w.saved = await save(w, two_cases())
    w.path = path(w.saved.batch_id)
    w.actor = w.tester
    return w


async def read(w, offset=0):
    response = await w.client.get(
        w.path, params={"project_id": str(w.pid), "omitted_offset": offset}
    )
    assert response.status_code == 200, response.text[:350]
    return response.json()


@pytest.mark.parametrize("generating", [2], indirect=True)
async def test_history_opens_saved_cases_and_correct_line_sides(reviewed):
    w = reviewed
    current = await detail(w)
    assert current["latest_batch_id"] == str(w.saved.batch_id)
    assert current["latest_batch_attempt"] == 1
    preview = await read(w)
    assert preview["title"] == w.source.change.title
    assert preview["state"] == "open" and not preview["older_commit"]
    assert preview["project_id"] == str(w.pid)
    assert len(preview["cases"]) == 2
    assert "generation_config" not in preview
    code = next(c for c in preview["cases"] if c["observation"])
    assert code["disposition"] == "pending"
    assert code["steps"][0]["action"] and code["confidence_note"]
    links = {e["side"]: e for e in code["evidence"] if e["scope"] == "case"}
    for side, sha, text in [
        ("base", w.source.change.base_sha, "return 1"),
        ("head", w.source.change.head_sha, "return 2"),
    ]:
        assert text in links[side]["excerpt"]
        assert (
            links[side]["url"]
            == f"https://github.com/acme/demo/blob/{sha}/cart.py#L4-L4"
        )
    assert any(
        e["url"].endswith("/commit/" + preview["head_sha"]) for e in code["evidence"]
    )
    first, second = w.saved.case_ids
    async with w.sessions.begin() as db:
        await reviews.accept_case(db, w.saved.batch_id, first, None, w.admin)
        await reviews.reject_case(db, w.saved.batch_id, second, "other", w.admin)
    refreshed = await read(w)
    by_id = {c["id"]: c for c in refreshed["cases"]}
    assert by_id[str(first)]["disposition"] == "accepted"
    assert by_id[str(first)]["status"] == "draft" and by_id[str(first)]["evidence"]
    assert by_id[str(second)]["disposition"] == "rejected"


@pytest.mark.parametrize("generating", [2], indirect=True)
async def test_review_hides_damaged_or_erased_evidence_and_foreign_links(reviewed):
    w = reviewed
    first, second = w.saved.case_ids
    async with w.sessions.begin() as db:
        rows = (await db.scalars(select(Evidence).filter_by(case_id=second))).all()
        for idx, row in enumerate(rows):
            row.excerpt = "unverified"
            if idx:
                row.excerpt_hash = None
        foreign = Case(
            project_id=w.other, title="private foreign case", status="active"
        )
        db.add(foreign)
        await db.flush()
        batch = await db.get(Batch, w.saved.batch_id)
        batch.generation_config = {
            **batch.generation_config,
            "similar": {str(first): str(foreign.id), str(second): str(first)},
        }
    data = await read(w)
    assert "unverified" not in str(data) and "private foreign" not in str(data)
    by_id = {c["id"]: c for c in data["cases"]}
    assert by_id[str(first)]["similar_id"] is None
    assert by_id[str(second)]["similar_id"] == str(first)
    assert not by_id[str(second)]["evidence"]
    assert (
        await w.client.get(w.path, params={"project_id": str(w.other)})
    ).status_code == 404
    assert (
        await w.client.get(path(uuid4()), params={"project_id": str(w.pid)})
    ).status_code == 404
    async with w.sessions.begin() as db:
        (await db.get(Batch, w.saved.batch_id)).project_id = w.other
    assert (
        await w.client.get(w.path, params={"project_id": str(w.other)})
    ).status_code == 403


@pytest.mark.parametrize("generating", [2], indirect=True)
async def test_failed_retry_keeps_last_completed_link_and_history_is_ordered(reviewed):
    w = reviewed
    async with w.sessions.begin() as db:
        row = await db.get(ChangeSnapshot, w.snapshot)
        await snapshots.advance(db, w.pid, row.id, row.revision, "ready", manual=True)
        await snapshots.advance(db, w.pid, row.id, row.revision, "generating")
        await snapshots.advance(
            db, w.pid, row.id, row.revision, "failed", reason="Timeout"
        )
    current = await detail(w)
    assert current["latest_batch_id"] == str(w.saved.batch_id)
    assert current["attempt"] == 2 and current["latest_batch_attempt"] == 1
    async with w.sessions.begin() as db:
        newer = await snapshots.observe(
            db, w.pid, w.source.change.model_copy(update={"head_sha": "a" * 40})
        )
        successor = Batch(
            project_id=w.pid,
            generation_mode="pull_request",
            status="complete",
            change_snapshot_id=newer.id,
            change_attempt=1,
            generation_config={"reason": "No behaviour change."},
            created_at=datetime.now(timezone.utc) + timedelta(minutes=1),
        )
        db.add(successor)
        await db.flush()
    old = await read(w)
    assert old["older_commit"] and old["next_batch_id"] == str(successor.id)
    w.path = path(successor.id)
    new = await read(w)
    assert (
        new["previous_batch_id"] == str(w.saved.batch_id) and not new["next_batch_id"]
    )
    assert new["cases"] == [] and new["reason"] == "No behaviour change."


async def test_large_omissions_are_paged_and_rebases_hide_changed_manifests(generating):
    w = generating
    w.app.include_router(router)
    async with w.sessions.begin() as db:
        row = await db.get(ChangeSnapshot, w.snapshot)
        row.omitted_files = [
            {"path": f"vendor/{i}", "omitted": "generated"} for i in range(48)
        ]
    from tests.services.test_pr_draft_generation import answer

    saved = await save(w, answer())
    w.path = path(saved.batch_id)
    start = await read(w)
    assert start["omission_total"] == 48 and len(start["omissions"]) == 25
    assert len((await read(w, 25))["omissions"]) == 23
    assert (
        await w.client.get(
            w.path, params={"project_id": str(w.pid), "omitted_offset": -1}
        )
    ).status_code == 422
    async with w.sessions.begin() as db:
        row = await db.get(ChangeSnapshot, w.snapshot)
        row.omitted_files = [{"path": "another generation", "omitted": "excluded"}]
    old = await read(w)
    assert not old["manifest_available"] and old["omissions"] == []
