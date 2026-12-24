"""On real PostgreSQL: a source and a memory whose vectors were lost with ChromaDB come back.

``tests/regression/test_vectors_lost_with_chromadb_are_rebuilt.py`` covers the
behaviour on SQLite. This runs the scheduled jobs' statements, and the savepoint
around a failed rebuild, on the database the product uses.

Requires ``TESTLOOKUP_POSTGRES_TEST_DSN``. Every row lives under one fresh
project, removed (cascade) at teardown.
"""
from __future__ import annotations

import os
import uuid
from unittest.mock import MagicMock

import pytest
from chromadb.api.models.Collection import Collection
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services import agent_memory_service as memories
from tests.regression import test_vectors_lost_with_chromadb_are_rebuilt as shared

pytest.importorskip("asyncpg")

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

RUN = uuid.uuid4()
chroma = shared.chroma


@pytest.fixture
async def knowledge(chroma, monkeypatch, tmp_path):
    from app.db import postgres as app_postgres
    from app.models.postgres import Project, TestRun

    dsn = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    await app_postgres.dispose_engine_for_loop()
    engine = create_async_engine(dsn, pool_size=2, max_overflow=0)  # a worker's pool on the smallest install
    session = async_sessionmaker(engine, expire_on_commit=False)
    tag = f"lost-vectors-{uuid.uuid4().hex[:8]}"
    async with session() as db:
        db.add(Project(id=shared.PROJECT, name=tag, slug=tag, is_active=True))
        await db.flush()
        db.add(TestRun(id=RUN, project_id=shared.PROJECT, build_number=tag, jenkins_job=tag, ingestion_source="unknown"))
        await db.commit()
    try:
        yield shared.Knowledge(session, monkeypatch, tmp_path)
    finally:
        async with session() as db:
            await db.execute(delete(Project).where(Project.id == shared.PROJECT))
            await db.commit()
        await engine.dispose()
        await app_postgres.dispose_engine_for_loop()


async def test_a_restored_source_and_memory_are_found_again(knowledge, chroma, monkeypatch):
    source_id = await knowledge.add_document(shared.TWO_SECTIONS)
    await knowledge.sync(source_id)
    memory_id = await shared.remember(knowledge, "Checkout times out", run_id=RUN)
    before = await knowledge.vector_ids(source_id)
    chroma.lose_everything()

    with monkeypatch.context() as outage:
        outage.setattr(Collection, "upsert", MagicMock(side_effect=RuntimeError("no space left on device")))
        with pytest.raises(RuntimeError, match="no space left"):
            await knowledge.sync(source_id)
    assert await knowledge.vector_ids(source_id) == before
    assert source_id in await knowledge.lost()

    assert (await knowledge.sync(source_id, "scheduled"))["status"] == "synced"
    assert await knowledge.search() == shared.TWO_CHUNKS
    assert source_id not in await knowledge.lost()

    assert await shared.recall(knowledge) == set()
    assert await memories.reindex_lost_memories() >= 1  # other modules can have left memories in this database
    assert await shared.recall(knowledge) == {memory_id}
