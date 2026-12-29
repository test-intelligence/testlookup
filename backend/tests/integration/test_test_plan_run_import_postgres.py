"""TM-9 B1 and M4 against real PostgreSQL: older plan results into runs, and the nightly comparison.

* a plan from before runs gets one run named "Imported results" with every
  result its audit trail holds, in order, and the plan reads as it did;
* a result the audit trail no longer holds comes from the plan item, and the
  report counts it; a result is never imported twice;
* a plan nobody imported yet is imported by its next result, whichever way it
  comes, so the task is never waited for;
* a result an older application version writes during a rollout is brought in
  before the next one, so the order stays the order they were recorded in;
* the task resumes at its cursor, skips a plan a request holds, notes a plan
  that fails and goes on, and fits a pool of 1 + 1 connections;
* the nightly check finds a result that is in one place only.

Self-owned, project-scoped fixtures in the configured database; the module
skips only when the explicit opt-in DSN is absent.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.postgres import (
    DataBackfill,
    ManagedTestCase,
    Project,
    ProjectMember,
    TestCaseAuditLog as AuditRow,
    TestPlan as PlanRow,
    TestPlanItem as PlanItemRow,
    TestPlanRun as RunRow,
    TestPlanRunItem as RunItemRow,
    TestPlanRunResult as ResultRow,
    User,
    UserRole,
)
from app.services import data_backfill_service as backfills
from app.services import feature_flags
from app.services import test_plan_run_import_service as imports
from app.services import test_plan_run_service as runs
from app.services import test_plan_run_vocab as vocab
from app.services.data_upgrade_vocab import CHECKS
from app.services.test_management_service import record_test_plan_execution, remove_test_plan_item
from app.worker import test_plan_run_runner as runner
from app.worker.data_backfill_runner import run_comparisons

asyncpg = pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

START = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


@pytest.fixture
async def pg_engine():
    from app.db.postgres import dispose_engine_for_loop

    await dispose_engine_for_loop()
    engine = create_async_engine(_dsn(), pool_size=4, max_overflow=0)
    try:
        yield engine
    finally:
        await engine.dispose()
        await dispose_engine_for_loop()


@pytest.fixture
async def world(pg_engine, monkeypatch):
    flag = SimpleNamespace(on=True)
    real = feature_flags.is_enabled

    async def _is_enabled(key, **kwargs):
        return flag.on if key == vocab.FLAG else await real(key, **kwargs)

    monkeypatch.setattr(feature_flags, "is_enabled", _is_enabled)
    token = uuid.uuid4().hex[:12]
    tess, enzo = (
        User(
            id=uuid.uuid4(), email=f"tm5i-{name}-{token}@example.invalid", username=f"tm5i-{name}-{token}",
            full_name=name.title(), hashed_password="not-a-real-password", role=UserRole.QA_LEAD, is_active=True,
        )
        for name in ("tess", "enzo")
    )
    project = Project(id=uuid.uuid4(), name=f"TM5 import {token}", slug=f"tm5-import-{token}")
    factory = async_sessionmaker(pg_engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        session.add_all([tess, enzo, project])
        await session.flush()
        session.add_all([ProjectMember(user_id=p.id, project_id=project.id, role=p.role.value) for p in (tess, enzo)])
        await session.commit()
        # Another module's leftovers would be imported by the task below, and its rows are not ours to change.
        assert await imports.pending_import(session) == {"plans_to_import": 0, "audited_results": 0}
    try:
        yield SimpleNamespace(factory=factory, tess=tess, enzo=enzo, project=project, flag=flag)
    finally:
        async with factory() as session:
            await session.execute(delete(DataBackfill).where(DataBackfill.name.in_([vocab.BACKFILL, *CHECKS.values()])))
            await session.execute(delete(AuditRow).where(AuditRow.project_id == project.id))
            await session.execute(delete(Project).where(Project.id == project.id))
            await session.execute(delete(User).where(User.id.in_([tess.id, enzo.id])))
            await session.commit()


async def _old_plan(world, name, results, *, audited=True):
    """A plan as release 0.1.1 left it.

    ``results`` maps a case title to its results, oldest first, as ``(status, notes, minutes since START)``. The
    plan item holds the newest; each has its audit row, unless ``audited`` is False or the title is not in it.
    """
    wanted = set(results) if audited is True else set(audited or ())
    async with world.factory() as session:
        plan = PlanRow(id=uuid.uuid4(), project_id=world.project.id, name=name, status="draft", created_by_id=world.tess.id)
        session.add(plan)
        await session.flush()
        items = {}
        for place, (title, recorded) in enumerate(results.items()):
            case = ManagedTestCase(id=uuid.uuid4(), project_id=world.project.id, title=title, version=3, status="approved")
            session.add(case)
            await session.flush()
            item = PlanItemRow(id=uuid.uuid4(), plan_id=plan.id, test_case_id=case.id, order_index=place)
            if recorded:
                status, notes, minutes = recorded[-1]
                item.execution_status, item.execution_notes = status, notes
                item.executed_at = START + timedelta(minutes=minutes)
                item.executed_by_id, item.actual_duration_minutes = world.enzo.id, 7
                item.executed_case_version = 2
            session.add(item)
            items[title] = item.id
            for status, notes, minutes in recorded if title in wanted else ():
                session.add(_audit(world, item.id, status, notes, START + timedelta(minutes=minutes)))
        await session.flush()
        shown = [recorded[-1][0] for recorded in results.values() if recorded]
        plan.total_cases, plan.executed_cases = len(results), len(shown)
        plan.passed_cases, plan.failed_cases, plan.blocked_cases = (shown.count(s) for s in ("passed", "failed", "blocked"))
        await session.commit()
        return plan.id, items


def _audit(world, item_id, status, notes, at, *, actor=None):
    return AuditRow(
        id=uuid.uuid4(), entity_type="test_plan_item", entity_id=item_id, project_id=world.project.id,
        action="executed", actor_id=(actor or world.enzo).id, created_at=at + timedelta(seconds=1),
        new_values={
            "execution_status": status, "execution_notes": notes, "actual_duration_minutes": 7,
            "executed_by_id": str((actor or world.enzo).id), "executed_at": at.isoformat(),
        },
    )


async def _plan_columns(world, plan_id):
    async with world.factory() as session:
        plan = await session.get(PlanRow, plan_id)
        rows = (
            await session.execute(
                select(PlanItemRow.id, PlanItemRow.execution_status, PlanItemRow.execution_notes, PlanItemRow.executed_at,
                       PlanItemRow.executed_by_id, PlanItemRow.actual_duration_minutes, PlanItemRow.executed_case_version)
                .where(PlanItemRow.plan_id == plan_id).order_by(PlanItemRow.order_index)
            )
        ).all()
        counters = (plan.total_cases, plan.executed_cases, plan.passed_cases, plan.failed_cases, plan.blocked_cases)
        return counters, [(r.id, r.execution_status or "not_run", *r[2:]) for r in rows]


async def _results(world, plan_id):
    """Every result of the plan's runs: ``{case title: [(run, number, status, notes, source)]}``."""
    async with world.factory() as session:
        rows = (
            await session.execute(
                select(RunRow.name, RunItemRow.case_title, ResultRow.number, ResultRow.status, ResultRow.notes, ResultRow.source)
                .join(RunItemRow, RunItemRow.run_id == RunRow.id).outerjoin(ResultRow, ResultRow.run_item_id == RunItemRow.id)
                .where(RunRow.plan_id == plan_id).order_by(RunRow.number, RunItemRow.order_index, ResultRow.number)
            )
        ).all()
    found: dict = {}
    for row in rows:
        found.setdefault(row.case_title, [])
        if row.number is not None:
            found[row.case_title].append((row.name, row.number, row.status, row.notes, row.source))
    return found


async def _parity(world):
    async with world.factory() as session:
        return await imports.parity_report(session)


async def _backfill(world, **kwargs):
    return await runner.run_import_backfill(world.factory, **kwargs)


# ── what the import makes ────────────────────────────────────────────────────


async def test_every_audited_result_goes_into_one_run_and_the_plan_reads_the_same(world):
    plan_id, _items = await _old_plan(world, "Sprint 41", {
        "Pay by card": [("failed", "no receipt", 0), ("blocked", None, 10), ("passed", "fixed", 60)],
        "Refund": [("failed", "wrong total", 5)],
        "Pay by voucher": [],
    })
    before = await _plan_columns(world, plan_id)
    done = await _backfill(world)
    assert (done["finished"], done["plans"], done["results"], done["latest_only"], done["plans_to_import"]) == (True, 1, 4, 0, 0)
    assert await _plan_columns(world, plan_id) == before

    name = vocab.IMPORTED_NAME
    assert await _results(world, plan_id) == {
        "Pay by card": [(name, 1, "failed", "no receipt", "import"), (name, 2, "blocked", None, "import"),
                        (name, 3, "passed", "fixed", "import")],
        "Refund": [(name, 1, "failed", "wrong total", "import")],
        "Pay by voucher": [],
    }
    async with world.factory() as session:
        run = (await session.execute(select(RunRow).where(RunRow.plan_id == plan_id))).scalar_one()
        newest = (await session.execute(select(ResultRow).where(ResultRow.notes == "fixed"))).scalar_one()
        held = (await session.execute(select(RunItemRow).where(RunItemRow.run_id == run.id, RunItemRow.case_title == "Pay by card"))).scalar_one()
        first = (await session.execute(select(ResultRow).where(ResultRow.run_item_id == held.id, ResultRow.number == 1))).scalar_one()
    assert (run.number, run.state, run.source, run.created_by_id) == (1, "open", "import", None)
    # It started when its first result was recorded, not when the task ran.
    assert run.created_at == START
    assert (newest.case_version, newest.recorded_at, newest.duration_minutes) == (2, START + timedelta(minutes=60), 7)
    # Only the newest result's version was ever recorded.
    assert (first.case_version, first.recorded_by_id) == (None, world.enzo.id)
    assert (held.status, held.result_count, held.executed_at) == ("passed", 3, START + timedelta(minutes=60))
    assert (await _parity(world))["drift"] == 0


async def test_a_second_run_of_the_task_changes_nothing(world):
    plan_id, _items = await _old_plan(world, "Sprint 41", {"Pay by card": [("passed", None, 0)]})
    await _backfill(world)
    once = await _results(world, plan_id)
    again = await _backfill(world)
    assert (again["plans"], again["results"], again["finished"]) == (0, 0, True)
    assert await _results(world, plan_id) == once
    async with world.factory() as session:
        states = (await session.execute(select(DataBackfill.state).where(DataBackfill.name == vocab.BACKFILL))).scalars().all()
    assert states == ["finished", "finished"]


async def test_a_result_without_an_audit_row_comes_from_the_plan_and_is_reported(world):
    # Purged history, and a plan that came in with a project archive: only the newest result is known.
    plan_id, _items = await _old_plan(world, "Old release", {
        "Pay by card": [("failed", "long ago", 0), ("passed", "newest", 30)], "Refund": [("blocked", "no access", 5)],
    }, audited=["Refund"])
    before = await _plan_columns(world, plan_id)
    done = await _backfill(world)
    assert (done["results"], done["latest_only"]) == (2, 1)
    assert done["plans_latest_only"] == [{"plan_id": str(plan_id), "plan": "Old release", "results": 1}]
    assert (await _results(world, plan_id))["Pay by card"] == [(vocab.IMPORTED_NAME, 1, "passed", "newest", "import")]
    assert await _plan_columns(world, plan_id) == before
    assert (await _parity(world))["drift"] == 0


async def test_the_newest_result_is_added_when_the_audit_trail_ends_before_it(world):
    plan_id, items = await _old_plan(world, "Sprint 41", {"Pay by card": [("passed", "newest", 90)]}, audited=False)
    async with world.factory() as session:
        session.add(_audit(world, items["Pay by card"], "failed", "first", START))
        await session.commit()
    before = await _plan_columns(world, plan_id)
    done = await _backfill(world)
    assert (done["results"], done["latest_only"]) == (2, 1)
    assert [r[1:4] for r in (await _results(world, plan_id))["Pay by card"]] == [(1, "failed", "first"), (2, "passed", "newest")]
    assert await _plan_columns(world, plan_id) == before


async def test_a_plan_without_results_gets_no_run(world):
    plan_id, _items = await _old_plan(world, "Draft", {"Pay by card": []})
    done = await _backfill(world)
    assert done["plans"] == 0
    async with world.factory() as session:
        assert await session.scalar(select(func.count()).select_from(RunRow).where(RunRow.plan_id == plan_id)) == 0


async def test_an_old_audit_row_without_a_time_or_a_known_person_still_counts(world):
    plan_id, items = await _old_plan(world, "Sprint 40", {"Pay by card": [("passed", None, 60)]}, audited=False)
    async with world.factory() as session:
        gone = uuid.uuid4()
        session.add(AuditRow(
            id=uuid.uuid4(), entity_type="test_plan_item", entity_id=items["Pay by card"], project_id=world.project.id,
            action="executed", actor_id=None, created_at=START, new_values={"execution_status": "failed", "executed_by_id": str(gone)},
        ))
        await session.execute(update(PlanItemRow).where(PlanItemRow.id == items["Pay by card"]).values(executed_at=None, executed_by_id=None))
        await session.commit()
    before = await _plan_columns(world, plan_id)
    assert (await _backfill(world))["results"] == 2
    async with world.factory() as session:
        first = (await session.execute(select(ResultRow).where(ResultRow.number == 1, ResultRow.recorded_at == START))).scalar_one()
    assert (first.status, first.recorded_by_id) == ("failed", None)
    assert await _plan_columns(world, plan_id) == before
    assert (await _parity(world))["drift"] == 0


# ── nobody waits for the task ────────────────────────────────────────────────


async def _execute(world, plan_id, item_id, status, notes=None):
    async with world.factory() as session:
        await record_test_plan_execution(session, plan_id, item_id, status, notes, None, world.tess)
        await session.commit()


@pytest.mark.parametrize("enabled", [True, False])
async def test_the_next_result_brings_the_older_ones_in_first(world, enabled):
    plan_id, items = await _old_plan(world, "Sprint 41", {
        "Pay by card": [("failed", "first", 0), ("blocked", "second", 5)], "Refund": [("passed", None, 1)],
    })
    world.flag.on = enabled
    await _execute(world, plan_id, items["Pay by card"], "passed", "third")
    found = await _results(world, plan_id)
    assert [r[2:] for r in found["Pay by card"]] == [
        ("failed", "first", "import"), ("blocked", "second", "import"), ("passed", "third", "person")]
    assert {r[0] for r in found["Pay by card"]} == {vocab.IMPORTED_NAME}
    counters, _rows = await _plan_columns(world, plan_id)
    assert counters == (2, 2, 2, 0, 0)
    assert (await _backfill(world))["plans"] == 0
    assert (await _parity(world))["drift"] == 0


async def test_starting_a_run_keeps_the_older_results_in_a_run_of_their_own(world):
    plan_id, _items = await _old_plan(world, "Sprint 41", {"Pay by card": [("failed", "first", 0)]})
    async with world.factory() as session:
        [run] = await runs.start_runs(session, plan_id, world.tess)
        await session.commit()
    assert (run.number, run.name) == (2, "Run 2")
    assert (await _results(world, plan_id))["Pay by card"] == [(vocab.IMPORTED_NAME, 1, "failed", "first", "import")]
    assert (await _plan_columns(world, plan_id))[0] == (1, 0, 0, 0, 0)
    assert (await _parity(world))["drift"] == 0


@pytest.mark.parametrize("enabled", [True, False])
async def test_a_test_case_that_leaves_the_plan_keeps_its_older_results_in_a_run(world, enabled):
    """The plan item held the only copy a screen reads, and it is deleted."""
    world.flag.on = enabled
    plan_id, items = await _old_plan(world, "Sprint 41", {
        "Pay by card": [("failed", "no receipt", 0), ("passed", "fixed", 60)], "Refund": [("failed", "wrong total", 5)],
    })
    async with world.factory() as session:
        await remove_test_plan_item(session, plan_id, items["Pay by card"], await session.get(User, world.tess.id))
        await session.commit()
    name = vocab.IMPORTED_NAME
    assert await _results(world, plan_id) == {
        "Pay by card": [(name, 1, "failed", "no receipt", "import"), (name, 2, "passed", "fixed", "import")],
        "Refund": [(name, 1, "failed", "wrong total", "import")],
    }
    async with world.factory() as session:
        plan = await session.get(PlanRow, plan_id)
        assert (plan.total_cases, plan.executed_cases, plan.failed_cases, plan.passed_cases) == (1, 1, 1, 0)


async def test_a_test_case_without_a_result_leaves_the_plan_without_making_a_run(world):
    plan_id, items = await _old_plan(world, "Sprint 41", {"Pay by card": [], "Refund": [("failed", None, 5)]})
    async with world.factory() as session:
        await remove_test_plan_item(session, plan_id, items["Pay by card"], await session.get(User, world.tess.id))
        await session.commit()
        assert await session.scalar(select(func.count()).select_from(RunRow).where(RunRow.plan_id == plan_id)) == 0


async def test_results_an_older_version_writes_during_a_rollout_keep_their_place(world):
    plan_id, items = await _old_plan(world, "Sprint 41", {"Pay by card": [], "Refund": []})
    item_id = items["Pay by card"]
    await _execute(world, plan_id, item_id, "failed", "new pod")
    at = datetime.now(timezone.utc)
    async with world.factory() as session:      # what release 0.1.1 does: the plan item and the audit row
        await session.execute(update(PlanItemRow).where(PlanItemRow.id == item_id).values(
            execution_status="blocked", execution_notes="old pod again", executed_at=at, executed_by_id=world.enzo.id,
            actual_duration_minutes=7, executed_case_version=3))
        session.add(_audit(world, item_id, "failed", "old pod", at - timedelta(seconds=1)))
        session.add(_audit(world, item_id, "blocked", "old pod again", at))
        await session.commit()
    report = await _parity(world)
    assert (report["results_missing"], report["drift"]) == (2, 3)       # the item differs, and its results are in no run
    await _execute(world, plan_id, item_id, "passed", "new pod again")
    assert [r[1:] for r in (await _results(world, plan_id))["Pay by card"]] == [
        (1, "failed", "new pod", "person"), (2, "failed", "old pod", "import"), (3, "blocked", "old pod again", "import"),
        (4, "passed", "new pod again", "person")]
    assert (await _parity(world))["drift"] == 0


# ── the task ─────────────────────────────────────────────────────────────────


async def test_the_task_goes_on_after_its_cursor(world):
    plans = sorted([(await _old_plan(world, f"Plan {n}", {"Pay by card": [("passed", None, n)]}))[0] for n in range(3)])
    stopped = await _backfill(world, seconds=0)
    assert stopped["finished"] is False
    async with world.factory() as session:
        await backfills.advance(session, uuid.UUID(stopped["backfill_id"]), cursor=str(plans[0]), add={"plans": 1, "results": 1})
        await session.commit()
    done = await _backfill(world)
    assert (done["backfill_id"], done["plans"], done["results"]) == (stopped["backfill_id"], 3, 3)
    assert await _results(world, plans[0]) == {}         # what is before the cursor is not looked at again in this run
    assert done["plans_to_import"] == 1
    assert (await _backfill(world))["plans"] == 1        # a new run starts from the beginning


async def test_a_plan_a_request_holds_is_left_to_that_request(world):
    held, _items = await _old_plan(world, "Held", {"Pay by card": [("passed", None, 0)]})
    free, _items = await _old_plan(world, "Free", {"Pay by card": [("passed", None, 0)]})
    async with world.factory() as request:
        await request.execute(select(PlanRow).where(PlanRow.id == held).with_for_update())
        done = await _backfill(world)
        await request.rollback()
    assert (done["plans"], done["busy"], done["plans_to_import"]) == (1, 1, 1)
    assert await _results(world, held) == {} and await _results(world, free) != {}


async def test_a_plan_that_fails_is_noted_and_the_rest_go_on(world, monkeypatch):
    bad, _items = await _old_plan(world, "Bad", {"Pay by card": [("passed", None, 0)]})
    good, _items = await _old_plan(world, "Good", {"Pay by card": [("passed", None, 0)]})
    real = imports.import_plan_results

    async def _sometimes(db, plan):
        made = await real(db, plan)
        if plan.id == bad:
            raise RuntimeError("a row nobody expected")
        return made

    monkeypatch.setattr(imports, "import_plan_results", _sometimes)
    done = await _backfill(world)
    assert (done["plans"], done["failed"], done["failed_plans"]) == (1, 1, [{"plan_id": str(bad), "error": "RuntimeError"}])
    assert await _results(world, bad) == {} and await _results(world, good) != {}
    async with world.factory() as session:
        row = (await session.execute(select(DataBackfill).where(DataBackfill.name == vocab.BACKFILL))).scalar_one()
    assert (row.state, row.error) == ("failed", "1 could not be processed; the next run tries them again.")
    monkeypatch.setattr(imports, "import_plan_results", real)
    assert (await _backfill(world))["plans"] == 1


async def test_the_task_and_the_check_fit_the_production_pool(world):
    from app.core.metrics import data_parity_checks_total as checks, test_plan_run_results_imported_total as imported

    plan_id, _items = await _old_plan(world, "Sprint 41", {"Pay by card": [("failed", None, 0), ("passed", None, 1)]})
    engine = create_async_engine(_dsn(), pool_size=1, max_overflow=1, pool_timeout=5)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        counted, clean = imported._value.get(), checks.labels(data=vocab.BACKFILL, status="clean")._value.get()
        async with factory() as _busy:          # the spare connection is taken by something else
            await _busy.execute(text("select 1"))
            assert (await runner.run_import_backfill(factory))["results"] == 2
            assert (await run_comparisons(factory))[vocab.BACKFILL]["drift"] == 0
    finally:
        await engine.dispose()
    assert (imported._value.get() - counted, checks.labels(data=vocab.BACKFILL, status="clean")._value.get() - clean) == (2, 1)
    assert await _results(world, plan_id) != {}


# ── the nightly check ────────────────────────────────────────────────────────


async def test_the_check_names_what_differs_and_keeps_its_last_answers(world, monkeypatch):
    from app.core.metrics import data_parity_checks_total as checks

    plan_id, items = await _old_plan(world, "Sprint 41", {"Pay by card": [("passed", None, 0)], "Refund": []})
    waiting = (await run_comparisons(world.factory))[vocab.BACKFILL]
    assert (waiting["drift"], waiting["plans_to_import"], waiting["plans_with_runs"]) == (0, 1, 0)
    await _backfill(world)
    async with world.factory() as session:
        await session.execute(update(PlanItemRow).where(PlanItemRow.id == items["Refund"]).values(execution_status="failed"))
        await session.commit()
    drifted = checks.labels(data=vocab.BACKFILL, status="drift")._value.get()
    report = (await run_comparisons(world.factory))[vocab.BACKFILL]
    assert (report["drift"], report["items_that_differ"], report["plans_with_runs"]) == (1, 1, 1)
    assert report["sample"] == [{
        "plan_id": str(plan_id), "plan_item_id": str(items["Refund"]), "test_case": "Refund",
        "plan_shows": "failed", "run_holds": "not_run",
    }]
    assert checks.labels(data=vocab.BACKFILL, status="drift")._value.get() - drifted == 1

    monkeypatch.setattr(backfills.prune, "__kwdefaults__", {"keep": 2})
    await run_comparisons(world.factory)
    async with world.factory() as session:
        kept = await backfills.recent(session, vocab.PARITY)
    assert [row.report["drift"] for row in kept] == [1, 1]
