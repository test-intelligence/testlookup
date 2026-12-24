"""An in-memory SQLite copy of the schema plus an httpx wire for outbound-integration tests.

``open_world()`` keeps NOT NULL and UNIQUE constraints (a mock cannot see either); PostgreSQL-only
types become JSON. ``Wire`` answers requests in-process, so nothing ever opens a socket.
"""
from __future__ import annotations

import contextlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any, Callable

import httpx
from sqlalchemy import Column, MetaData, Table, UniqueConstraint, func
from sqlalchemy import types as sqltypes
from sqlalchemy.dialects import sqlite
from sqlalchemy.dialects.sqlite import DATETIME as SQLITE_DATETIME
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.postgres import Base, Project, TestCase as CaseRow, TestRun as RunRow, TestStatus

T0 = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)


class AwareDateTime(SQLITE_DATETIME):
    """SQLite drops the zone; PostgreSQL hands back aware values."""

    cache_ok = True

    def result_processor(self, dialect, coltype):
        inner = super().result_processor(dialect, coltype)

        def process(value):
            parsed = inner(value) if inner is not None else value
            if isinstance(parsed, datetime) and parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed

        return process


@lru_cache(maxsize=1)
def schema() -> MetaData:
    metadata = MetaData()
    dialect = sqlite.dialect()
    for name, source in Base.metadata.tables.items():
        parts: list[Any] = []
        for column in source.columns:
            kind = column.type
            try:
                kind.compile(dialect=dialect)
            except Exception:  # noqa: BLE001 - no SQLite DDL for JSONB / ARRAY / INET
                kind = sqltypes.JSON()
            default = column.server_default
            is_now = default is not None and "now" in str(getattr(default, "arg", "")).lower()
            parts.append(
                Column(
                    column.name, kind, primary_key=column.primary_key,
                    nullable=column.nullable or default is not None,
                    server_default=func.now() if is_now else None,
                )
            )
        for constraint in source.constraints:
            if isinstance(constraint, UniqueConstraint):
                parts.append(UniqueConstraint(*[c.name for c in constraint.columns]))
        for index in source.indexes:
            partial = any(options.get("where") is not None for options in index.dialect_options.values())
            if index.unique and not partial and len(index.columns) == len(index.expressions):
                parts.append(UniqueConstraint(*[c.name for c in index.columns]))
        Table(name, metadata, *parts)
    return metadata


@contextlib.asynccontextmanager
async def open_world():
    """An ``async_sessionmaker`` over a fresh in-memory database."""
    engine = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    dialect = engine.sync_engine.dialect
    dialect.colspecs = {**dialect.colspecs, sqltypes.DateTime: AwareDateTime}
    async with engine.begin() as conn:
        await conn.run_sync(schema().create_all)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def add_project(maker, name: str = "Checkout") -> uuid.UUID:
    pid = uuid.uuid4()
    async with maker() as db:
        db.add(Project(id=pid, name=name, slug=f"p-{pid.hex[:12]}", is_active=True))
        await db.commit()
    return pid


async def add_run(
    maker, project_id: uuid.UUID, cases: dict[str, tuple[str, str | None]] | None = None,
    *, minutes: int = 0, **fields: Any,
) -> uuid.UUID:
    """A finished run. ``cases`` maps fingerprint -> (status, error message); the counters follow it."""
    cases = cases or {}
    statuses = [status for status, _ in cases.values()]
    passed, failed = statuses.count("PASSED"), statuses.count("FAILED")
    broken, skipped = statuses.count("BROKEN"), statuses.count("SKIPPED")
    executed = len(statuses) - skipped
    rid = uuid.uuid4()
    values: dict[str, Any] = dict(
        id=rid, project_id=project_id, build_number=f"b-{rid.hex[:6]}", status="FAILED" if failed + broken else "PASSED",
        total_tests=len(statuses), passed_tests=passed, failed_tests=failed, broken_tests=broken,
        skipped_tests=skipped, pass_rate=(100.0 * passed / executed) if executed else 0.0,
        end_time=T0 + timedelta(minutes=minutes), created_at=T0 + timedelta(minutes=minutes),
    )
    values.update(fields)
    async with maker() as db:
        db.add(RunRow(**values))
        await db.flush()
        for fingerprint, (status, message) in cases.items():
            db.add(
                CaseRow(
                    id=uuid.uuid4(), test_run_id=rid, test_fingerprint=fingerprint,
                    test_name=f"test_{fingerprint}", status=TestStatus(status), error_message=message,
                    created_at=T0 + timedelta(minutes=minutes),
                )
            )
        await db.commit()
    return rid


Handler = Callable[[httpx.Request], httpx.Response]


class Wire:
    """Records each request and answers with ``handler``; stands in for an http-client factory."""

    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.requests: list[httpx.Request] = []

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)

    def client(self, **_kwargs: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self._answer), follow_redirects=False)

    def methods(self) -> list[str]:
        return [request.method for request in self.requests]

    def json(self, index: int = -1) -> Any:
        return json.loads(self.requests[index].content)
