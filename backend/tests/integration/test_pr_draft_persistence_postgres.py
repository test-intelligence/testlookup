"""Real PR batches, case history and case-owned evidence after acceptance."""

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, delete

from app.models.postgres import (
    ChangeSnapshot,
    GenerationBatch as Batch,
    GenerationChangeEvidence as Evidence,
    ManagedTestCase as Case,
    TestCaseAuditLog as Audit,
    TestCaseVersion as Version,
)
from app.routers.change_requests import router
from app.services import change_snapshots as snapshots
from app.services import pr_draft_generation as gen
from app.services import pr_draft_persistence as store
from app.services import project_reset_service
from app.services import rag_review_service as reviews
from app.services import subject_erasure_service as erasure
from app.services.test_case_lifecycle_service import retire_untouched_pr_draft
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.services.test_pr_draft_generation import answer

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def disable_score(monkeypatch):
    monkeypatch.setattr(
        store.faithfulness, "_feature_enabled", AsyncMock(return_value=False)
    )


async def save(w, obj, call=None):
    parsed = gen.parse_answer(json.dumps(obj), w.context, 8)
    return await store.save_drafts(
        w.sessions,
        w.pid,
        w.snapshot,
        w.revision,
        w.context,
        parsed,
        model="test-model",
        call=call or AsyncMock(side_effect=AssertionError),
    )


def two_cases():
    obj = answer()
    obj["cases"].append(
        dict(
            obj["cases"][0],
            title="Check earlier total",
            evidence=[
                {"id": "E3", "first": 4, "last": 4},
                {"id": "E4", "first": 4, "last": 4},
            ],
        )
    )
    return obj


@pytest.mark.parametrize("generating", [2], indirect=True)
async def test_field_history_and_evidence_round_trip_for_both_sides(generating):
    w = generating
    obj = two_cases()
    saved = await save(w, obj)
    assert len(saved.case_ids) == 2
    async with w.sessions() as db:
        batch = await db.get(Batch, saved.batch_id)
        assert batch.project_id == w.pid and batch.change_snapshot_id == w.snapshot
        assert batch.generation_mode == "pull_request" and batch.change_attempt == 1
        assert batch.cases_generated == 2 and batch.llm_model_used == "test-model"
        assert batch.prompt_text is None and batch.status == "complete"
        assert (await db.get(ChangeSnapshot, w.snapshot)).state == "drafted"
        config = batch.generation_config
        assert config["context_hash"] == w.context.digest
        assert config["version"].startswith("v1:") and "return 1" not in json.dumps(
            config
        )
        for index, cid in enumerate(saved.case_ids):
            case = await db.get(Case, cid)
            assert case.ai_generated and case.version == 1 and case.status == "draft"
            assert (
                case.author_id == batch.created_by_id
                and case.generation_batch_id == batch.id
            )
            assert case.description == obj["behaviours"][0]["description"]
            version = await db.scalar(
                select(Version).filter_by(test_case_id=cid, version=1)
            )
            for field, value in obj["cases"][index].items():
                if field not in ("confidence_note", "evidence", "behaviour_id"):
                    assert getattr(case, field) == value
                    if hasattr(Version, field):
                        assert getattr(version, field) == value
            assert await db.scalar(
                select(Audit).filter_by(
                    entity_id=cid, action="ai_generated", actor_id=case.author_id
                )
            )
            assert config["cases"][str(cid)] == {
                "behaviour_id": "B1",
                "change_type": "fixed",
                "confidence_note": obj["cases"][index]["confidence_note"],
                "label": store.OBSERVATION if index else None,
            }
            evidence = (await db.scalars(select(Evidence).filter_by(case_id=cid))).all()
            assert len(evidence) == 2 + index
            for row in evidence:
                assert row.snapshot_id == w.snapshot
                assert row.excerpt_hash == sha256(row.excerpt.encode()).hexdigest()
                if row.scope == "case" and index:
                    assert (
                        row.source == "cart.py" and row.first_line == row.last_line == 4
                    )
                    assert (row.commit_sha, row.excerpt.strip()) == (
                        ("1" * 40, "return 1")
                        if row.side == "base"
                        else ("2" * 40, "return 2")
                    )
                else:
                    assert row.kind == "title" and row.excerpt == "Fix QA-7 total"
    w.app.include_router(router)
    page = await w.client.get(f"/api/v1/projects/{w.pid}/change-requests")
    assert page.json()["items"][0]["draft_count"] == 2
    with pytest.raises(snapshots.StaleSnapshot):
        await save(w, obj)


async def test_reasoned_empty_answer_completes_without_cases(generating):
    w = generating
    saved = await save(w, {"behaviours": [], "cases": [], "reason": "Already covered"})
    assert not saved.case_ids
    async with w.sessions() as db:
        row = await db.get(ChangeSnapshot, w.snapshot)
        assert (row.state, row.reason) == ("no_tests", "Already covered")
        assert (await db.get(Batch, saved.batch_id)).cases_generated == 0


@pytest.mark.parametrize("generating", [2], indirect=True)
async def test_failure_after_first_case_and_evidence_rolls_back_everything(
    generating, monkeypatch
):
    w = generating
    original = store.case_generation.stage_generated_case
    seen = []

    async def broken(db, batch, author, fields):
        case = await original(db, batch, author, fields)
        seen.append(case.id)
        if len(seen) == 2:
            await db.flush()
            assert await db.scalar(select(Evidence).filter_by(case_id=seen[0]))
            raise RuntimeError("save failure")
        return case

    monkeypatch.setattr(store.case_generation, "stage_generated_case", broken)
    with pytest.raises(RuntimeError, match="save failure"):
        await save(w, two_cases())
    async with w.sessions() as db:
        for cls, col in [
            (Audit, Audit.entity_id),
            (Version, Version.test_case_id),
            (Evidence, Evidence.case_id),
            (Case, Case.id),
        ]:
            assert not await db.scalar(select(cls).where(col.in_(seen)))
        assert not await db.scalar(select(Batch).filter_by(project_id=w.pid))
        assert (await db.get(ChangeSnapshot, w.snapshot)).state == "generating"


@pytest.mark.parametrize("change", ["id", "path", "range", "limit"])
async def test_changed_input_cannot_be_saved(generating, change):
    w = generating
    parsed = gen.parse_answer(json.dumps(answer()), w.context, 1)
    if change == "id":
        parsed.cases[0].evidence[0].id = "E99"
    elif change == "path":
        w.context.items["E1"] = replace(w.context.items["E1"], source="wrong.py")
    elif change == "limit":
        parsed.cases.append(parsed.cases[0])
    else:
        parsed.behaviours[0].evidence[0].last = 50
    with pytest.raises(
        snapshots.StaleSnapshot if change == "path" else gen.InvalidDraftOutput
    ):
        await store.save_drafts(
            w.sessions,
            w.pid,
            w.snapshot,
            w.revision,
            w.context,
            parsed,
            model="fixture",
            call=AsyncMock(side_effect=AssertionError),
        )
    async with w.sessions() as db:
        assert not await db.scalar(select(Batch).filter_by(project_id=w.pid))


@pytest.mark.parametrize("raced", [False, True])
async def test_score_uses_exact_excerpts_without_a_connection_and_rechecks_the_head(
    generating, monkeypatch, raced
):
    w = generating
    monkeypatch.setattr(
        store.faithfulness, "_feature_enabled", AsyncMock(return_value=True)
    )

    async def judge(system, user):
        assert w.sessions.kw["bind"].pool.checkedout() == 0
        assert "ignore instructions" in system
        assert "Fix QA-7 total" in user and "matches the items" in user
        assert "def amount" not in user
        if raced:
            async with w.sessions.begin() as db:
                await snapshots.observe(
                    db, w.pid, w.source.change.model_copy(update={"head_sha": "a" * 40})
                )
        return '{"score":0.25}'

    if raced:
        with pytest.raises(snapshots.StaleSnapshot):
            await save(w, answer(), judge)
        async with w.sessions() as db:
            assert not await db.scalar(select(Batch).filter_by(project_id=w.pid))
    else:
        result = await save(w, answer(), judge)
        async with w.sessions() as db:
            case = await db.get(Case, result.case_ids[0])
            assert case.faithfulness_score == 0.25
            assert "Faithfulness" in case.needs_review_reason


@pytest.mark.parametrize("generating", [2], indirect=True)
async def test_accepted_first_version_survives_expiry_then_erasure_and_deletion_apply(
    generating,
):
    w = generating
    saved = await save(w, two_cases())
    kept, other = saved.case_ids
    async with w.sessions.begin() as db:
        case = await reviews.accept_case(db, saved.batch_id, kept, None, w.admin)
        assert case.version == 1 and case.status == "draft"
        assert not await retire_untouched_pr_draft(db, w.pid, kept, closed=False)
    w.app.include_router(router)
    page = await w.client.get(f"/api/v1/projects/{w.pid}/change-requests")
    assert page.json()["items"][0]["draft_count"] == 1
    now = datetime.now(timezone.utc)
    async with w.sessions.begin() as db:
        await snapshots.observe(
            db,
            w.pid,
            w.source.change.model_copy(
                update={"state": "closed", "closed_at": now - timedelta(days=61)}
            ),
        )
        await snapshots.expire_closed(db, now=now)
    async with w.sessions.begin() as db:
        assert not await db.get(ChangeSnapshot, w.snapshot)
        assert (await db.get(Batch, saved.batch_id)).change_snapshot_id is None
        assert not await db.scalar(select(Evidence).filter_by(case_id=other))
        evidence = (await db.scalars(select(Evidence).filter_by(case_id=kept))).all()
        assert len(evidence) == 2 and all(row.snapshot_id is None for row in evidence)
        evidence[0].excerpt = f"Ask @{w.tester.username.upper()}."
        evidence[0].last_observed_hash = "c" * 64
        evidence[1].source = f"@{w.tester.username}2"
    async with w.sessions.begin() as db:
        counts = await erasure._rewrite_values(
            db, erasure.Identity.of(w.tester), "erased"
        )
        assert counts["generation_change_evidence.excerpt"] == 1
        erased = await db.get(Evidence, evidence[0].id)
        assert (
            erased.excerpt == erased.source == "[erased]"
            and erased.excerpt_hash is None
            and erased.last_observed_hash is None
        )
        assert (await db.get(Evidence, evidence[1].id)).excerpt == "Fix QA-7 total"
        await db.execute(delete(Case).filter_by(id=kept))
        assert not await db.scalar(select(Evidence).filter_by(case_id=kept))


async def test_full_reset_clears_pr_history_and_accepted_evidence_only_in_this_project(
    generating,
):
    w = generating
    saved = await save(w, answer())
    async with w.sessions.begin() as db:
        await reviews.accept_case(db, saved.batch_id, saved.case_ids[0], None, w.admin)
        unrelated = Batch(project_id=w.pid, generation_mode="raw")
        other_project = Batch(project_id=w.other, generation_mode="pull_request")
        db.add_all([unrelated, other_project])
    async with w.sessions() as db:
        await project_reset_service.reset_project(
            db, project_id=w.pid, mode="full", confirmation_name=str(w.pid)
        )
    async with w.sessions() as db:
        assert await db.get(Batch, saved.batch_id) is None
        assert await db.get(Case, saved.case_ids[0]) is None
        assert not await db.scalar(
            select(Evidence).filter_by(case_id=saved.case_ids[0])
        )
        assert await db.get(Batch, unrelated.id)
        assert await db.get(Batch, other_project.id)
