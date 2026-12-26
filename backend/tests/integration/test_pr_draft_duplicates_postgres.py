"""Cross-batch and same-batch duplicate decisions on real PR detail reads."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, delete

from app.models.postgres import (
    GenerationBatch as Batch,
    GenerationChangeEvidence as Evidence,
    ManagedTestCase as Case,
    ChangeSnapshot,
)
from app.routers.change_requests import router
from app.services import case_generation, pr_draft_duplicates as duplicates
from app.services import pr_draft_persistence as store
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.integration.test_pr_draft_persistence_postgres import save
from tests.services.test_pr_draft_generation import answer

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def without_judge(monkeypatch):
    monkeypatch.setattr(
        store.faithfulness, "_feature_enabled", AsyncMock(return_value=False)
    )


async def library(w, *, other=False, status="active", **changes):
    pid = w.other if other else w.pid
    obj = answer()
    fields = case_generation.content(
        dict(
            obj["cases"][0], description=obj["behaviours"][0]["description"], **changes
        ),
        pid,
    )
    async with w.sessions.begin() as db:
        case = Case(**fields, project_id=pid, status=status, dup_fingerprint="obsolete")
        db.add(case)
        await db.flush()
        return case.id


async def detail(w):
    if not getattr(w, "detail", None):
        w.app.include_router(router)
        async with w.sessions() as db:
            request_id = (await db.get(ChangeSnapshot, w.snapshot)).change_request_id
        w.detail = f"/api/v1/projects/{w.pid}/change-requests/{request_id}"
    res = await w.client.get(w.detail)
    assert res.status_code == 200
    return res.json()["snapshots"][0]


async def test_only_match_completes_with_no_drafts_and_a_real_link(generating):
    w = generating
    existing = await library(w)
    saved = await save(w, answer())
    assert saved.case_ids == ()
    async with w.sessions() as db:
        batch = await db.get(Batch, saved.batch_id)
        assert batch.cases_generated == 0
        assert batch.generation_config["duplicates"] == [str(existing)]
        assert not await db.scalar(select(Evidence).filter_by(snapshot_id=w.snapshot))
    info = await detail(w)
    assert (
        info["state"] == "no_tests"
        and info["reason"] == "All proposed cases already exist."
    )
    assert info["duplicate_count"] == 1 and info["duplicates"] == [
        {"id": str(existing), "title": "Check cart totals"}
    ]
    async with w.sessions.begin() as db:
        await db.execute(delete(Case).filter_by(id=existing))
    info = await detail(w)
    assert info["duplicate_count"] == 1 and not info["duplicates"]


@pytest.mark.parametrize("generating", [4], indirect=True)
async def test_within_batch_matches_resolve_to_saved_ids(generating):
    w = generating
    obj = answer()
    first = obj["cases"][0]
    second = dict(first, test_data="0 items")
    obj["cases"].extend([first, second, second])
    saved = await save(w, obj)
    assert len(saved.case_ids) == 2
    kept, close = map(str, saved.case_ids)
    info = await detail(w)
    assert info["duplicate_count"] == 2 and [
        row["id"] for row in info["duplicates"]
    ] == [kept, close]
    (match,) = info["similar_cases"]
    assert match["draft"]["id"] == close and match["existing"]["id"] == kept
    async with w.sessions() as db:
        assert (await db.get(Batch, saved.batch_id)).cases_generated == 2


async def test_close_is_saved_and_linked_but_foreign_and_retired_matches_never_count(
    generating,
):
    w = generating
    foreign = await library(w, other=True)
    for status in ["deprecated", "archived", "rejected"]:
        await library(w, status=status)
    close = await library(w, test_data="3 items")
    saved = await save(w, answer())
    assert len(saved.case_ids) == 1
    info = await detail(w)
    assert info["duplicate_count"] == 0
    assert info["similar_cases"][0]["existing"]["id"] == str(close)
    async with w.sessions.begin() as db:
        batch = await db.get(Batch, saved.batch_id)
        batch.generation_config = dict(
            batch.generation_config,
            duplicates=[str(foreign)],
            similar={str(saved.case_ids[0]): str(foreign)},
        )
    info = await detail(w)
    assert not info["duplicates"] and not info["similar_cases"]
    assert str(foreign) not in str(info)


async def test_exact_title_search_is_not_limited_by_similarity_shortlist(
    generating, monkeypatch
):
    w = generating
    monkeypatch.setattr(duplicates, "_SIMILAR_PER_DRAFT", 1)
    for number in range(4):
        await library(w, test_data=str(number))
    target = await library(w)
    await save(w, answer())
    info = await detail(w)
    assert [c["id"] for c in info["duplicates"]] == [str(target)]
