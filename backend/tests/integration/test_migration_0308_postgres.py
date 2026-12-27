"""Migration 0308 (TM-5 files and defects on a result) on real PostgreSQL, in a scratch schema.

* The constraints: a stored file has one row, a size over zero and a known scan status; a defect is on a result once.
* A file and a link go with their result; a link goes with its defect; a person who is deleted leaves both.
* upgrade -> downgrade -> upgrade works, and head has the columns the ORM declares.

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

from app.models.postgres import TestPlanRunEvidence as FileRow, TestPlanRunResultDefect as LinkRow

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

THIS = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0308_run_evidence_defects.py"
PARENTS = ("users", "projects", "test_plan_run_results", "defects")
TABLES = ("test_plan_run_evidence", "test_plan_run_result_defects")
FILE = (
    "INSERT INTO test_plan_run_evidence (id, project_id, result_id, file_name, media_type, size_bytes, sha256, "
    "storage_key, scan_status, uploaded_by_id) VALUES (:id, :project, :result, 'shot.png', 'image/png', :size, "
    "'0', :key, :scan, :person)"
)
LINK = "INSERT INTO test_plan_run_result_defects (result_id, defect_id, linked_by_id) VALUES (:result, :defect, :person)"


async def _migrate(conn, step: str) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    spec = importlib.util.spec_from_file_location("m_0308_pg", THIS)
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
    """A connection to a scratch schema with the four tables the new ones refer to, upgraded."""
    dsn = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    engine = create_async_engine(dsn, pool_size=1, max_overflow=0)
    scratch = f"tm5d_{uuid.uuid4().hex[:10]}"
    try:
        async with engine.connect() as connection:
            base = (await connection.execute(text("SELECT current_schema()"))).scalar_one()
            await connection.execute(text(f'CREATE SCHEMA "{scratch}"'))
            for table in PARENTS:
                await connection.execute(text(f'CREATE TABLE "{scratch}".{table} (id uuid PRIMARY KEY)'))
            await connection.execute(text(f'SET search_path TO "{scratch}", "{base}"'))
            await connection.commit()
            connection.info["schemas"] = (base, scratch)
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


async def _refused(conn, sql: str, **params) -> str:
    with pytest.raises(IntegrityError) as refused:
        await conn.execute(text(sql), params)
    await conn.rollback()
    return str(refused.value.orig)


async def _parents(conn) -> dict[str, uuid.UUID]:
    made = {}
    for name, table in zip(("person", "project", "result", "defect"), PARENTS):
        made[name] = uuid.uuid4()
        await _write(conn, f"INSERT INTO {table} (id) VALUES (:id)", id=made[name])
    return made


def _file(row: dict[str, uuid.UUID], **changed) -> dict:
    wanted = {name: row[name] for name in ("project", "result", "person")}
    return {"id": uuid.uuid4(), "size": 1, "key": f"k-{uuid.uuid4()}", "scan": "clean", **wanted, **changed}


async def test_the_constraints(conn):
    row = await _parents(conn)
    await _write(conn, FILE, **_file(row, key="k"))
    await _write(conn, FILE, **_file(row, scan="not_scanned"))
    assert "uq_test_plan_run_evidence_storage_key" in await _refused(conn, FILE, **_file(row, key="k"))
    assert "ck_test_plan_run_evidence_size" in await _refused(conn, FILE, **_file(row, size=0))
    assert "ck_test_plan_run_evidence_scan" in await _refused(conn, FILE, **_file(row, scan="infected"))
    link = {name: row[name] for name in ("result", "defect", "person")}
    await _write(conn, LINK, **link)
    assert "pk_test_plan_run_result_defects" in await _refused(conn, LINK, **link)


async def test_what_a_delete_takes_along(conn):
    row = await _parents(conn)
    await _write(conn, FILE, **_file(row))
    await _write(conn, LINK, **{name: row[name] for name in ("result", "defect", "person")})
    await _write(conn, "DELETE FROM users WHERE id = :id", id=row["person"])
    assert await _rows(conn, "SELECT uploaded_by_id FROM test_plan_run_evidence") == [(None,)]
    assert await _rows(conn, "SELECT linked_by_id FROM test_plan_run_result_defects") == [(None,)]
    await _write(conn, "DELETE FROM defects WHERE id = :id", id=row["defect"])
    assert await _rows(conn, "SELECT count(*) FROM test_plan_run_result_defects") == [(0,)]
    assert await _rows(conn, "SELECT count(*) FROM test_plan_run_evidence") == [(1,)]
    await _write(conn, "DELETE FROM test_plan_run_results WHERE id = :id", id=row["result"])
    assert await _rows(conn, "SELECT count(*) FROM test_plan_run_evidence") == [(0,)]


async def test_the_orm_and_the_way_back(conn):
    base, scratch = conn.info["schemas"]
    for _again in range(2):
        for model in (FileRow, LinkRow):
            want = {(c.name, "YES" if c.nullable else "NO") for c in model.__table__.columns}
            indexes = {index.name for index in model.__table__.indexes}
            for schema in (base, scratch):
                got = await _rows(
                    conn, "SELECT column_name, is_nullable FROM information_schema.columns "
                          "WHERE table_schema = :s AND table_name = :t", s=schema, t=model.__tablename__)
                assert set(got) == want, (schema, model.__tablename__)
                built = await _rows(
                    conn, "SELECT indexname FROM pg_indexes WHERE schemaname = :s AND tablename = :t",
                    s=schema, t=model.__tablename__)
                assert indexes <= {name for (name,) in built}, (schema, model.__tablename__)
        await _migrate(conn, "downgrade")
        assert await _rows(
            conn, "SELECT table_name FROM information_schema.tables WHERE table_schema = :s "
                  "AND table_name = ANY(:names)", s=scratch, names=list(TABLES)) == []
        await _migrate(conn, "upgrade")
