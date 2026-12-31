"""Migration 0286 (TM-3 V3 baselines) on real PostgreSQL, in a scratch schema.

* The flag ``test_baselines`` is ON on an EMPTY database (a new install), OFF
  on one that holds a user or a project (an upgraded install), and a row that
  already exists is left exactly as it is. The downgrade deletes only the
  untouched seed.
* The names are unique per project whatever their letter case; a baseline is
  replaced once; deleting a release, a plan or the author keeps the baseline;
  deleting the project takes it with its items.
* upgrade -> downgrade -> upgrade works, and head has the columns the ORM declares.

Requires ``TESTLOOKUP_POSTGRES_TEST_DSN`` and a database migrated to head. The
shared tables are only read.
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

from app.models.postgres import TestBaseline as BaselineRow, TestBaselineItem as ItemRow

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

# Columns that later migrations added: head has them, the scratch schema does not.
LATER_COLUMNS = {"requirement_links", "source_content_digest"}  # 0310, 0321

MIGRATION = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0286_test_baselines.py"
FLAG = "test_baselines"
PARENTS = ("users", "projects", "releases", "test_plans")


@pytest.fixture
async def conn():
    dsn = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    engine = create_async_engine(dsn, pool_size=1, max_overflow=0)
    scratch = f"tm3b_{uuid.uuid4().hex[:10]}"
    try:
        async with engine.connect() as connection:
            base = (await connection.execute(text("SELECT current_schema()"))).scalar_one()
            await connection.execute(text(f'CREATE SCHEMA "{scratch}"'))
            for table in PARENTS:
                await connection.execute(text(f'CREATE TABLE "{scratch}".{table} (id uuid PRIMARY KEY)'))
            await connection.execute(text(
                f'CREATE TABLE "{scratch}".feature_flags (LIKE "{base}".feature_flags INCLUDING ALL)'))
            await connection.execute(text(f'SET search_path TO "{scratch}", "{base}"'))
            await connection.commit()
            connection.info["schemas"] = (base, scratch)
            try:
                yield connection
            finally:
                await connection.rollback()
                await connection.execute(text("RESET search_path"))
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{scratch}" CASCADE'))
                await connection.commit()
    finally:
        await engine.dispose()


async def _run(conn, step: str) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    spec = importlib.util.spec_from_file_location("m_0286_pg", MIGRATION)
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


async def _write(conn, sql: str, **params) -> None:
    await conn.execute(text(sql), params)
    await conn.commit()


async def _rows(conn, sql: str, **params):
    rows = (await conn.execute(text(sql), params)).all()
    await conn.commit()
    return [tuple(row) for row in rows]


async def _flag(conn):
    return await _rows(conn, "SELECT enabled_global, rollout_percent FROM feature_flags WHERE key = :k", k=FLAG)


async def _parent(conn, table: str) -> uuid.UUID:
    row_id = uuid.uuid4()
    await _write(conn, f"INSERT INTO {table} (id) VALUES (:id)", id=row_id)
    return row_id


async def _baseline(conn, project: uuid.UUID, name: str, **columns) -> uuid.UUID:
    values = {
        "id": uuid.uuid4(), "project_id": project, "name": name, "source_kind": "filter", "item_count": 1,
        "content_digest": "0" * 64, **columns,
    }
    await _write(
        conn, f"INSERT INTO test_baselines ({', '.join(values)}) VALUES ({', '.join(':' + c for c in values)})",
        **values,
    )
    return values["id"]


async def test_the_flag_is_on_for_a_new_install(conn):
    await _run(conn, "upgrade")
    assert await _flag(conn) == [(True, 100)]


@pytest.mark.parametrize("table", ["users", "projects"])
async def test_the_flag_is_off_for_an_upgraded_install(conn, table):
    await _parent(conn, table)
    await _run(conn, "upgrade")
    assert await _flag(conn) == [(False, 100)]


async def test_a_row_someone_edited_survives_both_ways(conn):
    await _run(conn, "upgrade")
    await _run(conn, "downgrade")
    assert await _flag(conn) == []
    await _run(conn, "upgrade")
    await _write(conn, "UPDATE feature_flags SET rollout_percent = 40, updated_at = now() + interval '1 second'")
    await _run(conn, "downgrade")
    await _run(conn, "upgrade")
    assert await _flag(conn) == [(True, 40)]


async def test_the_constraints_and_what_a_delete_takes_along(conn):
    await _run(conn, "upgrade")
    project, other = await _parent(conn, "projects"), await _parent(conn, "projects")
    release, plan, author = [await _parent(conn, t) for t in ("releases", "test_plans", "users")]
    first = await _baseline(
        conn, project, "Release 2.4", release_id=release, release_name="2.4", source_plan_id=plan, created_by_id=author)
    await _baseline(conn, other, "Release 2.4")
    second = await _baseline(conn, project, "Release 2.5", supersedes_id=first)
    for refused in (
        {"name": "RELEASE 2.4"},
        {"name": "Again", "supersedes_id": first},
        {"name": "Nothing in it", "item_count": 0},
        {"name": "Odd source", "source_kind": "guess"},
    ):
        with pytest.raises(IntegrityError):
            await _baseline(conn, project, refused.pop("name"), **refused)
        await conn.rollback()

    case = uuid.uuid4()
    add = ("INSERT INTO test_baseline_items (id, baseline_id, test_case_id, case_version, case_title) "
           "VALUES (:id, :b, :c, :v, 'Pay')")
    await _write(conn, add, id=uuid.uuid4(), b=first, c=case, v=1)
    for version in (2, 0):   # the case is in it already; there is no version 0
        with pytest.raises(IntegrityError):
            await _write(conn, add, id=uuid.uuid4(), b=first, c=case if version else uuid.uuid4(), v=version)
        await conn.rollback()

    for table, row_id in (("releases", release), ("test_plans", plan), ("users", author)):
        await _write(conn, f"DELETE FROM {table} WHERE id = :id", id=row_id)
    assert await _rows(
        conn, "SELECT release_id, release_name, source_plan_id, created_by_id FROM test_baselines WHERE id = :id",
        id=first) == [(None, "2.4", None, None)]
    await _write(conn, "DELETE FROM test_baselines WHERE id = :id", id=first)
    assert await _rows(conn, "SELECT supersedes_id FROM test_baselines WHERE id = :id", id=second) == [(None,)]
    assert await _rows(conn, "SELECT count(*) FROM test_baseline_items") == [(0,)]
    await _write(conn, "DELETE FROM projects WHERE id = :id", id=project)
    assert await _rows(conn, "SELECT project_id FROM test_baselines") == [(other,)]


async def test_the_tables_match_the_orm_and_go_with_the_downgrade(conn):
    base, scratch = conn.info["schemas"]
    await _run(conn, "upgrade")
    for model in (BaselineRow, ItemRow):
        want = {(c.name, "YES" if c.nullable else "NO") for c in model.__table__.columns}
        for schema in (base, scratch):
            got = await _rows(
                conn, "SELECT column_name, is_nullable FROM information_schema.columns "
                      "WHERE table_schema = :s AND table_name = :t", s=schema, t=model.__tablename__)
            later = LATER_COLUMNS if schema == scratch else set()
            assert set(got) == {c for c in want if c[0] not in later}, (schema, model.__tablename__)
    await _run(conn, "downgrade")
    assert await _rows(
        conn, "SELECT table_name FROM information_schema.tables WHERE table_schema = :s "
              "AND table_name LIKE 'test_baseline%'", s=scratch) == []
