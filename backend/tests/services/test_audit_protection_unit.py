"""TM-4 A6: what the switch for the database's protection records and answers, without a PostgreSQL.

The triggers are a set of table names here; the settings, the audit rows and the people are real rows. What the
triggers do is in ``tests/integration/test_audit_protection_postgres.py`` and ``…_rules_postgres.py``.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import DBAPIError

from app.core.deps import CREDENTIAL_KIND_API_KEY, CREDENTIAL_KIND_JWT, _bind_credential_kind
from app.models.postgres import SettingsAuditLog, User, UserRole
from app.models.schemas import AuditProtectionWrite
from app.routers import app_settings as routes
from app.services import audit_protection as protection
from tests.worker_task_fakes import TaskDb


class World:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.db = TaskDb(["users", "app_settings", "settings_audit_log"], monkeypatch)
        self.on: set[str] = set()
        self.refuses: str | None = None
        self.ada = User(id=uuid.uuid4(), username="ada", email="ada@example.test", full_name="Ada Admin",
                        hashed_password="x", role=UserRole.ADMIN, is_active=True)
        self.db.add(self.ada)
        _bind_credential_kind(self.ada, CREDENTIAL_KIND_JWT)
        monkeypatch.setattr(protection, "_unprotected", self._unprotected)
        monkeypatch.setattr(protection, "_switch", self._switch)

    async def _unprotected(self, _db: Any) -> tuple[str, ...]:
        return tuple(table for table in protection.PROTECTED_TABLES if table not in self.on)

    async def _switch(self, _db: Any, enabled: bool) -> None:
        if self.refuses:
            raise protection.ProtectionRefused(self.refuses)
        self.on = set(protection.PROTECTED_TABLES) if enabled else set()

    def get(self) -> Any:
        async def _get() -> Any:
            async with self.db.session() as db:
                return await routes.get_audit_protection(current_user=self.ada, db=db)
        return self.db.run(_get())

    def put(self, enabled: bool, reason: str | None = None) -> Any:
        async def _put() -> Any:
            async with self.db.session() as db:
                body = AuditProtectionWrite(enabled=enabled, reason=reason)
                return await routes.update_audit_protection(payload=body, current_user=self.ada, db=db)
        return self.db.run(_put())

    def hourly(self) -> bool:
        async def _check() -> bool:
            async with self.db.session() as db:
                found = await protection.report_if_lifted(db)
                await db.commit()
                return found
        return self.db.run(_check())

    def recorded(self) -> list[tuple[Any, ...]]:
        rows = sorted(self.db.all(SettingsAuditLog), key=lambda row: row.created_at)
        return [(row.action, row.actor_name, row.reason, row.after_value["protection"]) for row in rows]


@pytest.fixture
def world(monkeypatch):
    w = World(monkeypatch)
    yield w
    w.db.close()


def test_turning_it_on_and_off_is_recorded_with_the_person_and_the_reason(world):
    assert (world.get().status, world.get().changed_at) == ("off", None)
    on = world.put(True)
    assert (on.status, on.changed_by, on.unprotected, on.lifted) == ("on", "Ada Admin", [], False)
    off = world.put(False, "  Repair of a wrong import ")
    assert (off.status, off.reason) == ("off", "Repair of a wrong import")
    assert sorted(world.recorded()) == [
        ("disabled", "ada", "Repair of a wrong import", "off"), ("enabled", "ada", None, "on")]


def test_the_state_it_already_has_changes_nothing_and_records_nothing(world):
    world.put(False, "Nothing to do")
    world.put(True)
    first = world.get()
    assert world.put(True).changed_at == first.changed_at
    assert [row[0] for row in world.recorded()] == ["enabled"]


@pytest.mark.parametrize("why, code", [
    (protection.NEEDS_REASON, 422), (protection.BUSY, 409), (protection.NOT_OWNER, 409),
])
def test_a_refusal_is_its_sentence_and_leaves_everything_as_it_was(why, code, world):
    world.put(True)
    if why != protection.NEEDS_REASON:
        world.refuses = why
    with pytest.raises(HTTPException) as refused:
        world.put(False, "   " if why == protection.NEEDS_REASON else "Repair")
    assert (refused.value.status_code, refused.value.detail) == (code, why)
    assert world.get().status == "on" and len(world.recorded()) == 1


def test_an_api_key_cannot_change_it(world):
    _bind_credential_kind(world.ada, CREDENTIAL_KIND_API_KEY)
    with pytest.raises(HTTPException) as refused:
        world.put(True)
    assert refused.value.status_code == 403
    assert world.get().status == "off" and world.recorded() == []


def test_the_hourly_check_records_once_that_it_was_switched_off_in_the_database(world):
    world.on = {"identity_events"}
    assert world.hourly() is False, "nobody turned it on here"
    assert (world.get().status, len(world.get().unprotected)) == ("incomplete", 9)

    world.put(True)
    assert world.hourly() is False
    world.on -= {"identity_events", "test_signatures"}
    assert (world.get().lifted, world.get().unprotected) == (True, ["identity_events", "test_signatures"])
    assert [world.hourly(), world.hourly()] == [True, True]
    assert [row for row in world.recorded() if row[0] == "found_off"] == [
        ("found_off", protection.CHECK_ACTOR, "Switched off in the database, outside TestLookup.", "incomplete")]


@pytest.mark.parametrize("back_on", ["here", "in the database"])
def test_switched_off_a_second_time_is_a_second_record(back_on, world):
    world.put(True)
    world.on = set()
    assert world.hourly() is True
    if back_on == "here":
        world.put(True)
    else:
        world.on = set(protection.PROTECTED_TABLES)
    assert world.hourly() is False and world.get().lifted is False
    world.on = set()
    assert world.hourly() is True
    assert [row[3] for row in world.recorded() if row[0] == "found_off"] == ["off", "off"]


# ── taking the locks ─────────────────────────────────────────────────────────


class _Refusing:
    """A session whose ``ALTER TABLE`` answers the given SQLSTATEs in turn, then succeeds."""

    def __init__(self, *states: str) -> None:
        self.states, self.tries = list(states), 0

    def begin_nested(self) -> Any:
        class _Savepoint:
            async def __aenter__(self) -> None:
                return None

            async def __aexit__(self, *_exc: Any) -> bool:
                return False
        return _Savepoint()

    async def execute(self, statement: Any) -> None:
        if protection.PROTECTED_TABLES[0] in str(statement):
            self.tries += 1
            if self.states:
                raise DBAPIError("ALTER TABLE", {}, SimpleNamespace(sqlstate=self.states.pop(0)))  # type: ignore[arg-type]


@pytest.mark.asyncio
@pytest.mark.parametrize("states, says, tries", [
    (("55P03", "40P01"), None, 3),
    (("55P03",) * 9, protection.BUSY, 5),
    (("42501",), protection.NOT_OWNER, 1),
])
async def test_a_table_in_use_is_tried_again_and_a_table_of_another_owner_is_not(states, says, tries, monkeypatch):
    monkeypatch.setattr(protection, "_PAUSE_SECONDS", 0)
    db = _Refusing(*states)
    if says is None:
        await protection._switch(db, True)
    else:
        with pytest.raises(protection.ProtectionRefused) as refused:
            await protection._switch(db, True)
        assert str(refused.value) == says
    assert db.tries == tries


@pytest.mark.asyncio
async def test_any_other_database_error_is_not_dressed_up(monkeypatch):
    monkeypatch.setattr(protection, "_PAUSE_SECONDS", 0)
    with pytest.raises(DBAPIError):
        await protection._switch(_Refusing("42P01"), False)
