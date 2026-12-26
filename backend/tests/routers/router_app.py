"""Shared harness for the router tests in this directory: the real app on a throwaway SQLite database.

Only ``get_db`` is replaced, so authentication, ``require_role``, the project role floor and project scope
are the ones production runs. The tables are COPIES of the mapped ones: columns, primary keys and unique
constraints. Foreign keys, CHECKs, indexes and PostgreSQL-only defaults are left to ``tests/integration``.
"""
from __future__ import annotations

import itertools
import tempfile
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from httpx import ASGITransport, AsyncClient
from sqlalchemy import Column, MetaData, Table, UniqueConstraint, event, text
from sqlalchemy import types as sqltypes
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import DATETIME as SQLITE_DATETIME
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import NullPool

from app.core.security import create_access_token
from app.db.postgres import get_db
from app.models.postgres import (
    AccessAuditLog,
    ProjectActivityEvent,
    ApiKey,
    AppSetting,
    FederatedIdentity,
    IdentityEvent,
    MfaRecoveryCode,
    OAuthAuthorizationCode,
    OAuthGrant,
    Project,
    ProjectMember,
    RefreshTokenRecord,
    SecretRef,
    SettingsAuditLog,
    SSOConfiguration,
    User,
    UserRole,
)
from tests.session_factory_fakes import use_sessions

#: What a signed-in request reads or writes whatever the route.
CORE = (
    User, Project, ProjectMember, ApiKey, AppSetting, IdentityEvent, RefreshTokenRecord, SettingsAuditLog,
    AccessAuditLog, MfaRecoveryCode, SecretRef, FederatedIdentity, SSOConfiguration, ProjectActivityEvent,
    # Whatever ends a session ends the assistants connected with it.
    OAuthAuthorizationCode, OAuthGrant,
)


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


class _AwareDateTime(SQLITE_DATETIME):
    """SQLite returns naive datetimes; PostgreSQL returns aware ones."""

    def result_processor(self, dialect: Any, coltype: Any) -> Any:
        inner = super().result_processor(dialect, coltype)

        def process(value: Any) -> Any:
            parsed = inner(value) if inner is not None else value
            if isinstance(parsed, datetime) and parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed

        return process


def _server_default(column: Any) -> Any:
    rendered = str(getattr(column.server_default, "arg", ""))
    return None if column.server_default is None or "::" in rendered or "gen_random" in rendered \
        else column.server_default.arg


def _sqlite_copy(models: tuple[Any, ...]) -> MetaData:
    metadata = MetaData()
    for table in dict.fromkeys(m.__table__ for m in models):
        columns = [
            Column(c.name, c.type, primary_key=c.primary_key, nullable=c.nullable, server_default=_server_default(c))
            for c in table.columns
        ]
        uniques = [
            UniqueConstraint(*[c.name for c in constraint.columns])
            for constraint in table.constraints if isinstance(constraint, UniqueConstraint)
        ]
        Table(table.name, metadata, *columns, *uniques)
    return metadata


def _clock() -> str:
    return datetime.now(timezone.utc).isoformat(sep=" ")


@asynccontextmanager
async def database(*models: Any):
    """A session factory on a fresh database holding ``CORE`` and ``models``.

    A temporary file, not ``:memory:``: each session then has its own connection, so work done in a second
    session (token revocation, ``record_activity(None, ...)``) is committed apart from the request's, as in
    production.
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path = (Path(folder) / "app.db").as_posix()
        engine = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=NullPool, connect_args={"timeout": 1})
        dialect = engine.sync_engine.dialect
        dialect.colspecs = {**dialect.colspecs, sqltypes.DateTime: _AwareDateTime}

        @event.listens_for(engine.sync_engine, "connect")
        def _connected(connection: Any, _record: Any) -> None:
            connection.isolation_level = None  # SQLAlchemy sends BEGIN itself, so SAVEPOINT works
            connection.create_function("clock_timestamp", 0, _clock)
            connection.create_function("now", 0, _clock)
            connection.create_function("pg_advisory_xact_lock", -1, lambda *_key: None)
            connection.create_function("hashtextextended", 2, lambda *_key: 0)
            cursor = connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=OFF")
            cursor.close()

        @event.listens_for(engine.sync_engine, "begin")
        def _begin(connection: Any) -> None:
            connection.exec_driver_sql("BEGIN")

        @event.listens_for(engine.sync_engine, "before_cursor_execute", retval=True)
        def _raw_uuids(_conn: Any, _cursor: Any, statement: str, parameters: Any, _ctx: Any, many: bool) -> Any:
            if not many and isinstance(parameters, tuple):  # text() statements bind uuid objects as they are
                parameters = tuple(p.hex if isinstance(p, uuid.UUID) else p for p in parameters)
            return statement, parameters

        async with engine.begin() as connection:
            await connection.run_sync(_sqlite_copy((*CORE, *models)).create_all)
            await connection.exec_driver_sql(
                "CREATE TABLE auth_token_revocations (jti TEXT PRIMARY KEY, user_id TEXT, expires_at TEXT, valid_from TEXT)"
            )
        try:
            yield async_sessionmaker(engine, expire_on_commit=False)
        finally:
            await engine.dispose()


def _durable_store(sessions: Any) -> Any:
    """``token_revocation._durable_execute`` on ``sessions``; SQLite returns the cutoff as text."""
    async def execute(statement: str, params: dict[str, Any]) -> list[Any]:
        async with sessions() as db:
            result = await db.execute(text(statement), params)
            rows = result.fetchall() if result.returns_rows else []
            await db.commit()
        return [[datetime.fromisoformat(v) if isinstance(v, str) else v for v in row] for row in rows]

    return execute


_hosts = itertools.count(1)


@asynccontextmanager
async def running_app(sessions: Any, monkeypatch: Any, fake_redis: Any):
    """An HTTP client on the real app, reading and writing ``sessions``."""
    import app.db.redis_client as redis_client
    from app.core import deps, token_revocation
    from app.main import app, limiter
    from app.services import auth_session_tokens

    async def _uncached(*_a: Any, **_k: Any) -> None:
        return None

    async def _issued_at(_db: Any) -> datetime:  # PostgreSQL's clock_timestamp()
        return datetime.now(timezone.utc)

    monkeypatch.setattr(redis_client, "get_redis", lambda: fake_redis)
    use_sessions(monkeypatch, sessions)  # work done in a session of its own
    monkeypatch.setattr(deps, "invalidate_membership_cache", _uncached)
    monkeypatch.setattr(auth_session_tokens, "_database_issued_at", _issued_at)
    monkeypatch.setattr(token_revocation, "_durable_execute", _durable_store(sessions))
    limiter.reset()

    async def _session():
        async with sessions() as session:
            yield session

    n = next(_hosts)
    transport = ASGITransport(app=app, client=(f"10.91.{n % 250}.{(n // 250) % 250 + 1}", 5000))
    app.dependency_overrides[get_db] = _session
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_db, None)


async def save(sessions: Any, *rows: Any) -> Any:
    async with sessions() as db:
        db.add_all(rows)
        await db.commit()
    return rows[0]


async def make_project(sessions: Any, **values: Any) -> Project:
    tag = uuid.uuid4().hex[:8]
    return await save(sessions, Project(**{
        "id": uuid.uuid4(), "name": f"P {tag}", "slug": f"p-{tag}", "is_active": True, **values,
    }))


async def make_user(sessions: Any, role: UserRole | str, *projects: Project, **values: Any) -> User:
    tag = uuid.uuid4().hex[:10]
    user = User(**{
        "id": uuid.uuid4(), "email": f"{tag}@example.test", "username": f"u{tag}", "hashed_password": "x",
        "role": UserRole(role).value, "is_active": True, **values,
    })
    members = [ProjectMember(user_id=user.id, project_id=p.id, role=UserRole(role).value) for p in projects]
    return await save(sessions, user, *members)


def auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


