"""``/api/v1/feature-flags``: an administrator's change reaches each project's feed, the audit trail and the flag."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.postgres import FeatureFlag, ProjectActivityEvent, SettingsAuditLog, UserRole
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

URL = "/api/v1/feature-flags"


@pytest.fixture
async def sessions():
    async with database(FeatureFlag) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def admin(sessions):
    return await make_user(sessions, UserRole.ADMIN, full_name="Ada Admin")


async def _announced(sessions) -> list[tuple]:
    async with sessions() as db:
        rows = (await db.execute(select(ProjectActivityEvent))).scalars().all()
    assert {r.event_type for r in rows} <= {"feature_flag.project_toggled"}
    return sorted((str(r.project_id), r.context["flag_key"], r.context["state"]) for r in rows)


async def test_each_project_hears_only_about_its_own_switch(client, sessions, admin):
    first, second, third = [str((await make_project(sessions)).id) for _ in range(3)]
    gone = str(uuid.uuid4())

    created = await client.post(URL, json={"key": "beta_view", "enabled_projects": [first, second, gone]}, headers=auth(admin))
    assert created.status_code == 201, created.text
    assert await _announced(sessions) == sorted([(first, "beta_view", "enabled"), (second, "beta_view", "enabled")])

    await client.patch(f"{URL}/beta_view", json={"enabled_projects": [second, third]}, headers=auth(admin))
    changed = sorted([(first, "beta_view", "enabled"), (second, "beta_view", "enabled"),
                      (first, "beta_view", "disabled"), (third, "beta_view", "enabled")])
    assert await _announced(sessions) == changed

    await client.patch(f"{URL}/beta_view", json={"rollout_percent": 10}, headers=auth(admin))  # no project changed
    assert await _announced(sessions) == changed


async def test_an_entry_that_names_no_project_does_not_stop_the_others_being_told(client, sessions, admin):
    project = str((await make_project(sessions)).id)
    await save(sessions, FeatureFlag(id=uuid.uuid4(), key="beta_view", enabled_global=True, rollout_percent=100,
                                     enabled_projects=["checkout", project]))
    cleared = await client.patch(f"{URL}/beta_view", json={"enabled_projects": []}, headers=auth(admin))
    assert cleared.status_code == 200, cleared.text
    assert await _announced(sessions) == [(project, "beta_view", "disabled")]


async def test_a_flag_shows_who_changed_it_last_and_why(client, sessions, admin):
    await save(sessions, FeatureFlag(id=uuid.uuid4(), key="beta_view", enabled_global=False, rollout_percent=100),
               FeatureFlag(id=uuid.uuid4(), key="other", enabled_global=False, rollout_percent=100))
    await client.patch(f"{URL}/beta_view", json={"enabled_global": True, "reason": "pilot"}, headers=auth(admin))
    await client.patch(f"{URL}/other", json={"rollout_percent": 5}, headers=auth(admin))

    flag = (await client.get(f"{URL}/beta_view", headers=auth(admin))).json()
    history = (await client.get(f"{URL}/beta_view/history", headers=auth(admin))).json()

    assert (flag["enabled_global"], flag["updated_by_name"], flag["last_change_reason"]) == (True, "Ada Admin", "pilot")
    assert [(h["action"], h["actor_name"], h["reason"]) for h in history] == [("update", admin.username, "pilot")]
    assert "enabled_global" in str(history[0]["changed_fields"])


async def test_an_unknown_flag_is_404_and_nothing_is_written(client, sessions, admin):
    headers = auth(admin)
    answers = [await client.get(f"{URL}/nope", headers=headers), await client.get(f"{URL}/nope/history", headers=headers),
               await client.patch(f"{URL}/nope", json={"rollout_percent": 1}, headers=headers),
               await client.delete(f"{URL}/nope", headers=headers)]
    assert [a.status_code for a in answers] == [404] * 4
    async with sessions() as db:
        assert (await db.execute(select(SettingsAuditLog))).all() == []


async def test_only_an_administrator_opens_a_flag_or_its_history(client, sessions):
    await save(sessions, FeatureFlag(id=uuid.uuid4(), key="beta_view", enabled_global=True, rollout_percent=100))
    lead = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    for path in ("", "/beta_view", "/beta_view/history"):
        assert (await client.get(f"{URL}{path}", headers=auth(lead))).status_code == 403
    status = await client.get(f"{URL}/beta_view/status", headers=auth(lead))
    assert status.json() == {"key": "beta_view", "enabled": True}  # and no configuration
