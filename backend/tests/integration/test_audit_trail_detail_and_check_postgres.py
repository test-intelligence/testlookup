"""TM-4 A1 and A4 against real PostgreSQL: what the Audit tab reads, and the check of the audit records.

1. ``GET /audit`` read by ``next_cursor`` repeats and skips nothing while new entries are written; ``page`` answers
   what it always did.
2. Each entry says what it is about today, and what the page opens; nothing for something that is gone.
3. An administrator starts the check, the worker's runner compares every record with the signed checkpoints, and
   the answer names each period in which one was changed, removed or added.

The check covers the audit tables of the whole database, which other modules share: the test removes its checkpoints.
"""
from __future__ import annotations

import asyncio
import inspect
import math
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.deps import get_current_active_user, get_db
from app.models import postgres as models
from app.models.postgres import (
    AccessAuditLog,
    AuditCheckpoint,
    DataBackfill,
    ManagedTestCase,
    TestCaseAuditLog as AuditRow,
    UserRole,
)
from app.routers import admin_maintenance
from app.services import audit_integrity_service as integrity
from app.services import audit_seal
from app.services.test_management_query_service import encode_audit_cursor
from app.worker import tasks
from app.worker.audit_integrity_runner import run_check
from tests.integration.plan_run_world import call, case, dsn, edit, plan, plan_run_world, start, user

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

CHECK = "/api/v1/admin/maintenance/audit-integrity"
OURS = "test_case_audit_logs"
#: Before everything else in the database, so the checkpoints of a test cover its own entries only.
EARLY = datetime(2020, 1, 1, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        ada = user(uuid.uuid4().hex[:12], "admin", UserRole.ADMIN)
        async with made.factory() as session:
            session.add(ada)
            await session.commit()
        made.ada = ada
        made.sent, made.seen_by_the_worker = [], []

        def _send(**kwargs):
            """The broker: it refuses what the real task could not be called with, as Celery does."""
            inspect.signature(tasks.check_audit_integrity.run).bind(**kwargs["kwargs"])
            made.sent.append(kwargs["kwargs"]["run_id"])
            made.seen_by_the_worker.append(committed(kwargs["kwargs"]["run_id"]))
            return type("Sent", (), {"id": "task-1"})()

        monkeypatch.setattr(tasks.check_audit_integrity, "apply_async", _send)
        try:
            yield made
        finally:
            async with made.factory() as session:
                await session.execute(delete(AuditCheckpoint))
                await session.execute(delete(DataBackfill).where(DataBackfill.name == integrity.NAME))
                await session.execute(delete(AccessAuditLog).where(AccessAuditLog.actor_user_id == ada.id))
                await session.execute(delete(type(ada)).where(type(ada).id == ada.id))
                await session.commit()


def committed(run_id: str) -> int:
    """How many checks with this id another connection sees now. ``apply_async`` is not a coroutine: a thread reads."""
    async def read() -> int:
        engine = create_async_engine(dsn(), poolclass=NullPool)
        try:
            async with engine.connect() as connection:
                return (await connection.execute(
                    select(func.count()).select_from(DataBackfill).where(DataBackfill.id == uuid.UUID(run_id)))).scalar_one()
        finally:
            await engine.dispose()

    with ThreadPoolExecutor(1) as pool:
        return pool.submit(asyncio.run, read()).result()


async def audit(world, **params):
    return await call(world, "GET", "/audit", user=world.vera, params={"project_id": str(world.project.id), **params})


# ── A1 ───────────────────────────────────────────────────────────────────────


async def trail(world, count):
    """``count`` entries, two at each moment: what a page boundary falls between."""
    at = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    async with world.factory() as session:
        session.add_all([
            AuditRow(project_id=world.project.id, entity_type="test_case", entity_id=uuid.uuid4(), action="updated",
                     details=f"change {index}", created_at=at + timedelta(minutes=index // 2))
            for index in range(count)
        ])
        await session.commit()


async def write_one(world, details):
    async with world.factory() as session:
        session.add(AuditRow(project_id=world.project.id, entity_type="test_case", entity_id=uuid.uuid4(),
                             action="updated", details=details))
        await session.commit()


async def test_the_cursor_reads_every_entry_once_while_new_ones_are_written(world):
    await trail(world, 7)
    whole = await audit(world, size=50)
    assert whole["total"] == 7 and whole["next_cursor"] is None
    expected = [item["id"] for item in whole["items"]]

    seen, cursor, answers = [], None, 0
    while True:
        answer = await audit(world, size=2, **({"cursor": cursor} if cursor else {}))
        seen += [item["id"] for item in answer["items"]]
        assert answer["total"] == 7 + answers, "all of them, not what is left"
        assert answer["pages"] == math.ceil(answer["total"] / 2)
        cursor, answers = answer["next_cursor"], answers + 1
        if cursor is None:
            break
        await write_one(world, f"written meanwhile {answers}")
    assert seen == expected, "neither an entry twice nor one left out"
    assert answers == 4

    # The pages an existing client reads are unchanged: page 2 is counted from the newest, whatever was written.
    second = await audit(world, page=2, size=2)
    assert (second["page"], second["size"], second["total"], second["pages"]) == (2, 2, 10, 5)
    # A last page that is full has nothing after it.
    first = await audit(world, size=5)
    last = await audit(world, size=5, cursor=first["next_cursor"])
    assert (len(last["items"]), last["total"], last["next_cursor"]) == (5, 10, None)

    without_zone = SimpleNamespace(created_at=datetime(2026, 12, 1), id=uuid.uuid4())
    for cursor in ("nonsense", encode_audit_cursor(without_zone)):
        await call(world, "GET", f"/audit?project_id={world.project.id}&cursor={cursor}", user=world.vera, expect=422)


async def test_an_entry_names_what_it_is_about_and_what_the_page_opens(world):
    pay = await case(world, "Pay by card")
    gone = await case(world, "Pay by cheque")
    sprint, _cases = await plan(world, "Read the receipt", name="Sprint 42")
    run = await start(world, sprint)
    await edit(world, pay, title="Pay by debit card")
    async with world.factory() as session:
        await session.execute(delete(ManagedTestCase).where(ManagedTestCase.id == gone))
        await session.commit()

    entries = (await audit(world, size=100))["items"]
    about = {(e["entity_type"], e["entity_id"]): (e["subject_name"], e["link_kind"], e["link_id"]) for e in entries}
    assert about[("test_case", str(pay))] == ("Pay by debit card", "case", str(pay)), "its name today"
    assert about[("test_case", str(gone))] == (None, None, None)
    plans = {value for (kind, _), value in about.items() if kind == "test_plan"}
    assert plans and all(name == "Sprint 42" and kind == "plan" for name, kind, _ in plans)
    runs = {value for (kind, _), value in about.items() if kind == "test_plan_run"}
    assert runs == {(run["name"], "run", run["id"])}
    title = next(e for e in entries if e["entity_id"] == str(pay) and e["action"] == "updated")
    assert (title["old_values"]["title"], title["new_values"]["title"]) == ("Pay by card", "Pay by debit card")


async def test_each_kind_of_entry_opens_where_that_thing_is(world):
    sprint, _cases = await plan(world, "Pay by card", name="Sprint 42")
    run = await start(world, sprint)
    at = world.project.id
    things = {
        "requirement": models.Requirement(project_id=at, key="REQ-7", key_norm="req-7", title="Take cards", source="manual"),
        "test_case_folder": models.TestCaseFolder(project_id=at, name="Cards", path="Checkout/Cards",
                                                  path_key="checkout/cards", depth=2),
        "test_suite": models.TestSuite(project_id=at, name="Checkout"),
        "shared_steps": models.SharedStepBlock(project_id=at, name="Sign in", name_key="sign in"),
        "test_strategy": models.TestStrategy(project_id=at, name="Risk first"),
        "test_environment": models.TestEnvironment(project_id=at, name="Staging", type="staging"),
        "test_case_field": models.TestCaseFieldDefinition(project_id=at, key="browser", name="Browser", name_key="browser",
                                                          type="text"),
        "test_case_template": models.TestCaseTemplate(project_id=at, name="Smoke", name_key="smoke"),
    }
    async with world.factory() as session:
        session.add_all(things.values())
        await session.flush()
        plan_item = await session.scalar(select(models.TestPlanItem.id).where(models.TestPlanItem.plan_id == sprint))
        run_item = await session.scalar(select(models.TestPlanRunItem.id).where(models.TestPlanRunItem.run_id == uuid.UUID(run["id"])))
        ids = {**{kind: thing.id for kind, thing in things.items()},
               "test_plan_item": plan_item, "test_plan_run_item": run_item}
        session.add_all([
            AuditRow(project_id=at, entity_type=kind, entity_id=entity_id, action="updated", details="opens")
            for kind, entity_id in ids.items()
        ])
        await session.commit()

    entries = [e for e in (await audit(world, size=100))["items"] if e["details"] == "opens"]
    assert {e["entity_type"]: (e["subject_name"], e["link_kind"], e["link_id"]) for e in entries} == {
        "requirement": ("REQ-7 Take cards", "requirement", "req-7"),
        "test_case_folder": ("Checkout/Cards", "folder", str(ids["test_case_folder"])),
        "test_suite": ("Checkout", "suite", "Checkout"),
        "shared_steps": ("Sign in", "shared_steps", str(ids["shared_steps"])),
        "test_strategy": ("Risk first", "strategy", str(ids["test_strategy"])),
        "test_plan_item": ("Pay by card", "plan", str(sprint)),
        "test_plan_run_item": ("Pay by card", "run", run["id"]),
        # Named, and nothing on the page to open.
        "test_environment": ("Staging", None, None),
        "test_case_field": ("Browser", None, None),
        "test_case_template": ("Smoke", None, None),
    }


# ── A4 ───────────────────────────────────────────────────────────────────────


async def admin(world, method="GET", path="", *, by=None, expect=200):
    app = FastAPI()
    app.include_router(admin_maintenance.router)

    async def _db():
        async with world.factory() as session:
            yield session
            await session.commit()                      # as get_db does

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: by or world.ada
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        answer = await http.request(method, CHECK + path)
    assert answer.status_code == expect, answer.text
    return answer.json()


async def sealed(world, now=None):
    """The hourly checkpoint over everything written until ``now`` (the worker's own run leaves out the last minutes)."""
    async with world.factory() as session:
        until = (now or datetime.now(timezone.utc)) + audit_seal.SEAL_LAG
        for _ in range(50):                             # a long history takes several runs of the hourly task
            if not await audit_seal.seal(session, now=until):
                break
        await session.commit()


async def checked(world):
    started = await admin(world, "POST", "/check", expect=202)
    assert started["running"] is True
    await run_check(world.factory, world.sent[-1])
    answer = await admin(world)
    assert (answer["running"], answer["error"]) == (False, None)
    return answer["last"]


async def by_hand(world, statement) -> None:
    async with world.factory() as session:
        await session.execute(statement)
        await session.commit()


async def test_the_check_names_the_period_in_which_an_entry_was_changed_removed_or_added(world):
    assert await admin(world) == {"sealing": False, "running": False, "started_at": None, "error": None, "last": None}
    await trail(world, 4)
    await sealed(world)
    first = await checked(world)
    ours = next(table for table in first["tables"] if table["table"] == OURS)
    assert first["intact"] is True and [table["table"] for table in first["tables"]] == [
        table.name for table in audit_seal.SEALED_TABLES]
    assert ours["problem_count"] == 0 and ours["entries_covered"] >= 4 and ours["covered_through"]
    await write_one(world, "after the checkpoint")
    newer = next(table for table in (await checked(world))["tables"] if table["table"] == OURS)
    assert newer["entries_not_yet_covered"] == ours["entries_not_yet_covered"] + 1

    mine = select(AuditRow.id).where(AuditRow.project_id == world.project.id, AuditRow.details == "change 0")
    await by_hand(world, update(AuditRow).where(AuditRow.id.in_(mine)).values(details="nothing happened"))
    changed = await checked(world)
    (problem,) = next(table for table in changed["tables"] if table["table"] == OURS)["problems"]
    assert changed["intact"] is False
    assert (problem["problem"], problem["message"]) == ("rows_altered", "At least one entry was changed.")
    async with world.factory() as session:
        covering = (await session.execute(select(AuditCheckpoint).where(
            AuditCheckpoint.table_name == OURS, AuditCheckpoint.seq == problem["seq"]))).scalar_one()
    assert datetime.fromisoformat(problem["to"]) == covering.window_end
    assert datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc) <= covering.window_end

    await by_hand(world, delete(AuditRow).where(AuditRow.project_id == world.project.id, AuditRow.details == "change 3"))
    removed = await checked(world)
    (problem,) = next(table for table in removed["tables"] if table["table"] == OURS)["problems"]
    assert problem["message"] == f"1 of {covering.row_count:,} entries are missing."

    await trail(world, 2)       # two entries dated into a period that is already signed
    added = await checked(world)
    (problem,) = next(table for table in added["tables"] if table["table"] == OURS)["problems"]
    assert problem["message"] == f"1 more than the {covering.row_count:,} entries that were there at the time."


async def test_the_answer_lists_a_part_of_many_problems_and_counts_them_all(world, monkeypatch):
    monkeypatch.setattr(integrity, "PROBLEMS_SHOWN", 2)
    for hour in range(3):                               # a checkpoint for each of three hours
        async with world.factory() as session:
            session.add(AuditRow(project_id=world.project.id, entity_type="test_case", entity_id=uuid.uuid4(),
                                 action="updated", details="counted", created_at=EARLY + timedelta(hours=hour)))
            await session.commit()
        await sealed(world, now=EARLY + timedelta(hours=hour, minutes=30))
    await by_hand(world, update(AuditRow).where(AuditRow.project_id == world.project.id, AuditRow.details == "counted")
                  .values(details="changed"))
    ours = next(table for table in (await checked(world))["tables"] if table["table"] == OURS)
    assert (ours["problem_count"], len(ours["problems"])) == (3, 2)


async def test_the_answers_kept_are_the_newest(world, monkeypatch):
    monkeypatch.setattr(integrity, "KEEP", 2)
    for _ in range(3):
        await checked(world)
    async with world.factory() as session:
        kept = (await session.execute(select(DataBackfill.id).where(DataBackfill.name == integrity.NAME))).scalars().all()
    assert {str(one) for one in kept} == set(world.sent[1:])


@pytest.mark.parametrize("sealing", [True, False])
async def test_the_answer_says_whether_new_records_get_checkpoints(world, monkeypatch, sealing):
    monkeypatch.setattr(settings, "AUDIT_SEAL_ENABLED", sealing)
    assert (await admin(world))["sealing"] is sealing


async def test_one_check_at_a_time_for_an_administrator_and_a_lost_one_can_be_started_again(world):
    for person in (world.lena, world.tess):
        await admin(world, by=person, expect=403)
        await admin(world, "POST", "/check", by=person, expect=403)
    first = await admin(world, "POST", "/check", expect=202)
    again = await admin(world, "POST", "/check", expect=202)
    assert len(world.sent) == 1 and again["started_at"] == first["started_at"]
    assert world.seen_by_the_worker == [1], "the worker is never handed a check that is not saved yet"
    # Who started it is recorded, once.
    async with world.factory() as session:
        rows = (await session.execute(select(AccessAuditLog).where(AccessAuditLog.actor_user_id == world.ada.id))).scalars().all()
    assert [(row.action, row.after_value["task_name"]) for row in rows] == [
        (admin_maintenance.MAINTENANCE_TRIGGER_AUDIT_KEY, "check_audit_integrity")]

    await by_hand(world, update(DataBackfill).where(DataBackfill.name == integrity.NAME).values(
        started_at=datetime.now(timezone.utc) - integrity.STALE_AFTER - timedelta(minutes=1)))
    lost = await admin(world)
    assert (lost["running"], lost["error"], lost["last"]) == (False, integrity.STALE_SENTENCE, None)
    await admin(world, "POST", "/check", expect=202)
    assert len(world.sent) == 2 and world.sent[0] != world.sent[1]


async def test_a_check_that_cannot_run_says_so_and_the_last_answer_stays(world, monkeypatch):
    await checked(world)
    before = (await admin(world))["last"]

    async def _breaks(_db):
        raise RuntimeError("the disk is full")

    await admin(world, "POST", "/check", expect=202)
    monkeypatch.setattr(integrity, "check", _breaks)
    with pytest.raises(RuntimeError):
        await run_check(world.factory, world.sent[-1])
    failed = await admin(world)
    assert (failed["running"], failed["error"]) == (False, "The check stopped with an error (RuntimeError). Start it again.")
    assert failed["last"] == before

    def _refuses(**_kwargs):
        raise ConnectionError("the broker is down")

    monkeypatch.setattr(tasks.check_audit_integrity, "apply_async", _refuses)
    refused = await admin(world, "POST", "/check", expect=503)
    assert refused["detail"].startswith("The task queue is unavailable")
    assert (await admin(world))["error"] == integrity.NOT_STARTED_SENTENCE
