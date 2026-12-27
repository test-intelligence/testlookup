"""Migration 0306 (TM-5 assignment and environments) on real PostgreSQL, in a scratch schema.

* Runs that exist keep everything and read as "no environment" and "nobody".
* The constraints: an environment's name is used once per project whatever its
  capitals, and its type is one of the known ones.
* Deleting an environment or a person keeps the run and its test cases;
  deleting the project takes the environments.
* The three indexes on the tables of 0287 are valid.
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

from app.models.postgres import (
    TestEnvironment as EnvironmentRow,
    TestPlanRun as RunRow,
    TestPlanRunItem as RunItemRow,
)

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

VERSIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"
RUNS_0287, THIS = "0287_test_plan_runs.py", "0306_run_assignment_environments.py"
PARENTS = ("users", "projects", "releases", "test_plans", "test_plan_items")
INDEXES = {"ix_test_plan_runs_environment", "ix_test_plan_runs_matrix", "ix_test_plan_run_items_assigned"}


async def _migrate(conn, file: str, step: str) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    spec = importlib.util.spec_from_file_location(f"m_{file[:4]}_pg", VERSIONS / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def _go(sync_conn):
        context = MigrationContext.configure(sync_conn)
        module.op = Operations(context)
        # As a real run: alembic owns the transaction, so autocommit_block() can commit it.
        with context.begin_transaction():
            getattr(module, step)()

    await conn.commit()
    await conn.run_sync(_go)
    await conn.commit()


@pytest.fixture
async def conn():
    """A connection to a scratch schema at 0287."""
    dsn = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    engine = create_async_engine(dsn, pool_size=1, max_overflow=0)
    scratch = f"tm5e_{uuid.uuid4().hex[:10]}"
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
                await _migrate(connection, RUNS_0287, "upgrade")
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


async def _parent(conn, table: str) -> uuid.UUID:
    row_id = uuid.uuid4()
    await _write(conn, f"INSERT INTO {table} (id) VALUES (:id)", id=row_id)
    return row_id


async def _run_with_a_case(conn, project: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """A run and its one test case, as 0287 holds them."""
    run, item = uuid.uuid4(), uuid.uuid4()
    await _write(
        conn, "INSERT INTO test_plan_runs (id, project_id, plan_id, number, name, state, source) "
              "VALUES (:id, :project, :plan, 1, 'Run 1', 'open', 'person')",
        id=run, project=project, plan=await _parent(conn, "test_plans"))
    await _write(
        conn, "INSERT INTO test_plan_run_items (id, run_id, test_case_id, case_version, case_title) "
              "VALUES (:id, :run, :case, 1, 'Pay by card')", id=item, run=run, case=uuid.uuid4())
    return run, item


ENVIRONMENT = "INSERT INTO test_environments (id, project_id, name, type) VALUES (:id, :project, :name, :type)"


async def test_the_runs_that_exist_keep_everything(conn):
    run, item = await _run_with_a_case(conn, await _parent(conn, "projects"))
    await _migrate(conn, THIS, "upgrade")
    assert await _rows(conn, "SELECT id, name, environment_id, environment_name, matrix_id FROM test_plan_runs") == [
        (run, "Run 1", None, None, None)]
    assert await _rows(conn, "SELECT id, assigned_to_id, assigned_by_id, assigned_at FROM test_plan_run_items") == [
        (item, None, None, None)]


async def test_the_constraints_of_an_environment(conn):
    await _migrate(conn, THIS, "upgrade")
    here, there = await _parent(conn, "projects"), await _parent(conn, "projects")
    await _write(conn, ENVIRONMENT, id=uuid.uuid4(), project=here, name="Staging", type="staging")
    await _write(conn, ENVIRONMENT, id=uuid.uuid4(), project=there, name="Staging", type="staging")
    assert "uq_test_environments_project_name" in await _refused(
        conn, ENVIRONMENT, id=uuid.uuid4(), project=here, name="STAGING", type="test")
    assert "ck_test_environments_type" in await _refused(
        conn, ENVIRONMENT, id=uuid.uuid4(), project=here, name="Lab", type="lab")


async def test_what_a_delete_takes_along(conn):
    await _migrate(conn, THIS, "upgrade")
    project, person, lead = await _parent(conn, "projects"), await _parent(conn, "users"), await _parent(conn, "users")
    run, item = await _run_with_a_case(conn, project)
    environment = uuid.uuid4()
    await _write(conn, ENVIRONMENT, id=environment, project=project, name="Staging", type="staging")
    await _write(conn, "UPDATE test_plan_runs SET environment_id = :env, environment_name = 'Staging'", env=environment)
    await _write(conn, "UPDATE test_plan_run_items SET assigned_to_id = :one, assigned_by_id = :by, assigned_at = now()",
                 one=person, by=lead)
    await _write(conn, "DELETE FROM test_environments WHERE id = :id", id=environment)
    assert await _rows(conn, "SELECT id, environment_id, environment_name FROM test_plan_runs") == [(run, None, "Staging")]
    await _write(conn, "DELETE FROM users WHERE id = :id", id=person)
    assert await _rows(conn, "SELECT id, assigned_to_id, assigned_by_id FROM test_plan_run_items") == [(item, None, lead)]
    await _write(conn, ENVIRONMENT, id=uuid.uuid4(), project=project, name="Staging", type="staging")
    await _write(conn, "DELETE FROM projects WHERE id = :id", id=project)
    assert await _rows(conn, "SELECT count(*) FROM test_environments") == [(0,)]


async def test_the_indexes_the_orm_and_the_way_back(conn):
    base, scratch = conn.info["schemas"]
    run, item = await _run_with_a_case(conn, await _parent(conn, "projects"))
    for _again in range(2):
        await _migrate(conn, THIS, "upgrade")
        built = await _rows(
            conn, "SELECT c.relname, i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                  "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = :s AND c.relname = ANY(:names)",
            s=scratch, names=sorted(INDEXES))
        assert dict(built) == dict.fromkeys(INDEXES, True)
        for model in (EnvironmentRow, RunRow, RunItemRow):
            want = {(c.name, "YES" if c.nullable else "NO") for c in model.__table__.columns}
            for schema in (base, scratch):
                got = await _rows(
                    conn, "SELECT column_name, is_nullable FROM information_schema.columns "
                          "WHERE table_schema = :s AND table_name = :t", s=schema, t=model.__tablename__)
                assert set(got) == want, (schema, model.__tablename__)
        await _migrate(conn, THIS, "downgrade")
        assert await _rows(
            conn, "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = :s "
                  "AND (table_name = 'test_environments' OR column_name LIKE 'assigned%' "
                  "OR column_name LIKE 'environment%' OR column_name = 'matrix_id')", s=scratch) == []
        # The run and its test case are still there.
        assert await _rows(conn, "SELECT r.id, i.id FROM test_plan_runs r JOIN test_plan_run_items i ON i.run_id = r.id") == [(run, item)]


@pytest.mark.filterwarnings("error:Revision .* is present more than once")
async def test_oauth_and_assignments_follow_one_revision_path():
    """Direct calls to upgrade() alone cannot detect a reused revision ID."""
    from alembic.script import ScriptDirectory

    scripts = ScriptDirectory(str(VERSIONS.parent))
    assert len(scripts.get_heads()) == 1
    path = list(scripts.iterate_revisions("0308", "0287"))
    assert [step.revision for step in path] == [f"{n:04d}" for n in range(308, 287, -1)]
    assert Path(scripts.get_revision("0288").path).name == "0288_oauth_connections.py"
    assert Path(scripts.get_revision("0306").path).name == THIS


async def test_assignment_round_trip_preserves_oauth_and_recorded_results(conn):
    """Exercise the two formerly colliding migrations together in the scratch schema."""
    project, user = await _parent(conn, "projects"), await _parent(conn, "users")
    _, item = await _run_with_a_case(conn, project)
    await _write(conn, "UPDATE test_plan_run_items SET status='passed', result_count=1 WHERE id=:id", id=item)
    await _write(
        conn, "INSERT INTO test_plan_run_results (id, run_item_id, number, status, source, recorded_at) "
              "VALUES (:id, :item, 1, 'passed', 'person', now())", id=uuid.uuid4(), item=item)

    # No fallback to the shared OAuth tables if a migration stops creating one.
    _, scratch = conn.info["schemas"]
    await _write(conn, f'SET search_path TO "{scratch}"')
    await _migrate(conn, "0288_oauth_connections.py", "upgrade")
    client, grant = uuid.uuid4(), uuid.uuid4()
    await _write(
        conn, "INSERT INTO oauth_clients (id, client_id, kind, name, redirect_uris) "
              "VALUES (:id, 'fixture', 'registered', 'Fixture', '[]')", id=client)
    await _write(
        conn, "INSERT INTO oauth_grants (id, user_id, project_id, client_pk, scopes, resource, "
              "approved_at, expires_at, revoked_at, revoked_reason) "
              "VALUES (:id, :user, :project, :client, '[]', 'https://example.invalid/mcp', "
              "now(), now() + interval '1 day', now(), 'disconnected')",
        id=grant, user=user, project=project, client=client)
    await _write(
        conn, "INSERT INTO oauth_authorization_codes (id, code_hash, client_pk, user_id, project_id, scopes, "
              "resource, redirect_uri, code_challenge, created_at, expires_at, used_at, grant_id) "
              "VALUES (:id, :digest, :client, :user, :project, '[]', 'https://example.invalid/mcp', "
              "'https://example.invalid/callback', 'fixture', now(), now() + interval '1 minute', now(), :grant)",
        id=uuid.uuid4(), digest=uuid.uuid4().hex * 2, client=client, user=user, project=project, grant=grant)
    await _write(
        conn, "INSERT INTO oauth_tokens (id, grant_id, kind, token_hash, scopes, issued_at, expires_at) "
              "VALUES (:id, :grant, 'refresh', :digest, '[]', now(), now() + interval '1 day')",
        id=uuid.uuid4(), grant=grant, digest=uuid.uuid4().hex * 2)

    async def snapshot():
        return [
            await _rows(conn, f"SELECT to_jsonb(t) FROM {table} t ORDER BY id")
            for table in ("oauth_clients", "oauth_grants", "oauth_tokens", "oauth_authorization_codes",
                          "test_plan_run_results")
        ]

    before = await snapshot()
    await _migrate(conn, THIS, "upgrade")
    assert await snapshot() == before
    env = uuid.uuid4()
    await _write(conn, ENVIRONMENT, id=env, project=project, name="Lab", type="test")
    await _write(conn, "UPDATE test_plan_runs SET environment_id=:env, environment_name='Lab'", env=env)
    await _write(conn, "UPDATE test_plan_run_items SET assigned_to_id=:user, assigned_at=now()", user=user)
    await _migrate(conn, THIS, "downgrade")
    assert await snapshot() == before
    await _migrate(conn, THIS, "upgrade")
    assert await snapshot() == before
    assert await _rows(
        conn, "SELECT r.environment_id, i.assigned_to_id, i.status, i.result_count "
              "FROM test_plan_runs r JOIN test_plan_run_items i ON i.run_id=r.id") == [(None, None, "passed", 1)]
