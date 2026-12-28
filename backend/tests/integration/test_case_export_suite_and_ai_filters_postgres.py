"""Every export of test cases holds the cases the list shows for a Suite filter and for AI drafts (real PostgreSQL).

The Cases tab sends its list parameters to the exports as they are. ``suite_name`` and ``ai_generated`` were on the
list route only, FastAPI dropped them on the export routes, and a filtered list exported the whole project.

Through the real routes, one selection at a time, the ids are compared with the list's own answer:

* ``/cases/export/excel`` and ``/cases/export/v2``;
* ``/cases/history/export`` (the versions of the same cases);
* ``POST /case-exports/cases`` and ``/history``, run to the end by the real runner on its own session.

Statuses are named in each compared selection, because the defaults differ on purpose: without one the list leaves
out deprecated and archived cases and an export holds every status (the last test).
"""
from __future__ import annotations

import csv
import io
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.deps import get_current_active_user, get_db
from app.models.postgres import (
    ManagedTestCase,
    Project,
    ProjectMember,
    SettingsAuditLog,
    TestCaseVersion,
    User,
    UserRole,
)
from app.routers import test_management as tm_router
from app.worker import test_case_export_runner as runner

asyncpg = pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

BASE = "/api/v1/test-management"
T0 = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)
IN_USE = ["draft", "active"]

#: key: (suite as stored, written by AI, status, saved versions)
CASES = {
    "checkout_ai_draft": ("  Checkout ", True, "draft", 2),
    "checkout_person": ("checkout", False, "active", 1),
    "checkout_ai_retired": ("CHECKOUT", True, "deprecated", 1),
    "login_ai_draft": ("Login", True, "draft", 1),
    "login_ai_active": ("Login", True, "active", 1),
    "login_person_draft": ("Login", False, "draft", 1),
    "no_suite": (None, False, "draft", 1),
}
#: name: (what the page sends, the cases it means)
SELECTIONS = {
    "suite": ({"suite_name": "cHeckout", "status": IN_USE}, {"checkout_ai_draft", "checkout_person"}),
    "suite with spaces": ({"suite_name": " Login ", "status": IN_USE},
                          {"login_ai_draft", "login_ai_active", "login_person_draft"}),
    "AI drafts": ({"ai_generated": True, "status": ["draft"]}, {"checkout_ai_draft", "login_ai_draft"}),
    "written by a person": ({"ai_generated": False, "status": IN_USE},
                            {"checkout_person", "login_person_draft", "no_suite"}),
    "AI drafts of a suite": ({"suite_name": "checkout", "ai_generated": True, "status": ["draft"]},
                             {"checkout_ai_draft"}),
    "an unknown suite": ({"suite_name": "Payments", "status": IN_USE}, set()),
}


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


class _Store:
    """The object store, in memory: what the runner put."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def put_object(self, key, content, content_type="application/json", bucket=None):
        self.objects[key] = bytes(content)


@pytest.fixture
async def pg_engine():
    # The app's own engine and Valkey client are built lazily on whichever loop first touches them; close both
    # before and after, or the next module gets "Event loop is closed".
    from app.db import postgres as app_postgres
    from app.db.redis_client import close_redis

    dsn = _dsn()
    await app_postgres.dispose_engine_for_loop()
    await close_redis()
    engine = create_async_engine(dsn, pool_size=4, max_overflow=0)
    try:
        yield engine
    finally:
        await engine.dispose()
        await close_redis()
        await app_postgres.dispose_engine_for_loop()


@pytest.fixture
async def world(pg_engine, monkeypatch):
    token = uuid.uuid4().hex[:10]
    lead = User(id=uuid.uuid4(), email=f"tcsa-{token}@example.invalid", username=f"tcsa-{token}", full_name="TCSA Lead",
                hashed_password="not-a-real-password", role=UserRole.QA_LEAD, is_active=True)
    a, b = (Project(id=uuid.uuid4(), name=f"TCSA {n} {token}", slug=f"tcsa-{n}-{token}") for n in ("a", "b"))

    def case(project, title, suite, ai, status, order):
        return ManagedTestCase(id=uuid.uuid4(), project_id=project.id, title=title, suite_name=suite, status=status,
                               version=1, priority="high", severity="major", test_type="functional",
                               is_automated=False, automation_status="not_automated", ai_generated=ai,
                               created_at=T0 + timedelta(days=order))

    cases = {key: case(a, key, suite, ai, status, order)
             for order, (key, (suite, ai, status, _versions)) in enumerate(CASES.items())}
    # The same suite name and an AI draft in another project: never in A's list or files.
    foreign = case(b, "foreign", "Checkout", True, "draft", 0)
    factory = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with factory() as s:
        s.add_all([lead, a, b])
        await s.flush()
        s.add_all([ProjectMember(user_id=lead.id, project_id=p.id, role=lead.role.value) for p in (a, b)])
        s.add_all([*cases.values(), foreign])
        await s.flush()
        s.add_all([
            TestCaseVersion(id=uuid.uuid4(), test_case_id=row.id, version=number, title=row.title, status=row.status,
                            change_type="created" if number == 1 else "updated", source="person",
                            changed_by_id=lead.id, created_at=T0 + timedelta(hours=number))
            for row, versions in [*((cases[key], CASES[key][3]) for key in cases), (foreign, 1)]
            for number in range(1, versions + 1)
        ])
        await s.commit()
    # The tests run the runner themselves; the route only stages the job and "sends" it.
    monkeypatch.setattr(runner, "_task", lambda: SimpleNamespace(apply_async=lambda **_kwargs: None))
    try:
        yield SimpleNamespace(factory=factory, a=a, lead=lead, keys={str(row.id): key for key, row in cases.items()})
    finally:
        async with factory() as s:
            await s.execute(delete(SettingsAuditLog).where(
                SettingsAuditLog.setting_key.in_([f"test_management_export:{p.id}" for p in (a, b)])))
            await s.execute(delete(Project).where(Project.id.in_([a.id, b.id])))     # the jobs go with them
            await s.execute(delete(User).where(User.id == lead.id))
            await s.commit()


def _client(world):
    app = FastAPI()
    app.include_router(tm_router.router)

    async def _db():
        async with world.factory() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: world.lead
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _get(world, path, **params):
    async with _client(world) as client:
        response = await client.get(f"{BASE}/{path}", params={"project_id": str(world.a.id), **params})
    assert response.status_code == 200, response.text
    return response


def _named(world, ids) -> list[str]:
    """The case keys of a file's ids; an id of another project's case fails here."""
    return sorted(world.keys[str(case_id)] for case_id in ids)


async def _listed(world, sent) -> list[str]:
    return _named(world, [item["id"] for item in (await _get(world, "cases", size=200, **sent)).json()["items"]])


def _csv_ids(content: bytes, column: str) -> list[str]:
    return [row[column] for row in csv.DictReader(io.StringIO(content.decode("utf-8-sig")))]


async def _excel(world, sent) -> list[str]:
    openpyxl = pytest.importorskip("openpyxl")
    content = (await _get(world, "cases/export/excel", **sent)).content
    sheet = openpyxl.load_workbook(io.BytesIO(content))["Test Cases"]
    assert sheet.cell(row=1, column=19).value == "ID"
    return _named(world, [sheet.cell(row=r, column=19).value for r in range(2, sheet.max_row + 1)])


async def _v2(world, sent) -> list[str]:
    return _named(world, _csv_ids((await _get(world, "cases/export/v2", format="csv", **sent)).content, "ID"))


async def _history(world, sent) -> list[str]:
    rows = (await _get(world, "cases/history/export", format="json", **sent)).json()["rows"]
    return _named(world, [row["case_id"] for row in rows])


async def _job(world, kind, fmt, sent) -> bytes:
    """Start the job over HTTP, run the real runner, and return the stored file."""
    store = _Store()
    async with _client(world) as client:
        started = await client.post(f"{BASE}/case-exports/{kind}", params={"project_id": str(world.a.id)},
                                    json={"format": fmt, **sent})
    assert started.status_code == 202, started.text
    assert started.json()["filters"] == sent, "the job row keeps every filter it was sent"
    outcome = await runner.run_export_job(started.json()["id"], storage=store, session_factory=world.factory)
    assert outcome == "succeeded"
    (content,) = store.objects.values()
    return content


async def _background_cases(world, sent) -> list[str]:
    return _named(world, _csv_ids(await _job(world, "cases", "csv", sent), "ID"))


async def _background_history(world, sent) -> list[str]:
    return _named(world, [row["case_id"] for row in json.loads(await _job(world, "history", "json", sent))["rows"]])


CASE_EXPORTS = {"excel": _excel, "v2": _v2, "background cases": _background_cases}
HISTORY_EXPORTS = {"history": _history, "background history": _background_history}


@pytest.mark.parametrize("selection", SELECTIONS)
async def test_every_export_holds_the_cases_the_list_shows(world, selection):
    sent, meant = SELECTIONS[selection]
    listed = await _listed(world, sent)
    assert listed == sorted(meant)
    for name, export in CASE_EXPORTS.items():
        assert await export(world, sent) == listed, name
    # One row per saved version of the same cases.
    versions = sorted(key for key in listed for _ in range(CASES[key][3]))
    for name, export in HISTORY_EXPORTS.items():
        assert await export(world, sent) == versions, name


async def test_without_a_status_an_export_adds_the_retired_cases_of_the_same_selection(world):
    for sent, meant, retired in (
        ({"suite_name": "Checkout"}, {"checkout_ai_draft", "checkout_person"}, {"checkout_ai_retired"}),
        ({"ai_generated": True}, {"checkout_ai_draft", "login_ai_draft", "login_ai_active"}, {"checkout_ai_retired"}),
    ):
        assert await _listed(world, sent) == sorted(meant)
        for name, export in {**CASE_EXPORTS, **HISTORY_EXPORTS}.items():
            assert set(await export(world, sent)) == meant | retired, name
