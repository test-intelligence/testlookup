"""Paging through a suite's cases gives every one of them exactly once, against real PostgreSQL.

``GET /suites/{suite_name}/cases`` ordered its rows by a time alone. The tests of
one run share that time, and PostgreSQL orders equal rows as it likes, anew for
each OFFSET / LIMIT: a suite of 10 tests read in pages of 2 showed one test twice
and never showed another. A suite with automated tests and authored cases lost
more: each kind was paged on its own and the two pages were cut to one.

Each test reads one suite with every page size from 1 to past its end, through
the real route, and compares the pages laid end to end with the suite.
"""
from __future__ import annotations

import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

from app.models.postgres import (
    ManagedTestCase,
    TestCase as AutomatedResult,
    TestPlan as PlanRow,
    TestPlanItem as PlanItemRow,
    TestRun as AutomatedRun,
)
from tests.integration.plan_run_world import BASE, client, plan_run_world

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

SUITE = "Checkout"
NOON = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


@pytest.fixture
async def world(monkeypatch):
    async with plan_run_world(monkeypatch) as made:
        yield made


async def automated(world, at, *names, status="PASSED"):
    """One run, created at ``at``, with a result for each name: ``{name: result id}``."""
    run = AutomatedRun(
        id=uuid.uuid4(), project_id=world.project.id, build_number=f"b-{uuid.uuid4().hex[:8]}", status="PASSED",
        primary_suite_name=SUITE, created_at=at,
    )
    results = {
        name: AutomatedResult(
            id=uuid.uuid4(), test_run_id=run.id, test_fingerprint=uuid.uuid5(world.project.id, name).hex,
            test_name=name, suite_name=SUITE, status=status)
        for name in names
    }
    async with world.factory() as session:
        session.add(run)
        await session.flush()
        session.add_all(results.values())
        await session.commit()
    return {name: str(result.id) for name, result in results.items()}


async def authored(world, at, *titles, ran_at=None):
    """Authored cases, all created at ``at``; with ``ran_at``, each has a result in a plan from then."""
    cases = [
        ManagedTestCase(id=uuid.uuid4(), project_id=world.project.id, title=title, suite_name=SUITE, status="active",
                        created_at=at)
        for title in titles
    ]
    async with world.factory() as session:
        session.add_all(cases)
        await session.flush()
        if ran_at is not None:
            plan = PlanRow(id=uuid.uuid4(), project_id=world.project.id, name="Sprint 42")
            session.add(plan)
            await session.flush()
            session.add_all([
                PlanItemRow(id=uuid.uuid4(), plan_id=plan.id, test_case_id=case.id, execution_status="passed",
                            executed_at=ran_at)
                for case in cases
            ])
        await session.commit()


async def at_every_size(world, total):
    """The suite's rows in order: the same, and each once, whatever the page size."""
    async with client(world, world.vera) as http:

        async def read(page, size):
            response = await http.get(f"{BASE}/suites/{SUITE}/cases", params={
                "project_id": str(world.project.id), "page": page, "size": size})
            assert response.status_code == 200, response.text
            return response.json()

        whole = await read(1, total + 5)
        assert (whole["total"], len(whole["items"])) == (total, total)
        for size in range(1, total + 2):
            pages = -(-total // size)
            rows = []
            for page in range(1, pages + 1):
                answer = await read(page, size)
                assert (answer["total"], answer["page"], answer["pages"], answer["size"]) == (total, page, pages, size)
                assert len(answer["items"]) == min(size, total - size * (page - 1)), (size, page)
                rows += answer["items"]
            twice = {name: times for name, times in Counter(row["test_name"] for row in rows).items() if times > 1}
            assert twice == {}, f"pages of {size}"
            assert rows == whole["items"], f"pages of {size}"
            assert (await read(pages + 1, size))["items"] == []
    return whole["items"]


async def test_the_tests_of_one_run_each_come_once(world):
    names = [f"test_{number:02}" for number in range(10)]
    await automated(world, NOON, *names)

    rows = await at_every_size(world, 10)

    assert sorted(row["test_name"] for row in rows) == names


async def test_the_authored_cases_of_one_import_each_come_once(world):
    titles = [f"Case {number:02}" for number in range(10)]
    await authored(world, NOON, *titles)

    rows = await at_every_size(world, 10)

    assert sorted(row["test_name"] for row in rows) == titles


async def test_a_suite_of_both_kinds_loses_no_row_and_stays_newest_first(world):
    await automated(world, NOON, "test_new_a", "test_new_b", "test_new_c")
    await automated(world, NOON - 4 * HOUR, "test_old_a", "test_old_b")
    await authored(world, NOON - 2 * HOUR, "Between a", "Between b")
    await authored(world, NOON - 9 * HOUR, "Oldest")
    # Written long ago and run last: its place is that of its run.
    await authored(world, NOON - 90 * HOUR, "Ran last", ran_at=NOON + HOUR)
    # Created, or run, at the same instant as the newest automated tests.
    await authored(world, NOON, "Tied a", "Tied b")
    await authored(world, NOON - 90 * HOUR, "Tied by its run", ran_at=NOON)

    rows = await at_every_size(world, 12)

    names = [row["test_name"] for row in rows]
    assert names[0] == "Ran last"
    assert set(names[1:7]) == {"test_new_a", "test_new_b", "test_new_c", "Tied a", "Tied b", "Tied by its run"}
    assert set(names[7:9]) == {"Between a", "Between b"}
    assert set(names[9:11]) == {"test_old_a", "test_old_b"}
    assert names[11] == "Oldest"
    assert Counter(row["source"] for row in rows) == {"automation": 5, "manual": 7}


async def test_of_two_runs_at_one_instant_the_same_result_is_always_shown(world):
    names = [f"test_{number:02}" for number in range(8)]
    attempts = [await automated(world, NOON, *names, status=status) for status in ("PASSED", "FAILED", "BROKEN")]
    await automated(world, NOON - HOUR, *names, status="SKIPPED")

    rows = await at_every_size(world, 8)

    assert {row["test_name"]: row["id"] for row in rows} == {
        name: max(attempt[name] for attempt in attempts) for name in names}
    assert {row["execution_count"] for row in rows} == {4}
