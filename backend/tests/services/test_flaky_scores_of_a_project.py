"""The nightly Flaky score of a project: every test is scored, from the runs that gave a result.

The sweep used to stop at the first 500 tests, counted a skipped run as a pass and asked the database once per test.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, func, select

from app.models.postgres import FlakyScore, PerfBaseline, Project
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.services.flaky_score_service import MIN_OBSERVATIONS, score_project, store_scores
from tests.agents.agent_sqlite import aware_datetimes, sqlite_sessions

STATUS = {"P": "PASSED", "F": "FAILED", "B": "BROKEN", "S": "SKIPPED", "U": "UNKNOWN"}


@pytest.fixture
async def db(monkeypatch):
    aware_datetimes(monkeypatch)
    async with sqlite_sessions(CaseRow, FlakyScore, PerfBaseline, Project, RunRow) as maker, maker() as session:
        yield session


async def _project(db, histories: dict[str, str]) -> uuid.UUID:
    """A project whose tests ran as ``histories`` says, oldest run first. All tests share the runs."""
    project_id = uuid.uuid4()
    db.add(Project(id=project_id, name=project_id.hex, slug=project_id.hex))
    first = datetime.now(timezone.utc) - timedelta(days=2)
    runs = [RunRow(id=uuid.uuid4(), project_id=project_id, build_number=str(n), created_at=first + timedelta(hours=n))
            for n in range(max(map(len, histories.values())))]
    db.add_all(runs)
    db.add_all([
        CaseRow(id=uuid.uuid4(), test_run_id=runs[n].id, test_fingerprint=name, test_name=f"{name} in run {n}",
                status=STATUS[letter])
        for name, history in histories.items() for n, letter in enumerate(history)])
    await db.commit()
    return project_id


async def test_every_test_of_a_large_project_is_scored(db):
    project_id = await _project(db, {f"test-{n}": "PFPFP" for n in range(620)})
    scores = await score_project(db, project_id)
    assert {score.test_fingerprint for score in scores} == {f"test-{n}" for n in range(620)}
    assert await store_scores(db, project_id, scores) == 620


async def test_a_skipped_run_is_neither_a_pass_nor_an_observation(db):
    project_id = await _project(db, {
        "fails when it runs": "FSFSFUFSFS",
        "flips": "PSFSPSFSPS",
        "mostly skipped": "PSSSFSSSPS",
    })
    scores = {score.test_fingerprint: score for score in await score_project(db, project_id)}

    failing, flipping, skipped = (scores[name] for name in ("fails when it runs", "flips", "mostly skipped"))
    assert (failing.observation_count, failing.components["result_volatility"]) == (5, 0.0)
    assert (flipping.observation_count, flipping.components["result_volatility"]) == (5, 1.0)
    assert flipping.score > failing.score
    assert skipped.observation_count == 3 < MIN_OBSERVATIONS and not skipped.is_scored
    # The name is the latest one, also when the latest run skipped the test.
    assert flipping.test_name == "flips in run 9"


async def test_the_stored_scores_are_read_once_and_updated_in_place(db):
    names = [f"test-{n}" for n in range(30)]
    project_id = await _project(db, {name: "PFPFP" for name in names})
    other = await _project(db, {names[0]: "PPPPP"})
    await store_scores(db, other, await score_project(db, other))
    reads: list[str] = []

    def count(_connection, _cursor, statement, *_rest):
        if statement.startswith("SELECT") and "flaky_score" in statement:
            reads.append(statement)

    scores = await score_project(db, project_id)
    event.listen(db.bind.sync_engine, "before_cursor_execute", count)
    assert await store_scores(db, project_id, [*scores, scores[0]], window_days=7) == 31  # the same test twice
    assert len(reads) == 1
    event.remove(db.bind.sync_engine, "before_cursor_execute", count)
    await db.commit()
    db.expunge_all()

    scores = await score_project(db, project_id)
    assert await store_scores(db, project_id, scores, window_days=30) == 30
    await db.commit()
    rows = (await db.execute(select(FlakyScore.project_id, FlakyScore.window_days, func.count()).group_by(
        FlakyScore.project_id, FlakyScore.window_days))).all()
    assert sorted(rows, key=lambda row: row[2]) == [(other, 30, 1), (project_id, 30, 30)]
