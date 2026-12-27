"""A throwaway project for the test plan run integration tests (TM-5).

Not a test module: the ``test_test_plan_run*_postgres.py`` files import from it.
In the database named by ``TESTLOOKUP_POSTGRES_TEST_DSN`` (migrated to head)
``plan_run_world`` makes two projects with a release each: a tester, a QA
engineer, a QA lead and a viewer are members of the first, a QA lead of the
other is an outsider. The rest are calls to the real test-management router.
Everything is deleted afterwards.
"""
from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.deps import get_current_active_user, get_db
from app.models.postgres import (
    ManagedTestCase,
    Project,
    ProjectMember,
    Release,
    SettingsAuditLog,
    TestCaseAuditLog as AuditRow,
    TestPlan as PlanRow,
    TestPlanItem as PlanItemRow,
    User,
    UserRole,
)
from app.models.schemas import ManagedTestCaseCreate, ManagedTestCaseUpdate
from app.models.schemas import TestPlanCreate as PlanCreate, TestPlanItemCreate as PlanItemCreate
from app.routers import test_management as tm_router
from app.services import feature_flags
from app.services import test_plan_run_vocab as vocab
from app.services.test_management_service import (
    add_test_plan_item,
    create_managed_test_case,
    create_test_plan,
    update_managed_test_case,
)
from app.services.test_plan_run_import_service import parity_report

BASE = "/api/v1/test-management"
STEPS = [
    {"step_number": 1, "action": "Open the basket", "expected_result": "The basket opens"},
    {"step_number": 2, "action": "Pay by card", "expected_result": "The payment is taken"},
    {"step_number": 3, "action": "Read the receipt", "expected_result": "It names the card"},
]


def dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


def _switch(monkeypatch) -> SimpleNamespace:
    """The ``test_plan_runs`` answer for this test; every other flag keeps its own."""
    answer = SimpleNamespace(on=True, asked=[])
    real = feature_flags.is_enabled

    async def _is_enabled(key, **kwargs):
        if key != vocab.FLAG:
            return await real(key, **kwargs)
        answer.asked.append(kwargs.get("project_id"))
        return answer.on

    monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
    return answer


def user(token: str, name: str, role: UserRole) -> User:
    return User(
        id=uuid.uuid4(), email=f"tm5-{name}-{token}@example.invalid", username=f"tm5-{name}-{token}",
        full_name=f"TM5 {name.title()}", hashed_password="not-a-real-password", role=role, is_active=True,
    )


@asynccontextmanager
async def plan_run_world(monkeypatch):
    from app.db.postgres import dispose_engine_for_loop

    flag = _switch(monkeypatch)
    await dispose_engine_for_loop()
    pg_engine = create_async_engine(dsn(), pool_size=4, max_overflow=0)
    token = uuid.uuid4().hex[:12]
    tess = user(token, "tester", UserRole.TESTER)
    enzo = user(token, "engineer", UserRole.QA_ENGINEER)
    lena = user(token, "lead", UserRole.QA_LEAD)
    vera = user(token, "viewer", UserRole.VIEWER)
    outsider = user(token, "outsider", UserRole.QA_LEAD)
    people = [tess, enzo, lena, vera, outsider]
    project = Project(id=uuid.uuid4(), name=f"TM5 runs {token}", slug=f"tm5-runs-{token}")
    other = Project(id=uuid.uuid4(), name=f"TM5 runs other {token}", slug=f"tm5-runs-other-{token}")
    factory = async_sessionmaker(pg_engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        session.add_all([*people, project, other])
        await session.flush()
        session.add_all([
            ProjectMember(user_id=person.id, project_id=project.id, role=person.role.value)
            for person in (tess, enzo, lena, vera)
        ])
        session.add(ProjectMember(user_id=outsider.id, project_id=other.id, role=UserRole.QA_LEAD.value))
        release = Release(project_id=project.id, name="Release 2.4")
        foreign_release = Release(project_id=other.id, name="Release 9")
        session.add_all([release, foreign_release])
        await session.commit()
    try:
        yield SimpleNamespace(
            factory=factory, tess=tess, enzo=enzo, lena=lena, vera=vera, outsider=outsider,
            project=project, other=other, release=release, foreign_release=foreign_release, flag=flag,
        )
    finally:
        ids = [project.id, other.id]
        async with factory() as session:
            await session.execute(delete(AuditRow).where(AuditRow.project_id.in_(ids)))
            await session.execute(delete(SettingsAuditLog).where(SettingsAuditLog.actor_id.in_([p.id for p in people])))
            await session.execute(delete(Project).where(Project.id.in_(ids)))
            await session.execute(delete(User).where(User.id.in_([person.id for person in people])))
            await session.commit()
        await pg_engine.dispose()
        await dispose_engine_for_loop()


def client(world, user):
    app = FastAPI()
    app.include_router(tm_router.router)

    async def _db():
        async with world.factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def call(world, method, path, *, user=None, expect=200, **kwargs):
    async with client(world, user or world.tess) as http:
        response = await http.request(method, f"{BASE}{path}", **kwargs)
    assert response.status_code == expect, response.text
    if expect == 204:
        return None
    return response.json() if "json" in response.headers.get("content-type", "") else response


async def case(world, title, *, steps=None, **fields):
    async with world.factory() as session:
        made = await create_managed_test_case(session, ManagedTestCaseCreate(
            project_id=world.project.id, title=title, steps=STEPS if steps is None else steps, **fields,
        ), world.tess)
        await session.commit()
        return made.id


async def edit(world, case_id, **fields):
    async with world.factory() as session:
        case = await session.get(ManagedTestCase, case_id)
        await update_managed_test_case(
            session, case_id, ManagedTestCaseUpdate(expected_version=case.version, **fields), world.tess,
        )
        await session.commit()


async def plan(world, *titles, name="Sprint 42"):
    """A plan with a case per title: ``(plan id, {title: (case id, plan item id)})``."""
    async with world.factory() as session:
        plan = await create_test_plan(session, PlanCreate(project_id=world.project.id, name=name), world.tess)
        await session.commit()
    cases = {}
    for title in titles:
        cases[title] = await add(world, plan.id, await case(world, title))
    return plan.id, cases


async def add(world, plan_id, case_id):
    async with world.factory() as session:
        item = await add_test_plan_item(session, plan_id, PlanItemCreate(test_case_id=case_id), world.tess)
        await session.commit()
        return case_id, item.id


async def start(world, plan_id, *, user=None, expect=201, **body):
    return await call(world, "POST", f"/plans/{plan_id}/runs", user=user, expect=expect, json=body)


async def items(world, run_id, **params):
    answer = await call(world, "GET", f"/plan-runs/{run_id}/items", user=world.vera, params=params)
    return {item["case_title"]: item for item in answer["items"]}


async def record(world, run_id, item_id, *, user=None, expect=201, **body):
    return await call(
        world, "POST", f"/plan-runs/{run_id}/items/{item_id}/results", user=user, expect=expect, json=body,
    )


async def execute(world, plan_id, item_id, status, *, expect=200, user=None, **body):
    return await call(
        world, "PATCH", f"/plans/{plan_id}/items/{item_id}/execute", expect=expect, user=user,
        json={"execution_status": status, **body},
    )


async def runs(world, plan_id):
    return await call(world, "GET", f"/plans/{plan_id}/runs", user=world.vera)


async def counters(world, plan_id):
    """What the plan itself shows, with the older readers' columns."""
    async with world.factory() as session:
        plan = await session.get(PlanRow, plan_id)
        items = (
            await session.execute(select(PlanItemRow).where(PlanItemRow.plan_id == plan_id).order_by(PlanItemRow.order_index))
        ).scalars().all()
        return SimpleNamespace(
            total=plan.total_cases, executed=plan.executed_cases, passed=plan.passed_cases,
            failed=plan.failed_cases, blocked=plan.blocked_cases,
            statuses=[item.execution_status or "not_run" for item in items], items=items,
        )


async def agree(world):
    """No plan of this database shows something its current run does not hold."""
    async with world.factory() as session:
        report = await parity_report(session)
    assert (report["drift"], report["sample"]) == (0, []), report
