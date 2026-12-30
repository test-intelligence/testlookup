"""Migration 0315 on real PostgreSQL: the unused assistant tables of 0307 go, and nothing else changes.

* A database at head has nothing left of them.
* The downgrade brings back 0307's six tables and its triggers, and the upgrade
  takes them away again: every table, index, constraint, function, sequence and
  trigger of the schema is then exactly what it was.
* A row in one of the tables stops the upgrade before anything is dropped.
* An upgrade that was interrupted half-way can simply run again.
* People, projects and memberships can be changed and deleted afterwards.

It works in a database of its own, made from ``TESTLOOKUP_POSTGRES_TEST_DSN`` and
dropped at the end, because the triggers are on tables the other modules use.
"""
from __future__ import annotations

import importlib.util
import os
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration._disposable_database import disposable_database

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio(loop_scope="module")]

MIGRATION = Path(__file__).resolve().parents[2] / "migrations/versions/0315_drop_assistant_project_grants.py"

#: Everything with a name in the schema. A trigger carries its state, so 0314's stay switched off.
CATALOG = """
SELECT 'relation' AS kind, c.relkind::text || ' ' || c.relname AS name
  FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace
UNION ALL
SELECT 'constraint', conrelid::regclass::text || ' ' || conname || ' ' || pg_get_constraintdef(oid)
  FROM pg_constraint WHERE connamespace = 'public'::regnamespace
UNION ALL
SELECT 'function', p.oid::regprocedure::text || ' ' || md5(p.prosrc)
  FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace
UNION ALL
SELECT 'trigger', tgrelid::regclass::text || ' ' || tgname || ' ' || tgenabled::text
  FROM pg_trigger WHERE NOT tgisinternal
"""
LINK = """INSERT INTO assistant_identity_link (id, user_id, issuer, subject, evidence_id)
          VALUES (gen_random_uuid(), :user, 'https://issuer.example.invalid', 'someone', gen_random_uuid())"""


def _module():
    spec = importlib.util.spec_from_file_location("m_0315_pg", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _migrate(conn, step: str) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    module = _module()

    def _go(sync_conn):
        context = MigrationContext.configure(sync_conn)
        module.op = Operations(context)
        # As a real run: alembic owns the transaction, so autocommit_block() can commit it.
        with context.begin_transaction():
            getattr(module, step)()

    await conn.commit()
    try:
        await conn.run_sync(_go)
        await conn.commit()
    finally:
        await conn.rollback()


async def _catalog(conn) -> set[tuple[str, str]]:
    rows = {tuple(row) for row in (await conn.execute(text(CATALOG))).all()}
    await conn.commit()
    return rows


async def _write(conn, sql: str, **params) -> None:
    await conn.execute(text(sql), params)
    await conn.commit()


async def _person(conn) -> uuid.UUID:
    person, name = uuid.uuid4(), f"m0315-{uuid.uuid4().hex[:8]}"
    await _write(
        conn,
        "INSERT INTO users (id, username, email, hashed_password, role, is_active) "
        "VALUES (:id, CAST(:name AS varchar), CAST(:name AS varchar) || '@example.invalid', 'x', 'VIEWER', true)",
        id=person, name=name,
    )
    return person


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def conn():
    dsn = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    async with disposable_database(dsn) as own:
        engine = create_async_engine(own, pool_size=1, max_overflow=0)
        try:
            async with engine.connect() as connection:
                yield connection
        finally:
            await engine.dispose()


async def test_nothing_of_the_unused_design_is_left_at_head(conn):
    module = _module()
    names = " ".join(name for _, name in await _catalog(conn))
    assert len(names) > 10_000, "the catalogue was not read"
    for gone in (*module.TABLES, *module.FUNCTIONS, module.SEQUENCE, *{name for _, name in module.LIVE_TRIGGERS}):
        assert gone not in names


async def test_down_and_up_again_leaves_the_schema_exactly_as_it_was(conn):
    module = _module()
    before = await _catalog(conn)
    await _migrate(conn, "downgrade")
    added = await _catalog(conn) - before
    assert before <= await _catalog(conn), "the downgrade changed something that was there"
    for table in module.TABLES:
        assert ("relation", f"r {table}") in added
    for table, trigger in module.LIVE_TRIGGERS:
        assert ("trigger", f"{table} {trigger} O") in added

    await _migrate(conn, "upgrade")
    assert await _catalog(conn) == before


async def test_a_row_stops_the_upgrade_and_nothing_is_dropped(conn):
    before = await _catalog(conn)
    person = await _person(conn)
    await _migrate(conn, "downgrade")
    full = await _catalog(conn)
    await _write(conn, LINK, user=person)

    with pytest.raises(RuntimeError, match=r"nothing was dropped.*assistant_identity_link \(1\)"):
        await _migrate(conn, "upgrade")
    assert await _catalog(conn) == full

    # What the message says to do.
    await _write(conn, "DROP TABLE assistant_identity_link CASCADE")
    await _migrate(conn, "upgrade")
    assert await _catalog(conn) == before


async def test_an_interrupted_upgrade_can_run_again(conn):
    before = await _catalog(conn)
    await _migrate(conn, "downgrade")
    # As if it had stopped after some of its steps, each of which commits by itself.
    await _write(conn, "DROP TRIGGER retire_assistant_authority ON users")
    await _write(conn, "DROP TABLE assistant_protocol_receipt")
    await _write(conn, "DROP TABLE assistant_disconnect")
    await _migrate(conn, "upgrade")
    assert await _catalog(conn) == before
    await _migrate(conn, "upgrade")
    assert await _catalog(conn) == before


async def test_the_tables_that_carried_its_triggers_still_take_changes(conn):
    person, project = await _person(conn), uuid.uuid4()
    await _write(conn, "INSERT INTO projects (id, name, slug, is_active) VALUES (:id, :name, :name, true)",
                 id=project, name=f"m0315-{project.hex[:8]}")
    await _write(conn, "INSERT INTO project_members (id, user_id, project_id, role) "
                       "VALUES (gen_random_uuid(), :user, :project, 'VIEWER')", user=person, project=project)
    await _write(conn, "UPDATE users SET role = 'QA_ENGINEER' WHERE id = :id", id=person)
    await _write(conn, "UPDATE projects SET is_active = false WHERE id = :id", id=project)
    await _write(conn, "UPDATE project_members SET role = 'QA_LEAD' WHERE user_id = :id", id=person)
    await _write(conn, "DELETE FROM project_members WHERE user_id = :id", id=person)
    await _write(conn, "DELETE FROM projects WHERE id = :id", id=project)
    await _write(conn, "DELETE FROM users WHERE id = :id", id=person)
    left = (await conn.execute(text("SELECT count(*) FROM users WHERE id = :id"), {"id": person})).scalar_one()
    await conn.commit()
    assert left == 0
