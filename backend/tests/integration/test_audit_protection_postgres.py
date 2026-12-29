"""TM-4 A6 with the application on a real database: turning the protection on and off, and what still works with it on.

The protection is a state of the whole database, which other modules share: the ``world`` here switches it off again
before anything of the test is deleted, whatever the test did.
"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from app.core.deps import CREDENTIAL_KIND_API_KEY, CREDENTIAL_KIND_JWT, _bind_credential_kind, get_current_active_user, get_db
from app.models.identity_retention import IdentityRetentionDocument
from app.models.postgres import (
    AccessAuditLog,
    AppSetting,
    IdentityEvent,
    ProjectRetentionPolicy,
    SettingsAuditLog,
    TestCaseAuditLog as AuditRow,
    TestCaseVersion as VersionRow,
    TestPlanVersion as PlanVersionRow,
    TestSignature as SignatureRow,
    UserRole,
)
from app.routers import app_settings
from app.services import audit_protection, identity_retention_service, project_reset_service, retention_service
from app.services.subject_rights_vocab import ERASED_DISPLAY
from tests.integration.plan_run_world import call, plan, plan_run_world, user

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

BACKEND = Path(__file__).resolve().parents[2]
URL = "/api/v1/settings/audit-protection"
REASON = "Repair of a wrong import"


async def _off(factory) -> None:
    async with factory() as session:
        for table in audit_protection.PROTECTED_TABLES:
            await session.execute(text(
                f"ALTER TABLE {table} DISABLE TRIGGER audit_protection_row, DISABLE TRIGGER audit_protection_truncate"
            ))
        await session.execute(delete(AppSetting).where(AppSetting.key == audit_protection.SETTING_KEY))
        await session.execute(delete(SettingsAuditLog).where(SettingsAuditLog.setting_key == audit_protection.SETTING_KEY))
        await session.commit()


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        ada = user(uuid.uuid4().hex[:12], "admin", UserRole.ADMIN)
        async with made.factory() as session:
            session.add(ada)
            await session.commit()
        _bind_credential_kind(ada, CREDENTIAL_KIND_JWT)
        made.ada = ada
        try:
            yield made
        finally:
            await _off(made.factory)
            async with made.factory() as session:
                await session.execute(delete(SettingsAuditLog).where(SettingsAuditLog.actor_id == ada.id))
                await session.execute(delete(type(ada)).where(type(ada).id == ada.id))
                await session.commit()


async def setting(world, method: str = "GET", *, by=None, expect: int = 200, **body):
    app = FastAPI()
    app.include_router(app_settings.router)

    async def _db():
        async with world.factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: by or world.ada
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        answer = await http.request(method, URL, json=body or None)
    assert answer.status_code == expect, answer.text
    return answer.json()


async def turned_on(world):
    state = await setting(world, "PUT", enabled=True)
    assert state["status"] == "on"


async def recorded(world):
    async with world.factory() as session:
        return (await session.execute(
            select(SettingsAuditLog).where(SettingsAuditLog.setting_key == audit_protection.SETTING_KEY)
            .order_by(SettingsAuditLog.created_at)
        )).scalars().all()


async def by_hand(world, statement) -> None:
    async with world.factory() as session:
        await session.execute(statement)
        await session.commit()


async def refused(world, statement) -> None:
    with pytest.raises(DBAPIError) as caught:
        await by_hand(world, statement)
    assert caught.value.orig.sqlstate == "42501"


async def count(world, *where) -> int:
    async with world.factory() as session:
        return (await session.execute(select(func.count()).where(*where))).scalar_one()


# ── the switch ──────────────────────────────────────────────────────────────


async def test_an_administrator_turns_it_on_and_off_and_both_are_on_record(world):
    assert (await setting(world))["status"] == "off"
    on = await setting(world, "PUT", enabled=True)
    assert (on["status"], on["changed_by"], on["reason"], on["unprotected"]) == ("on", world.ada.full_name, None, [])
    assert await setting(world, "PUT", enabled=True) == on       # the same again records nothing

    asked = await setting(world, "PUT", enabled=False, expect=422)
    assert asked["detail"] == audit_protection.NEEDS_REASON
    assert await setting(world, "PUT", enabled=False, reason="   ", expect=422) == asked
    assert (await setting(world))["status"] == "on"

    off = await setting(world, "PUT", enabled=False, reason=f" {REASON} ")
    assert (off["status"], off["reason"]) == ("off", REASON)
    assert [(row.action, row.actor_id, row.actor_name, row.reason, row.after_value) for row in await recorded(world)] == [
        ("enabled", world.ada.id, world.ada.username, None, {"protection": "on"}),
        ("disabled", world.ada.id, world.ada.username, REASON, {"protection": "off"}),
    ]


async def test_only_an_administrator_sees_or_changes_it(world):
    for person in (world.lena, world.vera):
        await setting(world, by=person, expect=403)
        await setting(world, "PUT", by=person, expect=403, enabled=True)
    _bind_credential_kind(world.ada, CREDENTIAL_KIND_API_KEY)    # a key reads it and never changes it
    await setting(world, "PUT", expect=403, enabled=True)
    assert (await setting(world))["status"] == "off"


async def test_an_erased_administrator_is_not_named_any_more(world):
    await turned_on(world)
    async with world.factory() as session:
        stored = await session.scalar(select(AppSetting.value).where(AppSetting.key == audit_protection.SETTING_KEY))
    assert world.ada.username not in str(stored) and world.ada.full_name not in str(stored)
    await by_hand(world, update(type(world.ada)).where(type(world.ada).id == world.ada.id).values(
        erased_at=datetime.now(timezone.utc)))
    assert (await setting(world, by=world.ada))["changed_by"] == ERASED_DISPLAY


async def test_an_open_write_makes_it_wait_and_then_give_way(world, monkeypatch):
    monkeypatch.setattr(audit_protection, "_LOCK_TIMEOUT", "100ms")
    monkeypatch.setattr(audit_protection, "_PAUSE_SECONDS", 0.05)
    async with world.factory() as writer:
        writer.add(AuditRow(entity_type="test_case", entity_id=uuid.uuid4(), project_id=world.project.id, action="updated"))
        await writer.flush()
        busy = await setting(world, "PUT", enabled=True, expect=409)
        assert busy["detail"] == audit_protection.BUSY
        assert (await setting(world))["status"] == "off"        # none of the tables, not some
        waiting = asyncio.create_task(setting(world, "PUT", enabled=True))
        await asyncio.sleep(0.15)
        await writer.commit()
    assert (await waiting)["status"] == "on"
    assert await count(world, AuditRow.project_id == world.project.id, AuditRow.action == "updated") == 1


# ── switched off behind TestLookup's back ───────────────────────────────────


async def _hourly(world) -> bool:
    async with world.factory() as session:
        found = await audit_protection.report_if_lifted(session)
        await session.commit()
        return found


async def test_switching_it_off_in_the_database_is_seen_and_put_on_record_once(world):
    assert await _hourly(world) is False                        # never turned on: nothing to report
    await turned_on(world)
    assert await _hourly(world) is False
    await by_hand(world, text("ALTER TABLE test_case_audit_logs DISABLE TRIGGER audit_protection_row"))
    seen = await setting(world)
    assert (seen["status"], seen["lifted"], seen["unprotected"]) == ("incomplete", True, ["test_case_audit_logs"])

    assert [await _hourly(world), await _hourly(world)] == [True, True]
    found = [row for row in await recorded(world) if row.action == "found_off"]
    assert [(row.actor_id, row.actor_name, row.after_value["tables"]) for row in found] == [
        (None, audit_protection.CHECK_ACTOR, ["test_case_audit_logs"])]

    await turned_on(world)                                      # the button puts all of it back
    assert (await setting(world))["lifted"] is False
    assert await _hourly(world) is False
    for table in audit_protection.PROTECTED_TABLES:
        await by_hand(world, text(f"ALTER TABLE {table} DISABLE TRIGGER audit_protection_row"))
    seen = await setting(world)
    assert (seen["status"], seen["lifted"], seen["unprotected"]) == ("off", True, [])
    assert await _hourly(world) is True                         # a second time is a second record
    # Turning it off now is a decision of its own, although the database has nothing left to switch.
    assert (await setting(world, "PUT", enabled=False, reason=REASON))["lifted"] is False
    assert [(row.action, row.after_value["protection"]) for row in await recorded(world)] == [
        ("enabled", "on"), ("found_off", "incomplete"), ("enabled", "on"), ("found_off", "off"), ("disabled", "off")]


async def test_some_tables_switched_on_by_hand_is_not_on(world):
    await by_hand(world, text("ALTER TABLE test_signatures ENABLE TRIGGER audit_protection_row"))
    assert (await setting(world))["status"] == "off"            # emptying the table is still possible
    await by_hand(world, text("ALTER TABLE test_signatures ENABLE TRIGGER audit_protection_truncate"))
    state = await setting(world)
    assert (state["status"], state["lifted"], len(state["unprotected"])) == ("incomplete", False, 9)
    assert (await setting(world, "PUT", enabled=False, reason=REASON))["status"] == "off"


# ── what works with it on ───────────────────────────────────────────────────


async def test_everyday_work_goes_on(world):
    await turned_on(world)
    plan_id, cases = await plan(world, "Pay", "Refund", name="Sprint 41")
    pay = cases["Pay"][0]
    await call(world, "PATCH", f"/cases/{pay}", user=world.lena, json={"title": "Pay by card", "expected_version": 1})
    labelled = await call(world, "PUT", f"/cases/{pay}/history/1/label", user=world.lena, json={"label": "release 2.4"})
    assert labelled["label"] == "release 2.4"
    await refused(world, update(VersionRow).where(VersionRow.test_case_id == pay).values(title="Rewritten"))
    await refused(world, update(AuditRow).where(AuditRow.entity_id == pay).values(actor_name="nobody"))
    await refused(world, delete(AuditRow).where(AuditRow.entity_id == pay))

    before = await count(world, PlanVersionRow.plan_id == plan_id)
    assert before >= 1
    await refused(world, text("DELETE FROM test_plans WHERE id = :id").bindparams(id=plan_id))
    await call(world, "DELETE", f"/plans/{plan_id}", user=world.lena, expect=204)
    assert await count(world, PlanVersionRow.plan_id == plan_id) == 0


class _Nothing:
    def __getitem__(self, _name):
        return self

    async def count_documents(self, _filter):
        return 0

    async def delete_many(self, _filter):
        class _Result:
            deleted_count = 0
        return _Result()

    async def list_objects(self, _prefix, bucket=None):
        return []

    async def delete_prefix(self, _prefix, bucket=None):
        return 0


@pytest.fixture
def no_stores(monkeypatch):
    from app.services import analysis_cache_retention, semantic_search

    async def _none(*_args, **_kwargs):
        return None

    async def _caches(*_args, **_kwargs):
        return {"redis": None, "semantic": None}

    monkeypatch.setattr(analysis_cache_retention, "purge_project_analysis_caches", _caches)
    monkeypatch.setattr(semantic_search, "purge_project_documents", _none)
    monkeypatch.setattr(semantic_search, "purge_runs_documents", _none)


async def test_the_retention_purge_removes_what_is_old_and_nothing_else(world, no_stores):
    now = datetime.now(timezone.utc)
    project, person = world.project.id, world.lena
    async with world.factory() as session:
        session.add(ProjectRetentionPolicy(
            project_id=project, enabled=True, raw_events_days=7, runs_days=30, artifacts_days=7, audit_days=365,
        ))
        for age in (400, 10):
            at = now - timedelta(days=age)
            session.add_all([
                AuditRow(entity_type="test_case", entity_id=uuid.uuid4(), project_id=project, action="a6", created_at=at),
                AccessAuditLog(project_id=project, action="a6", actor_name=person.username, created_at=at),
                SignatureRow(
                    project_id=project, entity_type="test_case", entity_id=uuid.uuid4(), entity_label="Pay",
                    action="approve", meaning="approved", method="password", content_digest="0",
                    signer_id=person.id, signer_name="Lena", created_at=at,
                ),
            ])
        await session.commit()
    await turned_on(world)
    async with world.factory() as session:
        done = await retention_service.run_purge(
            session, project_id=project, mode="execute", now=now, mongo=_Nothing(), storage=_Nothing(),
        )
        # The way is closed again at once, in the same transaction.
        with pytest.raises(DBAPIError):
            async with session.begin_nested():
                await session.execute(delete(AuditRow).where(AuditRow.project_id == project))
        await session.commit()
    assert done["mode"] == "execute"
    for model in (AuditRow, AccessAuditLog, SignatureRow):
        where = [model.project_id == project]
        if model is not SignatureRow:
            where.append(model.action == "a6")
        assert await count(world, *where) == 1, model.__tablename__
    await _off(world.factory)
    await by_hand(world, delete(AccessAuditLog).where(AccessAuditLog.project_id == project))
    await by_hand(world, delete(SignatureRow).where(SignatureRow.project_id == project))


async def test_a_full_project_reset_takes_the_history_with_it(world):
    plan_id, cases = await plan(world, "Pay", name="Sprint 41")
    case_id = cases["Pay"][0]
    await turned_on(world)
    async with world.factory() as session:
        done = await project_reset_service.reset_project(
            session, project_id=world.project.id, mode="full", confirmation_name=world.project.name,
            actor_id=world.ada.id, actor_name=world.ada.username,
        )
        await session.commit()
    assert done["deleted"]["managed_test_cases"] == 1
    assert await count(world, VersionRow.test_case_id == case_id) == 0
    assert await count(world, PlanVersionRow.plan_id == plan_id) == 0
    assert await count(world, AuditRow.entity_id == case_id) >= 1        # what was done stays on record


async def test_the_sign_in_purge_removes_its_batch(world, monkeypatch):
    """The real batch with a ten-year policy, undone afterwards: the installation's own events are not touched."""
    policy = IdentityRetentionDocument(enabled=True, retention_days=3650, approved_at=datetime.now(timezone.utc))
    monkeypatch.setattr(identity_retention_service, "document", lambda _row: policy)
    now = datetime.now(timezone.utc)
    async with world.factory() as session:
        row = IdentityEvent(
            event_type="SSO_LOGIN", actor_name="a6", success=True, created_at=now - timedelta(days=4000),
        )
        session.add(row)
        await session.commit()
    await turned_on(world)
    await refused(world, delete(IdentityEvent).where(IdentityEvent.id == row.id))
    async with world.factory() as session:
        done = await retention_service.purge_identity_events_batch(session, now=now, scheduled=True)
        assert (done["status"], done["deleted"]) == ("completed", 1)
        await session.rollback()
    await _off(world.factory)
    await by_hand(world, delete(IdentityEvent).where(IdentityEvent.id == row.id))


# ── from the command line, and through a migration ──────────────────────────


async def _python(*command: str, **environment: str) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        sys.executable, *command, cwd=BACKEND, env={**os.environ, **environment},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    out, _none = await process.communicate()
    return int(process.returncode or 0), out.decode()


async def test_the_script_does_the_same(world):
    dsn = os.environ["TESTLOOKUP_POSTGRES_TEST_DSN"]
    script = "scripts/audit_protection.py"
    steps = [
        (("status",), 1, '"status": "off"'),
        (("on", "--operator", "lena"), 0, '"status": "on"'),
        (("status",), 0, '"changed_by": "lena"'),
        (("off",), 1, audit_protection.NEEDS_REASON),
        (("off", "--reason", REASON), 0, f'"reason": "{REASON}"'),
    ]
    for arguments, code, says in steps:
        assert (result := await _python(script, *arguments, DATABASE_URL=dsn))[0] == code, result[1]
        assert says in result[1]
    assert [(row.action, row.actor_name) for row in await recorded(world)] == [
        ("enabled", "lena"), ("disabled", "audit-protection-script")]


NEXT = '''
from alembic import op
revision, down_revision, branch_labels, depends_on = "a6_next", "{head}", None, None

def upgrade():
    op.execute("UPDATE settings_audit_log SET reason = 'filled in' WHERE setting_key = 'audit_protection'")
    with op.get_context().autocommit_block():
        op.execute("SELECT 1")
    op.execute("DELETE FROM test_case_versions")

def downgrade():
    pass
'''


async def test_a_later_migration_can_fill_in_a_column_of_a_protected_table(tmp_path):
    """The real ``migrations/env.py`` on a database of its own, with the protection on."""
    import asyncpg
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    dsn = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    server, name = make_url(dsn), f"tl_a6_{uuid.uuid4().hex[:10]}"
    login = dict(host=server.host, port=server.port, user=server.username, password=server.password)
    own = server.set(database=name).render_as_string(hide_password=False)
    admin = await asyncpg.connect(**login, database=server.database)
    try:
        await admin.execute(f'CREATE DATABASE "{name}" TEMPLATE template0')
        assert (result := await _python("-m", "alembic", "upgrade", "head", DATABASE_URL=own))[0] == 0, result[1]
        assert (result := await _python("scripts/audit_protection.py", "status", DATABASE_URL=own))[0] == 1
        assert '"status": "off"' in result[1]                    # a new installation starts without it
        assert (result := await _python("scripts/audit_protection.py", "on", DATABASE_URL=own))[0] == 0, result[1]

        head = ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini"))).get_current_head()
        (tmp_path / "a6_next.py").write_text(NEXT.format(head=head), encoding="utf-8")
        ini = (BACKEND / "alembic.ini").read_text(encoding="utf-8").replace(
            "script_location = migrations",
            f"script_location = {BACKEND / 'migrations'}\npath_separator = os\n"
            f"version_locations = {BACKEND / 'migrations' / 'versions'}{os.pathsep}{tmp_path}",
        )
        (tmp_path / "alembic.ini").write_text(ini, encoding="utf-8")
        result = await _python("-m", "alembic", "-c", str(tmp_path / "alembic.ini"), "upgrade", "head", DATABASE_URL=own)
        assert result[0] == 0, result[1]
        check = await asyncpg.connect(**login, database=name)
        try:
            assert await check.fetchval("SELECT reason FROM settings_audit_log") == "filled in"
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await check.execute("UPDATE settings_audit_log SET reason = 'by hand'")
        finally:
            await check.close()
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()
