"""Migration 0309 (TM-4 A5, electronic signatures) on real PostgreSQL, in a scratch schema.

* An existing project keeps working as before: the setting is there and off.
* The constraints: a signature is on one of four kinds of item, for one of four actions, with one of three meanings.
* A signature stays when its project or its signer is deleted, without the id.
* upgrade -> downgrade -> upgrade works, and head has the columns and indexes the ORM declares.

Requires ``TESTLOOKUP_POSTGRES_TEST_DSN`` and a database migrated to head. The shared tables are only read.
"""
from __future__ import annotations

import importlib.util
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.models.postgres import TestSignature as SignatureRow
from app.services import test_signature_vocab as vocab

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

THIS = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0309_electronic_signatures.py"
SETTING = "require_electronic_signatures"
SIGN = (
    "INSERT INTO test_signatures (id, project_id, entity_type, entity_id, entity_label, entity_version, action, "
    "meaning, method, content_digest, signer_id, signer_name) VALUES (:id, :project, :entity_type, :entity, 'Pay', 2, "
    ":action, :meaning, :method, '0', :signer, 'Lena')"
)


async def _migrate(conn, step: str) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    spec = importlib.util.spec_from_file_location("m_0309_pg", THIS)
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
    """A connection to a scratch schema with a project and a person from before, upgraded."""
    dsn = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    engine = create_async_engine(dsn, pool_size=1, max_overflow=0)
    scratch = f"tm4a5_{uuid.uuid4().hex[:10]}"
    try:
        async with engine.connect() as connection:
            base = (await connection.execute(text("SELECT current_schema()"))).scalar_one()
            await connection.execute(text(f'CREATE SCHEMA "{scratch}"'))
            made = {"project": uuid.uuid4(), "signer": uuid.uuid4()}
            for table, row in (("projects", made["project"]), ("users", made["signer"])):
                await connection.execute(text(f'CREATE TABLE "{scratch}".{table} (id uuid PRIMARY KEY)'))
                await connection.execute(text(f'INSERT INTO "{scratch}".{table} (id) VALUES (:id)'), {"id": row})
            await connection.execute(text(f'SET search_path TO "{scratch}", "{base}"'))
            await connection.commit()
            connection.info["schemas"], connection.info["made"] = (base, scratch), made
            try:
                await _migrate(connection, "upgrade")
                yield connection
            finally:
                await connection.rollback()
                await connection.execute(text("RESET search_path"))
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{scratch}" CASCADE'))
                await connection.commit()
    finally:
        await engine.dispose()


async def _write(conn, sql: str, **params) -> None:
    await conn.execute(text(sql), params)
    await conn.commit()


async def _rows(conn, sql: str, **params) -> list[tuple]:
    rows = (await conn.execute(text(sql), params)).all()
    await conn.commit()
    return [tuple(row) for row in rows]


def _signature(conn, **changed) -> dict:
    return {"id": uuid.uuid4(), "entity": uuid.uuid4(), "entity_type": "test_case", "action": "approve",
            "meaning": "approved", "method": "password", **conn.info["made"], **changed}


async def test_an_existing_project_does_not_require_signatures(conn):
    assert await _rows(conn, f"SELECT {SETTING} FROM projects") == [(False,)]
    assert await _rows(conn, "SELECT count(*) FROM test_signatures") == [(0,)]


async def test_the_database_takes_the_words_of_the_vocabulary_and_no_others(conn):
    for column, words in (
        ("entity_type", vocab.ENTITY_TYPES), ("action", vocab.ACTIONS), ("meaning", vocab.MEANINGS),
        ("method", vocab.METHODS),
    ):
        for word in words:
            await _write(conn, SIGN, **_signature(conn, **{column: word}))
        with pytest.raises(IntegrityError) as refused:
            await conn.execute(text(SIGN), _signature(conn, **{column: "other"}))
        await conn.rollback()
        assert "ck_test_signatures_" in str(refused.value.orig), column


async def test_a_signature_stays_without_its_project_and_signer(conn):
    await _write(conn, SIGN, **_signature(conn))
    await _write(conn, "DELETE FROM projects")
    await _write(conn, "DELETE FROM users")
    assert await _rows(conn, "SELECT project_id, signer_id, signer_name FROM test_signatures") == [(None, None, "Lena")]


async def test_the_orm_and_the_way_back(conn):
    base, scratch = conn.info["schemas"]
    table = SignatureRow.__table__
    want = {(c.name, "YES" if c.nullable else "NO") for c in table.columns}
    for _again in range(2):
        for schema in (base, scratch):
            got = await _rows(
                conn, "SELECT column_name, is_nullable FROM information_schema.columns "
                      "WHERE table_schema = :s AND table_name = 'test_signatures'", s=schema)
            assert set(got) == want, schema
            built = await _rows(
                conn, "SELECT indexname FROM pg_indexes WHERE schemaname = :s AND tablename = 'test_signatures'",
                s=schema)
            assert {index.name for index in table.indexes} <= {name for (name,) in built}, schema
        await _migrate(conn, "downgrade")
        assert await _rows(
            conn, "SELECT table_name FROM information_schema.tables WHERE table_schema = :s "
                  "AND table_name = 'test_signatures'", s=scratch) == []
        assert await _rows(
            conn, "SELECT column_name FROM information_schema.columns WHERE table_schema = :s "
                  "AND table_name = 'projects' AND column_name = :c", s=scratch, c=SETTING) == []
        await _migrate(conn, "upgrade")
