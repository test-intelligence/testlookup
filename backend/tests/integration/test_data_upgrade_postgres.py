"""TM-9 M3, M4 on a real database: what an upgrade left to bring in, and the four comparisons of old and new.

The records are made by the real routes and services, then changed behind their back the way a write path that
forgets the newer table would. Every comparison sees that change, names the record and nothing else. The database
is shared with other modules, so every count is compared with what it was before the test.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, text, update

from app.core.deps import get_current_active_user, get_db
from app.models.postgres import (
    DataBackfill,
    Requirement,
    TestCaseRequirementLink as Link,
    TestPlan as PlanRow,
    TestPlanItem as PlanItemRow,
    TestPlanVersion as PlanVersionRow,
    TestStrategy as StrategyRow,
    User,
    UserRole,
)
from app.routers import admin_maintenance
from app.services import data_upgrade_service as upgrades
from app.services import data_upgrade_vocab as vocab
from app.services import feature_flags
from app.services import test_strategy_history_service as strategy_history
from app.services import test_strategy_history_vocab as strategy_words
from app.worker.data_backfill_runner import run_comparisons
from app.worker.test_plan_backfill_runner import run_baseline_backfill
from tests.integration.plan_run_world import call, case, plan, plan_run_world

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        real = feature_flags.is_enabled

        async def _is_enabled(key, **kwargs):
            return True if key == "test_case_requirement_traceability" else await real(key, **kwargs)

        monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
        await _forget(made)
        try:
            yield made
        finally:
            await _forget(made)


async def _forget(world):
    async with world.factory() as session:
        await session.execute(delete(DataBackfill).where(DataBackfill.name.in_([*vocab.NAMES, *vocab.CHECKS.values()])))
        await session.commit()


async def compared(world, name):
    async with world.factory() as session:
        return await upgrades.compare(session, name)


async def change(world, *statements):
    async with world.factory() as session:
        for statement in statements:
            await session.execute(statement)
        await session.commit()


async def strategy(world, name="Payments strategy"):
    async with world.factory() as session:
        row = StrategyRow(project_id=world.project.id, name=name, version_label="v1.0", status="draft",
                          objective="No regressions", entry_criteria=["Build is green"], created_by_id=world.lena.id)
        session.add(row)
        await session.flush()
        lead = await session.get(User, world.lena.id)
        await strategy_history.record_strategy_version(session, row, lead, strategy_words.CREATED, source="ai")
        await session.commit()
        return row.id


# ── plans and strategies against their newest version ────────────────────────


async def _two_plans(world):
    first, cases = await plan(world, "Pay", "Refund", name="Sprint 41")
    second, _none = await plan(world, name="Sprint 42")
    return first, second, cases["Pay"][0], cases["Refund"][0]


PLAN_CHANGES = {
    "its name": lambda plan_id, _case: update(PlanRow).where(PlanRow.id == plan_id).values(name="Sprint 41 b"),
    "its version": lambda plan_id, _case: update(PlanRow).where(PlanRow.id == plan_id).values(version=PlanRow.version + 1),
    "its tags": lambda plan_id, _case: update(PlanRow).where(PlanRow.id == plan_id).values(tags=["smoke"]),
    "its start": lambda plan_id, _case: update(PlanRow).where(PlanRow.id == plan_id).values(
        planned_start_date=datetime(2026, 12, 1, tzinfo=timezone.utc)),
    "a test case less": lambda plan_id, case_id: delete(PlanItemRow).where(
        PlanItemRow.plan_id == plan_id, PlanItemRow.test_case_id == case_id),
    "another pinned version": lambda plan_id, case_id: update(PlanItemRow).where(
        PlanItemRow.plan_id == plan_id, PlanItemRow.test_case_id == case_id).values(pinned_case_version=77),
}


@pytest.mark.parametrize("what", PLAN_CHANGES, ids=str)
async def test_a_plan_changed_without_a_version_is_found_and_named(world, what):
    first, _second, pay, _refund = await _two_plans(world)
    before = await compared(world, vocab.PLAN_HISTORY)
    assert before["drift"] == 0, before["sample"]
    await change(world, PLAN_CHANGES[what](first, pay))
    report = await compared(world, vocab.PLAN_HISTORY)
    assert (report["drift"], report["checked"]) == (1, before["checked"])
    assert [entry["id"] for entry in report["sample"]] == [str(first)]


async def test_no_list_and_an_empty_list_are_the_same_plan(world):
    first, _second, _pay, _refund = await _two_plans(world)
    for empty in ("null", "[]"):
        await change(world, text("UPDATE test_plans SET tags = CAST(:v AS json) WHERE id = :p").bindparams(v=empty, p=first))
        assert (await compared(world, vocab.PLAN_HISTORY))["drift"] == 0


async def test_a_strategy_changed_without_a_version_is_found_and_named(world):
    made = [await strategy(world, name) for name in ("Payments strategy", "Refunds strategy")]
    before = await compared(world, vocab.STRATEGY_HISTORY)
    assert before["drift"] == 0, before["sample"]
    row = StrategyRow.id == made[1]
    for fields in ({"objective": "Changed by hand"}, {"risk_assessment": [{"risk": "late", "impact": "high"}]}):
        await change(world, update(StrategyRow).where(row).values(**fields))
        report = await compared(world, vocab.STRATEGY_HISTORY)
        assert (report["drift"], report["checked"]) == (1, before["checked"])
        assert report["sample"] == [{"id": str(made[1]), "name": "Refunds strategy"}]
        await change(world, update(StrategyRow).where(row).values(objective="No regressions", risk_assessment=None))


async def test_a_plan_that_was_never_brought_in_waits_and_is_no_difference(world):
    first, second, _pay, _refund = await _two_plans(world)
    before = await compared(world, vocab.PLAN_HISTORY)
    await change(world, delete(PlanVersionRow).where(PlanVersionRow.plan_id.in_([first, second])),
                 update(PlanRow).where(PlanRow.id == first).values(name="Renamed before the upgrade"))
    report = await compared(world, vocab.PLAN_HISTORY)
    assert (report["drift"], report["waiting"] - before["waiting"], before["checked"] - report["checked"]) == (0, 2, 2)
    done = await run_baseline_backfill(world.factory)
    assert (done["written"], done["waiting"]) == (before["waiting"] + 2, 0)
    after = await compared(world, vocab.PLAN_HISTORY)
    assert (after["drift"], after["waiting"], after["checked"]) == (0, 0, before["checked"] + before["waiting"])


# ── requirement links against their records ──────────────────────────────────


async def _link(world, case_id, key):
    return await call(world, "POST", f"/cases/{case_id}/requirements", user=world.lena, expect=201, json={
        "requirement_key": key, "link_type": "verifies"})


async def test_a_link_whose_record_has_another_key_or_project_is_found(world):
    pay = await case(world, "Pay")
    one, _two = await _link(world, pay, "REQ-1"), await _link(world, pay, "REQ-2")
    before = await compared(world, vocab.REQUIREMENTS)
    assert before["drift"] == 0, before["sample"]
    mine = Requirement.project_id == world.project.id
    async with world.factory() as session:
        records = dict((await session.execute(select(Requirement.key, Requirement.id).where(mine))).tuples().all())
    row = Link.id == uuid.UUID(one["id"])
    await change(world, update(Link).where(row).values(requirement_id=records["REQ-2"]))
    report = await compared(world, vocab.REQUIREMENTS)
    assert (report["drift"], report["checked"]) == (1, before["checked"])
    assert report["sample"] == [{"id": one["id"], "name": "Pay", "key": "REQ-1", "record_key": "REQ-2"}]
    await change(world, update(Link).where(row).values(requirement_id=None))
    alone = await compared(world, vocab.REQUIREMENTS)
    assert (alone["drift"], alone["waiting"] - before["waiting"]) == (0, 1)


# ── the settings page ────────────────────────────────────────────────────────


def _admin_client(world, person):
    app = FastAPI()
    app.include_router(admin_maintenance.router)

    async def _db():
        async with world.factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: person
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


PATH = "/api/v1/admin/maintenance/data-upgrades"


async def test_the_page_shows_what_waits_the_last_copy_and_the_last_comparison(world):
    first, _second, _pay, _refund = await _two_plans(world)
    await strategy(world)
    world.lena.role = UserRole.ADMIN          # an administrator of the instance, for these requests only
    async with _admin_client(world, world.lena) as http:
        fresh = {kind["name"]: kind for kind in (await http.get(PATH)).json()}
        assert list(fresh) == list(vocab.NAMES)
        assert all((k["last_copy"], k["last_check"], k["running"], k["stopped"]) == (None, None, False, False)
                   for k in fresh.values())
        assert fresh["test_plan_history"]["total"] >= 2 and fresh["test_strategy_history"]["total"] >= 1

        await change(world, delete(PlanVersionRow).where(PlanVersionRow.plan_id == first))
        waits = {kind["name"]: kind for kind in (await http.get(PATH)).json()}
        assert waits["test_plan_history"]["waiting"] == fresh["test_plan_history"]["waiting"] + 1
        await run_baseline_backfill(world.factory)
        reports = await run_comparisons(world.factory)
        shown = {kind["name"]: kind for kind in (await http.get(PATH)).json()}
    copy = shown["test_plan_history"]["last_copy"]
    assert shown["test_plan_history"]["waiting"] == 0
    assert (copy["name"], copy["state"], copy["error"]) == ("test_plan_history", "finished", None)
    assert copy["report"]["written"] >= 1 and copy["finished_at"]
    for name in vocab.NAMES:
        check = shown[name]["last_check"]
        assert (check["name"], check["report"]) == (vocab.CHECKS[name], reports[name])


async def test_a_copy_that_was_cut_off_is_shown_as_stopped_and_goes_on(world):
    first, _second, _pay, _refund = await _two_plans(world)
    await change(world, delete(PlanVersionRow).where(PlanVersionRow.plan_id == first))
    long_ago = datetime.now(timezone.utc) - timedelta(hours=2)
    async with world.factory() as session:
        session.add(DataBackfill(id=uuid.uuid4(), name=vocab.PLAN_HISTORY, state="running", started_at=long_ago,
                                 updated_at=long_ago, report={"written": 40, "batches": 1}))
        await session.commit()
        stopped = (await upgrades.overview(session))[1]
    assert (stopped["running"], stopped["stopped"]) == (False, True)
    done = await run_baseline_backfill(world.factory)
    async with world.factory() as session:
        kind = (await upgrades.overview(session))[1]
    assert (kind["running"], kind["stopped"], kind["last_copy"].state) == (False, False, "finished")
    assert kind["last_copy"].report["written"] == 40 + done["written"], "one line for one copy, however often it was stopped"


async def test_nobody_but_an_administrator_reads_it_or_starts_the_comparison(world):
    for person in (world.lena, world.vera):
        async with _admin_client(world, person) as http:
            assert (await http.get(PATH)).status_code == 403
            assert (await http.post(f"{PATH}/check")).status_code == 403


# ── the production pool ──────────────────────────────────────────────────────


async def test_the_comparisons_fit_the_production_pool_and_keep_their_answers(world):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from tests.integration.plan_run_world import dsn

    await _two_plans(world)
    engine = create_async_engine(dsn(), pool_size=1, max_overflow=1, pool_timeout=5)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as busy:             # the spare connection is taken by something else
            await busy.execute(text("select 1"))
            for _night in range(2):
                await run_comparisons(factory)
    finally:
        await engine.dispose()
    async with world.factory() as session:
        for name in vocab.NAMES:
            kept = (await session.execute(select(DataBackfill).where(DataBackfill.name == vocab.CHECKS[name]))).scalars().all()
            assert [row.state for row in kept] == ["finished", "finished"]
