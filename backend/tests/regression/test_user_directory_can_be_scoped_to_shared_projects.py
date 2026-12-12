"""The user directory is limited to people who share an active project.

A QA lead could list every account on the instance: name, e-mail address and
role. On an instance shared by teams that should not see each other, that is
a directory of everyone. A non-administrator is therefore limited to
themselves and their active-project colleagues. The former
``USER_DIRECTORY_SCOPE=instance`` value remains accepted for deployment
compatibility but cannot widen that authorization boundary.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from starlette.responses import Response

from app.core.config import settings
from app.models.postgres import Project, ProjectMember, User, UserRole
from app.routers import users as route

_TABLES = [User.__table__, Project.__table__, ProjectMember.__table__]


@pytest.fixture
async def world():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(User.metadata.create_all, tables=_TABLES)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        def user(name: str, role: UserRole = UserRole.QA_ENGINEER) -> User:
            row = User(id=uuid.uuid4(), email=f"{name}@example.com", username=name, full_name=name.title(),
                       hashed_password="x", role=role.value)
            db.add(row)
            return row

        people = {name: user(name) for name in ("ada", "bob", "cy", "dee", "eve")}
        people["lead"] = user("lead", UserRole.QA_LEAD)
        people["admin"] = user("admin", UserRole.ADMIN)
        alpha, beta = (Project(id=uuid.uuid4(), name=n, slug=n) for n in ("alpha", "beta"))
        archived = Project(id=uuid.uuid4(), name="archived", slug="archived", is_active=False)
        db.add_all([alpha, beta, archived])
        await db.flush()
        for name, project in (
            ("lead", alpha), ("ada", alpha), ("bob", alpha), ("cy", beta), ("dee", beta),
            ("lead", archived), ("eve", archived),
        ):
            db.add(ProjectMember(id=uuid.uuid4(), user_id=people[name].id, project_id=project.id))
        await db.commit()
        yield db, people
    await engine.dispose()


async def _listed(db, caller) -> set[str]:
    rows = await route.list_users(
        response=Response(), is_active=None, role=None, q=None, page=1, page_size=50, db=db, current_user=caller,
    )
    return {row.username for row in rows}


async def test_legacy_instance_scope_cannot_widen_a_leads_directory(world, monkeypatch):
    db, people = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "instance")
    assert await _listed(db, people["lead"]) == {"lead", "ada", "bob"}


async def test_scoped_a_lead_sees_themselves_and_their_project_colleagues(world, monkeypatch):
    db, people = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "projects")
    assert await _listed(db, people["lead"]) == {"lead", "ada", "bob"}


async def test_an_inactive_shared_project_does_not_expose_a_colleague(world, monkeypatch):
    db, people = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "projects")
    assert "eve" not in await _listed(db, people["lead"])


async def test_scoped_the_count_header_matches_what_is_listed(world, monkeypatch):
    db, people = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "projects")
    response = Response()
    await route.list_users(response=response, is_active=None, role=None, q=None, page=1, page_size=50,
                           db=db, current_user=people["lead"])
    assert response.headers["X-Total-Count"] == "3", "the total must not reveal how many accounts exist"


async def test_scoped_an_administrator_still_sees_everyone(world, monkeypatch):
    db, people = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "projects")
    assert await _listed(db, people["admin"]) == set(people)


async def test_scoped_a_person_outside_the_callers_projects_reads_as_not_found(world, monkeypatch):
    db, people = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "projects")
    assert (await route.get_user(people["ada"].id, db=db, current_user=people["lead"])).username == "ada"
    with pytest.raises(HTTPException) as hidden:
        await route.get_user(people["cy"].id, db=db, current_user=people["lead"])
    with pytest.raises(HTTPException) as absent:
        await route.get_user(uuid.uuid4(), db=db, current_user=people["lead"])
    assert (hidden.value.status_code, hidden.value.detail) == (absent.value.status_code, absent.value.detail)


async def test_scoped_a_lead_with_no_project_sees_only_themselves(world, monkeypatch):
    db, people = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "projects")
    loner = User(id=uuid.uuid4(), email="loner@example.com", username="loner", hashed_password="x",
                 role=UserRole.QA_LEAD.value)
    db.add(loner)
    await db.commit()
    assert await _listed(db, loner) == {"loner"}
    assert (await db.execute(select(User))).scalars().all()  # the others exist; they are just not shown


async def test_scoped_an_administrators_project_bound_key_gets_the_scoped_view(world, monkeypatch):
    """A key bound to one project is a pipeline's credential, whoever owns it."""
    from app.core.deps import _bind_api_key_project

    db, people = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "projects")
    admin = people["admin"]
    _bind_api_key_project(admin, uuid.uuid4())
    try:
        assert await _listed(db, admin) == {"admin"}
    finally:
        _bind_api_key_project(admin, None)
    assert await _listed(db, admin) == set(people)
