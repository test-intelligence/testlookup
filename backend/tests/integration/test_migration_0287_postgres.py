"""Migration 0287 (TM-5 test plan runs) on real PostgreSQL, in a scratch schema.

* The flag ``test_plan_runs`` is ON on an EMPTY database (a new install), OFF
  on one that holds a user or a project (an upgraded install), and a row that
  already exists is left exactly as it is. The downgrade deletes only the
  untouched seed.
* The constraints: run numbers are unique in a plan, a closed run says when, a
  case is in a run once and an audit row makes one result only.
* Deleting a release, a plan item, a case's row or a person keeps the run and
  its results; deleting the plan or the project takes them.
* upgrade -> downgrade -> upgrade works, and head has the columns the ORM declares.

Requires ``TESTLOOKUP_POSTGRES_TEST_DSN`` and a database migrated to head. The
shared tables are only read.
"""
from __future__ import annotations

import importlib.util
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.models.postgres import (
    DataBackfill,
    TestPlanRun as RunRow,
    TestPlanRunItem as RunItemRow,
    TestPlanRunResult as ResultRow,
    TestPlanRunStepResult as StepRow,
)

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

MIGRATION = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0287_test_plan_runs.py"
FLAG = "test_plan_runs"
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
PARENTS = ("users", "projects", "releases", "test_plans", "test_plan_items")
#: Columns a later migration added (0289, tested in ``test_migration_0289_postgres.py``).
LATER = {
    "test_plan_runs": {"environment_id", "environment_name", "matrix_id"},
    "test_plan_run_items": {"assigned_to_id", "assigned_by_id", "assigned_at"},
}


@pytest.fixture
async def conn():
    dsn = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    engine = create_async_engine(dsn, pool_size=1, max_overflow=0)
    scratch = f"tm5r_{uuid.uuid4().hex[:10]}"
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

    spec = importlib.util.spec_from_file_location("m_0287_pg", MIGRATION)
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


async def _add(conn, table: str, **values) -> uuid.UUID:
    values = {"id": uuid.uuid4(), **values}
    await _write(
        conn, f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join(':' + c for c in values)})", **values)
    return values["id"]


async def _refused(conn, table: str, **values) -> None:
    with pytest.raises(IntegrityError):
        await _add(conn, table, **values)
    await conn.rollback()


async def test_the_constraints(conn):
    await _run(conn, "upgrade")
    project, plan = await _parent(conn, "projects"), await _parent(conn, "test_plans")
    run = {"project_id": project, "plan_id": plan, "name": "Run 1", "source": "person"}
    first = await _add(conn, "test_plan_runs", **run, number=1)
    for refused in (
        {"number": 1}, {"number": 0}, {"number": 2, "state": "paused"}, {"number": 2, "source": "guess"},
        {"number": 2, "state": "closed"}, {"number": 2, "closed_at": NOW},
    ):
        await _refused(conn, "test_plan_runs", **{**run, **refused})
    await _add(conn, "test_plan_runs", **run, number=2, state="closed", closed_at=NOW)

    item = {"run_id": first, "case_version": 1, "case_title": "Pay"}
    case = uuid.uuid4()
    held = await _add(conn, "test_plan_run_items", **item, test_case_id=case)
    for refused in (
        {"test_case_id": case}, {"case_version": 0}, {"status": "green", "result_count": 1},
        {"status": "passed"}, {"result_count": 1},      # a result without a status, a status without a result
    ):
        await _refused(conn, "test_plan_run_items", **{**item, "test_case_id": uuid.uuid4(), **refused})

    audit = uuid.uuid4()
    result = {"run_item_id": held, "status": "passed", "source": "person", "recorded_at": NOW}
    made = await _add(conn, "test_plan_run_results", **result, number=1, audit_log_id=audit)
    for refused in ({"number": 1}, {"number": 2, "audit_log_id": audit}, {"number": 2, "status": "not_run"},
                    {"number": 2, "source": "guess"}):
        await _refused(conn, "test_plan_run_results", **{**result, **refused})
    await _add(conn, "test_plan_run_results", **result, number=2)
    await _add(conn, "test_plan_run_results", **result, number=3)       # an imported result may have no audit row

    await _add(conn, "test_plan_run_step_results", result_id=made, step_number=1, status="failed", note="No receipt")
    for refused in ({"step_number": 1}, {"step_number": 0}, {"step_number": 2, "status": "not_run"}):
        await _refused(conn, "test_plan_run_step_results", **{"result_id": made, "status": "passed", **refused})
    await _refused(conn, "data_backfills", name="x", state="paused")


async def test_what_a_delete_takes_along(conn):
    await _run(conn, "upgrade")
    project, plan, release, plan_item, person = [
        await _parent(conn, t) for t in ("projects", "test_plans", "releases", "test_plan_items", "users")]
    run = await _add(
        conn, "test_plan_runs", project_id=project, plan_id=plan, name="Run 1", source="person", number=1,
        release_id=release, release_name="2.4", created_by_id=person, state="closed", closed_at=NOW, closed_by_id=person)
    item = await _add(
        conn, "test_plan_run_items", run_id=run, test_case_id=uuid.uuid4(), case_version=1, case_title="Pay",
        plan_item_id=plan_item, status="passed", result_count=1, executed_by_id=person, executed_at=NOW)
    result = await _add(
        conn, "test_plan_run_results", run_item_id=item, number=1, status="passed", source="person", recorded_at=NOW,
        recorded_by_id=person)
    await _add(conn, "test_plan_run_step_results", result_id=result, step_number=1, status="passed")

    for table, row_id in (("releases", release), ("test_plan_items", plan_item), ("users", person)):
        await _write(conn, f"DELETE FROM {table} WHERE id = :id", id=row_id)
    assert await _rows(conn, "SELECT release_id, release_name, created_by_id, closed_by_id, state FROM test_plan_runs") == [
        (None, "2.4", None, None, "closed")]
    assert await _rows(conn, "SELECT plan_item_id, executed_by_id, status FROM test_plan_run_items") == [
        (None, None, "passed")]
    assert await _rows(conn, "SELECT recorded_by_id, status FROM test_plan_run_results") == [(None, "passed")]

    other = await _add(conn, "test_plan_runs", project_id=project, plan_id=await _parent(conn, "test_plans"),
                       name="Run 1", source="person", number=1)
    await _write(conn, "DELETE FROM test_plans WHERE id = :id", id=plan)
    assert await _rows(conn, "SELECT id FROM test_plan_runs") == [(other,)]
    for table in ("test_plan_run_items", "test_plan_run_results", "test_plan_run_step_results"):
        assert await _rows(conn, f"SELECT count(*) FROM {table}") == [(0,)], table
    await _write(conn, "DELETE FROM projects WHERE id = :id", id=project)
    assert await _rows(conn, "SELECT count(*) FROM test_plan_runs") == [(0,)]


async def test_the_tables_match_the_orm_and_go_with_the_downgrade(conn):
    base, scratch = conn.info["schemas"]
    await _run(conn, "upgrade")
    for model in (RunRow, RunItemRow, ResultRow, StepRow, DataBackfill):
        want = {(c.name, "YES" if c.nullable else "NO") for c in model.__table__.columns}
        for schema in (base, scratch):
            got = await _rows(
                conn, "SELECT column_name, is_nullable FROM information_schema.columns "
                      "WHERE table_schema = :s AND table_name = :t", s=schema, t=model.__tablename__)
            later = LATER.get(model.__tablename__, set()) if schema == scratch else set()
            assert set(got) == {one for one in want if one[0] not in later}, (schema, model.__tablename__)
    await _run(conn, "downgrade")
    assert await _rows(
        conn, "SELECT table_name FROM information_schema.tables WHERE table_schema = :s "
              "AND (table_name LIKE 'test_plan_run%' OR table_name = 'data_backfills')", s=scratch) == []
