"""PostgreSQL locking, admission and lease behavior against an isolated schema."""

import asyncio
import os
import uuid
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from motor.motor_asyncio import AsyncIOMotorClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db import mongo, postgres
from app.models.postgres import PipelineEventOutbox
from app.services import pipeline_event_admission, pipeline_event_delivery, pipeline_event_log


pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def postgres_outbox(monkeypatch):
    dsn = os.environ.get("TESTLOOKUP_POSTGRES_TEST_DSN")
    if not dsn:
        pytest.skip("requires a disposable PostgreSQL DSN")
    schema = f"pipeline_event_fixture_{uuid.uuid4().hex}"
    admin = create_async_engine(dsn)
    engine = create_async_engine(dsn, connect_args={"server_settings": {"search_path": schema}})
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(pipeline_event_log, "get_session_factory", lambda: factory)
    monkeypatch.setattr(postgres, "get_session_factory", lambda: factory)
    project, run, pipeline = (uuid.uuid4() for _ in range(3))
    try:
        async with admin.begin() as db:
            await db.execute(text(f"CREATE SCHEMA {schema}"))
        async with engine.begin() as db:
            await db.execute(text("CREATE TABLE projects (id uuid PRIMARY KEY)"))
            await db.execute(text("CREATE TABLE test_runs (id uuid PRIMARY KEY, project_id uuid)"))
            await db.execute(text("CREATE TABLE agent_pipeline_runs (id uuid PRIMARY KEY, test_run_id uuid)"))
            await db.execute(text("CREATE TABLE test_cases (id uuid PRIMARY KEY, test_run_id uuid)"))
            await db.execute(text("INSERT INTO projects VALUES (:project)"), {"project": project})
            await db.execute(text("INSERT INTO test_runs VALUES (:run, :project)"), {"run": run, "project": project})
            await db.execute(text("INSERT INTO agent_pipeline_runs VALUES (:pipeline, :run)"), {
                "pipeline": pipeline, "run": run,
            })
            await db.run_sync(PipelineEventOutbox.__table__.create)
        yield factory, project, pipeline
    finally:
        await engine.dispose()
        async with admin.begin() as db:
            await db.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        await admin.dispose()


async def test_project_purge_fence_global_capacity_and_single_claim(postgres_outbox, monkeypatch):
    factory, project, pipeline = postgres_outbox
    monkeypatch.setattr(pipeline_event_admission, "PIPELINE_EVENT_CAPACITY", 1)
    async with factory.begin() as purge:
        assert await pipeline_event_admission.lock_project_event_history(purge, project, exclusive=True)
        assert not await pipeline_event_log.emit_event(str(pipeline), "decision_made")

    # Separate producers cannot both take the last admission slot.
    results = await asyncio.gather(*[
        pipeline_event_log.emit_event(str(pipeline), "decision_made") for _ in range(5)
    ])
    assert results.count(True) == 1
    claims = await asyncio.gather(
        pipeline_event_delivery._claim_one(), pipeline_event_delivery._claim_one(),
    )
    assert sum(claim is not None for claim in claims) == 1
    async with factory() as db:
        row = (await db.scalars(select(PipelineEventOutbox))).one()
    assert row.status == "sending" and row.attempts == 1


async def _setting(db) -> str:
    return await db.scalar(text("SELECT current_setting('statement_timeout')"))


async def test_a_stalled_event_leaves_the_callers_transaction_usable(postgres_outbox, monkeypatch):
    """The event is optional: when its table is locked for too long, only the event is dropped."""
    factory, _, pipeline = postgres_outbox
    monkeypatch.setattr(pipeline_event_log, "_ADMISSION_SECONDS", 0.3)
    before, after = uuid.uuid4(), uuid.uuid4()
    insert = text("INSERT INTO projects VALUES (:id)")
    backend = text("SELECT pg_backend_pid()")
    async with factory() as blocker, factory() as caller:
        await blocker.execute(text("LOCK TABLE pipeline_event_outbox IN ACCESS EXCLUSIVE MODE"))
        await caller.execute(insert, {"id": before})
        connection = await caller.scalar(backend)
        # The outer limit only ends the test if the event waits for the lock without one.
        async with asyncio.timeout(20):
            assert not await pipeline_event_log.emit_event(str(pipeline), "stage_completed", db=caller)
        assert await caller.scalar(backend) == connection
        assert await _setting(caller) == "0"
        await caller.execute(insert, {"id": after})
        await caller.commit()
        await blocker.rollback()
    async with factory() as db:
        kept = select(func.count()).select_from(text("projects")).where(text("id IN (:a, :b)"))
        assert await db.scalar(kept, {"a": before, "b": after}) == 2
        assert (await db.scalars(select(PipelineEventOutbox))).all() == []


@pytest.mark.parametrize("admitted", [True, False])
@pytest.mark.parametrize(("own", "during"), [("0", "300ms"), ("7s", "300ms"), ("120ms", "120ms")])
async def test_the_event_limit_ends_with_the_event(postgres_outbox, monkeypatch, own, during, admitted):
    """A limit set in a savepoint outlives it, so it has to be handed back; a stricter one of the caller's stays."""
    factory, _, pipeline = postgres_outbox
    monkeypatch.setattr(pipeline_event_log, "_ADMISSION_SECONDS", 0.3)
    if not admitted:
        monkeypatch.setattr(pipeline_event_admission, "PIPELINE_EVENT_CAPACITY", 0)
    seen = []
    stage = pipeline_event_log.stage_pipeline_event

    async def watched(db, **event):
        seen.append(await _setting(db))
        await stage(db, **event)

    monkeypatch.setattr(pipeline_event_log, "stage_pipeline_event", watched)
    async with factory() as caller:
        await caller.execute(text("SELECT set_config('statement_timeout', :own, true)"), {"own": own})
        assert await pipeline_event_log.emit_event(str(pipeline), "stage_completed", db=caller) is admitted
        assert (seen, await _setting(caller)) == ([during], own)
        if own != "120ms":
            await caller.execute(text("SELECT pg_sleep(0.5)"))
        await caller.commit()
        # Nothing reaches the next transaction on this connection.
        assert await _setting(caller) == "0"
        assert len((await caller.scalars(select(PipelineEventOutbox))).all()) == admitted


async def test_postgres_and_mongo_recover_after_uncertain_receipt(postgres_outbox, monkeypatch):
    uri = os.environ.get("TESTLOOKUP_MONGO_EVENT_TEST_URI")
    if not uri:
        pytest.skip("requires a disposable MongoDB URI")
    factory, _, pipeline = postgres_outbox
    client = AsyncIOMotorClient(uri, serverSelectionTimeoutMS=3000)
    database = client[f"pipeline_event_fixture_{uuid.uuid4().hex}"]
    monkeypatch.setattr(mongo, "get_mongo_db", lambda: database)
    monkeypatch.setattr(pipeline_event_log, "get_mongo_db", lambda: database)
    identity = uuid.uuid4()
    try:
        await client.admin.command("ping")
        assert await pipeline_event_log.emit_event(str(pipeline), "decision_made", event_id=identity)
        assert (await pipeline_event_delivery.relay_pipeline_events())["delivered"] == 1
        original = await database.pipeline_event_log.find_one({"_id": str(identity)})
        assert original["event_id"] == str(identity)

        # Simulate a lost SQL acknowledgement after Mongo committed the event.
        async with factory.begin() as db:
            row = await db.get(PipelineEventOutbox, identity)
            row.status = "pending"
            row.delivered_at = None
            row.next_attempt_at = datetime.now(timezone.utc)
        assert (await pipeline_event_delivery.relay_pipeline_events())["delivered"] == 1
        assert await database.pipeline_event_log.find_one({"_id": str(identity)}) == original
        assert await database.pipeline_event_log.count_documents({}) == 1
        assert [event["event_id"] for event in await pipeline_event_log.get_pipeline_timeline(str(pipeline))] == [
            str(identity),
        ]
    finally:
        await client.drop_database(database.name)
        client.close()
