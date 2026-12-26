"""An assistant's code and tokens under requests that arrive together, on PostgreSQL.

The router tests in ``tests/routers/test_oauth_token_and_connection_routes.py`` send one request after another to a
database without row locks. A code or a refresh token that two requests present in the same instant is accepted once
only because of the locks taken in ``app/services/oauth/connections.py``, so that is shown here.

Requires ``TESTLOOKUP_POSTGRES_TEST_DSN`` (migrated to head).
"""
from __future__ import annotations

import asyncio
import os
import uuid

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.postgres import (
    OAuthAuthorizationCode,
    OAuthClient,
    OAuthGrant,
    OAuthToken,
    Project,
    ProjectMember,
    User,
    UserRole,
)
from app.services.oauth import connections
from tests.routers.deployed_app import deployed_app
from tests.routers.oauth_flow import answer_in, connect, decide, exchange, publish, renew, turn_on
from tests.routers.router_app import make_project, make_user, save

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

TOGETHER = 6


@pytest.fixture
async def sessions():
    dsn = os.environ.get("TESTLOOKUP_POSTGRES_TEST_DSN")
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is required for this integration test")
    engine = create_async_engine(dsn, pool_size=TOGETHER * 3)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    yield maker
    await engine.dispose()


@pytest.fixture
async def project(sessions):
    made = await make_project(sessions, name=f"Races {uuid.uuid4().hex[:8]}")
    yield made
    async with sessions() as db:
        await db.execute(delete(Project).where(Project.id == made.id))
        await db.commit()


async def _member(sessions, project) -> User:
    """In two steps: the foreign key wants the person first."""
    made = await make_user(sessions, UserRole.QA_ENGINEER)
    await save(sessions, ProjectMember(id=uuid.uuid4(), user_id=made.id, project_id=project.id, role=UserRole.QA_ENGINEER))
    return made


@pytest.fixture
async def person(sessions, project):
    made = await _member(sessions, project)
    yield made
    async with sessions() as db:
        await db.execute(delete(User).where(User.id == made.id))
        await db.execute(delete(OAuthClient))
        await db.commit()


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    turn_on(monkeypatch)
    publish(monkeypatch)
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


async def _connections_of(sessions, person) -> list[OAuthGrant]:
    async with sessions() as db:
        return list((await db.execute(select(OAuthGrant).where(OAuthGrant.user_id == person.id))).scalars())


async def test_a_code_presented_by_several_requests_at_once_opens_one_connection(client, sessions, person, project):
    code = answer_in(await decide(client, person, project))["code"]

    answers = await asyncio.gather(*(exchange(client, code) for _ in range(TOGETHER)))

    assert sorted(answer.status_code for answer in answers) == [200] + [400] * (TOGETHER - 1)
    [connection] = await _connections_of(sessions, person)
    assert connection.revoked_reason == connections.ENDED_CODE_REPLAY, "a code seen twice may have been stolen"


async def test_a_refresh_token_presented_by_several_requests_at_once_is_exchanged_once(client, sessions, person, project):
    tokens = await connect(client, person, project)

    answers = await asyncio.gather(*(renew(client, tokens["refresh_token"]) for _ in range(TOGETHER)))

    assert sorted(answer.status_code for answer in answers) == [200] + [400] * (TOGETHER - 1)
    [connection] = await _connections_of(sessions, person)
    assert connection.revoked_reason == connections.ENDED_REFRESH_REPLAY


async def _take_away(sessions, person, *, hold: float = 0) -> None:
    async with sessions() as db:
        await connections.end_connections_of_person(db, person.id, reason=connections.ENDED_ACCOUNT_LOCKED)
        await asyncio.sleep(hold)
        await db.commit()


async def test_access_taken_away_during_the_exchange_waits_for_it_and_ends_what_it_opened(
    client, sessions, person, project, monkeypatch,
):
    code = answer_in(await decide(client, person, project))["code"]
    issue, reached = connections._issue, asyncio.Event()

    async def slowly(*args, **kwargs):
        issued = await issue(*args, **kwargs)
        reached.set()
        await asyncio.sleep(0.3)  # the connection is written and not yet committed
        return issued

    monkeypatch.setattr(connections, "_issue", slowly)
    exchanging = asyncio.create_task(exchange(client, code))
    await asyncio.wait_for(reached.wait(), 10)
    await _take_away(sessions, person)

    assert (await exchanging).status_code == 200
    [connection] = await _connections_of(sessions, person)
    assert connection.revoked_reason == connections.ENDED_ACCOUNT_LOCKED


async def test_an_exchange_that_starts_while_access_is_taken_away_opens_nothing(client, sessions, person, project):
    code = answer_in(await decide(client, person, project))["code"]

    taking = asyncio.create_task(_take_away(sessions, person, hold=0.3))
    await asyncio.sleep(0.1)
    answer = await exchange(client, code)
    await taking

    assert (answer.status_code, answer.json()["error"]) == (400, "invalid_grant")
    assert await _connections_of(sessions, person) == []


async def test_removing_the_person_or_the_project_removes_the_connection(client, sessions, person, project):
    other = await _member(sessions, project)
    await connect(client, person, project)
    await connect(client, other, project)

    async def rows() -> tuple[int, int, int]:
        async with sessions() as db:
            mine = select(OAuthGrant.id).where(OAuthGrant.project_id == project.id)
            counted = [
                select(func.count()).select_from(OAuthGrant).where(OAuthGrant.project_id == project.id),
                select(func.count()).select_from(OAuthToken).where(OAuthToken.grant_id.in_(mine)),
                select(func.count()).select_from(OAuthAuthorizationCode)
                .where(OAuthAuthorizationCode.project_id == project.id),
            ]
            return tuple([(await db.execute(query)).scalar_one() for query in counted])  # type: ignore[return-value]

    assert await rows() == (2, 4, 2)
    async with sessions() as db:
        await db.execute(delete(User).where(User.id == other.id))
        await db.commit()
    assert await rows() == (1, 2, 1)
    async with sessions() as db:
        await db.execute(update(User).where(User.id == person.id).values(full_name="Still here"))
        await db.execute(delete(Project).where(Project.id == project.id))
        await db.commit()
        left = await db.execute(select(func.count()).select_from(OAuthToken).join(OAuthGrant).where(
            OAuthGrant.user_id == person.id))
        assert left.scalar_one() == 0
    assert await rows() == (0, 0, 0)
