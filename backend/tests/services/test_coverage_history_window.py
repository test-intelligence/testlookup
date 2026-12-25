"""The stored coverage points of one project (``coverage_snapshot_service.coverage_history``), read from real rows.

The page draws a line through whatever this returns, so a day without a snapshot must stay a gap, and "nothing measured
yet" must not look like "nothing in this window". How a day is measured is in ``tests/test_coverage_snapshot.py``.
"""
from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import Date, Integer, bindparam, column, text

from app.models.postgres import CoverageSnapshot
from app.services import coverage_snapshot_service as svc
from app.services.analytics_scope import AnalyticsScope
from tests.integration_world_fakes import T0, add_project, open_world

TODAY = date(2026, 11, 2)
POINT = [column("snapshot_day", Date), *(column(name, Integer) for name in ("total_tests", "automated_count", "total_suites"))]


class PostgresTypes:
    """The service's own SQL on SQLite, which stores ids and days as text: only the types are translated."""

    def __init__(self, db) -> None:
        self.db = db

    async def execute(self, statement, params):
        if "snap_first" in params:
            statement = statement.bindparams(bindparam("snap_first", type_=Date))
        statement = statement.columns(*(POINT if "total_tests" in statement.text else POINT[:1]))
        return await self.db.execute(statement, {**params, "snap_project": params["snap_project"].hex})


@pytest.fixture
async def world():
    async with open_world() as maker:
        yield maker, await add_project(maker, "Ours"), await add_project(maker, "Theirs")


async def store(maker, project: uuid.UUID, days_ago: dict[int, tuple[int, int]]) -> None:
    async with maker() as db:
        db.add_all(CoverageSnapshot(
            project_id=project, snapshot_day=TODAY - timedelta(days=back), snapshot_date=T0, total_tests=known,
            automated_count=run, total_suites=2, suite_coverage=[]) for back, (known, run) in days_ago.items())
        await db.commit()


async def history(maker, project: uuid.UUID, days: int) -> dict:
    scope = AnalyticsScope(project_id=project, allowed_project_ids=None, release_ids=(), suite_names=(), days=days)
    async with maker() as db:
        await db.execute(text("PRAGMA reverse_unordered_selects = ON"))  # a missing ORDER BY shows
        return await svc.coverage_history(PostgresTypes(db), scope, today=TODAY)


async def test_the_window_shows_its_own_days_in_order_and_leaves_gaps_open(world):
    maker, ours, theirs = world
    await store(maker, ours, {1: (10, 5), 7: (0, 0), 8: (4, 1), 3: (8, 8)})
    await store(maker, theirs, {2: (99, 99), 30: (99, 99)})

    body = await history(maker, ours, 7)

    assert [(point["day"], point["catalogue_tests"], point["exercised_tests"], point["exercised_pct"]) for point in body["points"]] == [
        ("2026-10-26", 0, 0, None), ("2026-10-30", 8, 8, 100.0), ("2026-11-01", 10, 5, 50.0)]
    assert (body["window_days"], body["measured"], body["reason"]) == (7, True, None)
    assert body["first_snapshot_day"] == "2026-10-25", "the project's first day is told even when it is outside the window"


async def test_an_empty_window_is_not_an_unmeasured_project(world):
    maker, ours, theirs = world
    await store(maker, ours, {40: (10, 5)})

    measured, never = await history(maker, ours, 7), await history(maker, theirs, 7)

    assert (measured["points"], measured["measured"], measured["reason"], measured["first_snapshot_day"]) == ([], True, None, "2026-09-23")
    assert (never["points"], never["measured"], never["reason"], never["first_snapshot_day"]) == ([], False, svc.NO_SNAPSHOT_REASON, None)
