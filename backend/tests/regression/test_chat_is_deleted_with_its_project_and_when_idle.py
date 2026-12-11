"""Chat conversations do not outlive their project, and can expire when idle.

A conversation holds what a person asked about a project and the assistant's
answers. Deleting the project kept all of it (the key was SET NULL), and
nothing ever removed an old conversation.
"""
from __future__ import annotations

import importlib
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.models.postgres import ChatMessage, ChatSession
from app.services import chat_retention

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def test_the_models_key_cascades_and_the_migration_changes_it_both_ways():
    key = next(iter(ChatSession.__table__.c.project_id.foreign_keys))
    assert key.column.table.name == "projects" and key.ondelete == "CASCADE"

    migration = importlib.import_module("migrations.versions.0278_chat_sessions_follow_their_project")
    assert (migration.revision, migration.down_revision) == ("0278", "0277")
    source = Path(migration.__file__).read_text()
    assert '_replace("CASCADE")' in source and '_replace("SET NULL")' in source
    assert "NOT VALID" in source and "VALIDATE CONSTRAINT" in source


@pytest.fixture
async def db():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _enforce_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as conn:
        # The two chat tables alone, without their keys to users and projects.
        await conn.exec_driver_sql(
            "CREATE TABLE chat_sessions (id CHAR(32) PRIMARY KEY, user_id CHAR(32) NOT NULL, project_id CHAR(32), "
            "active_test_run_id CHAR(32), active_report_id VARCHAR(64), active_report_version INTEGER, "
            "title VARCHAR(500), created_at DATETIME, updated_at DATETIME)"
        )
        await conn.exec_driver_sql(
            "CREATE TABLE chat_messages (id CHAR(32) PRIMARY KEY, session_id CHAR(32) NOT NULL "
            "REFERENCES chat_sessions (id) ON DELETE CASCADE, role VARCHAR(20) NOT NULL, content TEXT NOT NULL, "
            "sources JSON, created_at DATETIME)"
        )
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def _conversation(db, *, touched: datetime, last_message: datetime | None) -> uuid.UUID:
    session = ChatSession(id=uuid.uuid4(), user_id=uuid.uuid4(), created_at=touched, updated_at=touched)
    db.add(session)
    await db.flush()
    if last_message is not None:
        db.add(ChatMessage(id=uuid.uuid4(), session_id=session.id, role="user", content="why did it fail?",
                           created_at=last_message))
    await db.commit()
    return session.id


async def _left(db) -> tuple[set[uuid.UUID], int]:
    sessions = set((await db.execute(select(ChatSession.id))).scalars().all())
    messages = (await db.execute(select(func.count()).select_from(ChatMessage))).scalar_one()
    return sessions, messages


async def test_nothing_is_deleted_unless_a_period_is_set(db, monkeypatch):
    assert type(settings).model_fields["CHAT_RETENTION_DAYS"].default == 0
    monkeypatch.setattr(settings, "CHAT_RETENTION_DAYS", 0)
    old = await _conversation(db, touched=NOW - timedelta(days=4000), last_message=NOW - timedelta(days=4000))
    assert await chat_retention.purge_idle_conversations(db, now=NOW) == 0
    assert await _left(db) == ({old}, 1)


async def test_an_idle_conversation_goes_with_its_messages_and_a_used_one_stays(db, monkeypatch):
    monkeypatch.setattr(settings, "CHAT_RETENTION_DAYS", 90)
    idle = await _conversation(db, touched=NOW - timedelta(days=200), last_message=NOW - timedelta(days=120))
    empty = await _conversation(db, touched=NOW - timedelta(days=91), last_message=None)
    # Started long ago, but someone wrote in it last week.
    used = await _conversation(db, touched=NOW - timedelta(days=200), last_message=NOW - timedelta(days=7))
    recent = await _conversation(db, touched=NOW - timedelta(days=89), last_message=NOW - timedelta(days=89))

    assert await chat_retention.purge_idle_conversations(db, now=NOW) == 2
    await db.commit()

    sessions, messages = await _left(db)
    assert sessions == {used, recent} and idle not in sessions and empty not in sessions
    assert messages == 2
    assert await chat_retention.purge_idle_conversations(db, now=NOW) == 0


def test_the_hourly_task_runs_the_purge_and_owns_the_commit():
    from app.worker import tasks

    source = Path(tasks.__file__).read_text()
    step = source[source.index("idle_chat = None"):source.index("sealed_audit = None")]
    assert "chat_retention.purge_idle_conversations(chat_db)" in step and "await chat_db.commit()" in step
    assert "commit(" not in Path(chat_retention.__file__).read_text()
