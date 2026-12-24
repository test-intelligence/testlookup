"""Changing a registered AI agent, and the lifetime of its keys (``agent_principal_service``).

``tests/test_agent_principals.py`` drives the routes. Here are the rules those tests do not reach: moving an agent to
other projects, a new purpose or end date, who may stand behind it, and that no key outlives its agent.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.postgres import (
    AgentPermissionGrant,
    ApiKey,
    IdentityEvent,
    Project,
    ProjectActivityEvent,
    ProjectMember,
    User,
)
from app.services import agent_principal_service as svc
from app.services.agent_principal_service import AgentPrincipalError
from tests.integration_world_fakes import add_project, open_world

NOW = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)
TRIGGER, RISK = "analysis.trigger", "risk.write"


def user(name: str, role: str = "QA_ENGINEER", **fields) -> User:
    return User(id=uuid.uuid4(), username=name, email=f"{name}@example.test", hashed_password="x", role=role,
                **{"is_active": True, **fields})


@pytest.fixture
async def world(monkeypatch):
    """An engineer who works in two projects sponsors one agent, registered in the first of them."""
    monkeypatch.setattr(svc, "_now", lambda: NOW)
    monkeypatch.setattr(svc, "get_password_hash", lambda _value: "not a real hash")
    async with open_world() as maker:
        first, second = await add_project(maker, "First"), await add_project(maker, "Second")
        admin, sponsor = user("ada", "ADMIN"), user("sam")
        async with maker() as db:
            db.add_all([admin, sponsor, *(ProjectMember(user_id=sponsor.id, project_id=project, role="QA_ENGINEER")
                                          for project in (first, second))])
            await db.commit()
            agent = await svc.register_agent(
                db, actor=admin, name="Triage bot", purpose="Triage", sponsor_user_id=sponsor.id, project_ids=[first],
                permissions=[TRIGGER], expires_days=90)
            await db.commit()
        async with maker() as db:
            yield SimpleNamespace(db=db, maker=maker, first=first, second=second, admin=await db.get(User, admin.id),
                                  sponsor=await db.get(User, sponsor.id), agent=await db.get(User, agent.id))


async def update(world, **changes):
    updated = await svc.update_agent(world.db, world.agent, actor=world.admin, **changes)
    await world.db.commit()
    return updated


async def register(world, sponsor: User) -> User:
    agent = await svc.register_agent(world.db, actor=world.admin, name="Other bot", purpose="x", sponsor_user_id=sponsor.id,
                                     project_ids=[world.first], permissions=[TRIGGER], expires_days=30)
    await world.db.commit()
    return agent


async def mint(world, agent: User | None = None, **changes) -> ApiKey:
    key, _raw = await svc.mint_agent_key(world.db, agent or world.agent, actor=world.admin, **{
        "project_id": world.first, "name": "ci", "scopes": ["project:read"], **changes})
    await world.db.commit()
    return key


async def refusal(call) -> tuple[int, str]:
    with pytest.raises(AgentPrincipalError) as refused:
        await call
    return refused.value.status_code, str(refused.value.detail)


async def access(world) -> tuple[set, set]:
    """Where the agent is a member, and what it may do there."""
    members = (await world.db.execute(select(ProjectMember.project_id).where(ProjectMember.user_id == world.agent.id))).scalars()
    grants = (await world.db.execute(select(AgentPermissionGrant.project_id, AgentPermissionGrant.permission))).all()
    return set(members), {tuple(grant) for grant in grants}


async def feed(world) -> list[tuple]:
    rows = (await world.db.execute(select(ProjectActivityEvent).where(
        ProjectActivityEvent.event_type == "agent.grants_changed"))).scalars().all()
    return sorted((row.project_id, row.context["permissions"]) for row in rows)


async def last_event(world) -> dict:
    events = (await world.db.execute(select(IdentityEvent).where(IdentityEvent.event_type == "AGENT_UPDATED"))).scalars().all()
    assert len(events) == 1 and events[0].actor_id == world.admin.id
    return events[0].detail


# -- Changing an agent ----------------------------------------------------------


async def test_an_agent_moved_to_another_project_keeps_nothing_in_the_old_one(world):
    await update(world, project_ids=[world.second])

    assert await access(world) == ({world.second}, {(world.second, TRIGGER)})
    assert await feed(world) == sorted([
        (world.first, "nothing (removed from this project)"), (world.second, TRIGGER)])
    event = await last_event(world)
    assert (event["before"], event["after"]) == ({str(world.first): [TRIGGER]}, {str(world.second): [TRIGGER]})
    left = (await world.db.execute(select(ProjectMember.user_id).where(ProjectMember.project_id == world.first))).scalars().all()
    assert left == [world.sponsor.id], "the people of the old project were removed with the agent"


async def test_new_permissions_replace_the_old_ones_and_the_projects_stay(world):
    await update(world, project_ids=[world.first, world.second])
    await update(world, permissions=[RISK, RISK])
    assert await access(world) == ({world.first, world.second}, {(world.first, RISK), (world.second, RISK)})


async def test_another_agent_keeps_its_permissions(world):
    other = await register(world, world.sponsor)
    await update(world, permissions=[RISK])
    held = await svc.grants_by_project(world.db, [world.agent.id, other.id])
    assert held == {world.agent.id: {world.first: [RISK]}, other.id: {world.first: [TRIGGER]}}


async def test_an_agent_can_be_left_with_reading_only(world):
    await update(world, permissions=[])
    assert await access(world) == ({world.first}, set())
    assert await feed(world) == [(world.first, "reads only")]


async def test_a_new_purpose_and_end_date_leave_its_access_alone(world):
    await update(world, purpose="  Nightly triage ", expires_days=1)

    assert (world.agent.agent_purpose, world.agent.agent_expires_at) == ("Nightly triage", NOW + timedelta(days=1))
    assert await access(world) == ({world.first}, {(world.first, TRIGGER)})
    event = await last_event(world)
    assert event["changed"] == ["purpose", "expires_at"] and event["before"] == event["after"]
    assert await feed(world) == [], "the project was told that permissions changed"


@pytest.mark.parametrize(("days", "allowed"), [(0, False), (1, True), (365, True), (366, False)])
async def test_an_agent_ends_within_a_year(world, days, allowed):
    register = dict(actor=world.admin, name="Second bot", purpose="x", sponsor_user_id=world.sponsor.id,
                    project_ids=[world.first], permissions=[], expires_days=days)
    if allowed:
        assert (await update(world, expires_days=days)).agent_expires_at == NOW + timedelta(days=days)
        assert (await svc.register_agent(world.db, **register)).agent_expires_at == NOW + timedelta(days=days)
    else:
        assert await refusal(update(world, expires_days=days)) == (422, "expires_days must be between 1 and 365")
        assert (await refusal(svc.register_agent(world.db, **register)))[0] == 422


async def test_a_project_that_is_gone_or_closed_to_the_sponsor_changes_nothing(world):
    unknown = uuid.uuid4()
    async with world.maker() as db:
        archived = Project(id=uuid.uuid4(), name="Archived", slug="archived", is_active=False)
        private = Project(id=uuid.uuid4(), name="Private", slug="private", is_active=True)
        db.add_all([archived, private])
        await db.commit()

    status, said = await refusal(update(world, project_ids=[world.first, archived.id, unknown]))
    assert status == 404 and str(archived.id) in said and str(unknown) in said and str(world.first) not in said
    status, said = await refusal(update(world, project_ids=[private.id]))
    assert (status, "Private: the sponsor is not a member" in said) == (422, True)
    assert await access(world) == ({world.first}, {(world.first, TRIGGER)})


async def test_a_revoked_agent_is_neither_changed_nor_given_a_key(world):
    await svc.revoke_agent(world.db, world.agent, actor=world.admin, reason="leaked")
    for call in (update(world, purpose="again"), mint(world)):
        assert await refusal(call) == (409, "The agent is revoked; register a new one")
    assert world.agent.agent_purpose == "Triage"


async def test_a_person_is_not_found_or_listed_as_an_agent(world):
    assert await svc.list_agents(world.db) == await svc.list_agents(world.db, sponsor_id=world.sponsor.id) == [world.agent]
    assert await svc.list_agents(world.db, sponsor_id=world.admin.id) == []
    assert await svc.get_agent(world.db, world.agent.id) is world.agent
    for other in (world.sponsor.id, uuid.uuid4()):
        assert await refusal(svc.get_agent(world.db, other)) == (404, "Agent not found")


# -- Who stands behind it -------------------------------------------------------


@pytest.mark.parametrize(("fields", "status", "says"), [
    (None, 404, "Sponsor not found"),
    ({"is_active": False}, 422, "deactivated"),
    ({"erased_at": NOW}, 422, "deactivated"),
    ({"is_service_account": True}, 422, "must be a person"),
    ({"is_synthetic": True}, 422, "must be a person"),
    ({"principal_type": "agent"}, 422, "must be a person"),
], ids=["nobody", "account off", "erased", "service account", "demo user", "another agent"])
async def test_an_agent_needs_a_person_with_a_working_account(world, fields, status, says):
    sponsor = user("other", "ADMIN", **(fields or {}))
    if fields is not None:
        world.db.add(sponsor)
        await world.db.commit()
    before = (await world.db.execute(select(User.id))).scalars().all()

    refused = await refusal(svc.register_agent(
        world.db, actor=world.admin, name="Bot", purpose="x", sponsor_user_id=sponsor.id, project_ids=[world.first],
        permissions=[], expires_days=7))

    assert refused[0] == status and says in refused[1]
    assert (await world.db.execute(select(User.id))).scalars().all() == before


async def test_a_person_who_leaves_takes_every_key_of_their_own_agents_and_nobody_elses(world):
    """Also the key of an agent that was switched off before: it would work again as soon as somebody turned that agent on."""
    colleague = user("cora")
    world.db.add_all([colleague, ProjectMember(user_id=colleague.id, project_id=world.first, role="QA_ENGINEER")])
    await world.db.commit()
    theirs, off = await register(world, colleague), await register(world, world.sponsor)
    keys = {name: await mint(world, agent) for name, agent in (("own", world.agent), ("off", off), ("theirs", theirs))}
    off.is_active = False
    await world.db.commit()

    revoked = await svc.deactivate_agents_of_sponsor(world.db, world.sponsor, actor=world.admin, reason="left the company")
    await world.db.commit()

    assert {key.key_id for key in revoked} == {keys["own"].id, keys["off"].id}
    async with world.maker() as db:
        assert {name for name, key in keys.items() if (await db.get(ApiKey, key.id)).is_active} == {"theirs"}
        assert [(await db.get(User, agent.id)).is_active for agent in (world.agent, off, theirs)] == [False, False, True]


async def test_revoking_an_agent_twice_keeps_the_first_reason_only(world):
    await mint(world)
    first = await svc.revoke_agent(world.db, world.agent, actor=world.admin, reason="its key leaked")
    again = await svc.revoke_agent(world.db, world.agent, actor=world.admin, reason="clean up")
    events = (await world.db.execute(select(IdentityEvent).where(IdentityEvent.event_type == "AGENT_REVOKED"))).scalars().all()
    assert (len(first), again) == (1, [])
    assert [(event.detail["reason"], event.detail["revoked_keys"]) for event in events] == [("its key leaked", 1)]


# -- Keys -----------------------------------------------------------------------


@pytest.mark.parametrize(("agent_days", "key_days", "lives"), [(90, 7, 7), (3, 7, 3), (3, 3, 3), (90, 30, 30)])
async def test_a_key_never_outlives_its_agent(world, agent_days, key_days, lives):
    world.agent.agent_expires_at = NOW + timedelta(days=agent_days)
    assert (await mint(world, expires_days=key_days)).expires_at == NOW + timedelta(days=lives)


async def test_an_end_date_without_a_zone_is_utc(world):
    world.agent.agent_expires_at = datetime(2026, 11, 4, 9, 0)
    assert (await mint(world, expires_days=7)).expires_at == NOW + timedelta(days=2)


@pytest.mark.parametrize("days", [0, 31])
async def test_a_key_lives_one_to_thirty_days(world, days):
    assert await refusal(mint(world, expires_days=days)) == (422, "expires_days must be between 1 and 30")


async def test_a_key_carries_each_scope_once_and_at_least_one(world):
    key = await mint(world, scopes=[" project:read", "", "project:write", "project:read"], name=" nightly ")
    assert (key.scopes, key.name, key.project_id, key.user_id) == (
        ["project:read", "project:write"], "nightly", world.first, world.agent.id)
    status, said = await refusal(mint(world, scopes=["", "  "]))
    assert status == 422 and "at least one scope: project:read, project:write, stream:write" in said
    assert len((await world.db.execute(select(ApiKey))).all()) == 1
