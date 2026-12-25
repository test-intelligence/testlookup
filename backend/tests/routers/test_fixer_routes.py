"""The Fixer's routes: who may start a run, when a run is refused, and whose fix attempts a person can open."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.security import hash_token
from app.db import redis_client
from app.models.postgres import AgentConfig, ApiKey, FixAttempt, ProjectMember, SettingsAuditLog, UserRole
from app.worker import tasks
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save


class _Locks:
    """The app's Redis with the set-if-absent the dispatch lock needs."""

    def __init__(self, redis):
        self._redis = redis

    def __getattr__(self, name):
        return getattr(self._redis, name)

    async def set(self, key, value, ex=None, nx=False):
        if nx and await self._redis.get(key) is not None:
            return None
        return await self._redis.set(key, value, ex=ex)


@pytest.fixture
async def sessions():
    async with database(AgentConfig, FixAttempt) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
def queued(client, monkeypatch, fake_redis):
    """What reached the broker, and a way to take the broker down."""
    locks, state = _Locks(fake_redis), SimpleNamespace(runs=[], down=False)

    def _delay(*args):
        if state.down:
            raise ConnectionError("no broker")
        state.runs.append(args)

    monkeypatch.setattr(redis_client, "get_redis", lambda: locks)
    monkeypatch.setattr(tasks, "run_fixer_run_task", SimpleNamespace(delay=_delay))
    return state


@pytest.fixture
async def team(sessions):
    ours, theirs = await make_project(sessions), await make_project(sessions)
    return SimpleNamespace(
        ours=ours, theirs=theirs, url=f"/api/v1/projects/{ours.id}/fixer", admin=await make_user(sessions, UserRole.ADMIN),
        engineer=await make_user(sessions, UserRole.QA_ENGINEER, ours), viewer=await make_user(sessions, UserRole.VIEWER, ours),
        outsider=await make_user(sessions, UserRole.QA_LEAD, theirs))


async def _policy(sessions, project, *, mode="shadow", runner="none", enabled=True):
    await save(sessions, AgentConfig(
        id=uuid.uuid4(), project_id=project.id, agent_id="fixer", enabled=enabled, mode=mode, config_version=1,
        config={"extensions": {"fixer": {"runner": {"type": runner}, "schedule": "daily"}}}))


def _attempt(project, status="proposed", *, minutes=0, **values):
    return FixAttempt(id=uuid.uuid4(), project_id=project.id, fixer_run_id=uuid.uuid4(), test_fingerprint="fp",
                      status=status, attempt_no=1, egress_opened=False,
                      created_at=datetime.now(timezone.utc) - timedelta(minutes=minutes), **values)


async def _requested(sessions) -> list:
    async with sessions() as db:
        rows = await db.execute(select(SettingsAuditLog.setting_key, SettingsAuditLog.actor_id, SettingsAuditLog.changed_fields))
        return [(key, actor, fields) for key, actor, fields in rows if key.startswith("fixer.run")]


# -- starting a run ---------------------------------------------------------------------------------------------


async def test_members_read_the_policy_in_force(client, sessions, team):
    before = (await client.get(f"{team.url}/config", headers=auth(team.viewer))).json()
    await _policy(sessions, team.ours, mode="suggest", runner="docker")
    after = (await client.get(f"{team.url}/config", headers=auth(team.viewer))).json()

    assert (before["enabled"], before["mode"], before["schedule"]) == (False, "shadow", "off")
    assert (after["enabled"], after["mode"], after["runner"]["type"], after["schedule"]) == (
        True, "suggest", "docker", "daily")
    assert (await client.get(f"{team.url}/config", headers=auth(team.outsider))).status_code == 403


async def test_an_engineer_starts_one_run_at_a_time_and_is_on_record(client, sessions, team, queued):
    await _policy(sessions, team.ours)

    started = await client.post(f"{team.url}/run", headers=auth(team.engineer))
    again = await client.post(f"{team.url}/run", headers=auth(team.engineer))

    run_id = started.json()["fixer_run_id"]
    assert (started.status_code, again.status_code) == (202, 409)
    assert queued.runs == [(str(team.ours.id), run_id, "manual")]
    assert await _requested(sessions) == [
        (f"fixer.run:{team.ours.id}", team.engineer.id, [f"fixer_run_id:{run_id}"])]


async def test_a_run_that_could_not_be_queued_leaves_the_next_one_free(client, sessions, team, queued):
    await _policy(sessions, team.ours)
    queued.down = True
    assert (await client.post(f"{team.url}/run", headers=auth(team.engineer))).status_code == 503
    assert await _requested(sessions) == []
    queued.down = False
    assert (await client.post(f"{team.url}/run", headers=auth(team.engineer))).status_code == 202


@pytest.mark.parametrize("policy,answer,says", [
    (None, 403, "disabled"), ({"enabled": False}, 403, "disabled"), ({"mode": "suggest"}, 422, "docker"),
])
async def test_a_policy_that_does_not_allow_a_run_refuses_it(client, sessions, team, queued, policy, answer, says):
    if policy is not None:
        await _policy(sessions, team.ours, **policy)
    response = await client.post(f"{team.url}/run", headers=auth(team.engineer))
    assert response.status_code == answer and says in response.json()["detail"]
    assert (queued.runs, await _requested(sessions)) == ([], [])


@pytest.mark.parametrize("status,minutes,answer", [
    ("validating", 5, 409), ("selected", 5, 409), ("proposed", 5, 202), ("validating", 90, 202)])
async def test_only_a_recent_unfinished_attempt_blocks_a_run(client, sessions, team, queued, status, minutes, answer):
    await _policy(sessions, team.ours)
    await save(sessions, _attempt(team.ours, status, minutes=minutes), _attempt(team.theirs, "validating"))
    assert (await client.post(f"{team.url}/run", headers=auth(team.engineer))).status_code == answer
    assert len(queued.runs) == (answer == 202)


async def test_the_role_in_this_project_decides_who_may_start_a_run(client, sessions, team, queued):
    await _policy(sessions, team.ours)
    visitor = await make_user(sessions, UserRole.QA_LEAD, team.theirs)
    await save(sessions, ProjectMember(id=uuid.uuid4(), user_id=visitor.id, project_id=team.ours.id, role="VIEWER"))
    for person in (team.viewer, visitor, team.outsider):
        assert (await client.post(f"{team.url}/run", headers=auth(person))).status_code == 403
    assert (queued.runs, await _requested(sessions)) == ([], [])


# -- what the runs tried ----------------------------------------------------------------------------------------------


async def test_attempts_are_paged_newest_first_for_this_project_only(client, sessions, team):
    await save(sessions, _attempt(team.theirs, test_name="foreign"),
               *[_attempt(team.ours, minutes=n, test_name=f"t{n}") for n in (3, 1, 2)])

    async def _page(**params):
        body = (await client.get(f"{team.url}/attempts", params=params, headers=auth(team.viewer))).json()
        return [a["test_name"] for a in body["items"]], body["total"]

    assert await _page() == (["t1", "t2", "t3"], 3)
    assert await _page(limit=1, offset=1) == (["t2"], 3)
    assert await _page(limit=0, offset=-5) == (["t1"], 3)  # brought into range, not an error
    assert await _page(offset=3) == ([], 3)
    assert (await client.get(f"{team.url}/attempts", headers=auth(team.outsider))).status_code == 403


async def test_an_attempt_opens_with_its_patch_for_its_own_project(client, sessions, team):
    ledger = uuid.uuid4()
    row = _attempt(team.ours, test_name="t", patch="--- a\n+++ b", runner_log_digest="ab12", ledger_run_id=ledger,
                   validation_reruns=5, validation_passed=4)
    foreign = _attempt(team.theirs)
    await save(sessions, row, foreign)
    url = "/api/v1/fixer/attempts"

    for person in (team.viewer, team.admin):
        body = (await client.get(f"{url}/{row.id}", headers=auth(person))).json()
        assert (body["patch"], body["runner_log_digest"], body["ledger_run_id"]) == ("--- a\n+++ b", "ab12", str(ledger))
        assert body["validation"] == {"reruns": 5, "passed": 4}
    for attempt_id, answer in ((foreign.id, 403), (uuid.uuid4(), 404), ("42", 400)):
        assert (await client.get(f"{url}/{attempt_id}", headers=auth(team.viewer))).status_code == answer


async def test_a_projects_key_opens_that_projects_attempts_only_even_when_an_administrator_made_it(client, sessions, team):
    ours, theirs = _attempt(team.ours), _attempt(team.theirs)
    await save(sessions, ours, theirs, ApiKey(
        id=uuid.uuid4(), user_id=team.admin.id, project_id=team.ours.id, name="ci", key_hint="tl_ci",
        key_hash=hash_token("tl_ci_key"), scopes=["project:read"], is_active=True))
    answers = [(await client.get(f"/api/v1/fixer/attempts/{row.id}", headers={"X-API-Key": "tl_ci_key"})).status_code
               for row in (ours, theirs)]
    assert answers == [200, 403]
