"""Knowledge sources behind generated tests: how old they are, what is cited, and what happens when one is withdrawn.

A reviewer trusts these answers: a source that is out of date says so, a case whose source is gone is marked, and a
requirement read from a document is known by its own id.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import settings
from app.models.postgres import (
    GenerationBatch, GenerationCaseSource, KnowledgeChunk, KnowledgeSource, KnowledgeSyncEvent, ManagedTestCase,
    ProjectMember, User,
)
from app.models.schemas import KnowledgeSourceFreshnessResponse
from app.services import knowledge_chunking_service, knowledge_sync_service
from app.services.knowledge_source_service import delete_source
from app.services.rag_eval_service import run_eval_for_batch
from app.services.rag_review_service import get_batch_preview
from tests.agents.agent_sqlite import aware_datetimes, sqlite_sessions

NOW = datetime(2026, 6, 1, 12, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


@pytest.fixture
async def world(monkeypatch):
    """One project with one member; ``indexed`` holds the texts given to the vector store."""
    aware_datetimes(monkeypatch)
    indexed: list[str] = []
    collection = SimpleNamespace(upsert=lambda *, ids, documents, metadatas: indexed.extend(documents), delete=lambda **_kw: None)
    monkeypatch.setattr(knowledge_chunking_service, "_get_or_create_knowledge_collection", AsyncMock(return_value=collection))
    monkeypatch.setattr("app.services.feature_flags.is_enabled", AsyncMock(return_value=True))
    async with sqlite_sessions(
        GenerationBatch, GenerationCaseSource, KnowledgeChunk, KnowledgeSource, KnowledgeSyncEvent, ManagedTestCase,
        ProjectMember, User,
    ) as maker, maker() as db:
        member, stranger = [
            User(id=uuid.uuid4(), email=f"{name}@example.com", username=name, hashed_password="x", role="QA_ENGINEER",
                 is_active=True)
            for name in ("ada", "bob")
        ]
        project_id = uuid.uuid4()
        db.add_all([member, stranger, ProjectMember(user_id=member.id, project_id=project_id, role="QA_ENGINEER")])
        await db.flush()
        yield SimpleNamespace(db=db, project_id=project_id, member=member, stranger=stranger, indexed=indexed)


async def _add(world, row):
    world.db.add(row)
    await world.db.flush()
    return row


async def _source(world, source_type="jira_issue", **values) -> KnowledgeSource:
    return await _add(world, KnowledgeSource(**{
        "project_id": world.project_id, "source_type": source_type, "title": "Checkout",
        "canonical_url": f"https://docs.example.com/{uuid.uuid4()}", **values,
    }))


async def _case(world, title, **values) -> ManagedTestCase:
    return await _add(world, ManagedTestCase(project_id=world.project_id, title=title, **values))


async def _batch(world, **values) -> GenerationBatch:
    return await _add(world, GenerationBatch(**{
        "project_id": world.project_id, "generation_mode": "grounded", "status": "completed", **values}))


async def _cite(world, case, source, batch=None, **values) -> GenerationCaseSource:
    return await _add(world, GenerationCaseSource(
        batch_id=batch.id if batch else uuid.uuid4(), case_id=case.id, source_id=source.id,
        chunk_vector_id=uuid.uuid4().hex, **values))


# ── how old is a source ──────────────────────────────────────────────────────


@pytest.fixture
def noon(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(knowledge_sync_service, "datetime", Clock)
    monkeypatch.setattr(settings, "KNOWLEDGE_STALE_THRESHOLD_JIRA_HOURS", 24)
    monkeypatch.setattr(settings, "KNOWLEDGE_STALE_THRESHOLD_URL_HOURS", 168)


@pytest.mark.parametrize(
    ("source_type", "synced_hours_ago", "stale_since", "threshold"),
    [
        ("jira_issue", 24, None, 24),
        ("jira_issue", 24.5, NOW - HOUR / 2, 24),
        ("external_url", 24.5, None, 168),
        ("external_url", 200, NOW - 32 * HOUR, 168),
        ("uploaded_document", 9000, None, 0),  # nobody can fetch a newer version of it
    ],
)
async def test_a_source_is_out_of_date_once_its_own_limit_has_passed(
    world, noon, source_type, synced_hours_ago, stale_since, threshold,
):
    source = await _source(world, source_type, last_synced_at=NOW - synced_hours_ago * HOUR)
    answer = KnowledgeSourceFreshnessResponse(**await knowledge_sync_service.get_freshness(world.db, source))
    assert (answer.is_stale, answer.stale_since) == (stale_since is not None, stale_since)
    assert (answer.hours_since_sync, answer.staleness_threshold_hours) == (synced_hours_ago, threshold)


async def test_a_source_that_never_synced_is_out_of_date_since_it_was_added(world, noon):
    source = await _source(world, created_at=NOW - 3 * HOUR)
    answer = KnowledgeSourceFreshnessResponse(**await knowledge_sync_service.get_freshness(world.db, source))
    assert (answer.is_stale, answer.stale_since, answer.hours_since_sync) == (True, NOW - 3 * HOUR, None)
    assert (answer.last_sync_status, answer.content_changed_on_last_sync) == (None, False)
    assert (answer.sync_event_count, answer.active_chunk_count) == (0, 0)


async def test_freshness_reports_the_newest_attempt_and_the_searchable_chunks_of_that_source_only(world, noon):
    source, other = await _source(world, last_synced_at=NOW - HOUR), await _source(world)
    for owner, hours_ago, status, changed in [
        (source, 1, "failed", False), (source, 5, "synced", True), (other, 0, "synced", True),
    ]:
        await _add(world, KnowledgeSyncEvent(source_id=owner.id, project_id=world.project_id, status=status,
                                             content_changed=changed, created_at=NOW - hours_ago * HOUR))
    for owner, active in [(source, True), (source, True), (source, False), (other, True)]:
        await _add(world, KnowledgeChunk(source_id=owner.id, project_id=world.project_id, vector_id=uuid.uuid4().hex,
                                         chunk_index=0, is_active=active))

    answer = await knowledge_sync_service.get_freshness(world.db, source)

    assert (answer["last_sync_status"], answer["content_changed_on_last_sync"]) == ("failed", False)
    assert (answer["sync_event_count"], answer["active_chunk_count"]) == (2, 2)


# ── a source is withdrawn ────────────────────────────────────────────────────


async def test_withdrawing_a_source_marks_every_case_that_cites_it(world):
    source, other = await _source(world), await _source(world)
    cited, cited_twice, elsewhere, dismissed = [
        await _case(world, title) for title in ("cited", "cited twice", "cites another", "mark was dismissed")]
    new_mark = await _cite(world, cited, source)
    await _cite(world, cited_twice, source)
    await _cite(world, cited_twice, other)
    untouched = await _cite(world, elsewhere, other)
    old_mark = await _cite(world, dismissed, source, is_stale=True, stale_detected_at=NOW)

    await delete_source(world.db, source.id, world.member)

    rows = await world.db.execute(select(ManagedTestCase.title, ManagedTestCase.is_stale, ManagedTestCase.stale_reason))
    archived = "Source archived since generation"
    assert {title: (stale, reason) for title, stale, reason in rows} == {
        "cited": (True, archived), "cited twice": (True, archived), "mark was dismissed": (True, archived),
        "cites another": (False, None),
    }
    assert (new_mark.is_stale, untouched.is_stale) == (True, False)
    assert new_mark.stale_detected_at > NOW == old_mark.stale_detected_at  # the date of the first mark stays

    # A reviewer looked at it and disagreed; deleting the archived source again is not a second withdrawal.
    cited.is_stale = False
    await world.db.flush()
    await delete_source(world.db, source.id, world.member)
    assert await world.db.scalar(select(ManagedTestCase.is_stale).where(ManagedTestCase.id == cited.id)) is False


# ── a batch of generated cases ───────────────────────────────────────────────


async def test_the_quality_of_a_batch_is_given_in_percent_of_its_own_cases(world):
    source, batch, other = await _source(world), await _batch(
        world, cases_generated=6, cases_accepted=4, cases_rejected=1, coverage_score=40), await _batch(world)
    first, second = await _case(world, "a"), await _case(world, "b")
    for case, owner in [(first, batch), (first, batch), (second, batch), (await _case(world, "c"), other)]:
        await _cite(world, case, source, owner)

    result = await run_eval_for_batch(world.db, batch.id)

    assert (result["acceptance_rate"], result["citation_presence_rate"], result["coverage_score"]) == (66.7, 33.3, 40)
    assert (result["cases_generated"], result["cases_accepted"], result["cases_rejected"]) == (6, 4, 1)
    assert (result["generation_mode"], result["status"]) == ("grounded", "completed")


async def test_a_batch_that_produced_nothing_has_rates_of_zero_and_an_unknown_one_none(world):
    empty = await _batch(world, status="failed")
    result = await run_eval_for_batch(world.db, empty.id)
    assert (result["acceptance_rate"], result["citation_presence_rate"], result["status"]) == (0, 0, "failed")
    assert await run_eval_for_batch(world.db, uuid.uuid4()) == {"error": "Batch not found"}


async def test_a_batch_is_shown_to_members_of_its_project_with_its_own_cases_in_order(world):
    source, batch, other = await _source(world), await _batch(world), await _batch(world)
    late = await _case(world, "late", generation_batch_id=batch.id, created_at=NOW)
    early = await _case(world, "early", generation_batch_id=batch.id, created_at=NOW - HOUR)
    foreign = await _case(world, "foreign", generation_batch_id=other.id)
    citation = await _cite(world, late, source, batch)
    await _cite(world, foreign, source, other)

    preview = await get_batch_preview(world.db, batch.id, world.member)

    assert (preview["batch"].id, preview["cases"], preview["citations"]) == (batch.id, [early, late], [citation])
    for batch_id, user, status in [(batch.id, world.stranger, 403), (uuid.uuid4(), world.member, 404)]:
        with pytest.raises(HTTPException) as refused:
            await get_batch_preview(world.db, batch_id, user)
        assert refused.value.status_code == status


# ── a document is cut into pieces ────────────────────────────────────────────


async def _index(world, monkeypatch, overlap, *requirements) -> list[KnowledgeChunk]:
    """The stored chunks of a document with one section; a chunk takes about 30 words."""
    monkeypatch.setattr(settings, "KNOWLEDGE_CHUNK_TARGET_TOKENS", 40)
    monkeypatch.setattr(settings, "KNOWLEDGE_CHUNK_MAX_TOKENS", 80)
    monkeypatch.setattr(settings, "KNOWLEDGE_CHUNK_OVERLAP_TOKENS", overlap)
    source = await _source(world)
    text = "## Checkout\n" + "\n".join(requirements)
    count = await knowledge_chunking_service.chunk_and_index(world.db, source, SimpleNamespace(raw_text=text), sync_version=1)
    rows = (await world.db.execute(select(KnowledgeChunk).order_by(KnowledgeChunk.chunk_index))).scalars().all()
    assert count == len(world.indexed)
    assert [row.chunk_index for row in rows] == list(range(count))
    return rows


def _requirement(key: str, words: int) -> str:
    return f"{key}: " + " ".join(f"w{key[-1]}.{n}" for n in range(1, words))


async def test_a_piece_repeats_the_end_of_the_one_before_so_that_no_sentence_is_cut_off(world, monkeypatch):
    first, second = _requirement("AC-1", 20), _requirement("AC-2", 20)
    await _index(world, monkeypatch, 3, first, second)
    assert world.indexed == [first, f"w1.17 w1.18 w1.19 {second}"]


@pytest.mark.parametrize(
    ("overlap", "first_words"),
    [(0, 20), (30, 20)],  # no overlap wanted; and a piece shorter than the overlap is not repeated whole
)
async def test_requirements_in_pieces_of_their_own_keep_their_ids(world, monkeypatch, overlap, first_words):
    rows = await _index(world, monkeypatch, overlap, _requirement("AC-1", first_words), _requirement("AC-2", 25))
    assert [(row.requirement_id, row.section_heading) for row in rows] == [("AC-1", "Checkout"), ("AC-2", "Checkout")]
    assert world.indexed == [_requirement("AC-1", first_words), _requirement("AC-2", 25)]


async def test_every_piece_of_a_very_long_requirement_carries_its_id(world, monkeypatch):
    rows = await _index(world, monkeypatch, 3, _requirement("AC-1", 10), _requirement("AC-2", 100), _requirement("AC-3", 10))
    assert [row.requirement_id for row in rows] == ["AC-1", "AC-2", "AC-2", "AC-3"]
    assert " ".join(world.indexed[1:3]) == _requirement("AC-2", 100)
    assert all(row.token_count <= 80 for row in rows)


@pytest.mark.xfail(strict=True, reason=(
    "BUG: _split_into_chunks reads the requirement id at the start of the piece, where the repeated words of the one "
    "before stand: with the default overlap of 50 only the first requirement of a section keeps its id, and the others "
    "are missing from the known requirements and their gaps"))
async def test_a_requirement_keeps_its_id_when_the_piece_starts_with_repeated_words(world, monkeypatch):
    rows = await _index(world, monkeypatch, 3, *[_requirement(f"AC-{n}", 25) for n in (1, 2, 3)])
    assert [row.requirement_id for row in rows] == ["AC-1", "AC-2", "AC-3"]
