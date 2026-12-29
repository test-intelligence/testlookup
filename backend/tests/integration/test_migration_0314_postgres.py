"""Migration 0314 (TM-4 A6, protection of the audit records) on real PostgreSQL, in a scratch schema.

* An upgrade switches nothing on, and a run that was cut off half way goes on.
* upgrade -> downgrade -> upgrade works, and a downgrade leaves neither triggers nor the setting.

What the triggers refuse is in ``test_audit_protection_rules_postgres.py``. Requires
``TESTLOOKUP_POSTGRES_TEST_DSN`` and a database migrated to head. The shared tables are not touched.
"""
from __future__ import annotations

import importlib.util
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.services.audit_protection import PROTECTED_TABLES, ROW_TRIGGER, SETTING_KEY, TRUNCATE_TRIGGER

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

THIS = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0314_audit_protection.py"
OFF = {(table, trigger, "D") for table in PROTECTED_TABLES for trigger in (ROW_TRIGGER, TRUNCATE_TRIGGER)}


async def _migrate(conn, step: str) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    spec = importlib.util.spec_from_file_location("m_0314_pg", THIS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def _go(sync_conn):
        context = MigrationContext.configure(sync_conn)
        module.op = Operations(context)
        with context.begin_transaction():
            getattr(module, step)()

    await conn.commit()
    await conn.run_sync(_go)
    await conn.commit()


@pytest.fixture
async def conn():
    """A connection to a scratch schema with the ten tables and the settings, before the upgrade."""
    dsn = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    engine = create_async_engine(dsn, pool_size=1, max_overflow=0)
    scratch = f"tm4a6_{uuid.uuid4().hex[:10]}"
    try:
        async with engine.connect() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{scratch}"'))
            await connection.execute(text(f'SET search_path TO "{scratch}"'))
            for table in PROTECTED_TABLES:
                await connection.execute(text(f"CREATE TABLE {table} (id uuid PRIMARY KEY)"))
            await connection.execute(text("CREATE TABLE app_settings (key text PRIMARY KEY)"))
            await connection.execute(text("INSERT INTO app_settings VALUES (:mine), ('smtp')"), {"mine": SETTING_KEY})
            await connection.commit()
            try:
                yield connection
            finally:
                await connection.rollback()
                await connection.execute(text("RESET search_path"))
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{scratch}" CASCADE'))
                await connection.commit()
    finally:
        await engine.dispose()


async def _state(conn) -> tuple[set[tuple[str, str, str]], int, list[str]]:
    """The triggers with their state, the number of functions, and the settings of the scratch schema."""
    here = "(SELECT oid FROM pg_namespace WHERE nspname = current_schema())"
    triggers = await conn.execute(text(
        "SELECT c.relname, t.tgname, t.tgenabled FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
        f"WHERE c.relnamespace = {here}"
    ))
    functions = await conn.execute(text(f"SELECT count(*) FROM pg_proc WHERE pronamespace = {here}"))
    settings = await conn.execute(text("SELECT key FROM app_settings ORDER BY key"))
    found = {(table, name, state if isinstance(state, str) else state.decode()) for table, name, state in triggers}
    result = found, functions.scalar_one(), list(settings.scalars())
    await conn.commit()
    return result


async def test_an_upgrade_switches_nothing_on_and_can_be_undone_and_repeated(conn):
    await _migrate(conn, "upgrade")
    assert await _state(conn) == (OFF, 1, [SETTING_KEY, "smtp"])
    await _migrate(conn, "downgrade")
    assert await _state(conn) == (set(), 0, ["smtp"])
    await _migrate(conn, "upgrade")
    assert await _state(conn) == (OFF, 1, ["smtp"])


async def test_an_upgrade_that_was_cut_off_goes_on(conn):
    await _migrate(conn, "upgrade")
    for table in PROTECTED_TABLES[4:]:
        await conn.execute(text(f"DROP TRIGGER {ROW_TRIGGER} ON {table}"))
        await conn.execute(text(f"DROP TRIGGER {TRUNCATE_TRIGGER} ON {table}"))
    first = PROTECTED_TABLES[0]
    await conn.execute(text(f"ALTER TABLE {first} ENABLE TRIGGER {ROW_TRIGGER}"))
    await _migrate(conn, "upgrade")
    # What is there is left as it is, switched on or not.
    assert (await _state(conn))[0] == OFF - {(first, ROW_TRIGGER, "D")} | {(first, ROW_TRIGGER, "O")}
