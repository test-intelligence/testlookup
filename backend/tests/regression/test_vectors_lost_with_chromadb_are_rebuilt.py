"""What is in PostgreSQL and not in ChromaDB any more is indexed again.

Every backup leaves ChromaDB out on purpose. After a restore onto a new
machine, or after its volume was lost, PostgreSQL still had the rows of every
knowledge source and its chunks, and the ``knowledge_chunks`` collection was
empty. ``run_sync`` skipped a source whose content had not changed, so nothing
indexed it again: the source read ``synced`` and no search found it. The
vectors of agent memories were written only when a memory was saved.

These tests run the real sync, retrieval and SQL (SQLite) against a real
in-process ChromaDB. Only the embedding model is replaced (no download).
"""
from __future__ import annotations

import asyncio
import socket
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import chromadb
import pytest
from chromadb.api.models.Collection import Collection
from chromadb.config import Settings as ChromaSettings
from chromadb.utils import embedding_functions
from chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2 import ONNXMiniLM_L6_V2
from sqlalchemy import select

from app.core.config import settings
from app.db import storage
from app.models.postgres import (
    AgentMemoryEntry, Base, GenerationCaseSource, KnowledgeChunk, KnowledgeSource, KnowledgeSyncEvent,
)
from app.services import agent_memory_service as memories
from app.services import chroma_collections as cc
from app.services import knowledge_chunking_service as chunking
from app.services.embedding_function import DEFAULT_EMBEDDER
from app.services.knowledge_sync_service import list_sources_missing_vectors, run_sync
from app.services.rag_retrieval_service import retrieve_chunks
from app.worker import tasks
from tests.test_subject_erasure_service import _sqlite_safe, maker as _sqlite_maker

pytestmark = pytest.mark.regression

maker = pytest.fixture(name="maker")(_sqlite_maker.__wrapped__)  # type: ignore[attr-defined]

PROJECT = uuid.uuid4()
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
TWO_SECTIONS = "## Login\nREQ-1: A locked account cannot sign in.\n\n## Checkout\nREQ-2: The cart shows the order total.\n"
TWO_CHUNKS = ["REQ-1: A locked account cannot sign in.", "REQ-2: The cart shows the order total."]


@pytest.fixture
def chroma(monkeypatch):
    """An empty ChromaDB of its own for each test, opened the way the app opens it."""
    embedded: list[str] = []

    def embed(_self, input):  # noqa: A002 - chromadb's own argument name
        embedded.extend(input)
        return [[0.1] * 384 for _ in input]

    monkeypatch.setattr(ONNXMiniLM_L6_V2, "__call__", embed)
    # Creating a collection registers the app's function as "default": put chromadb's back.
    monkeypatch.setitem(
        embedding_functions.known_embedding_functions, "default",
        embedding_functions.known_embedding_functions.get("default"),
    )
    # The in-process store is shared by every client, so the collections carry a prefix of their own.
    generation = cc.Generation(f"t{uuid.uuid4().hex[:7]}", DEFAULT_EMBEDDER)
    monkeypatch.setattr(cc, "current_generations", AsyncMock(return_value=cc.Generations(generation, None, ())))
    client = chromadb.EphemeralClient(ChromaSettings(anonymized_telemetry=False))
    monkeypatch.setattr("app.db.chroma.get_configured_chroma_client", AsyncMock(return_value=client))

    def lose_everything() -> None:
        for collection in client.list_collections():
            if collection.name.startswith(generation.prefix):
                client.delete_collection(collection.name)

    yield SimpleNamespace(client=client, generation=generation, embedded=embedded, lose_everything=lose_everything)
    lose_everything()


class Knowledge:
    """Knowledge sources in a database and an object store that both outlive ChromaDB."""

    def __init__(self, session: Any, monkeypatch: pytest.MonkeyPatch, folder: Any) -> None:
        monkeypatch.setattr(settings, "LOCAL_STORAGE_PATH", str(folder))
        self.documents = storage.LocalStorageProvider()
        self.session = session
        monkeypatch.setattr(storage, "get_storage_provider", lambda: self.documents)
        monkeypatch.setattr("app.services.feature_flags.is_enabled", AsyncMock(return_value=True))
        monkeypatch.setattr("app.services.activity.service.record", AsyncMock())
        monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", session)

    async def add_document(self, text: str) -> uuid.UUID:
        source = KnowledgeSource(
            id=uuid.uuid4(), project_id=PROJECT, source_type="uploaded_document", title="Rules",
            canonical_url=f"{PROJECT}/{uuid.uuid4()}.txt",
        )
        await self.write(source.canonical_url, text)
        async with self.session() as db:
            db.add(source)
            await db.commit()
        return source.id

    async def write(self, key: str, text: str) -> None:
        await self.documents.put_object(key=key, content=text.encode(), bucket=settings.KNOWLEDGE_DOCS_BUCKET)

    async def sync(self, source_id: uuid.UUID, trigger: str = "manual") -> dict:
        async with self.session() as db:
            return await run_sync(db, await db.get(KnowledgeSource, source_id), trigger=trigger)

    async def search(self) -> list[str]:
        async with self.session() as db:
            return sorted(c.chunk_text for c in await retrieve_chunks(db, PROJECT, "any question", top_k=50))

    async def source(self, source_id: uuid.UUID) -> KnowledgeSource:
        async with self.session() as db:
            return await db.get(KnowledgeSource, source_id)

    async def vector_ids(self, source_id: uuid.UUID) -> list[str]:
        """The vectors PostgreSQL has on record for a source."""
        async with self.session() as db:
            return list((await db.scalars(select(KnowledgeChunk.vector_id).where(
                KnowledgeChunk.source_id == source_id, KnowledgeChunk.is_active.is_(True),
            ).order_by(KnowledgeChunk.chunk_index))).all())

    async def lost(self) -> list[uuid.UUID]:
        async with self.session() as db:
            return await list_sources_missing_vectors(db)

    async def events(self, source_id: uuid.UUID) -> list[str]:
        async with self.session() as db:
            return list((await db.scalars(select(KnowledgeSyncEvent.status).where(
                KnowledgeSyncEvent.source_id == source_id,
            ))).all())


@pytest.fixture
async def knowledge(maker, chroma, monkeypatch, tmp_path):
    tables = [model.__table__ for model in (
        KnowledgeSource, KnowledgeChunk, KnowledgeSyncEvent, GenerationCaseSource, AgentMemoryEntry,
    )]
    for table in tables:
        _sqlite_safe(table, monkeypatch)
    async with maker.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)
    return Knowledge(maker.session, monkeypatch, tmp_path)


async def test_an_unchanged_source_is_indexed_again_when_its_vectors_are_gone(knowledge, chroma):
    source_id = await knowledge.add_document(TWO_SECTIONS)
    assert (await knowledge.sync(source_id))["status"] == "synced"
    assert await knowledge.search() == TWO_CHUNKS

    chroma.lose_everything()  # what a restore onto a new machine finds
    assert await knowledge.search() == []

    again = await knowledge.sync(source_id)

    assert await knowledge.search() == TWO_CHUNKS
    assert (again["status"], again["content_changed"], again["chunk_count"]) == ("synced", False, 2)


async def test_an_unchanged_source_is_still_skipped_while_its_vectors_are_there(knowledge, chroma):
    source_id = await knowledge.add_document(TWO_SECTIONS)
    await knowledge.sync(source_id)
    before = await knowledge.vector_ids(source_id)
    chroma.embedded.clear()

    assert (await knowledge.sync(source_id))["status"] == "skipped"

    assert chroma.embedded == []
    assert await knowledge.vector_ids(source_id) == before
    assert await knowledge.lost() == []


# -- ChromaDB cannot be asked: that is not "missing" --------------------------


def _is_down(monkeypatch):
    async def connect():
        with socket.socket() as held:  # bound and not listening: refused, whatever else runs here
            held.bind(("127.0.0.1", 0))
            return await asyncio.to_thread(chromadb.HttpClient, host="127.0.0.1", port=held.getsockname()[1])

    monkeypatch.setattr("app.db.chroma.get_configured_chroma_client", connect)


def _fails_the_lookup(monkeypatch):
    monkeypatch.setattr(Collection, "get", MagicMock(side_effect=RuntimeError("database is locked")))


def _answers_something_else(monkeypatch):
    monkeypatch.setattr(Collection, "get", MagicMock(return_value={"error": "starting up"}))


def _does_not_answer_in_time(monkeypatch):
    def late(*_args, **_kwargs):
        time.sleep(0.5)
        return {"ids": []}

    monkeypatch.setattr(cc, "LOOKUP_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(Collection, "get", late)


def _generation_in_use_is_unknown(monkeypatch):
    unknown = cc.Generations(cc.LEGACY_GENERATION, None, (), known=False)
    monkeypatch.setattr(cc, "current_generations", AsyncMock(return_value=unknown))


@pytest.mark.parametrize("chromadb_problem", [
    _is_down, _fails_the_lookup, _answers_something_else, _does_not_answer_in_time, _generation_in_use_is_unknown,
])
async def test_nothing_is_indexed_again_when_chromadb_cannot_be_asked(
    knowledge, chroma, monkeypatch, chromadb_problem,
):
    source_id = await knowledge.add_document(TWO_SECTIONS)
    await knowledge.sync(source_id)
    await remember(knowledge, "Checkout times out")
    before = await knowledge.vector_ids(source_id)
    chroma.embedded.clear()

    with monkeypatch.context() as outage:
        chromadb_problem(outage)
        assert (await knowledge.sync(source_id))["status"] == "skipped"
        assert await knowledge.lost() == []
        assert await memories.reindex_lost_memories() == 0

    assert chroma.embedded == []
    assert await knowledge.vector_ids(source_id) == before
    assert await knowledge.search() == TWO_CHUNKS


# -- What counts as missing ---------------------------------------------------


async def test_one_missing_vector_is_enough(knowledge, chroma):
    source_id = await knowledge.add_document(TWO_SECTIONS)
    await knowledge.sync(source_id)
    collection = await chunking._get_or_create_knowledge_collection()
    collection.delete(ids=(await knowledge.vector_ids(source_id))[1:])

    assert (await knowledge.sync(source_id))["status"] == "synced"
    assert await knowledge.search() == TWO_CHUNKS
    assert collection.count() == 2


async def test_an_older_chromadb_volume_does_not_pass_for_the_current_one(knowledge, chroma):
    """Restored next to an older volume, the database names vectors that volume never had."""
    source_id = await knowledge.add_document("REQ-1: The first version of the rule.")
    await knowledge.sync(source_id)
    collection = await chunking._get_or_create_knowledge_collection()
    older = collection.get(include=["embeddings", "documents", "metadatas"])
    await knowledge.write((await knowledge.source(source_id)).canonical_url, TWO_SECTIONS)
    await knowledge.sync(source_id)
    collection.delete(ids=await knowledge.vector_ids(source_id))
    collection.add(**{key: older[key] for key in ("ids", "embeddings", "documents", "metadatas")})
    assert await knowledge.lost() == [source_id]

    assert (await knowledge.sync(source_id))["status"] == "synced"
    assert await knowledge.search() == TWO_CHUNKS
    assert collection.count() == 2


async def test_a_source_that_was_archived_is_indexed_again_after_it_is_brought_back(knowledge, chroma):
    source_id = await knowledge.add_document(TWO_SECTIONS)
    await knowledge.sync(source_id)
    async with knowledge.session() as db:
        await chunking.retire_chunks_for_source(db, source_id)  # what archiving does
        await db.commit()

    assert (await knowledge.sync(source_id))["status"] == "synced"
    assert await knowledge.search() == TWO_CHUNKS


async def test_a_rebuild_that_fails_is_tried_again(knowledge, chroma, monkeypatch):
    source_id = await knowledge.add_document(TWO_SECTIONS)
    await knowledge.sync(source_id)
    before = await knowledge.vector_ids(source_id)
    chroma.lose_everything()

    with monkeypatch.context() as outage:
        outage.setattr(Collection, "upsert", MagicMock(side_effect=RuntimeError("no space left on device")))
        with pytest.raises(RuntimeError, match="no space left"):
            await knowledge.sync(source_id)

    assert (await knowledge.source(source_id)).sync_status == "failed"
    assert await knowledge.vector_ids(source_id) == before  # requirement links are read from these rows
    assert await knowledge.lost() == [source_id]
    assert (await knowledge.sync(source_id))["status"] == "synced"
    assert await knowledge.search() == TWO_CHUNKS


# -- The scheduled re-sync ----------------------------------------------------


async def run_task(task: Any, monkeypatch) -> dict:
    """Run a Celery task's own code, its coroutine on this test's loop."""
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        tasks, "_run_async", lambda coro: asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=60),
    )
    return await asyncio.to_thread(task.run)


async def add_indexed(knowledge: Knowledge, **values: Any) -> uuid.UUID:
    """A source that was indexed at some time, and one chunk row whose vector ChromaDB does not have."""
    source = KnowledgeSource(**{
        "id": uuid.uuid4(), "project_id": PROJECT, "source_type": "uploaded_document", "title": "Rules",
        "canonical_url": str(uuid.uuid4()), "sync_status": "synced", "last_synced_at": datetime.now(timezone.utc),
        "is_archived": False, **values,
    })
    async with knowledge.session() as db:
        db.add(source)
        await db.flush()
        db.add(KnowledgeChunk(
            id=uuid.uuid4(), source_id=source.id, project_id=PROJECT, vector_id=str(uuid.uuid4()),
            chunk_index=0, chunk_text_preview="Rule", token_count=1, sync_version=1, is_active=True,
        ))
        await db.commit()
    return source.id


async def test_the_scheduled_resync_brings_a_restored_document_back(knowledge, chroma, monkeypatch):
    """An uploaded document is never stale, so nobody but this task would sync it again."""
    lost = await knowledge.add_document(TWO_SECTIONS)
    await knowledge.sync(lost)
    chroma.lose_everything()
    intact = await knowledge.add_document("REQ-9: Added after the restore.")
    await knowledge.sync(intact)
    queued = MagicMock()
    monkeypatch.setattr(tasks.sync_knowledge_source, "apply_async", queued)

    result = await run_task(tasks.resync_stale_knowledge_sources, monkeypatch)

    assert (result["enqueued"], result["vectors_missing"], result["total_stale"]) == (1, 1, 0)
    assert [call.kwargs["kwargs"] for call in queued.call_args_list] == [{"source_id": str(lost), "trigger": "scheduled"}]
    await knowledge.sync(lost, "scheduled")
    assert await knowledge.search() == sorted([*TWO_CHUNKS, "REQ-9: Added after the restore."])


async def test_the_scheduled_resync_leaves_room_for_stale_sources(knowledge, monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    long_ago = NOW - timedelta(days=90)
    second = await add_indexed(knowledge, updated_at=NOW)
    first = await add_indexed(knowledge, updated_at=long_ago)  # left alone for longest
    stale = await add_indexed(
        knowledge, source_type="external_url", last_synced_at=long_ago, updated_at=NOW + timedelta(days=1),
    )
    assert await knowledge.lost() == [first, second, stale]
    queued = MagicMock()
    monkeypatch.setattr(tasks.sync_knowledge_source, "apply_async", queued)
    monkeypatch.setattr(settings, "KNOWLEDGE_RESYNC_BATCH_CAP", 1)

    await run_task(tasks.resync_stale_knowledge_sources, monkeypatch)

    assert {call.kwargs["kwargs"]["source_id"] for call in queued.call_args_list} == {str(stale), str(first)}


async def test_sources_that_cannot_be_synced_now_are_not_asked_to(knowledge, monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    document = await add_indexed(knowledge)
    page = await add_indexed(knowledge, source_type="external_url")
    await add_indexed(knowledge, is_archived=True)
    await add_indexed(knowledge, sync_status="syncing")

    assert set(await knowledge.lost()) == {document, page}
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    assert await knowledge.lost() == [document]


# -- Agent memory -------------------------------------------------------------


async def remember(knowledge: Knowledge, signature: str | None, **values: Any) -> uuid.UUID:
    entry_id = uuid.uuid4()
    async with knowledge.session() as db:
        await memories.persist_memory_entries(db, [{
            "id": entry_id, "project_id": PROJECT, "run_id": uuid.uuid4(), "entity_type": "analysis",
            "entity_id": "1", "error_signature": signature, "failure_category": "PRODUCT_BUG", **values,
        }])
    return entry_id


async def recall(knowledge: Knowledge) -> set[uuid.UUID]:
    async with knowledge.session() as db:
        found = await memories.recall_similar(db, PROJECT, "any failure", limit=50)
    return {match["memory"].id for match in found}


async def indexed_memories() -> dict[str, tuple[str, dict]]:
    held = (await memories._get_or_create_collection()).get(include=["documents", "metadatas"])
    return {
        vector_id: (document, {key: value for key, value in metadata.items() if key != "indexed_at"})
        for vector_id, document, metadata in zip(held["ids"], held["documents"], held["metadatas"])
    }


async def test_agent_memories_are_recalled_again_after_chromadb_was_lost(knowledge, chroma):
    saved = {await remember(knowledge, "Checkout times out"), await remember(knowledge, "Login  FAILS")}
    before = await indexed_memories()
    chroma.lose_everything()
    assert await recall(knowledge) == set()

    assert await memories.reindex_lost_memories() == 2

    assert await recall(knowledge) == saved
    assert await indexed_memories() == before  # as they were written when they were saved

    chroma.embedded.clear()
    assert await memories.reindex_lost_memories() == 0  # the next hour: nothing to do
    assert chroma.embedded == []


async def test_only_memories_that_can_be_recalled_are_indexed_again(knowledge, chroma):
    kept = await remember(knowledge, "Checkout times out")
    await remember(knowledge, "Expired", expires_at=datetime.now(timezone.utc) - timedelta(days=1))
    await remember(knowledge, None)
    await remember(knowledge, "")
    replaced = await remember(knowledge, "Replaced")
    async with knowledge.session() as db:
        assert await memories.supersede_memory_entry(
            db, project_id=PROJECT, memory_entry_id=replaced, replacement_entry_id=kept,
        )
        await db.commit()
    chroma.lose_everything()

    assert await memories.reindex_lost_memories() == 1
    assert await recall(knowledge) == {kept}


async def test_hourly_runs_work_through_more_memories_than_one_run_takes(knowledge, chroma, monkeypatch):
    saved = {await remember(knowledge, f"Failure {number}") for number in range(5)}
    chroma.lose_everything()
    monkeypatch.setattr(memories, "_REINDEX_BATCH", 2)

    indexed = [await memories.reindex_lost_memories(now=NOW + timedelta(hours=hour)) for hour in range(3)]

    assert sorted(indexed) == [1, 2, 2]
    assert await recall(knowledge) == saved


def _hourly_job(monkeypatch, reindex: AsyncMock) -> AsyncMock:
    purge = AsyncMock(side_effect=lambda *_args, **_kwargs: {"projects": 0, "errors": 0})
    monkeypatch.setattr(tasks, "_run_async", asyncio.run)
    monkeypatch.setattr(tasks, "_retention_purge_sweep", purge)
    monkeypatch.setattr(memories, "reindex_lost_memories", reindex)
    # The other hourly steps need a database: each logs that it failed, and the job goes on.
    monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", MagicMock(side_effect=OSError("no database")))
    return purge


def test_the_hourly_job_indexes_lost_memories_after_the_purge(monkeypatch):
    reindex = AsyncMock(side_effect=lambda: purge.await_count and 3)
    purge = _hourly_job(monkeypatch, reindex)

    assert tasks.run_retention_purges.run()["agent_memories_reindexed"] == 3
    reindex.reset_mock()
    tasks.run_retention_purges.run(project_id=str(PROJECT))  # one project's purge, asked for by an administrator
    reindex.assert_not_awaited()


def test_the_purge_result_survives_a_failed_memory_rebuild(monkeypatch):
    _hourly_job(monkeypatch, AsyncMock(side_effect=RuntimeError("no space left on device")))

    result = tasks.run_retention_purges.run()

    assert result["projects"] == 0 and "agent_memories_reindexed" not in result
