"""Deliveries that need a decision while a run is stored (``ingestion_pipeline``), on real rows.

Creating the run: a run somebody deleted must not come back, a run id of another project must not be written to, and every
upload under one name gets its own run. Storing the results: a test without a suite is shown under the
project's default suite. Finishing: when the first step fails, nothing is announced and nothing half done is kept.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models.postgres import ProjectActivityEvent, RunTombstone
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.models.schemas import BUILD_NUMBER_MAX_LENGTH
from app.services import ingestion_pipeline as svc
from tests.integration_world_fakes import add_project, open_world


@pytest.fixture
async def world():
    async with open_world() as maker:
        ours, theirs = await add_project(maker, "Ours"), await add_project(maker, "Theirs")
        yield SimpleNamespace(maker=maker, ours=ours, theirs=theirs)


async def create(world, project=None, **fields) -> uuid.UUID:
    async with world.maker() as db:
        run = await svc.create_run_from_payload(db, **{
            "project_id": str(project or world.ours), "build_number": "42", "ingestion_source": "sdk", **fields})
        await db.commit()
        return run.id


async def runs(world) -> list[tuple]:
    async with world.maker() as db:
        rows = await db.execute(select(RunRow.project_id, RunRow.build_number).order_by(RunRow.created_at, RunRow.build_number))
        return [tuple(row) for row in rows]


# -- Creating the run ---------------------------------------------------------------


async def test_a_run_that_was_deleted_does_not_come_back_with_a_late_delivery(world):
    deleted = uuid.uuid4()
    async with world.maker() as db:
        db.add(RunTombstone(run_id=deleted, project_id=world.ours))
        await db.commit()
    with pytest.raises(svc.RunTombstoned, match=f"{deleted} was deleted"):
        await create(world, run_id=str(deleted))
    assert await runs(world) == []
    assert await create(world, run_id=str(uuid.uuid4())) and len(await runs(world)) == 1


async def test_a_project_that_does_not_exist_gets_no_run(world):
    with pytest.raises(ValueError, match="not found"):
        await create(world, project=uuid.uuid4())
    assert await runs(world) == []


@pytest.mark.parametrize("reuse", [True, False], ids=["sdk", "upload"])
async def test_a_run_id_of_another_project_is_refused_and_that_run_is_left_alone(world, reuse):
    theirs = await create(world, world.theirs, branch="main")
    with pytest.raises(IntegrityError):
        await create(world, run_id=str(theirs), build_number="7", branch="ours", reuse_existing=reuse)
    async with world.maker() as db:
        (run,) = (await db.execute(select(RunRow))).scalars().all()
        assert (run.id, run.project_id, run.build_number, run.branch) == (theirs, world.theirs, "42", "main")


async def test_an_old_label_that_names_two_runs_is_not_added_to_either(world):
    """Rows from before the source identity: with two of them there is no telling which one this delivery continues."""
    async with world.maker() as db:
        db.add_all([RunRow(project_id=world.ours, build_number="42", ingestion_source="sdk", jenkins_job=job) for job in ("a", "b")])
        await db.commit()
    first = await create(world)
    assert len(await runs(world)) == 3
    assert await create(world) == first and len(await runs(world)) == 3, "a retry of the same delivery made one more run"


async def test_an_old_label_that_names_one_run_is_continued(world):
    async with world.maker() as db:
        old = RunRow(id=uuid.uuid4(), project_id=world.ours, build_number="42", ingestion_source="sdk")
        db.add_all([old, RunRow(project_id=world.theirs, build_number="42", ingestion_source="sdk")])
        await db.commit()
    assert await create(world, ci_actor="ada") == old.id and len(await runs(world)) == 2


async def test_however_many_uploads_share_a_name_each_gets_its_own_run(world):
    """They are numbered up to about fifty and get a random ending after that; no name may outgrow its column."""
    label = ("nightly build " * 9)[:BUILD_NUMBER_MAX_LENGTH - 1] + "x"
    for _ in range(52):
        await create(world, build_number=label, reuse_existing=False, ingestion_source="upload")
    names = [name for _, name in await runs(world)]
    assert len(set(names)) == 52 and {len(name) for name in names} == {BUILD_NUMBER_MAX_LENGTH}
    assert label in names and f"{label[:-2]}-2" in names and f"{label[:-3]}-10" in names


# -- Storing the results ---------------------------------------------------------------


async def ingest(world, results: list[dict]):
    run_id = await create(world)
    async with world.maker() as db:
        run = await db.get(RunRow, run_id)
        stored = await svc.ingest_test_results(db, run, results)
        await db.commit()
        rows = await db.execute(select(CaseRow.test_name, CaseRow.suite_name, CaseRow.status).order_by(CaseRow.test_name))
        return stored, run, [(row.test_name, row.suite_name, row.status) for row in rows]


async def test_a_test_without_a_suite_is_shown_under_the_projects_default_suite(world):
    from app.models.postgres import TestSuite

    sent = [{"test_name": "a", "status": "passed"}, {"test_name": "b", "status": "failed", "suite_name": "  "},
            {"test_name": "c", "status": "passed", "suite_name": "Checkout"}]
    before = [dict(case) for case in sent]

    stored, _run, rows = await ingest(world, sent)

    assert (stored, rows) == (3, [("a", "Default Suite (Ours)", "PASSED"), ("b", "Default Suite (Ours)", "FAILED"),
                                  ("c", "Checkout", "PASSED")])
    assert sent == before, "the caller could no longer tell that the report named no suite"
    async with world.maker() as db:
        suite = (await db.scalars(select(TestSuite).where(TestSuite.project_id == world.ours))).one()
        assert suite.is_default and suite.name == "Default Suite (Ours)"


async def test_uploads_without_a_suite_use_the_chosen_default_even_after_renaming_the_project(world):
    from app.models.postgres import Project, TestSuite

    async with world.maker.begin() as db:
        db.add(TestSuite(project_id=world.ours, name="Chosen by QA", is_default=True))
        project = await db.get(Project, world.ours)
        project.name = "New name"
    stored, _run, rows = await ingest(world, [{"test_name": "a", "status": "passed"}])
    assert (stored, rows) == (1, [("a", "Chosen by QA", "PASSED")])


async def test_an_outcome_nobody_knows_is_stored_and_counted_as_unknown(world):
    stored, run, rows = await ingest(world, [{"test_name": "a", "status": "flaky"}, {"test_name": "b", "status": "passed"}])
    assert (stored, [row[2] for row in rows]) == (2, ["UNKNOWN", "PASSED"])
    assert {name: n for name, n in run._ingestion_accepted_status_counts.items() if n} == {"UNKNOWN": 1, "PASSED": 1}
    assert (run.ingestion_attempted_tests, run.ingestion_rejected_tests, run.ingestion_complete) == (2, 0, True)


async def test_a_rejected_result_is_recorded_by_position_and_kind_and_never_by_its_text(world):
    stored, run, rows = await ingest(world, [
        {"test_name": "a", "status": "passed"}, {"test_name": "customer-4711", "status": 7}, {"test_name": "c", "status": "passed"}])
    assert (stored, [row[0] for row in rows], run.ingestion_complete, run.ingestion_rejected_tests) == (2, ["a", "c"], False, 1)
    (reason,) = run.ingestion_rejection_reasons
    assert (reason["row_index"], reason["error_type"]) == (1, "AttributeError") and "customer-4711" not in str(reason)


@pytest.mark.parametrize(("error", "code"), [
    (SimpleNamespace(sqlstate="22021"), "22021"), (SimpleNamespace(sqlstate=None, pgcode="23505"), "23505"), (None, None)])
def test_the_databases_own_code_is_kept_when_it_gave_one(error, code):
    refused = RuntimeError("password=hunter2")
    refused.orig = error
    reason = svc._safe_rejection_reason(3, "fp", refused)
    assert reason == {"row_index": 3, "fingerprint": "fp", "error_type": "RuntimeError", **({"code": code} if code else {})}


# -- Finishing the run ----------------------------------------------------------------------


@pytest.fixture
def finish(world, monkeypatch):
    """The real ``finalize_run``. Its first step marks the run, and of the later steps only the feed entry runs."""
    done = SimpleNamespace(steps=[], cache=AsyncMock(), stage=AsyncMock())
    run_step = svc._run_isolated_step

    async def aggregates(db, run_id):
        run = await db.get(RunRow, run_id)
        if run is not None:
            run.total_tests = 9

    async def only_the_feed(name, step):
        done.steps.append(name)
        return await run_step(name, step) if name == "activity_ledger" else True

    monkeypatch.setattr(svc, "AsyncSessionLocal", world.maker)
    monkeypatch.setattr(svc, "_update_run_aggregates", aggregates)
    monkeypatch.setattr(svc, "_run_isolated_step", only_the_feed)
    monkeypatch.setattr("app.services.run_downstream_outbox.stage_finalize_operations", done.stage)
    monkeypatch.setattr("app.services.run_downstream_outbox.activate_finalize_operations", AsyncMock())
    monkeypatch.setattr("app.services.cache_service.invalidate_analytics_cache", done.cache)

    async def finalize(run_id, project=None):
        await svc.finalize_run(str(run_id), str(project or world.ours), "42", run_ai=False)

    done.finalize = finalize
    return done


async def totals(world) -> list[int]:
    async with world.maker() as db:
        return list((await db.execute(select(RunRow.total_tests))).scalars())


async def entries(world) -> int:
    async with world.maker() as db:
        return await db.scalar(select(func.count()).select_from(ProjectActivityEvent))


async def test_when_the_first_step_fails_nothing_of_it_is_kept_and_no_later_step_runs(world, finish):
    run = await create(world)
    finish.stage.side_effect = ConnectionError("outbox table is locked")
    with pytest.raises(ConnectionError):
        await finish.finalize(run)
    assert (await totals(world), finish.steps, finish.cache.await_count) == ([0], [], 0)

    finish.stage.side_effect = None
    await finish.finalize(run)
    assert (await totals(world), await entries(world)) == ([9], 1)
    assert "activity_ledger" in finish.steps and finish.cache.await_count >= 1


async def test_a_run_or_project_that_is_gone_is_not_announced_as_finished(world, finish):
    run = await create(world)
    for run_id, project in ((uuid.uuid4(), None), (run, uuid.uuid4())):
        with pytest.raises(RuntimeError, match="disappeared"):
            await finish.finalize(run_id, project)
    assert (await totals(world), finish.steps, await entries(world)) == ([0], [], 0)
