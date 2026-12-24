"""A real in-memory database and a tiny Redis for tests that run Celery task bodies.

The tasks open their own ``AsyncSessionLocal`` and run on the worker's loop, so
the tests here are synchronous: they seed with ``db.run(...)``, call the real
task, and read the rows back on a NEW session. A task that forgets to commit
therefore leaves nothing to read, which a mocked session cannot show.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from sqlalchemy import event, select
from sqlalchemy import types as sqltypes
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import DATETIME as SQLITE_DATETIME
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool

from app.models.postgres import Base, Project
from tests.session_factory_fakes import use_sessions


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


class _AwareDateTime(SQLITE_DATETIME):
    """PostgreSQL returns aware timestamps; SQLite must too, or comparisons raise."""

    def result_processor(self, dialect: Any, coltype: Any) -> Any:
        inner = super().result_processor(dialect, coltype)

        def process(value: Any) -> Any:
            parsed = inner(value) if inner is not None else value
            if isinstance(parsed, datetime) and parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed

        return process


class TaskDb:
    """An in-memory SQLite database with the named tables, for sync tests."""

    def __init__(self, tables: Iterable[str], monkeypatch: Any) -> None:
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///:memory:", poolclass=StaticPool,
            connect_args={"check_same_thread": False},
        )
        dialect = self.engine.sync_engine.dialect
        dialect.colspecs = {**dialect.colspecs, sqltypes.DateTime: _AwareDateTime}

        @event.listens_for(self.engine.sync_engine, "connect")
        def _no_implicit_begin(connection: Any, _record: Any) -> None:
            connection.isolation_level = None

        @event.listens_for(self.engine.sync_engine, "begin")
        def _begin(connection: Any) -> None:
            connection.exec_driver_sql("BEGIN")

        chosen = [Base.metadata.tables[name] for name in tables]
        for table in chosen:
            for column in table.columns:
                default = getattr(column.server_default, "arg", None)
                if "::" in str(default) or "gen_random" in str(default):
                    monkeypatch.setattr(column, "server_default", None)
            # SQLite cannot parse PostgreSQL's regular-expression CHECKs.
            monkeypatch.setattr(table, "constraints", {
                rule for rule in table.constraints if " ~ " not in str(getattr(rule, "sqltext", ""))})
            # Only a unique index changes behaviour; the others may use PostgreSQL syntax.
            monkeypatch.setattr(table, "indexes", {index for index in table.indexes if index.unique})
            for index in table.indexes:
                # A partial unique index must stay partial, not become a full one.
                where = index.dialect_options["postgresql"]["where"]
                if where is not None:
                    monkeypatch.setitem(index.dialect_options["sqlite"], "where", where)
        # The same options as app.db.postgres.get_session_factory.
        self.session: Callable[[], AsyncSession] = async_sessionmaker(
            self.engine, expire_on_commit=False, autoflush=False,
        )

        async def _create() -> None:
            async with self.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all, tables=chosen)

        self.run(_create())
        use_sessions(monkeypatch, self.session)

    @staticmethod
    def run(coro: Any) -> Any:
        return asyncio.run(coro)

    def add(self, *rows: Any) -> None:
        async def _add() -> None:
            async with self.session() as db:
                db.add_all(rows)
                await db.commit()

        self.run(_add())

    def all(self, model: Any, *where: Any) -> list[Any]:
        async def _all() -> list[Any]:
            async with self.session() as db:
                return list((await db.execute(select(model).where(*where))).scalars().all())

        return self.run(_all())

    def project(self, slug: str, *, active: bool = True) -> uuid.UUID:
        pid = uuid.uuid4()
        self.add(Project(id=pid, name=f"Project {slug}", slug=slug, is_active=active))
        return pid

    def close(self) -> None:
        self.run(self.engine.dispose())


class LockRedis:
    """``SET NX`` with an owner, as the dedup lock uses it."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttl: dict[str, int] = {}
        self.lists: dict[str, list[str]] = {}
        self.stream: list[dict[str, Any]] = []

    async def set(self, key: str, value: str, ex: int | None = None, nx: bool = False) -> bool | None:
        if nx and key in self.data:
            return None
        self.data[key] = value
        if ex is not None:
            self.ttl[key] = ex
        return True

    async def get(self, key: str) -> bytes | None:
        value = self.data.get(key)
        return value.encode() if value is not None else None

    async def expire(self, key: str, seconds: int) -> bool:
        self.ttl[key] = seconds
        return key in self.data

    async def delete(self, *keys: str) -> int:
        return sum(self.data.pop(key, None) is not None for key in keys)

    async def xadd(self, _name: str, fields: dict[str, Any], **_options: Any) -> str:
        self.stream.append(fields)
        return "1-0"
