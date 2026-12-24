"""RegressionWatchman's baseline history: which runs count as a baseline, and what a cluster is compared to.

Drives ``_fetch_cluster_history`` and ``_classify`` on real runs and cases (in-memory SQLite). Fingerprints are
shared between projects, so every scope assertion is a real leak check. Pass rates are 0-100.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.agents import regression_watchman as module
from app.agents.regression_watchman import RegressionWatchman
from app.core.config import settings
from app.models.postgres import TestCase, TestRun
from tests.agents.agent_sqlite import accept_str_uuids, sqlite_sessions

T0 = datetime(2026, 5, 1, tzinfo=timezone.utc)
P, Q, RUN = uuid.UUID(int=1 << 99), uuid.UUID(int=2 << 99), uuid.UUID(int=3 << 99)


class World:
    def __init__(self, sessions):
        self.sessions = sessions

    async def add_run(self, day, *failed, project=P, branch="main", pass_rate=95.0, run_id=None, status="FAILED"):
        run_id = run_id or uuid.uuid4()
        ids = []
        async with self.sessions() as db:
            db.add(TestRun(id=run_id, project_id=project, build_number=str(day), branch=branch, pass_rate=pass_rate,
                           created_at=T0 + timedelta(days=day)))
            for fingerprint in failed:
                case_id = uuid.uuid4()
                db.add(TestCase(id=case_id, test_run_id=run_id, test_name="t", status=status,
                                test_fingerprint=fingerprint))
                ids.append(str(case_id))
            await db.commit()
        return ids

    async def current(self, *failed, **kw):
        ids = await self.add_run(100, *failed, run_id=RUN, **kw)
        return [{"cluster_id": "cl_001", "member_test_ids": ids}]

    async def history(self, clusters, branch="main"):
        return await RegressionWatchman()._fetch_cluster_history(str(RUN), str(P), clusters, branch)


@pytest.fixture
async def world(monkeypatch):
    accept_str_uuids(monkeypatch)
    monkeypatch.setattr(settings, "RELEASE_PASS_RATE_THRESHOLD", 90.0)
    async with sqlite_sessions(TestCase, TestRun) as sessions:
        monkeypatch.setattr(module, "AsyncSessionLocal", sessions)
        yield World(sessions)


NEVER = {"seen_in_baseline": False, "recent_occurrences": 0}


async def test_a_failure_also_in_a_good_earlier_run_is_seen(world):
    await world.add_run(1, "fp-a", "fp-b")
    assert await world.history(await world.current("fp-a")) == {"cl_001": {
        "seen_in_baseline": True, "recent_occurrences": 1, "baseline_run_count": 1, "cluster_fingerprints": 1}}


@pytest.mark.parametrize("other", [
    {"project": Q}, {"day": 101}, {"pass_rate": 76.4}, {"pass_rate": None},
], ids=["another project", "a later run", "below 85% of the threshold", "no pass rate"])
async def test_a_run_that_is_not_a_baseline_is_not_compared(world, other):
    await world.add_run(other.pop("day", 1), "fp-a", **other)
    assert await world.history(await world.current("fp-a")) == {"cl_001": {**NEVER, "baseline_run_count": 0}}


async def test_the_pass_rate_floor_is_inclusive(world):
    await world.add_run(1, "fp-a", pass_rate=76.5)  # exactly 90 x 0.85
    assert (await world.history(await world.current("fp-a")))["cl_001"]["baseline_run_count"] == 1


async def test_a_test_that_passed_in_the_baseline_was_not_failing_there(world):
    await world.add_run(1, "fp-a", status="PASSED")
    assert (await world.history(await world.current("fp-a")))["cl_001"] == {
        **NEVER, "baseline_run_count": 1, "cluster_fingerprints": 1}


async def test_the_same_branch_wins_and_other_branches_are_only_a_fallback(world):
    clusters = await world.current("fp-a")
    await world.add_run(1, "fp-a", branch="release")
    assert (await world.history(clusters))["cl_001"]["seen_in_baseline"] is True, "no run on main: use any branch"
    await world.add_run(2, branch="main")
    assert (await world.history(clusters))["cl_001"]["seen_in_baseline"] is False
    assert (await world.history(clusters, branch=None))["cl_001"]["baseline_run_count"] == 2


async def test_only_the_ten_newest_baselines_count(world):
    await world.add_run(1, "fp-a")
    for day in range(2, 12):
        await world.add_run(day)
    assert (await world.history(await world.current("fp-a")))["cl_001"] == {
        **NEVER, "baseline_run_count": 10, "cluster_fingerprints": 1}


async def test_a_cluster_without_members_or_with_unknown_members_has_no_history(world):
    await world.add_run(1, "fp-a")
    await world.current("fp-a")
    out = await world.history([{"id": "empty"}, {"cluster_id": "gone", "member_test_ids": [str(uuid.uuid4())]}])
    assert out == {"empty": {**NEVER, "baseline_run_count": 1}, "gone": {**NEVER, "baseline_run_count": 1}}


async def test_an_unseen_failure_with_enough_history_is_a_new_regression(world, monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    for day in (1, 2, 3):
        await world.add_run(day)
    out = await RegressionWatchman()._classify({
        "test_run_id": str(RUN), "project_id": str(P), "failure_clusters": await world.current("fp-a")})
    assert (out["cl_001"]["classification"], out["cl_001"]["reason_code"]) == ("new_regression", "NOT_IN_BASELINE")


async def test_occurrences_are_runs_not_tests(world):
    await world.add_run(1, "fp-a", "fp-b")
    clusters = await world.current("fp-a", "fp-b")
    assert (await world.history(clusters))["cl_001"]["recent_occurrences"] == 1, "two tests failed once, together"
    await world.add_run(2, "fp-b")
    assert (await world.history(clusters))["cl_001"]["recent_occurrences"] == 2


async def test_a_flaky_test_that_failed_in_three_baselines_is_known_flaky(world, monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    for day in (1, 2, 3):
        await world.add_run(day, "fp-a")
    clusters = await world.current("fp-a")
    [member] = clusters[0]["member_test_ids"]
    out = await RegressionWatchman()._classify({
        "test_run_id": str(RUN), "project_id": str(P), "failure_clusters": clusters,
        "analyses": {member: {"is_flaky": True, "failure_category": "FLAKY"}}})
    assert out["cl_001"]["classification"] == "known_flaky_recurrence"
    assert "3 prior occurrences" in out["cl_001"]["evidence"]
