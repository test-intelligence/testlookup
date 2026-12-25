"""In-memory SQLite built from the real ORM models, for the agent tests in this folder.

Real constraints (NOT NULL, CHECK, unique indexes) stay on; only what SQLite cannot parse is dropped:
CHECKs that use a PostgreSQL operator, and expression / NULLS LAST indexes. JSONB is created as JSON.
``accept_str_uuids`` coerces a ``str`` id bound to a UUID column, and ``aware_datetimes`` reads a
``timestamptz`` column back in UTC; asyncpg does both.
"""
from __future__ import annotations

import uuid
import asyncio
from contextlib import asynccontextmanager
from datetime import timezone
from functools import lru_cache

from sqlalchemy import CheckConstraint, Column, DefaultClause, MetaData, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import DATETIME
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool
from sqlalchemy.sql import sqltypes

from app.models.postgres import Base


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type, _compiler, **_kw):
    return "JSON"


_PG_ONLY = (" ~ ", "::", "jsonb_", "char_length", "octet_length")


@lru_cache(maxsize=1)
def _sqlite_metadata() -> MetaData:
    copy = MetaData()
    for table in Base.metadata.tables.values():
        table.to_metadata(copy)
    for table in copy.tables.values():
        for constraint in list(table.constraints):
            if isinstance(constraint, CheckConstraint) and any(op in str(constraint.sqltext) for op in _PG_ONLY):
                table.constraints.discard(constraint)
        for column in table.columns:
            if column.server_default is not None and "::" in str(getattr(column.server_default, "arg", "")):
                column.server_default = DefaultClause(text(str(column.server_default.arg).split("::")[0]))
        for index in list(table.indexes):
            if not index.unique or not all(isinstance(expr, Column) for expr in index.expressions):
                table.indexes.discard(index)
            elif index.dialect_options["postgresql"].get("where") is not None:
                index.dialect_options["sqlite"]["where"] = index.dialect_options["postgresql"]["where"]
    return copy


@asynccontextmanager
async def sqlite_sessions(*models):
    """An ``async_sessionmaker`` over a fresh database holding the tables of ``models``."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    metadata = _sqlite_metadata()
    tables = [metadata.tables[model.__tablename__] for model in models]
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: metadata.create_all(sync, tables=tables))
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


def accept_str_uuids(monkeypatch) -> None:
    original = sqltypes.Uuid.bind_processor

    def bind_processor(self, dialect):
        process = original(self, dialect)
        if process is None or not self.as_uuid:
            return process
        return lambda value: process(uuid.UUID(value) if isinstance(value, str) else value)

    monkeypatch.setattr(sqltypes.Uuid, "bind_processor", bind_processor)


def aware_datetimes(monkeypatch) -> None:
    original = DATETIME.result_processor

    def result_processor(self, dialect, coltype):
        process = original(self, dialect, coltype)
        if not self.timezone:
            return process

        def aware(value):
            value = process(value) if process else value
            return value.replace(tzinfo=timezone.utc) if value is not None else None

        return aware

    monkeypatch.setattr(DATETIME, "result_processor", result_processor)


def one_at_a_time(sessions):
    """Sessions of different tasks wait for each other: SQLite ignores ``FOR UPDATE``, which production
    relies on to serialise parallel writers of one row. A nested session of the same task is let through."""
    lock, owner = asyncio.Lock(), []

    @asynccontextmanager
    async def session():
        if owner == [asyncio.current_task()]:
            async with sessions() as db:
                yield db
            return
        async with lock:
            owner[:] = [asyncio.current_task()]
            try:
                async with sessions() as db:
                    yield db
            finally:
                owner.clear()

    return session


class EventLog(list):
    """Records pipeline events as ``(type, stage, detail)``: the timeline an operator reads."""

    async def emit(self, _pipeline_run_id, event_type, *, stage_name=None, detail=None, **_kw):
        self.append((event_type, stage_name, detail or {}))
        return True

    def types(self, stage_name=None):
        return [event for event, stage, _ in self if stage_name is None or stage == stage_name]
