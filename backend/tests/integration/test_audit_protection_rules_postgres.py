"""TM-4 A6 on a real database: what the triggers of migration 0314 refuse, and what they let through.

Every test switches the protection on inside a transaction that is rolled back at the end, so the shared database
never keeps it. One row is written to each protected table; then every column of every table is changed by hand.
"""
from __future__ import annotations

import importlib.util
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import JSON, Boolean, DateTime, Integer, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.models.postgres import Base
from app.services import audit_protection

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

_FILE = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0314_audit_protection.py"
_SPEC = importlib.util.spec_from_file_location("m_0314_rules", _FILE)
migration = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(migration)

REMOVALS = {table: tuple(filter(None, removals.split(","))) for table, removals, _rules in migration.TABLES}
RULES = {table: rules for table, _removals, rules in migration.TABLES}
TABLES = tuple(REMOVALS)
PURPOSES = ("retention", "project_reset", "plan_deleted")
ONCE = {("test_case_versions", "label")}

#: What each test finds: one row per table, by the person, project, case, plan, strategy and sign-in setup below.
ROWS = {
    "settings_audit_log": "(id, setting_key, action, actor_id, actor_name) VALUES (:id, 'smtp', 'updated', :person, 'lena')",
    "access_audit_logs": "(id, actor_user_id, actor_name, target_user_id, project_id, action) "
                         "VALUES (:id, :person, 'lena', :person, :project, 'role_changed')",
    "test_case_audit_logs": "(id, entity_type, entity_id, project_id, action, actor_id, actor_name, old_values) "
                            "VALUES (:id, 'test_case', :case, :project, 'updated', :person, 'lena', CAST(:odd AS json))",
    "identity_events": "(id, event_type, user_id, sso_config_id, actor_id, actor_name, success) "
                       "VALUES (:id, 'login', :person, :sso, :person, 'lena', true)",
    "test_signatures": "(id, project_id, entity_type, entity_id, entity_label, action, meaning, method, content_digest, "
                       "signer_id, signer_name) VALUES (:id, :project, 'test_case', :case, 'Pay', 'approve', 'approved', "
                       "'password', '0', :person, 'Lena')",
    "audit_checkpoints": "(id, table_name, seq, window_end, row_count, rows_sum, hash, key_id, signature) "
                         "VALUES (:id, 'a6_table', 1, now(), 1, '1', 'h', 'k', 's')",
    "audit_prunings": "(id, table_name, checkpoint_seq, removed_count, removed_sum) VALUES (:id, 'a6_table', 1, 1, '1')",
    "test_case_versions": "(id, test_case_id, version, title, status, change_type, changed_by_id, assignee_id) "
                          "VALUES (:id, :case, 1, 'Pay', 'draft', 'created', :person, :person)",
    "test_plan_versions": "(id, plan_id, version, name, change_type, changed_by_id, assigned_to_id) "
                          "VALUES (:id, :plan, 1, 'Sprint', 'created', :person, :person)",
    "test_strategy_versions": "(id, strategy_id, version, name, change_type, changed_by_id) "
                              "VALUES (:id, :strategy, 1, 'Payments', 'created', :person)",
}


def _required(table: str, given: dict) -> str:
    """An INSERT of ``given`` with a plain value in every other column that must have one."""
    columns = dict(given)
    for column in Base.metadata.tables[table].columns:
        if column.name in columns or column.nullable or column.server_default is not None:
            continue
        kind = column.type
        columns[column.name] = (
            "false" if isinstance(kind, Boolean) else "0" if isinstance(kind, Integer)
            else "now()" if isinstance(kind, DateTime) else "'[]'" if isinstance(kind, JSON)
            else "gen_random_uuid()" if isinstance(kind, UUID) else "'a6'"
        )
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join(columns.values())})"


class World:
    def __init__(self, conn):
        self.conn = conn
        self.ids = {name: uuid.uuid4() for name in ("person", "other", "project", "case", "plan", "strategy", "sso")}
        self.rows = {table: uuid.uuid4() for table in TABLES}

    async def run(self, sql: str, **params):
        return await self.conn.execute(text(sql), params)

    async def refused(self, sql: str, **params) -> str:
        """The refusal of ``sql``, which leaves the transaction usable."""
        with pytest.raises(DBAPIError) as caught:
            async with self.conn.begin_nested():
                await self.run(sql, **params)
        assert caught.value.orig.sqlstate == "42501", caught.value
        return str(caught.value)

    async def works(self, sql: str, **params) -> int:
        """Rows changed by ``sql``, which is undone again."""
        savepoint = await self.conn.begin_nested()
        count = (await self.run(sql, **params)).rowcount
        await savepoint.rollback()
        return count

    async def purpose(self, value: str) -> None:
        await self.run("SELECT set_config('testlookup.audit_change', :v, true)", v=value)

    async def row(self, table: str, column: str):
        return (await self.run(f"SELECT {column} FROM {table} WHERE id = :id", id=self.rows[table])).scalar_one()


@pytest.fixture
async def world():
    dsn = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    engine = create_async_engine(dsn, pool_size=1, max_overflow=0)
    try:
        async with engine.connect() as conn:
            made = World(conn)
            ids, tag = made.ids, uuid.uuid4().hex[:8]
            for name in ("person", "other"):
                await made.run(_required("users", {
                    "id": f"'{ids[name]}'", "username": f"'a6-{name}-{tag}'", "email": f"'a6-{name}-{tag}@example.test'",
                }))
            await made.run(_required("projects", {"id": f"'{ids['project']}'", "name": f"'a6 {tag}'", "slug": f"'a6-{tag}'"}))
            await made.run(_required("sso_configurations", {"id": f"'{ids['sso']}'"}))
            for table, name in (("managed_test_cases", "case"), ("test_plans", "plan"), ("test_strategies", "strategy")):
                await made.run(_required(table, {"id": f"'{ids[name]}'", "project_id": f"'{ids['project']}'"}))
            for table, sql in ROWS.items():
                wanted = {key: value for key, value in ids.items() if f":{key}" in sql}
                if ":odd" in sql:
                    # Valid as json and not as jsonb: the check must not read the row through jsonb.
                    wanted["odd"] = '{"note": "a\\u0000b", "twice": 1, "twice": 2}'
                await made.run(f"INSERT INTO {table} {sql}", id=made.rows[table], **wanted)
            yield made
            await conn.rollback()
    finally:
        await engine.dispose()


@pytest.fixture
async def protected(world):
    for table in TABLES:
        await world.run(f"ALTER TABLE {table} ENABLE TRIGGER audit_protection_row, ENABLE TRIGGER audit_protection_truncate")
    return world


# ── what an upgrade changes: nothing ─────────────────────────────────────────


@pytest.mark.parametrize("table", TABLES)
async def test_until_it_is_turned_on_every_change_goes_through(world, table):
    assert await world.works(f"UPDATE {table} SET id = gen_random_uuid() WHERE id = :id", id=world.rows[table]) == 1
    assert await world.works(f"DELETE FROM {table} WHERE id = :id", id=world.rows[table]) == 1


# ── what it refuses ──────────────────────────────────────────────────────────


def _another(column) -> str:
    kind = column.type
    if column.foreign_keys:
        # An existing row where there is one, so that only the protection can be what refuses it.
        return ":other" if next(iter(column.foreign_keys)).column.table.name == "users" else "gen_random_uuid()"
    if isinstance(kind, UUID):
        return "gen_random_uuid()"
    if isinstance(kind, Boolean):
        return f"NOT coalesce({column.name}, false)"
    if isinstance(kind, Integer):
        return f"coalesce({column.name}, 0) + 1"
    if isinstance(kind, DateTime):
        return f"coalesce({column.name}, now()) + interval '1 hour'"
    if isinstance(kind, JSON):
        return "'{\"changed\": 1}'"
    return "'changed'"


COLUMNS = [
    (table, column.name) for table in TABLES for column in Base.metadata.tables[table].columns
    if (table, column.name) not in ONCE
]


@pytest.mark.parametrize(("table", "name"), COLUMNS, ids=lambda value: value)
async def test_no_column_can_be_changed(protected, table, name):
    column = Base.metadata.tables[table].columns[name]
    value = _another(column)
    params = {"other": protected.ids["other"]} if value == ":other" else {}
    said = await protected.refused(
        f"UPDATE {table} SET {name} = {value} WHERE id = :id", id=protected.rows[table], **params,
    )
    assert f"UPDATE on {table} refused" in said and "Admin > Security & access > Audit dashboard" in said


@pytest.mark.parametrize("table", TABLES)
async def test_no_row_can_be_deleted_and_no_table_emptied(protected, table):
    assert f"DELETE on {table} refused" in await protected.refused(
        f"DELETE FROM {table} WHERE id = :id", id=protected.rows[table])
    assert f"TRUNCATE on {table} refused" in await protected.refused(f"TRUNCATE {table}")


async def test_an_update_that_changes_nothing_is_no_change(protected):
    for table, row in protected.rows.items():
        assert await protected.works(f"UPDATE {table} SET id = id WHERE id = :id", id=row) == 1


@pytest.mark.parametrize(("parent", "row"), [
    ("managed_test_cases", "case"), ("test_plans", "plan"), ("test_strategies", "strategy"), ("projects", "project"),
])
async def test_history_does_not_leave_with_what_it_belongs_to(protected, parent, row):
    assert "DELETE on test_" in await protected.refused(f"DELETE FROM {parent} WHERE id = :id", id=protected.ids[row])
    assert (await protected.run(f"SELECT count(*) FROM {parent} WHERE id = :id", id=protected.ids[row])).scalar_one() == 1


# ── what the application does ────────────────────────────────────────────────


@pytest.mark.parametrize("purpose", PURPOSES)
@pytest.mark.parametrize("table", TABLES)
async def test_a_removal_reaches_only_the_tables_that_accept_it(protected, table, purpose):
    await protected.purpose(purpose)
    sql, row = f"DELETE FROM {table} WHERE id = :id", protected.rows[table]
    if purpose in REMOVALS[table]:
        assert await protected.works(sql, id=row) == 1
    else:
        await protected.refused(sql, id=row)
    # A removal never opens the way for a change.
    await protected.refused(f"UPDATE {table} SET id = gen_random_uuid() WHERE id = :id", id=row)
    await protected.refused(f"TRUNCATE {table}")


async def test_a_name_that_is_no_removal_opens_nothing(protected):
    for purpose in ("anything", "retention,project_reset", " ", "actor_id>users"):
        await protected.purpose(purpose)
        for table, row in protected.rows.items():
            await protected.refused(f"DELETE FROM {table} WHERE id = :id", id=row)


async def test_a_migration_may_change_any_of_them(protected):
    await protected.purpose("migration")
    for table, row in protected.rows.items():
        assert await protected.works(f"UPDATE {table} SET id = gen_random_uuid() WHERE id = :id", id=row) == 1
        assert await protected.works(f"DELETE FROM {table} WHERE id = :id", id=row) == 1
        await protected.works(f"TRUNCATE {table}")


async def test_a_deleted_person_leaves_the_record_and_its_name(protected):
    await protected.run("DELETE FROM users WHERE id = :id", id=protected.ids["person"])
    cleared = 0
    for table, rules in RULES.items():
        for rule in rules:
            if rule.endswith(">users"):
                assert await protected.row(table, rule.split(">")[0]) is None
                cleared += 1
    assert cleared == 12
    assert await protected.row("test_case_audit_logs", "actor_name") == "lena"
    assert "twice" in await protected.row("test_case_audit_logs", "old_values::text")


async def test_a_deleted_sign_in_setup_leaves_its_events(protected):
    await protected.run("DELETE FROM sso_configurations WHERE id = :id", id=protected.ids["sso"])
    assert await protected.row("identity_events", "sso_config_id") is None


async def test_a_project_that_is_gone_leaves_its_audit_records(protected):
    await protected.purpose("project_reset")
    for parent in ("managed_test_cases", "test_plans", "test_strategies"):
        await protected.run(f"DELETE FROM {parent} WHERE project_id = :id", id=protected.ids["project"])
    await protected.purpose("")
    await protected.run("DELETE FROM projects WHERE id = :id", id=protected.ids["project"])
    for table in ("access_audit_logs", "test_case_audit_logs", "test_signatures"):
        assert await protected.row(table, "project_id") is None


async def test_an_id_cannot_be_emptied_while_its_row_is_there(protected):
    for table, rules in RULES.items():
        for rule in rules:
            if ">" in rule:
                await protected.refused(
                    f"UPDATE {table} SET {rule.split('>')[0]} = NULL WHERE id = :id", id=protected.rows[table])


async def test_a_version_gets_its_label_once(protected):
    row, sql = protected.rows["test_case_versions"], "UPDATE test_case_versions SET label = {} WHERE id = :id"
    await protected.refused("UPDATE test_case_versions SET label = 'release 2.4', title = 'x' WHERE id = :id", id=row)
    await protected.run(sql.format("'release 2.4'"), id=row)
    for again in ("'release 2.5'", "NULL"):
        await protected.refused(sql.format(again), id=row)
    assert await protected.row("test_case_versions", "label") == "release 2.4"


async def test_new_records_are_written_as_before(protected):
    for table, sql in ROWS.items():
        if table.startswith("test_") and table.endswith("_versions"):
            sql = sql.replace(", 1, ", ", 2, ")
        sql = sql.replace("'a6_table', 1", "'a6_table', 2")
        wanted = {key: value for key, value in protected.ids.items() if f":{key}" in sql}
        if ":odd" in sql:
            wanted["odd"] = "{}"
        assert await protected.works(f"INSERT INTO {table} {sql}", id=uuid.uuid4(), **wanted) == 1


async def test_the_service_and_the_migration_name_the_same_tables():
    assert audit_protection.PROTECTED_TABLES == TABLES
    assert (audit_protection.ROW_TRIGGER, audit_protection.TRUNCATE_TRIGGER) == (
        migration.ROW_TRIGGER, migration.TRUNCATE_TRIGGER)
