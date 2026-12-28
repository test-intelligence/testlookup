"""A project with requirements, test cases and closed test plan runs in memory, for the TM-7 unit tests.

Not a test module. The statements of the requirement services run for real, on the SQLite copy of the schema that
``integration_world_fakes`` makes, so a wrong filter, join or order is seen. What only PostgreSQL has (row locks,
the links a baseline froze as JSONB, the backfill's ``array_agg``) is tested in
``tests/integration/test_requirements_postgres.py``. ``bool_or`` and ``json_typeof`` have the same meaning in SQLite
under another name, so their names are changed on the way.
"""
from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select

from app.core.deps import get_current_active_user, get_db
from app.models.postgres import ManagedTestCase, Project, ProjectMember, Release, Requirement, User, UserRole
from app.models.postgres import TestCaseAuditLog as AuditRow
from app.models.postgres import TestCaseRequirementLink as LinkRow
from app.models.postgres import TestPlanRun as RunRow
from app.models.postgres import TestPlanRunItem as RunItemRow
from app.routers import test_management_data_exports as export_routes
from app.routers import test_management_requirements as routes
from app.services import feature_flags
from app.services.requirement_traceability_service import normalize_requirement_key
from tests.integration_world_fakes import open_world

_NAMES = {"bool_or(": "max(", "json_typeof(": "json_type("}


def _in_sqlite(_conn, _cursor, statement, parameters, _context, _executemany):
    for theirs, ours in _NAMES.items():
        statement = statement.replace(theirs, ours)
    return statement, parameters


@asynccontextmanager
async def requirement_world(monkeypatch):
    """``lena`` leads the project, ``vera`` may only read it, ``otto`` leads another one. Every flag is in ``on``."""
    async with open_world() as maker:
        event.listen(maker.kw["bind"].sync_engine, "before_cursor_execute", _in_sqlite, retval=True)
        lena, vera, otto = (
            User(id=uuid.uuid4(), email=f"{name}@example.invalid", username=name, full_name=full, hashed_password="x",
                 role=role, is_active=True)
            for name, full, role in (
                ("lena", "Lena Lead", UserRole.QA_LEAD), ("vera", None, UserRole.VIEWER), ("otto", None, UserRole.QA_LEAD),
            )
        )
        project = Project(id=uuid.uuid4(), name="Shop", slug="shop", is_active=True)
        other = Project(id=uuid.uuid4(), name="Bank", slug="bank", is_active=True)
        release = Release(id=uuid.uuid4(), project_id=project.id, name="Release 2.4")
        async with maker() as db:
            db.add_all([lena, vera, otto, project, other, release])
            db.add_all([
                ProjectMember(user_id=lena.id, project_id=project.id, role="QA_LEAD"),
                ProjectMember(user_id=vera.id, project_id=project.id, role="VIEWER"),
                ProjectMember(user_id=otto.id, project_id=other.id, role="QA_LEAD"),
            ])
            await db.commit()
        world = SimpleNamespace(
            maker=maker, lena=lena, vera=vera, otto=otto, project=project, other=other, release=release,
            on={"test_case_requirement_traceability", "test_plan_runs", "gitlab"}, runs=0,
            # An hour ago, in whole seconds: what is compared with it is written now.
            t0=datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1),
        )

        async def _is_enabled(key, **_kwargs):
            return key in world.on

        monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
        yield world


async def add(world, *rows):
    async with world.maker() as db:
        db.add_all(rows)
        await db.commit()
    return rows[0]


async def case(world, title, *, project=None, **fields):
    return await add(world, ManagedTestCase(**{
        "id": uuid.uuid4(), "project_id": (project or world.project).id, "title": title, "status": "active",
        "version": 1, **fields}))


async def requirement(world, key, *, project=None, **fields):
    return await add(world, Requirement(**{
        "id": uuid.uuid4(), "project_id": (project or world.project).id, "key": key,
        "key_norm": normalize_requirement_key(key), "status": "active", "source": "manual",
        "created_at": world.t0, "updated_at": world.t0, **fields}))


async def link(world, one, key, kind="verifies", **fields):
    return await add(world, LinkRow(**{
        "id": uuid.uuid4(), "project_id": one.project_id, "test_case_id": one.id, "requirement_key": key,
        "requirement_key_norm": normalize_requirement_key(key), "link_type": kind, **fields}))


async def plan_run(world, results, *, state="closed", release=None, environment=None, minutes=None, project=None):
    """One test plan run with a result for each case of ``results`` (case: status), later than the one before it."""
    world.runs += 1
    at = world.t0 + timedelta(minutes=world.runs if minutes is None else minutes)
    run = RunRow(
        id=uuid.uuid4(), project_id=(project or world.project).id, plan_id=uuid.uuid4(), number=world.runs,
        name=f"Run {world.runs}", state=state, source="person", closed_at=at if state == "closed" else None,
        release_id=release.id if release else None, release_name=release.name if release else None,
        environment_name=environment,
    )
    await add(world, run, *(
        RunItemRow(id=uuid.uuid4(), run_id=run.id, test_case_id=one.id, case_version=one.version, case_title=one.title,
                   status=status, executed_at=at, result_count=1)
        for one, status in results
    ))
    return run


async def stored(world, model=Requirement, **wanted):
    """The rows of a table, by key for requirements, else in a list."""
    async with world.maker() as db:
        found = (await db.execute(select(model).filter_by(**wanted))).scalars().all()
    return {row.key: row for row in found} if model is Requirement else list(found)


async def audits(world):
    return [(row.action, row.details) for row in sorted(await stored(world, AuditRow), key=lambda row: row.created_at)]


async def call(world, method, path, *, by=None, expect=200, **kwargs):
    """A request to the real routes; the sign-in and the session are the only things replaced."""
    app = FastAPI()
    app.include_router(routes.router)
    app.include_router(export_routes.router)

    async def _db():
        async with world.maker() as db:
            yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: by or world.lena
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        answer = await client.request(method, path, **kwargs)
    assert answer.status_code == expect, answer.text
    if not answer.content:
        return None
    return answer.json() if "json" in answer.headers["content-type"] else answer.text
