"""Migration 0324 on real PostgreSQL, in a scratch schema: three stored texts name the Admin menu.

* An upgrade rewrites the two flag descriptions and the hint of the audit protection's refusal, and the
  refusal then names the page as the screen does; a downgrade puts all three back; it can be repeated.
* A description an administrator changed is left alone, both ways, and so is a function whose source no
  longer holds the sentence. A database without the function or the rows upgrades without an error.
* The function's triggers stay as they were, switched on or off.

Requires ``TESTLOOKUP_POSTGRES_TEST_DSN``. The shared tables are not touched.
"""
from __future__ import annotations

import importlib.util
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

VERSIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"
TABLE = "settings_audit_log"
OLD_PATH, NEW_PATH = "Settings > Audit", "Admin > Security & access > Audit dashboard"


def _module(prefix: str):
    spec = importlib.util.spec_from_file_location(f"m_{prefix}_pg_0324", next(VERSIONS.glob(f"{prefix}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


THIS = _module("0324")
DESCRIPTIONS = {key: (old, new) for key, old, new in THIS.DESCRIPTIONS}


async def _migrate(conn, step: str, prefix: str = "0324") -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    module = _module(prefix)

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
    """A scratch schema with the flags table holding what 0251 and 0267 wrote, and one table for a trigger."""
    dsn = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    engine = create_async_engine(dsn, pool_size=1, max_overflow=0)
    scratch = f"m0324_{uuid.uuid4().hex[:10]}"
    try:
        async with engine.connect() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{scratch}"'))
            await connection.execute(text(f'SET search_path TO "{scratch}"'))
            await connection.execute(text(
                "CREATE TABLE feature_flags (key text PRIMARY KEY, description text, "
                "created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now())"
            ))
            for key, (old, _new) in DESCRIPTIONS.items():
                await connection.execute(
                    text("INSERT INTO feature_flags (key, description) VALUES (:key, :old)"), {"key": key, "old": old},
                )
            await connection.execute(text(f"CREATE TABLE {TABLE} (id int PRIMARY KEY, note text)"))
            await connection.execute(text(f"INSERT INTO {TABLE} VALUES (1, 'kept')"))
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


async def _with_the_function(conn, *, switched_on: bool = True) -> None:
    """The function as 0314 wrote it, with a row trigger on one table."""
    await conn.execute(text(_module("0314").CHECK))
    await conn.execute(text(
        f"CREATE TRIGGER audit_protection_row BEFORE UPDATE OR DELETE ON {TABLE} "
        f"FOR EACH ROW EXECUTE FUNCTION {THIS.FUNCTION}('')"
    ))
    if not switched_on:
        await conn.execute(text(f"ALTER TABLE {TABLE} DISABLE TRIGGER audit_protection_row"))
    await conn.commit()


async def _descriptions(conn) -> dict[str, str]:
    rows = await conn.execute(text("SELECT key, description FROM feature_flags"))
    found = {key: description for key, description in rows}
    await conn.commit()
    return found


async def _stamps(conn) -> list:
    rows = await conn.execute(text("SELECT key, created_at = updated_at FROM feature_flags ORDER BY key"))
    found = [tuple(row) for row in rows]
    await conn.commit()
    return found


async def _source(conn) -> str:
    source = (await conn.execute(text(
        "SELECT prosrc FROM pg_proc WHERE proname = :name "
        "AND pronamespace = (SELECT oid FROM pg_namespace WHERE nspname = current_schema())"
    ), {"name": THIS.FUNCTION})).scalar_one()
    await conn.commit()
    return source


async def _refusal(conn) -> str:
    with pytest.raises(DBAPIError) as caught:
        await conn.execute(text(f"UPDATE {TABLE} SET note = 'changed' WHERE id = 1"))
    await conn.rollback()
    assert caught.value.orig.sqlstate == "42501", caught.value
    return str(caught.value)


async def test_upgrade_rewrites_the_three_texts_and_downgrade_puts_them_back(conn):
    await _with_the_function(conn)
    before = await _source(conn)
    assert OLD_PATH in await _refusal(conn)

    await _migrate(conn, "upgrade")
    assert await _descriptions(conn) == {key: new for key, (_old, new) in DESCRIPTIONS.items()}
    assert await _stamps(conn) == [(key, True) for key in sorted(DESCRIPTIONS)], "updated_at is not touched"
    said = await _refusal(conn)
    assert NEW_PATH in said and OLD_PATH not in said
    assert f"UPDATE on {TABLE} refused" in said, "the rest of the refusal is as it was"
    assert await _source(conn) == before.replace(THIS.OLD_HINT, THIS.NEW_HINT)

    await _migrate(conn, "upgrade")  # a second run changes nothing
    assert await _source(conn) == before.replace(THIS.OLD_HINT, THIS.NEW_HINT)

    await _migrate(conn, "downgrade")
    assert await _descriptions(conn) == {key: old for key, (old, _new) in DESCRIPTIONS.items()}
    assert await _source(conn) == before
    assert OLD_PATH in await _refusal(conn)

    await _migrate(conn, "upgrade")
    assert NEW_PATH in await _refusal(conn)


async def test_a_description_an_administrator_changed_is_left_alone_both_ways(conn):
    mine = "Ours: ask the platform team before switching this off."
    await conn.execute(text("UPDATE feature_flags SET description = :d WHERE key = 'agent_principals'"), {"d": mine})
    await conn.commit()
    await _migrate(conn, "upgrade")
    found = await _descriptions(conn)
    assert found["agent_principals"] == mine
    assert found["suite_membership_legacy_writes"] == DESCRIPTIONS["suite_membership_legacy_writes"][1]

    # Changed after the upgrade: the downgrade leaves it too.
    await conn.execute(
        text("UPDATE feature_flags SET description = :d WHERE key = 'suite_membership_legacy_writes'"), {"d": mine},
    )
    await conn.commit()
    await _migrate(conn, "downgrade")
    assert await _descriptions(conn) == {"agent_principals": mine, "suite_membership_legacy_writes": mine}


async def test_a_function_without_the_sentence_is_left_alone(conn):
    await _with_the_function(conn)
    theirs = _module("0314").CHECK.replace(THIS.OLD_HINT, "Ask the database team.")
    await conn.execute(text(theirs))
    await conn.commit()
    before = await _source(conn)
    await _migrate(conn, "upgrade")
    assert await _source(conn) == before
    await _migrate(conn, "downgrade")
    assert await _source(conn) == before


async def test_a_database_without_the_function_or_the_rows_upgrades_and_downgrades(conn):
    await conn.execute(text("DELETE FROM feature_flags"))
    await conn.commit()
    await _migrate(conn, "upgrade")
    await _migrate(conn, "downgrade")
    assert await _descriptions(conn) == {}
    functions = await conn.execute(text(
        "SELECT count(*) FROM pg_proc WHERE pronamespace = (SELECT oid FROM pg_namespace WHERE nspname = current_schema())"
    ))
    assert functions.scalar_one() == 0, "nothing is created where 0314 never ran"
    await conn.commit()


async def test_a_trigger_that_is_switched_off_stays_off(conn):
    await _with_the_function(conn, switched_on=False)
    await _migrate(conn, "upgrade")
    state = (await conn.execute(text(
        "SELECT t.tgenabled FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
        "WHERE c.relname = :table AND c.relnamespace = (SELECT oid FROM pg_namespace WHERE nspname = current_schema())"
    ), {"table": TABLE})).scalar_one()
    assert (state if isinstance(state, str) else state.decode()) == "D"
    changed = await conn.execute(text(f"UPDATE {TABLE} SET note = 'changed' WHERE id = 1"))
    assert changed.rowcount == 1, "switched off, the table still accepts the change"
    await conn.rollback()
