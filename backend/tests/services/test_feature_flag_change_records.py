"""Changing a feature flag and the record it leaves (``feature_flags``), on real rows.

A flag switches a capability on for whole projects, so each change has to say who made it and which settings moved, and a
refused change has to leave nothing behind. Who may call this, and the feed entries, are in
``tests/routers/test_feature_flag_routes.py``; how a flag is evaluated is in ``test_feature_flags_service.py``.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.postgres import FeatureFlag, NightlyJobObservation, SettingsAuditLog, User
from app.services import feature_flags as svc
from app.worker.nightly_schedule import PERF_BASELINE_REFRESH, QUARANTINE_MAINTENANCE
from tests.integration_world_fakes import T0, open_world

ALL_FIELDS = ["description", "enabled_global", "enabled_projects", "enabled_roles", "id", "key", "rollout_percent"]
ADA = SimpleNamespace(id=uuid.UUID(int=1), username="ada", email="ada@acme.example")


@pytest.fixture
async def db(monkeypatch):
    async def lock(_db):
        return None

    monkeypatch.setattr(svc, "lock_global_agent_authority", lock)  # a PostgreSQL advisory lock
    async with open_world() as maker, maker() as session:
        yield session


async def create(db, key="beta_view", **fields) -> FeatureFlag:
    return await svc.create_flag(db, **{"key": key, "description": "Beta", "enabled_global": False, "enabled_projects": None,
                                        "enabled_roles": None, "rollout_percent": 100, "actor": ADA, **fields})


async def records(db, key="beta_view") -> list[tuple]:
    rows = (await db.execute(select(SettingsAuditLog).where(SettingsAuditLog.setting_key == f"feature_flag:{key}"))).scalars().all()
    return [(row.action, row.actor_name, sorted(row.changed_fields), row.reason) for row in rows]


async def test_a_new_flag_is_stored_with_who_made_it_and_why(db):
    project = uuid.uuid4()
    flag = await create(db, enabled_projects=[project], enabled_roles=["QA_LEAD"], rollout_percent=5, reason="  pilot ")
    assert (flag.enabled_projects, flag.enabled_roles, flag.rollout_percent, flag.updated_by_user_id) == (
        [str(project)], ["QA_LEAD"], 5, ADA.id)
    assert await records(db) == [("create", "ada", ALL_FIELDS, "pilot")]


async def test_a_key_that_exists_is_refused_and_the_flag_stays_as_it_was(db):
    await create(db)
    with pytest.raises(HTTPException) as refused:
        await create(db, enabled_global=True, reason="again")
    assert (refused.value.status_code, "beta_view" in refused.value.detail) == (409, True)
    (flag,) = await svc.list_flags(db)
    assert flag.enabled_global is False and len(await records(db)) == 1


async def test_a_change_names_only_the_settings_that_moved(db):
    await create(db, enabled_global=True, enabled_projects=[uuid.uuid4()], enabled_roles=["QA_LEAD"], rollout_percent=5)

    flag = await svc.update_flag(db, key="beta_view", actor=ADA, reason=" ", updates={
        "description": "Beta, wider", "enabled_projects": [], "enabled_roles": ["ADMIN"], "rollout_percent": 5, "enabled_global": None})

    assert (flag.description, flag.enabled_projects, flag.enabled_roles, flag.rollout_percent, flag.enabled_global) == (
        "Beta, wider", None, ["ADMIN"], 5, True)
    assert (await records(db))[1:] == [("update", "ada", ["description", "enabled_projects", "enabled_roles"], None)]


async def test_a_deleted_flag_is_gone_and_its_history_stays(db):
    await create(db)
    await create(db, "other")
    await svc.delete_flag(db, key="beta_view", actor=ADA)
    assert [flag.key for flag in await svc.list_flags(db)] == ["other"]
    assert sorted(await records(db)) == [("create", "ada", ALL_FIELDS, None), ("delete", "ada", ALL_FIELDS, None)]


@pytest.mark.parametrize("change", [
    lambda db: svc.delete_flag(db, key="nope", actor=ADA), lambda db: svc.update_flag(db, key="nope", updates={}, actor=ADA)])
async def test_a_flag_that_does_not_exist_is_404_and_leaves_no_record(db, change):
    with pytest.raises(HTTPException) as refused:
        await change(db)
    assert refused.value.status_code == 404 and await records(db, "nope") == []


# -- Who changed it last ---------------------------------------------------------------


async def test_the_last_change_shows_the_person_and_falls_back_to_the_recorded_name(db):
    known, unnamed = [User(id=uuid.uuid4(), email=f"{n}@acme.example", username=n, hashed_password="x", full_name=full)
                      for n, full in (("bob", "Bob Baker"), ("cem", None))]
    db.add_all([known, unnamed])
    for key, author in (("by_bob", known.id), ("by_cem", unnamed.id), ("by_nobody", None), ("by_somebody_gone", uuid.uuid4())):
        db.add(FeatureFlag(id=uuid.uuid4(), key=key, enabled_global=True, rollout_percent=100, updated_by_user_id=author))
        if key != "by_nobody":
            db.add(SettingsAuditLog(setting_key=f"feature_flag:{key}", action="update", actor_name="recorded", changed_fields=[], reason=key))
    await db.commit()

    shown = await svc.attach_last_change(db, await svc.list_flags(db))

    assert [(flag.key, flag.updated_by_name, flag.last_change_reason) for flag in shown] == [
        ("by_bob", "Bob Baker", "by_bob"), ("by_cem", "cem", "by_cem"), ("by_nobody", None, None),
        ("by_somebody_gone", "recorded", "by_somebody_gone")]
    assert await svc.attach_last_change(db, []) == []


async def test_the_history_is_of_this_flag_only_newest_first_and_cut(db):
    for minute, key in enumerate(["beta", "beta", "beta", "beta_view", "beta"]):
        db.add(SettingsAuditLog(setting_key=f"feature_flag:{key}", action="update", actor_name="ada", reason=str(minute),
                                changed_fields=None if minute == 4 else ["enabled_global"], created_at=T0 + timedelta(minutes=minute)))
    await db.commit()
    entries = await svc.flag_history(db, "beta", limit=3)
    assert [(entry["reason"], entry["changed_fields"]) for entry in entries] == [
        ("4", []), ("2", ["enabled_global"]), ("1", ["enabled_global"])]
    assert entries[0]["created_at"] == T0 + timedelta(minutes=4)


# -- A flag that owns a nightly job --------------------------------------------------------


async def nightly(db) -> dict:
    rows = (await db.execute(select(NightlyJobObservation).execution_options(populate_existing=True))).scalars().all()
    return {row.schedule_key: row.enabled_since for row in rows}


async def test_a_nightly_job_is_expected_from_the_moment_its_flag_really_goes_on(db):
    mine, other = QUARANTINE_MAINTENANCE, PERF_BASELINE_REFRESH
    db.add_all([NightlyJobObservation(schedule_key=schedule.key, monitoring_since=T0) for schedule in (mine, other)])
    await db.commit()

    async def change(**updates):
        flag = await svc.update_flag(db, key=mine.flag, updates=updates, actor=ADA)
        return flag.updated_at, (await nightly(db))[mine.key]

    await create(db, mine.flag, enabled_global=True, rollout_percent=0)
    assert await nightly(db) == {mine.key: None, other.key: None}, "on for nobody is off"
    switched_on, expected_since = await change(rollout_percent=10)
    assert expected_since == switched_on
    _, unchanged = await change(rollout_percent=50, description="wider")
    assert unchanged == switched_on, "a job that was already due must not get a new grace period"
    await change(enabled_global=False)
    switched_on_again, expected_since = await change(enabled_global=True)
    assert expected_since == switched_on_again > switched_on
    assert (await nightly(db))[other.key] is None


async def test_a_flag_created_switched_on_starts_its_nightly_job_at_once(db):
    db.add(NightlyJobObservation(schedule_key=PERF_BASELINE_REFRESH.key, monitoring_since=T0))
    await db.commit()
    flag = await create(db, PERF_BASELINE_REFRESH.flag, enabled_global=True)
    assert await nightly(db) == {PERF_BASELINE_REFRESH.key: flag.updated_at} and flag.updated_at is not None


# -- The shared cache -------------------------------------------------------------------------


async def test_every_process_answers_from_the_shared_copy_until_the_change_drops_it(db, monkeypatch):
    shared: dict[str, str] = {}

    class Redis:
        async def get(self, key):
            return shared.get(key)

        async def set(self, key, value, ex):
            assert ex == 30
            shared[key] = value

        async def delete(self, key):
            shared.pop(key, None)

    monkeypatch.setattr("app.db.redis_client.get_redis", Redis)
    project = uuid.uuid4()
    await create(db, enabled_global=True, enabled_projects=[project])
    assert await svc.is_enabled("beta_view", db=db, project_id=project) is True
    assert await svc.is_enabled("beta_view", db=db, project_id=uuid.uuid4()) is False, "the copy keeps the allow-list"

    await svc.update_flag(db, key="beta_view", updates={"enabled_global": False}, actor=ADA)
    assert await svc.is_enabled("beta_view", db=db, project_id=project) is True, "nobody is told before the commit"
    assert await svc.is_enabled("beta_view", db=db, project_id=project, fresh=True) is False
    await svc.invalidate_flag_cache("beta_view")
    assert await svc.is_enabled("beta_view", db=db, project_id=project) is False
