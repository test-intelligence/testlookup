"""The project-scoped user directory also scopes memberships and access history.

A QA lead is limited to people they share an active project with. Two reads
about one person did not originally follow that boundary:
``GET /users/{id}/memberships`` listed every project the person is in, and
``GET /users/{id}/access-audit`` listed every change to their access, for any
account on the instance. On an instance shared by teams that should not see
each other, that names the other teams' projects and who administers them.

A lead now reads both only for a person they can see, and only the rows about
active projects the lead is in. The legacy ``instance`` configuration value
cannot restore the unbounded reads.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.models.postgres import AccessAuditLog, Project, ProjectMember, User, UserRole
from app.routers import users as route

_TABLES = [User.__table__, Project.__table__, ProjectMember.__table__, AccessAuditLog.__table__]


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

        people = {name: user(name) for name in ("ada", "cy")}
        people["lead"] = user("lead", UserRole.QA_LEAD)
        people["admin"] = user("admin", UserRole.ADMIN)
        alpha, beta = (Project(id=uuid.uuid4(), name=n, slug=n) for n in ("alpha", "beta"))
        db.add_all([alpha, beta])
        await db.flush()
        # The lead is in alpha only. Ada is in both; Cy is in beta only.
        for name, project in (("lead", alpha), ("ada", alpha), ("ada", beta), ("cy", beta)):
            db.add(ProjectMember(id=uuid.uuid4(), user_id=people[name].id, project_id=project.id))
        for action, project in (("member.added", alpha), ("member.added", beta), ("user.role_changed", None)):
            db.add(AccessAuditLog(
                id=uuid.uuid4(), actor_user_id=people["admin"].id, actor_name="admin",
                target_user_id=people["ada"].id, project_id=project.id if project else None, action=action,
            ))
        await db.commit()
        yield db, people, {"alpha": alpha, "beta": beta}
    await engine.dispose()


async def _memberships(db, caller, person) -> set[str]:
    rows = await route.get_user_memberships(person.id, db=db, current_user=caller)
    return {row["project_name"] for row in rows}


async def _history(db, caller, person) -> list[tuple[str, str | None]]:
    rows = await route.get_user_access_audit(person.id, limit=50, db=db, current_user=caller)
    return sorted((row["action"], row["project_id"]) for row in rows)


async def test_legacy_instance_scope_cannot_widen_memberships_or_history(world, monkeypatch):
    db, people, projects = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "instance")
    assert await _memberships(db, people["lead"], people["ada"]) == {"alpha"}
    assert await _history(db, people["lead"], people["ada"]) == [
        ("member.added", str(projects["alpha"].id))
    ]
    reads = ((route.get_user_memberships, {}), (route.get_user_access_audit, {"limit": 50}))
    for read, extra in reads:
        with pytest.raises(HTTPException, match="User not found") as hidden:
            await read(people["cy"].id, db=db, current_user=people["lead"], **extra)
        assert hidden.value.status_code == 404


async def test_scoped_a_lead_reads_only_the_memberships_in_their_own_projects(world, monkeypatch):
    db, people, _ = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "projects")
    assert await _memberships(db, people["lead"], people["ada"]) == {"alpha"}


async def test_scoped_a_lead_reads_only_the_changes_about_their_own_projects(world, monkeypatch):
    db, people, projects = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "projects")
    # Not beta's row, and not the instance role change, which is about no project.
    assert await _history(db, people["lead"], people["ada"]) == [("member.added", str(projects["alpha"].id))]


@pytest.mark.parametrize("read", ["get_user_memberships", "get_user_access_audit"])
async def test_scoped_a_person_the_lead_cannot_see_reads_as_not_found(world, monkeypatch, read):
    db, people, _ = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "projects")
    extra = {"limit": 50} if read == "get_user_access_audit" else {}

    async def answer(user_id):
        with pytest.raises(HTTPException) as refused:
            await getattr(route, read)(user_id, db=db, current_user=people["lead"], **extra)
        return refused.value.status_code, refused.value.detail

    assert await answer(people["cy"].id) == await answer(uuid.uuid4()) == (404, "User not found")


async def test_scoped_an_administrator_still_reads_everything(world, monkeypatch):
    db, people, _ = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "projects")
    assert await _memberships(db, people["admin"], people["ada"]) == {"alpha", "beta"}
    assert len(await _history(db, people["admin"], people["ada"])) == 3


async def test_scoped_a_lead_reads_their_own_memberships(world, monkeypatch):
    db, people, _ = world
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "projects")
    assert await _memberships(db, people["lead"], people["lead"]) == {"alpha"}
