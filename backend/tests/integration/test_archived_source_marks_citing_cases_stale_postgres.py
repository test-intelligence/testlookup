"""On real PostgreSQL: archiving a knowledge source marks every case that cites it.

Archiving and deleting a source both called ``mark_cases_stale_for_source``,
which marks a citation only when the source's content hash differs from the one
the citation recorded. An archive changes no content, so the hashes are equal
and no case was ever marked: a Draft kept citing a withdrawn source and nothing
said so. The one test of the archive path replaced that function with a mock.

Here the product's own ``update_source`` and ``delete_source`` run over rows
this file writes. Only the feature gate and the vector store are replaced.

Requires ``TESTLOOKUP_POSTGRES_TEST_DSN``. Every row lives under fresh projects,
removed (cascade) at teardown.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

pytest.importorskip("asyncpg")

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

HASH = "a" * 64
CHANGED = "Source content changed since generation"
ARCHIVED = "Source archived since generation"


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


class World:
    """Two projects' sources and the cases that cite them, changed the way the product does."""

    def __init__(self, engine, admin, project: uuid.UUID, foreign: uuid.UUID) -> None:
        self.engine, self.admin, self.project, self.foreign = engine, admin, project, foreign

    async def source(self, title: str, *, project: uuid.UUID | None = None) -> uuid.UUID:
        from app.models.postgres import KnowledgeSource

        source_id = uuid.uuid4()
        owner = project or self.project
        async with AsyncSession(self.engine) as db:
            db.add(KnowledgeSource(
                id=source_id, project_id=owner, source_type="uploaded_document", title=title,
                canonical_url=f"{owner}/{title}.txt", content_hash=HASH, sync_status="synced",
            ))
            await db.commit()
        return source_id

    async def case(self, title: str, *sources: uuid.UUID, project: uuid.UUID | None = None) -> uuid.UUID:
        """One Draft citing one chunk of each of ``sources`` (a source named twice is cited twice)."""
        from app.models.postgres import GenerationBatch, GenerationCaseSource, ManagedTestCase

        case_id, batch_id = uuid.uuid4(), uuid.uuid4()
        owner = project or self.project
        async with AsyncSession(self.engine) as db:
            db.add_all([
                ManagedTestCase(id=case_id, project_id=owner, title=title, status="draft", version=1),
                GenerationBatch(id=batch_id, project_id=owner, generation_mode="grounded", status="complete"),
            ])
            await db.flush()
            db.add_all([
                GenerationCaseSource(
                    batch_id=batch_id, case_id=case_id, source_id=source_id, chunk_vector_id=f"chunk-{index}",
                    source_content_hash_at_generation=HASH,
                )
                for index, source_id in enumerate(sources)
            ])
            await db.commit()
        return case_id

    async def change(self, action: str, source_id: uuid.UUID, **payload) -> None:
        """``update_source`` or ``delete_source`` as an admin, committed as the route does."""
        from app.services import knowledge_source_service as service

        gate = patch.object(service, "require_rag_enabled_async", AsyncMock())
        retire = patch(
            "app.services.knowledge_chunking_service.retire_chunks_for_source", AsyncMock(return_value=0)
        )
        async with AsyncSession(self.engine) as db:
            with gate, retire:
                if action == "delete":
                    await service.delete_source(db, source_id, self.admin)
                else:
                    await service.update_source(db, source_id, payload, self.admin)
            await db.commit()

    async def resynced(self, source_id: uuid.UUID, content_hash: str) -> int:
        """The source's content changed and its sync ran the content check."""
        from app.models.postgres import KnowledgeSource
        from app.services.rag_staleness_service import mark_cases_stale_for_source

        async with AsyncSession(self.engine) as db:
            source = await db.get(KnowledgeSource, source_id)
            source.content_hash = content_hash
            await db.flush()
            marked = await mark_cases_stale_for_source(db, source_id)
            await db.commit()
        return marked

    async def dismiss(self, case_id: uuid.UUID) -> None:
        from app.services.rag_staleness_service import dismiss_stale

        async with AsyncSession(self.engine) as db:
            await dismiss_stale(db, case_id)
            await db.commit()

    async def stale_list(self, project: uuid.UUID | None = None) -> dict[uuid.UUID, str]:
        """What the stale list shows a reviewer: each marked case and its reason."""
        from app.services.rag_staleness_service import get_stale_cases

        async with AsyncSession(self.engine) as db:
            items, total = await get_stale_cases(db, project or self.project, page=1, size=100)
        assert total == len(items)
        return {item.id: item.stale_reason for item in items}

    async def citations(self, case_id: uuid.UUID) -> list[tuple[uuid.UUID, bool, datetime | None]]:
        from app.models.postgres import GenerationCaseSource

        async with AsyncSession(self.engine) as db:
            rows = (await db.execute(
                select(
                    GenerationCaseSource.source_id, GenerationCaseSource.is_stale,
                    GenerationCaseSource.stale_detected_at,
                ).where(GenerationCaseSource.case_id == case_id).order_by(GenerationCaseSource.chunk_vector_id)
            )).all()
        return [tuple(row) for row in rows]

    async def archived(self, source_id: uuid.UUID) -> bool:
        from app.models.postgres import KnowledgeSource

        async with AsyncSession(self.engine) as db:
            return await db.scalar(select(KnowledgeSource.is_archived).where(KnowledgeSource.id == source_id))


@pytest.fixture
async def world():
    import app.db.postgres as app_postgres
    from app.models.postgres import Project, User, UserRole

    await app_postgres.dispose_engine_for_loop()
    engine = create_async_engine(_dsn(), pool_size=2, max_overflow=0)
    tag = uuid.uuid4().hex[:10]
    mine, foreign = uuid.uuid4(), uuid.uuid4()
    admin = User(
        id=uuid.uuid4(), username=f"stale-{tag}", email=f"stale-{tag}@example.test",
        hashed_password="not-a-password", role=UserRole.ADMIN,
    )
    async with AsyncSession(engine, expire_on_commit=False) as db:
        db.add_all([
            admin,
            Project(id=mine, name=f"stale-{tag}", slug=f"stale-{tag}", is_active=True),
            Project(id=foreign, name=f"stale-f-{tag}", slug=f"stale-f-{tag}", is_active=True),
        ])
        await db.commit()
    try:
        yield World(engine, admin, mine, foreign)
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM projects WHERE id IN (:a, :b)"), {"a": mine, "b": foreign})
            await conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": admin.id})
        await engine.dispose()
        await app_postgres.dispose_engine_for_loop()


@pytest.mark.parametrize("action", ["archive", "delete"])
async def test_withdrawing_a_source_marks_each_case_that_cites_it_and_no_other(world, action):
    withdrawn, kept = await world.source("withdrawn"), await world.source("kept")
    foreign_source = await world.source("foreign", project=world.foreign)
    once = await world.case("cites it once", withdrawn)
    twice = await world.case("cites two of its chunks", withdrawn, withdrawn)
    mixed = await world.case("cites it and another", kept, withdrawn)
    other = await world.case("cites another source", kept)
    foreign_case = await world.case("another project", foreign_source, project=world.foreign)
    assert await world.stale_list() == {}

    started = datetime.now(timezone.utc) - timedelta(seconds=5)
    if action == "delete":
        await world.change("delete", withdrawn)
    else:
        await world.change("update", withdrawn, is_archived=True)

    assert await world.archived(withdrawn) is True
    assert await world.stale_list() == {once: ARCHIVED, twice: ARCHIVED, mixed: ARCHIVED}
    assert await world.stale_list(world.foreign) == {}
    for case_id in (once, twice, mixed):
        for source_id, is_stale, detected in await world.citations(case_id):
            # The citation of the source that stayed is not marked.
            assert is_stale is (source_id == withdrawn), (case_id, source_id)
            assert (detected is not None and detected >= started) is (source_id == withdrawn)
    assert [row[1] for row in await world.citations(other)] == [False]
    assert [row[1] for row in await world.citations(foreign_case)] == [False]


async def test_a_change_that_withdraws_nothing_marks_nothing(world):
    source = await world.source("renamed")
    await world.case("cites it", source)

    await world.change("update", source, title="renamed again", classification="confidential")
    await world.change("update", source, is_archived=False)

    assert await world.archived(source) is False
    assert await world.stale_list() == {}


async def test_a_dismissed_mark_returns_only_when_the_source_is_withdrawn_again(world):
    source = await world.source("withdrawn twice")
    case = await world.case("cites it", source)

    await world.change("update", source, is_archived=True)
    assert await world.stale_list() == {case: ARCHIVED}
    first_seen = (await world.citations(case))[0][2]

    # A reviewer who rechecked the Draft clears its mark. Archiving or deleting
    # the already archived source is no new event, so the mark stays cleared.
    await world.dismiss(case)
    await world.change("update", source, is_archived=True)
    await world.change("delete", source)
    assert await world.stale_list() == {}
    assert await world.citations(case) == [(source, True, first_seen)]

    # Restored and withdrawn again: that is a new event, and the mark returns.
    await world.change("update", source, is_archived=False)
    assert await world.stale_list() == {}
    await world.change("delete", source)
    assert await world.stale_list() == {case: ARCHIVED}
    assert await world.citations(case) == [(source, True, first_seen)]


async def test_an_archive_marks_a_case_whose_content_mark_was_dismissed(world):
    source = await world.source("changed then withdrawn")
    case = await world.case("cites it", source)

    # The content check still does its own work: a changed hash marks the
    # case, and the same hash again marks nothing.
    assert await world.resynced(source, "b" * 64) == 1
    assert await world.stale_list() == {case: CHANGED}
    assert await world.resynced(source, "b" * 64) == 0
    changed_at = (await world.citations(case))[0][2]
    await world.dismiss(case)
    assert await world.stale_list() == {}

    await world.change("update", source, is_archived=True)

    assert await world.stale_list() == {case: ARCHIVED}
    assert await world.citations(case) == [(source, True, changed_at)]


async def test_the_content_check_alone_never_sees_an_archive(world):
    """Why the archive needs a check of its own: its content hash is the one each citation recorded."""
    from app.services.rag_staleness_service import mark_cases_stale_for_source

    source = await world.source("unchanged")
    case = await world.case("cites it", source)
    async with AsyncSession(world.engine) as db:
        assert await mark_cases_stale_for_source(db, source) == 0
        await db.commit()
    assert await world.stale_list() == {}
    assert [row[1] for row in await world.citations(case)] == [False]
