"""A migrated PostgreSQL database for one test module, dropped when the module is done.

For a module that fills most of the schema, or changes it, and must not leave
anything behind in the database the other integration modules share.
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

# Mirror the caller-supplied URL; this helper never reads a test DSN.
DATABASE_ENVIRONMENT_KEYS = ("DATABASE_URL", "TESTLOOKUP_POSTGRES_TEST_DSN")


@asynccontextmanager
async def disposable_database(source_dsn: str):
    import asyncpg

    from app.db import postgres

    source = make_url(source_dsn)
    name = f"disposable_{uuid.uuid4().hex}"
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
        assert result.returncode == 0, f"disposable database migration failed\n{result.stderr[-4000:]}"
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
