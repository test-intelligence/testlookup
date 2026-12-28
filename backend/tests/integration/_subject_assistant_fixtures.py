"""Valid assistant rows and a disposable database for privacy lifecycle proofs.

Replay and disconnect history is intentionally append-only. Exercise its real
guards in a fresh migrated database, then drop that database, rather than
disabling triggers or leaking test receipts into the shared integration store.
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.engine import make_url

# Mirror the caller-supplied URL; this helper never reads a test DSN.
DATABASE_ENVIRONMENT_KEYS = ("DATABASE_URL", "TESTLOOKUP_POSTGRES_TEST_DSN")

HISTORY_KEYS = {
    "assistant_consent_replay": "transaction_digest",
    "assistant_disconnect": "provider_binding",
}


@asynccontextmanager
async def disposable_privacy_database(source_dsn: str):
    import asyncpg

    from app.db import postgres

    source = make_url(source_dsn)
    name = f"privacy_assistant_{uuid.uuid4().hex}"
    connect = {"user": source.username, "password": source.password,
               "host": source.host or "localhost", "port": source.port or 5432, "database": "postgres"}
    admin = await asyncpg.connect(**connect)
    try:
        await admin.execute(f'CREATE DATABASE "{name}" TEMPLATE template0')
    finally:
        await admin.close()
    dsn = source.set(database=name).render_as_string(hide_password=False)
    patch = pytest.MonkeyPatch()
    try:
        environment = dict(os.environ, DATABASE_URL=dsn)
        result = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
            cwd=Path(__file__).resolve().parents[2], env=environment,
            capture_output=True, text=True, check=False,
        )
        assert result.returncode == 0, f"privacy database migration failed\n{result.stderr[-4000:]}"
        await postgres.dispose_engine_for_loop()
        for key in DATABASE_ENVIRONMENT_KEYS:
            patch.setenv(key, dsn)
        patch.setattr(postgres.settings, "DATABASE_URL", dsn)
        yield dsn
    finally:
        await postgres.dispose_engine_for_loop()
        patch.undo()
        admin = await asyncpg.connect(**connect)
        try:
            await admin.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                                "WHERE datname = $1 AND pid <> pg_backend_pid()", name)
            await admin.execute(f'DROP DATABASE "{name}"')
        finally:
            await admin.close()


def assistant_values(table: str, now: datetime) -> dict[str, Any]:
    """Fresh values for SQL checks that a generic scalar filler cannot infer."""
    if table == "assistant_identity_link":
        return {"issuer": "https://issuer.example.invalid"}
    if table in {"assistant_consent", "assistant_oauth_grant"}:
        values = {"client_id": f"privacy-{uuid.uuid4().hex}", "resource": "https://mcp.example.invalid/mcp",
                  "scope": "testlookup.project.read", "policy_version": 1, "created_at": now,
                  "expires_at": now + timedelta(minutes=2)}
        if table == "assistant_consent":
            # The real BEFORE INSERT trigger claims transaction_digest in the
            # replay table. Pre-seeding that FK parent would be a replay.
            values.update({key: uuid.uuid4().bytes + uuid.uuid4().bytes
                           for key in ("handle_digest", "session_digest", "transaction_digest")})
        else:
            values["version"] = 1
        return values
    if table == "assistant_protocol_receipt":
        return {"digest": uuid.uuid4().bytes + uuid.uuid4().bytes,
                "context_digest": uuid.uuid4().bytes + uuid.uuid4().bytes,
                "kind": "pending", "created_at": now, "expires_at": now + timedelta(minutes=1)}
    return {}


async def history_keys(db: Any) -> dict[str, set[Any]]:
    from app.models.postgres import Base

    return {name: set((await db.execute(select(Base.metadata.tables[name].c[key]))).scalars())
            for name, key in HISTORY_KEYS.items()}


async def assert_preserved_history(db: Any, expected: dict[str, set[Any]]) -> None:
    assert await history_keys(db) == expected, "assistant replay/disconnect history changed unexpectedly"
