"""The nightly flakiness score, computed from a project's stored runs (``score_project``) and kept (``store_scores``).

The combining formula has its own tests. These cover what is read: which rows, of which project, in which
order, and what becomes of a test with too little history.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.models.postgres import FlakyScore, PerfBaseline
from app.models.postgres import TestCase as CaseRow
from app.services.flaky_score_service import score_project, store_scores
from tests.integration_world_fakes import add_project, add_run, open_world


@pytest.fixture
async def maker():
    async with open_world() as sessions:
        yield sessions


@pytest.fixture
def now():
    return datetime.now(timezone.utc)


async def play(maker, project, now, results: dict[str, str], *, first_day=20, **run) -> None:
    """One run a day, oldest first. ``results`` maps a test to its results, e.g. ``"PFPS"``; ``-`` is not run."""
    word = {"P": "PASSED", "F": "FAILED", "B": "BROKEN", "S": "SKIPPED"}
    for day in range(max(map(len, results.values()))):
        await add_run(
            maker, project,
            {test: (word[line[day]], None) for test, line in results.items() if line[day:day + 1] in word},
            created_at=now - timedelta(days=first_day - day), **run,
        )


async def scores(maker, project, **options) -> dict:
    async with maker() as db:
        return {row.test_fingerprint: row for row in await score_project(db, project, **options)}


async def test_a_test_that_flips_scores_and_a_steady_one_does_not(maker, now):
    project = await add_project(maker)
    await play(maker, project, now, {"flips": "PFPFP", "broke": "PPPBB", "fine": "PPPPP", "new": "PFPF"})

    found = await scores(maker, project)

    assert found["flips"].components["result_volatility"] == 1.0 and found["flips"].score == 0.45
    assert found["broke"].components["result_volatility"] == 0.25, "breaking once is one change, not flakiness"
    assert (found["fine"].score, found["fine"].confidence, found["fine"].test_name) == (0.0, "low", "test_fine")
    assert (found["new"].score, found["new"].observation_count) == (None, 4), "four results are not enough to judge"


async def test_only_this_projects_runs_of_the_last_thirty_days_count(maker, now):
    ours, theirs = await add_project(maker, "Ours"), await add_project(maker, "Theirs")
    await play(maker, ours, now, {"a": "FFFFF"}, first_day=40)
    await play(maker, ours, now, {"a": "PPPPPP"}, first_day=29)
    await play(maker, theirs, now, {"a": "FPFPFP"})

    mine = (await scores(maker, ours))["a"]

    assert (mine.observation_count, mine.score) == (6, 0.0)
    assert (await scores(maker, theirs))["a"].score == 0.45
    assert (await scores(maker, ours, window_days=60))["a"].observation_count == 11


async def test_a_test_that_fails_in_one_environment_only_shows_it(maker, now):
    project = await add_project(maker)
    await play(maker, project, now, {"arm": "FFF", "both": "FPP"}, environment="arm64")
    await play(maker, project, now, {"arm": "PPP", "both": "FPP"}, first_day=10, environment="x86")

    found = await scores(maker, project)

    assert found["arm"].components["environment_instability"] == 1.0
    assert found["both"].components["environment_instability"] == 0.0


async def test_runs_that_never_named_an_environment_are_not_one_environment(maker, now):
    project = await add_project(maker)
    await play(maker, project, now, {"a": "FFF"}, environment="arm64")
    await play(maker, project, now, {"a": "PPP"}, first_day=10)

    assert (await scores(maker, project))["a"].components["environment_instability"] == 0.0


async def test_retries_and_the_projects_own_run_times_add_to_the_score(maker, now):
    ours, theirs = await add_project(maker, "Ours"), await add_project(maker, "Theirs")
    await play(maker, ours, now, {"a": "PPPPP", "b": "PPPPP"})
    async with maker() as db:
        await db.execute(update(CaseRow).where(CaseRow.test_fingerprint == "a").values(retry_count=1))
        db.add_all([
            PerfBaseline(project_id=ours, test_fingerprint="a", mean_ms=200.0, stddev_ms=100.0),
            PerfBaseline(project_id=theirs, test_fingerprint="b", mean_ms=10.0, stddev_ms=500.0),
        ])
        await db.commit()

    found = await scores(maker, ours)

    assert found["a"].components == {
        "result_volatility": 0.0, "retry_rate": 1.0, "environment_instability": 0.0, "duration_variance": 0.5,
    }
    assert found["a"].score == 0.3
    assert found["b"].score == 0.0, "another project's timings were used"


async def test_when_the_history_is_too_long_the_recent_part_is_scored(maker, now):
    project = await add_project(maker)
    await play(maker, project, now, {"a": "FPFPFPPPPPP"})

    assert (await scores(maker, project, max_rows=6))["a"].components["result_volatility"] == 0.0
    whole = (await scores(maker, project, max_rows=11))["a"]
    assert (whole.observation_count, whole.components["result_volatility"]) == (11, 0.5)


async def test_a_project_with_no_recent_runs_has_no_scores(maker):
    assert await scores(maker, await add_project(maker)) == {}


async def test_every_test_of_a_big_project_is_scored(maker, now):
    """Only the first 500 were, without a word about the others."""
    project = await add_project(maker)
    tests = {f"t{n}": ("PASSED", None) for n in range(501)}
    for day in range(5):
        await add_run(maker, project, tests, created_at=now - timedelta(days=5 - day))

    assert len(await scores(maker, project)) == 501


async def test_a_skipped_run_is_no_evidence(maker, now):
    """Read as a pass, it made a test that fails every time it runs look flaky."""
    project = await add_project(maker)
    await play(maker, project, now, {"a": "FSFSFSFSF"})

    assert (await scores(maker, project))["a"].components["result_volatility"] == 0.0


# -- What is kept of it -----------------------------------------------------------


async def night(maker, project, **options) -> dict[str, FlakyScore]:
    """The nightly job for one project; returns the scores that are stored after it."""
    async with maker() as db:
        await store_scores(db, project, await score_project(db, project, **options))
        await db.commit()
        stored = await db.execute(select(FlakyScore).where(FlakyScore.project_id == project))
        return {row.test_fingerprint: row for row in stored.scalars()}


async def test_the_next_night_replaces_a_score_and_keeps_one_row_for_each_test(maker, now):
    ours, theirs = await add_project(maker, "Ours"), await add_project(maker, "Theirs")
    for project in (theirs, ours):
        await play(maker, project, now, {"a": "PFPFP", "b": "PPPPP", "new": "PFPF"}, first_day=20)
        first = await night(maker, project)
    assert {name: row.score for name, row in first.items()} == {"a": 0.45, "b": 0.0}, "four results are no score"
    assert first["a"].test_name == "test_a"

    await play(maker, ours, now, {"a": "PPPPP"}, first_day=10)
    second = await night(maker, ours)

    assert (second["a"].id, second["a"].observation_count) == (first["a"].id, 10) and second["a"].score < 0.45
    assert (await night(maker, theirs))["a"].score == 0.45, "another project's score of the same test was replaced"


async def test_a_score_says_when_it_was_last_computed(maker, now):
    """The page says 'over the last 30 days, scored <that day>'."""
    project, long_ago = await add_project(maker), now - timedelta(days=90)
    await play(maker, project, now, {"a": "PFPFP"})
    await night(maker, project)
    async with maker() as db:
        await db.execute(update(FlakyScore).values(computed_at=long_ago))
        await db.commit()

    assert (await night(maker, project))["a"].computed_at > long_ago


async def test_a_test_that_did_not_run_in_the_window_has_no_score_any_more(maker, now):
    """A renamed or removed test stayed in the flaky lists for ever."""
    project = await add_project(maker)
    await play(maker, project, now, {"gone": "PFPFP"}, first_day=45)
    assert list(await night(maker, project, window_days=60)) == ["gone"]

    assert await night(maker, project) == {}


async def test_a_cut_window_takes_no_score_away_from_the_tests_it_left_out(maker, now):
    """Then only the newest rows were read. A score nobody renewed for a whole window goes all the same."""
    project = await add_project(maker)
    await play(maker, project, now, {"early": "PFPFP"}, first_day=20)
    await play(maker, project, now, {"late": "PPPPP"}, first_day=10)
    assert set(await night(maker, project)) == {"early", "late"}

    assert set(await night(maker, project, max_rows=5)) == {"early", "late"}

    async with maker() as db:
        await db.execute(update(FlakyScore).where(FlakyScore.test_fingerprint == "early").values(
            computed_at=now - timedelta(days=31)))
        await db.commit()
    assert set(await night(maker, project, max_rows=5)) == {"late"}


async def test_storing_the_scores_of_some_tests_says_nothing_about_the_others(maker, now):
    project = await add_project(maker)
    await play(maker, project, now, {"a": "PFPFP", "b": "PPPPP"})
    await night(maker, project)
    async with maker() as db:
        some = [score for score in await score_project(db, project) if score.test_fingerprint == "a"]
        assert await store_scores(db, project, some) == 1
        await db.commit()
        assert set((await db.execute(select(FlakyScore.test_fingerprint))).scalars()) == {"a", "b"}
