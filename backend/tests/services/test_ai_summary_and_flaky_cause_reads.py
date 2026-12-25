"""Two small reads of ``analytics_service``: the AI analysis summary, and why a listed test is flaky.

The summary's SQL runs on SQLite. The cause read is PostgreSQL-only (``= ANY``), so its rows are given; the signals and
the cause made from them are the real ones.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update

from app.models.postgres import AIAnalysis, Project, Release
from app.models.postgres import TestCase as CaseRow
from app.services import analytics_service
from tests.integration_world_fakes import T0, add_project, add_run, open_world

# ── The AI analysis summary ──────────────────────────────────────────────

SPRING = uuid.UUID("5f0c2a51-0000-4000-8000-000000000041")


@pytest.fixture
async def world(monkeypatch):
    """Two projects. ``analysed`` adds a run whose tests carry the given analyses."""
    # SQLite compares dates as text, so the start of the window has to be written the way the rows are.
    monkeypatch.setattr(analytics_service, "_period_start", lambda days: f"{T0 - timedelta(days=days):%Y-%m-%d %H:%M:%S.%f}")
    async with open_world() as maker:
        ours, theirs = await add_project(maker, "Ours"), await add_project(maker, "Theirs")

        async def analysed(project, analyses, *, age=timedelta(0), **run):
            names = [f"t{n}" for n in range(len(analyses))]
            run_id = await add_run(maker, project, {name: ("FAILED", "x") for name in names}, **run)
            async with maker() as db:
                cases = (await db.execute(select(CaseRow).where(CaseRow.test_run_id == run_id))).scalars().all()
                by_name = {case.test_fingerprint: case for case in cases}
                for name, fields in zip(names, analyses):
                    db.add(AIAnalysis(test_case_id=by_name[name].id, created_at=T0 - age, **fields))
                await db.commit()
            return run_id

        async def summary(project=None, **scope):
            async with maker() as db:
                return await analytics_service.ai_analysis_summary(db, project and project.hex, 7, **scope)

        yield SimpleNamespace(maker=maker, ours=ours, theirs=theirs, analysed=analysed, summary=summary)


NOTHING = {"total_analysed": 0, "high_confidence": 0, "flaky_detected": 0, "backend_errors": 0, "pod_issues": 0,
           "needs_review": 0, "avg_confidence": None}


async def test_the_summary_counts_each_signal_of_this_projects_window(world):
    await world.analysed(world.ours, [
        {"confidence_score": 79, "is_flaky": True, "requires_human_review": True},
        {"confidence_score": 80, "backend_error_found": True, "is_flaky": True},
        {"confidence_score": 100, "backend_error_found": True, "pod_issue_found": True, "requires_human_review": False},
        {"confidence_score": None},
    ])
    await world.analysed(world.ours, [{"confidence_score": 10}], age=timedelta(days=7), minutes=1)
    await world.analysed(world.ours, [{"confidence_score": 10}], age=timedelta(days=7, seconds=1), minutes=2)
    await world.analysed(world.theirs, [{"confidence_score": 90, "is_flaky": True}])

    assert await world.summary(world.ours) == {
        "total_analysed": 5, "high_confidence": 2, "flaky_detected": 2, "backend_errors": 2, "pod_issues": 1,
        "needs_review": 1, "avg_confidence": 67.3,
    }


async def test_all_projects_means_the_callers_live_projects(world):
    gone = await add_project(world.maker, "Deleted")
    for project in (world.ours, world.theirs, gone):
        await world.analysed(project, [{"confidence_score": 90}])
    async with world.maker() as db:
        await db.execute(update(Project).where(Project.id == gone).values(is_active=False))
        await db.commit()

    assert (await world.summary(allowed_project_ids=[world.ours.hex, gone.hex]))["total_analysed"] == 1
    assert (await world.summary())["total_analysed"] == 2, "an administrator sees every live project"
    assert await world.summary(allowed_project_ids=[]) == NOTHING, "a person without projects saw numbers"


async def test_the_summary_follows_the_suite_and_the_release(world):
    async with world.maker() as db:
        db.add(Release(id=SPRING, project_id=world.ours, name="Spring"))
        await db.commit()
    released = await world.analysed(world.ours, [{"confidence_score": 90}], primary_release_id=SPRING)
    other = await world.analysed(world.ours, [{"confidence_score": 50}, {"confidence_score": 50}], minutes=5)
    async with world.maker() as db:
        await db.execute(update(CaseRow).where(CaseRow.test_run_id == released).values(suite_name=" Checkout "))
        await db.execute(update(CaseRow).where(CaseRow.test_run_id == other).values(suite_name="Search"))
        await db.commit()

    assert (await world.summary(world.ours, release_id=SPRING.hex))["total_analysed"] == 1
    assert (await world.summary(world.ours, suite_name="checkout"))["total_analysed"] == 1
    assert (await world.summary(world.ours, suite_name=["search", "checkout"]))["total_analysed"] == 3
    assert await world.summary(world.ours, suite_name="search", release_id=SPRING.hex) == NOTHING


# ── Why a listed test is flaky ───────────────────────────────────────────


class History:
    """A session that answers with the given executions, or fails."""

    def __init__(self, rows=(), broken=False) -> None:
        self.rows, self.broken, self.asked = rows, broken, []

    async def execute(self, statement, params):
        self.asked.append((str(statement), params))
        if self.broken:
            raise ConnectionError("the history cannot be read")
        return SimpleNamespace(fetchall=lambda: [SimpleNamespace(_mapping=row) for row in self.rows])


def executions(name: str, statuses: str, **fields) -> list[dict]:
    return [{"fp": name, "status": {"P": "PASSED", "F": "FAILED"}[letter], "created_at": T0 - timedelta(hours=n),
             "error_message": "total is 3" if letter == "F" else None, "stack_trace": None, "retry_count": 0,
             "is_flaky_run": False, **fields} for n, letter in enumerate(statuses)]


async def explain(db, *names) -> list[dict]:
    items = [{"test_fingerprint": name, "failure_rate_pct": 50.0} for name in names]
    await analytics_service._attach_flaky_likely_cause(db, items, days=14, project_id="p-1")
    return items


async def test_each_test_gets_the_cause_of_its_own_history():
    db = History([*executions("flips", "FPFPFPFP"), *executions("retried", "PPFPPPPP", is_flaky_run=True)])

    flips, retried, unknown = await explain(db, "flips", "retried", "no history")

    assert (flips["likely_cause_code"], retried["likely_cause_code"]) == ("intermittent", "in_run_retry")
    assert "flips" in flips["likely_cause"] and "retry" in retried["likely_cause"]
    assert unknown == {"test_fingerprint": "no history", "failure_rate_pct": 50.0}


async def test_one_read_of_the_projects_own_history_covers_the_whole_list():
    db = History()
    await explain(db, "a", None, "b")
    ((sql, values),) = db.asked
    assert values["fps"] == ["a", "b"]
    assert values["project_id"] == "p-1" and "tr.project_id = :project_id" in sql


async def test_the_list_is_shown_without_causes_when_the_history_cannot_be_read():
    assert await explain(History(broken=True), "a") == [{"test_fingerprint": "a", "failure_rate_pct": 50.0}]


async def test_a_list_without_tests_asks_nothing():
    db = History()
    assert await explain(db) == [] and await explain(db, None) and db.asked == []
