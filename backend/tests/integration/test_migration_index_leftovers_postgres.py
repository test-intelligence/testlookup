"""Concurrent builds recover interrupted migrations and keep completed indexes.

``CREATE INDEX CONCURRENTLY IF NOT EXISTS`` skips its build whenever the name is
taken, so each migration first asks the catalog (``_stale_index``) what holds
the name, and drops it CONCURRENTLY unless it is that very index, valid. "That
very index" is decided by having the server render the definition on an empty
copy of the table: Postgres stores an index as a parse tree and renders it back
in its own words, so a text comparison with the migration's source cannot work
(0167's ``DESC NULLS FIRST`` comes back as ``DESC``).

The 0166 and 0167 tests run their own ``_stale_index`` against real catalogs. Each
plants its state inside a transaction that is rolled back, so the shared
database keeps its indexes. The INVALID case marks the real index invalid in
``pg_index``, which needs a superuser; it skips without one.

The PR drafting migrations run in disposable schemas because their concurrent
builds commit before the migration revision is recorded.

Requires ``TESTLOOKUP_POSTGRES_TEST_DSN`` and a database migrated to head.
"""
from __future__ import annotations

import importlib.util
import os
import pathlib
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

pytestmark = pytest.mark.integration

VERSIONS = pathlib.Path(__file__).resolve().parents[2] / "migrations" / "versions"


def _migration(filename: str):
    spec = importlib.util.spec_from_file_location(filename[:-3], VERSIONS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


M0166 = _migration("0166_test_case_tags_trgm_index.py")
M0167 = _migration("0167_test_runs_natural_build_index.py")


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


async def _stale_after(migration, *plant: str):
    """What ``migration._stale_index`` answers once ``plant`` has run, rolled back after."""
    engine = create_async_engine(_dsn(), pool_size=1, max_overflow=0)

    def run(conn):
        transaction = conn.begin()
        try:
            conn.execute(text("SET LOCAL lock_timeout = '5s'"))
            for statement in plant:
                conn.execute(text(statement))
            return migration._stale_index(conn)
        finally:
            transaction.rollback()

    try:
        async with engine.connect() as conn:
            return await conn.run_sync(run)
    finally:
        await engine.dispose()


async def test_0166_keeps_the_index_it_built():
    assert await _stale_after(M0166) is None


async def test_0167_keeps_the_index_it_built():
    """The hard case: an expression the server renders nothing like the source."""
    assert await _stale_after(M0167) is None


async def test_a_free_name_needs_no_drop():
    assert await _stale_after(M0166, f"DROP INDEX {M0166.INDEX}") is None


async def test_an_invalid_leftover_is_dropped():
    try:
        stale = await _stale_after(
            M0166,
            "UPDATE pg_index SET indisvalid = false "
            f"WHERE indexrelid = CAST('{M0166.INDEX}' AS regclass)",
        )
    except DBAPIError as exc:
        if "permission denied" in str(exc):
            pytest.skip("marking an index INVALID needs a superuser")
        raise
    assert stale == f"public.{M0166.INDEX}"


@pytest.mark.parametrize("migration, replacement", [
    (M0166, [f"CREATE INDEX {M0166.INDEX} ON test_cases (test_name)"]),
    (M0166, [f"CREATE INDEX {M0166.INDEX} ON test_cases USING gin ((CAST(tags AS VARCHAR)) gin_trgm_ops)"]),
    (M0167, [f"CREATE INDEX {M0167.INDEX} ON test_runs (project_id, build_number DESC)"]),
], ids=["0166 btree", "0166 varchar cast", "0167 raw build_number"])
async def test_a_valid_index_that_is_not_this_one_is_dropped(migration, replacement):
    stale = await _stale_after(migration, f"DROP INDEX {migration.INDEX}", *replacement)
    assert stale == f"public.{migration.INDEX}"


@pytest.mark.parametrize("migration, plant", [
    (M0166, [f"CREATE INDEX {M0166.INDEX} ON test_runs (build_number)"]),
    # Renders exactly like the real one after USING: only the table differs.
    (M0166, ["CREATE TABLE r3_other_tags (tags jsonb)",
             f"CREATE INDEX {M0166.INDEX} ON r3_other_tags {M0166.DEFINITION}"]),
    (M0167, [f"CREATE INDEX {M0167.INDEX} ON test_cases (test_name)"]),
], ids=["0166 another table", "0166 same definition, another table", "0167 another table"])
async def test_an_index_of_this_name_on_another_table_stops_the_migration(migration, plant):
    """It is not this migration's index, so not this migration's to drop: the
    first version dropped it CONCURRENTLY (code review round 3)."""
    with pytest.raises(RuntimeError, match="on another table"):
        await _stale_after(migration, f"DROP INDEX {migration.INDEX}", *plant)


async def test_a_table_holding_the_name_stops_the_migration():
    with pytest.raises(RuntimeError, match="is not an index"):
        await _stale_after(M0166, f"DROP INDEX {M0166.INDEX}", f"CREATE TABLE {M0166.INDEX} (id int)")


async def test_the_probe_leaves_nothing_behind():
    engine = create_async_engine(_dsn(), pool_size=1, max_overflow=0)
    try:
        await _stale_after(M0166)
        await _stale_after(M0167)
        async with engine.connect() as conn:
            left = (await conn.execute(text(
                "SELECT count(*) FROM pg_class WHERE relname LIKE '\\_alembic\\_016%'"
            ))).scalar_one()
        assert left == 0
    finally:
        await engine.dispose()


@pytest.fixture
async def draft_schema():
    schema = f"pr_indexes_{uuid.uuid4().hex}"
    engine = create_async_engine(_dsn())
    try:
        async with engine.connect() as conn:
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
            # No fallback to the real tables or their indexes.
            await conn.execute(text(f"SET search_path TO {schema}"))
            for ddl in (
                "change_request_settings (enabled bool)",
                "users (sponsor_user_id uuid, principal_type text, is_synthetic bool, "
                "has_local_password bool, is_active bool)",
                "generation_batches (generation_mode text)",
                "change_snapshots (id uuid PRIMARY KEY)",
                "managed_test_cases (id uuid PRIMARY KEY, project_id uuid)",
            ):
                await conn.execute(text(f"CREATE TABLE {ddl}"))
            await conn.commit()
            try:
                yield conn
            finally:
                await conn.rollback()
                await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
                await conn.commit()
    finally:
        await engine.dispose()


def _apply(conn, action, *, interrupt=False):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    context = MigrationContext.configure(conn)
    with context.begin_transaction(), Operations.context(context):
        action()
        if interrupt:
            raise RuntimeError("interrupted before version update")


@pytest.mark.parametrize("filename", [
    "0291_github_poll.py", "0292_pr_draft_author.py", "0293_pr_draft_evidence.py",
    "0294_pr_generation_lease.py", "0303_agent_hidden_cases.py",
])
async def test_draft_index_survives_interrupted_upgrade_and_downgrade(draft_schema, filename):
    conn, migration = draft_schema, _migration(filename)
    oid = text("SELECT indexrelid FROM pg_index WHERE indexrelid = to_regclass(:name) AND indisvalid")
    name = {"name": migration.INDEX}
    with pytest.raises(RuntimeError, match="interrupted before version update"):
        await conn.run_sync(_apply, migration.upgrade, interrupt=True)
    first = await conn.scalar(oid, name)
    assert first is not None
    await conn.rollback()
    await conn.run_sync(_apply, migration.upgrade)
    assert await conn.scalar(oid, name) == first
    if migration.revision == "0293":
        # The committed index is attached in place and the FK is not duplicated.
        assert await conn.scalar(text(
            "SELECT conindid FROM pg_constraint WHERE conrelid = 'generation_batches'::regclass "
            "AND conname = 'uq_gb_change_attempt' AND contype = 'u'"
        )) == first
        assert await conn.scalar(text(
            "SELECT count(*) FROM pg_constraint WHERE conrelid = 'generation_batches'::regclass "
            "AND contype = 'f' AND confdeltype = 'n'"
        )) == 1
    await conn.rollback()
    with pytest.raises(RuntimeError, match="interrupted before version update"):
        await conn.run_sync(_apply, migration.downgrade, interrupt=True)
    await conn.run_sync(_apply, migration.downgrade)
    assert await conn.scalar(text("SELECT to_regclass(:name)"), name) is None


async def test_failed_draft_author_unique_build_is_replaced_on_retry(draft_schema):
    conn, migration = draft_schema, _migration("0292_pr_draft_author.py")
    await conn.execute(text("ALTER TABLE users ADD COLUMN pr_draft_project_id uuid"))
    await conn.execute(text(
        "INSERT INTO users VALUES (:sponsor, 'agent', true, false, true, :project), "
        "(:sponsor, 'agent', true, false, true, :project)"
    ), {"sponsor": uuid.uuid4(), "project": uuid.uuid4()})
    await conn.commit()
    valid = text("SELECT indisvalid FROM pg_index WHERE indexrelid = 'uq_users_pr_draft_sponsor'::regclass")
    with pytest.raises(DBAPIError, match="duplicate|unique index"):
        await conn.run_sync(_apply, migration.upgrade)
    assert await conn.scalar(valid) is False
    await conn.execute(text("DELETE FROM users"))
    await conn.commit()
    await conn.run_sync(_apply, migration.upgrade)
    assert await conn.scalar(valid) is True
