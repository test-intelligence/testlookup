"""AnomalyDetectionAgent's own SQL and classification rules, run against real tables.

The pool-boundary regression test replaces every query helper with a fake, so the
baseline selection, the new / reopened / persistent failure diff, the MAD-based
duration spike check, the batched flaky scan and the summary were never executed.
Here they run unmodified against an in-memory SQLite database built from the real
ORM models (``Project``, ``TestRun``, ``TestCase``, ``TestCaseHistory``). Only the
true externals are stubbed: the LLM, the pipeline-event emitter and the stage
progress / broadcast writers.

Two test-harness shims, neither of which touches a query:

* ``TestRun`` carries JSONB columns, which SQLite cannot render: JSONB is created
  as JSON (as in test_a_project_can_stay_out_of_model_training.py).
* The agent compares UUID columns with ``str`` ids (``str(row.id)``). asyncpg
  accepts a str for a uuid parameter; SQLAlchemy's non-native ``Uuid`` bind
  processor on SQLite calls ``.hex`` on it. ``_str_uuid_binds`` coerces a str to
  ``uuid.UUID`` first, which is what asyncpg does.

Fingerprints are deliberately shared between projects (production fingerprints
are hash(test_name + class_name), not project-qualified), so every project-scope
assertion is a real leak check.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateTable
from sqlalchemy.sql import sqltypes

from app.agents import anomaly_agent, base
from app.agents.anomaly_agent import AnomalyDetectionAgent
from app.models.postgres import Project, TestCase, TestCaseHistory, TestRun


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type, _compiler, **_kw):
    return "JSON"


NOW = datetime.now(timezone.utc).replace(microsecond=0)
PIPELINE = "11111111-1111-4111-8111-111111111111"

# The defaults in app/core/config.py, pinned so an env override cannot move the
# fixtures to the wrong side of a threshold. Units are in the names.
DEFAULTS = {
    "ANOMALY_REGRESSION_THRESHOLD": 10.0,  # percentage points of pass rate
    "ANOMALY_MIN_HISTORY_RUNS": 3,  # prior runs (also min flaky history)
    "ANOMALY_FLAKY_WINDOW_RUNS": 10,  # latest history rows per fingerprint
    "ANOMALY_FLAKY_LOOKBACK_DAYS": 30,
    "ANOMALY_PERF_HISTORY_DAYS": 30,
    "ANOMALY_MIN_PERF_SAMPLES": 5,
    "ANOMALY_PERF_SPIKE_MULTIPLIER": 2.0,  # current_ms must exceed 2.0 x median_ms
    "ANOMALY_PERF_MIN_ABSOLUTE_DELTA_MS": 1000,  # milliseconds
    "ANOMALY_SUMMARY_MAX_ITEMS": 8,
}


@pytest.fixture(autouse=True)
def _pinned_settings(monkeypatch):
    for name, value in DEFAULTS.items():
        monkeypatch.setattr(anomaly_agent.settings, name, value)


@pytest.fixture(autouse=True)
def _str_uuid_binds(monkeypatch):
    original = sqltypes.Uuid.bind_processor

    def bind_processor(self, dialect):
        process = original(self, dialect)
        if process is None or not self.as_uuid:
            return process

        def coerce(value):
            if isinstance(value, str):
                value = uuid.UUID(value)
            return process(value)

        return coerce

    monkeypatch.setattr(sqltypes.Uuid, "bind_processor", bind_processor)


@pytest.fixture
async def sessions():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        # Tables only: one TestCase index uses NULLS LAST, which SQLite refuses.
        for model in (Project, TestRun, TestCase, TestCaseHistory):
            await conn.execute(CreateTable(model.__table__))
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


class World:
    """Seeds real ORM rows. Every row carries its own time (no server defaults)."""

    def __init__(self, db):
        self.db = db
        self._build = 0

    async def project(self, slug: str) -> uuid.UUID:
        pid = uuid.uuid4()
        self.db.add(Project(id=pid, name=slug, slug=slug, is_active=True))
        await self.db.flush()
        return pid

    async def run(
        self, project_id, at: datetime, *, pass_rate=None, branch=None, suite="Orders", status="PASSED"
    ) -> uuid.UUID:
        self._build += 1
        rid = uuid.uuid4()
        self.db.add(
            TestRun(
                id=rid,
                project_id=project_id,
                build_number=str(self._build),
                branch=branch,
                primary_suite_name=suite,
                status=status,
                pass_rate=pass_rate,
                created_at=at,
                updated_at=at,
            )
        )
        await self.db.flush()
        return rid

    async def case(
        self,
        run_id,
        at: datetime,
        fingerprint: str,
        status: str,
        *,
        duration_ms=None,
        history: bool = True,
    ) -> uuid.UUID:
        """A TestCase plus (by default) its TestCaseHistory row, as ingestion writes them."""
        cid = uuid.uuid4()
        self.db.add(
            TestCase(
                id=cid,
                test_run_id=run_id,
                test_fingerprint=fingerprint,
                test_name=f"name::{fingerprint}",
                status=status,
                duration_ms=duration_ms,
                created_at=at,
            )
        )
        await self.db.flush()
        if not history:
            return cid
        self.db.add(
            TestCaseHistory(
                id=uuid.uuid4(),
                test_case_id=cid,
                test_run_id=run_id,
                test_fingerprint=fingerprint,
                status=status,
                duration_ms=duration_ms,
                created_at=at,
            )
        )
        await self.db.flush()
        return cid

    async def series(
        self,
        project_id,
        rows: dict[str, list],
        *,
        newest: datetime,
        step=timedelta(hours=1),
    ):
        """One run per column, oldest first, the last column at ``newest``.

        ``rows`` maps fingerprint -> [status | (status, ms)]; shorter lists are
        right-aligned so every list ends in the newest run. Returns the run ids.
        """
        width = max(len(v) for v in rows.values())
        run_ids = []
        for i in range(width):
            at = newest - step * (width - 1 - i)
            rid = await self.run(project_id, at)
            run_ids.append(rid)
            for fp, cells in rows.items():
                offset = width - len(cells)
                if i < offset:
                    continue
                cell = cells[i - offset]
                status, ms = cell if isinstance(cell, tuple) else (cell, None)
                await self.case(rid, at, fp, status, duration_ms=ms)
        return run_ids


@pytest.fixture
async def world(sessions):
    async with sessions() as db:
        yield World(db)
        await db.commit()


def _agent(monkeypatch, sessions=None) -> AnomalyDetectionAgent:
    agent = AnomalyDetectionAgent()
    for method in ("mark_stage_running", "mark_stage_done", "broadcast_progress"):
        monkeypatch.setattr(agent, method, AsyncMock())
    monkeypatch.setattr(base, "emit_event", AsyncMock())
    if sessions is not None:
        monkeypatch.setattr(anomaly_agent, "AsyncSessionLocal", sessions)
    return agent


# ── _get_baseline_pass_rate ──────────────────────────────────────────────────


async def test_baseline_is_the_median_of_the_latest_prior_runs_of_this_project_only(
    world, monkeypatch
):
    p, other = await world.project("p"), await world.project("other")
    oldest = await world.run(
        p, NOW - timedelta(hours=10), pass_rate=10.0
    )  # beyond the 3-run limit
    r1 = await world.run(p, NOW - timedelta(hours=6), pass_rate=90.0)
    await world.run(
        p, NOW - timedelta(hours=5), pass_rate=None
    )  # no pass rate: never a baseline
    r2 = await world.run(p, NOW - timedelta(hours=4), pass_rate=60.0)
    r3 = await world.run(p, NOW - timedelta(hours=3), pass_rate=80.0)
    await world.run(
        other, NOW - timedelta(hours=2), pass_rate=0.0
    )  # another tenant, newer
    current = await world.run(p, NOW - timedelta(hours=1), pass_rate=50.0)
    await world.run(p, NOW, pass_rate=0.0)  # ingested AFTER the current run

    median, ids, most_recent = await _agent(monkeypatch)._get_baseline_pass_rate(
        world.db, str(p), str(current)
    )

    assert ids == [
        str(r3),
        str(r2),
        str(r1),
    ]  # newest prior first, current/future/other/oldest excluded
    assert most_recent == str(r3)
    assert median == 80.0
    assert str(oldest) not in ids


async def test_baseline_needs_min_history_runs(world, monkeypatch):
    p = await world.project("p")
    await world.run(p, NOW - timedelta(hours=3), pass_rate=90.0)
    await world.run(p, NOW - timedelta(hours=2), pass_rate=90.0)
    current = await world.run(p, NOW - timedelta(hours=1), pass_rate=10.0)

    assert await _agent(monkeypatch)._get_baseline_pass_rate(
        world.db, str(p), str(current)
    ) == (None, [], None)


async def test_baseline_prefers_the_branch_and_falls_back_within_the_suite(
    world, monkeypatch
):
    p = await world.project("p")
    feat = [
        await world.run(p, NOW - timedelta(hours=h), pass_rate=rate, branch="feature")
        for h, rate in ((9, 40.0), (8, 50.0), (7, 60.0))
    ]
    main = [
        await world.run(p, NOW - timedelta(hours=h), pass_rate=100.0, branch="main")
        for h in (6, 5, 4)
    ]
    for h in (3, 2):
        await world.run(p, NOW - timedelta(hours=h), pass_rate=10.0, branch="feature", suite="Payments")
    await world.run(p, NOW - timedelta(minutes=80), pass_rate=10.0, branch="feature", status="IN_PROGRESS")
    current = await world.run(p, NOW - timedelta(hours=1), branch="feature")
    agent = _agent(monkeypatch)

    median, ids, _ = await agent._get_baseline_pass_rate(
        world.db, str(p), str(current), "feature"
    )
    assert (median, ids) == (50.0, [str(r) for r in reversed(feat)])

    # A missing branch can fall back to other branches of this suite only.
    scope = {"baseline_type": "branch=hotfix"}
    median, ids, _ = await agent._get_baseline_pass_rate(
        world.db, str(p), str(current), "hotfix", scope
    )
    assert scope["baseline_type"] == "suite"
    assert (median, ids) == (100.0, [str(r) for r in reversed(main)])


@pytest.mark.parametrize("suite", [None, "  ", "Billing"])
async def test_missing_or_new_suite_has_no_baseline(world, monkeypatch, suite):
    p = await world.project("p")
    for hours in (6, 5, 4):
        await world.run(p, NOW - timedelta(hours=hours), pass_rate=100.0)
        await world.run(p, NOW - timedelta(minutes=hours), pass_rate=100.0, suite=None)
    current = await world.run(p, NOW, suite=suite)
    assert await _agent(monkeypatch)._get_baseline_pass_rate(
        world.db, str(p), str(current)
    ) == (None, [], None)


# ── _classify_failure_diff ───────────────────────────────────────────────────


async def _diff_world(world):
    """older (t-3h) -> previous (t-2h) -> current (t-1h) in project p. A fourth
    run of the same project, on another branch, sits between older and previous
    with every fingerprint's status flipped: the caller names the older run, so
    if the diff looked up "the latest run before previous" itself it would pick
    that run and swap the new and reopened buckets."""
    p = await world.project("p")
    t_old, t_prev, t_cur = (NOW - timedelta(hours=h) for h in (3, 2, 1))
    t_leak = NOW - timedelta(hours=2, minutes=30)
    older = await world.run(p, t_old, pass_rate=90.0, branch="main")
    leak = await world.run(p, t_leak, pass_rate=100.0, branch="feature")
    prev = await world.run(p, t_prev, pass_rate=80.0, branch="main")
    cur = await world.run(p, t_cur, pass_rate=50.0, branch="main")

    plan = {  #                     older       previous    current
        "new_after_pass": ("PASSED", "PASSED", "FAILED"),
        "new_after_pass_absent_before": (None, "PASSED", "FAILED"),
        "new_after_pass_skipped_before": ("SKIPPED", "PASSED", "FAILED"),
        "new_absent": (None, None, "FAILED"),
        "new_after_skip": ("FAILED", "SKIPPED", "BROKEN"),
        "persistent": ("FAILED", "FAILED", "FAILED"),
        "persistent_broken": (None, "BROKEN", "FAILED"),
        "persistent_since_last_run": ("PASSED", "FAILED", "BROKEN"),
        "reopened": ("FAILED", "PASSED", "BROKEN"),
        "reopened_after_broken": ("BROKEN", "PASSED", "FAILED"),
        "green": ("FAILED", "PASSED", "PASSED"),
    }
    flipped = {"PASSED": "FAILED", "FAILED": "PASSED", "BROKEN": "PASSED"}
    current_ids = {}
    for fp, (s_old, s_prev, s_cur) in plan.items():
        if s_old:
            await world.case(older, t_old, fp, s_old)
            await world.case(leak, t_leak, fp, flipped.get(s_old, s_old))
        if s_prev:
            await world.case(prev, t_prev, fp, s_prev)
        current_ids[fp] = str(await world.case(cur, t_cur, fp, s_cur))
    return SimpleNamespace(project=p, older=older, prev=prev, cur=cur, ids=current_ids)


async def test_failure_diff_classifies_new_reopened_persistent_with_current_run_ids(
    world, monkeypatch
):
    w = await _diff_world(world)

    diff = await _agent(monkeypatch)._classify_failure_diff(
        world.db, str(w.cur), str(w.prev), str(w.older)
    )

    def names(bucket):
        return {e["test_fingerprint"] for e in diff[bucket]}

    assert names("new") == {
        "new_after_pass",
        "new_after_pass_absent_before",
        "new_after_pass_skipped_before",
        "new_absent",
        "new_after_skip",
    }
    # Failing in the previous run is persistent, whatever happened before it.
    assert names("persistent") == {
        "persistent",
        "persistent_broken",
        "persistent_since_last_run",
    }
    # Reopened is fail -> pass -> fail: it passed last run and failed again.
    assert names("reopened") == {"reopened", "reopened_after_broken"}
    for entry in diff["reopened"]:
        assert entry["prev_status"] == "PASSED"
    # A test that passes now is never a finding, whatever its past.
    assert "green" not in names("new") | names("persistent") | names("reopened")
    # The ids are the CURRENT run's TestCase ids (v1 returned the previous run's).
    for bucket in diff.values():
        for entry in bucket:
            assert entry["current_test_case_id"] == w.ids[entry["test_fingerprint"]]
    prev_status = {
        e["test_fingerprint"]: e["prev_status"] for b in diff.values() for e in b
    }
    assert prev_status["new_absent"] is None
    assert prev_status["new_after_skip"] == "SKIPPED"
    assert prev_status["persistent_broken"] == "BROKEN"


async def test_failure_diff_without_an_older_run_never_reopens(world, monkeypatch):
    p = await world.project("p")
    # A run that failed "b" exists, but the caller names no older run: the diff
    # must not go looking for one.
    earlier = await world.run(p, NOW - timedelta(hours=3))
    prev = await world.run(p, NOW - timedelta(hours=2))
    cur = await world.run(p, NOW - timedelta(hours=1))
    await world.case(earlier, NOW - timedelta(hours=3), "b", "FAILED")
    await world.case(prev, NOW - timedelta(hours=2), "a", "FAILED")
    await world.case(prev, NOW - timedelta(hours=2), "b", "PASSED")
    await world.case(cur, NOW - timedelta(hours=1), "a", "FAILED")
    await world.case(cur, NOW - timedelta(hours=1), "b", "FAILED")

    diff = await _agent(monkeypatch)._classify_failure_diff(
        world.db, str(cur), str(prev)
    )

    assert [e["test_fingerprint"] for e in diff["persistent"]] == ["a"]
    assert [e["test_fingerprint"] for e in diff["new"]] == ["b"]
    assert diff["reopened"] == []


async def test_failure_diff_of_a_green_run_is_empty(world, monkeypatch):
    p = await world.project("p")
    prev = await world.run(p, NOW - timedelta(hours=2))
    cur = await world.run(p, NOW - timedelta(hours=1))
    await world.case(prev, NOW - timedelta(hours=2), "a", "FAILED")
    await world.case(cur, NOW - timedelta(hours=1), "a", "PASSED")

    assert await _agent(monkeypatch)._classify_failure_diff(
        world.db, str(cur), str(prev)
    ) == {
        "new": [],
        "reopened": [],
        "persistent": [],
    }


# ── _detect_perf_anomalies ───────────────────────────────────────────────────


def _flat(ms: int, n: int = 5):
    return [("PASSED", ms)] * n


async def test_perf_spike_needs_every_threshold_and_project_scoped_recent_history(
    world, monkeypatch
):
    p, other = await world.project("p"), await world.project("other")
    history = {
        # median 1000 ms, MAD 0 -> bound 1003; 3000 ms clears 2x and +1000 ms
        "spike": _flat(1000),
        # median 5000: 9999 ms is under 2.0 x 5000 = 10000 (multiplier rule)
        "under_multiplier": _flat(5000),
        "over_multiplier": _flat(5000),
        # median 200: 1199 ms is +999 ms, under the 1000 ms absolute delta
        "under_abs_delta": _flat(200),
        "over_abs_delta": _flat(200),
        # median 2000, MAD 1000 -> bound 2000 + 3 x 1000 = 5000; 4500 ms clears
        # 2x (4000) and +1000 but stays inside the MAD band
        "inside_mad_band": [("PASSED", ms) for ms in (1000, 3000, 1000, 3000, 2000)],
        # four samples are fewer than ANOMALY_MIN_PERF_SAMPLES
        "too_few_samples": _flat(1000, 4),
    }
    await world.series(
        p, history, newest=NOW - timedelta(days=1), step=timedelta(days=1)
    )
    # Slow history in ANOTHER project for the spiking fingerprint would lift its
    # median above the current run if it leaked in.
    await world.series(other, {"spike": _flat(9000)}, newest=NOW - timedelta(hours=3))
    # Fast history in another project for a test with no history in this one
    # would hand it a baseline if it leaked in.
    await world.series(
        other, {"no_local_history": _flat(10)}, newest=NOW - timedelta(hours=3)
    )
    # Five 100 ms samples older than ANOMALY_PERF_HISTORY_DAYS (30) must not count.
    await world.series(
        p,
        {"stale_history": _flat(100)},
        newest=NOW - timedelta(days=40),
        step=timedelta(days=1),
    )

    # The current run's own rows are written without history here so each
    # fingerprint's baseline is exactly the samples above.
    cur = await world.run(p, NOW)
    current_ms = {
        "spike": 3000,
        "under_multiplier": 9999,
        "over_multiplier": 10001,
        "under_abs_delta": 1199,
        "over_abs_delta": 1201,
        "inside_mad_band": 4500,
        "too_few_samples": 50_000,
        "no_local_history": 50_000,
        "stale_history": 50_000,
    }
    for fp, ms in current_ms.items():
        await world.case(cur, NOW, fp, "PASSED", duration_ms=ms, history=False)
    await world.case(cur, NOW, "no_duration", "PASSED", duration_ms=None, history=False)

    found = await _agent(monkeypatch)._detect_perf_anomalies(world.db, str(cur), str(p))

    (anomaly,) = found
    assert anomaly["type"] == "performance_spike"
    assert set(anomaly["tests"]) == {
        "name::spike",
        "name::over_multiplier",
        "name::over_abs_delta",
    }
    assert anomaly["severity"] == "MEDIUM" and anomaly["sample_size"] == 3
    spike = next(d for d in anomaly["details"] if d["test_name"] == "name::spike")
    assert spike == {
        "test_name": "name::spike",
        "current_ms": 3000.0,
        "median_ms": 1000.0,
        "mad_ms": 0.0,
        "pct_above_median": 200.0,
        "sample_size": 5,
    }


async def test_five_spikes_make_the_perf_anomaly_high(world, monkeypatch):
    p = await world.project("p")
    fps = [f"slow{i}" for i in range(5)]
    await world.series(
        p,
        {fp: _flat(100) for fp in fps},
        newest=NOW - timedelta(days=1),
        step=timedelta(days=1),
    )
    cur = await world.run(p, NOW)
    for fp in fps:
        await world.case(cur, NOW, fp, "PASSED", duration_ms=5000)

    (anomaly,) = await _agent(monkeypatch)._detect_perf_anomalies(
        world.db, str(cur), str(p)
    )
    assert anomaly["severity"] == "HIGH" and anomaly["sample_size"] == 5


async def test_no_perf_anomaly_without_durations_or_spikes(world, monkeypatch):
    p = await world.project("p")
    await world.series(
        p,
        {"steady": _flat(1000)},
        newest=NOW - timedelta(days=1),
        step=timedelta(days=1),
    )
    cur = await world.run(p, NOW)
    agent = _agent(monkeypatch)
    assert (
        await agent._detect_perf_anomalies(world.db, str(cur), str(p)) == []
    )  # no current durations

    await world.case(cur, NOW, "steady", "PASSED", duration_ms=1100)
    assert (
        await agent._detect_perf_anomalies(world.db, str(cur), str(p)) == []
    )  # within baseline


# ── _find_flaky_tests_in_run ─────────────────────────────────────────────────

P, F, B, S = "PASSED", "FAILED", "BROKEN", "SKIPPED"


async def test_flaky_scan_needs_oscillation_inside_the_window_and_the_project(
    world, monkeypatch
):
    p, other = await world.project("p"), await world.project("other")
    # Oldest -> newest. The newest column is the current run, as ingestion writes it.
    history = {
        "quarantine": [P, F, F, P, F, F, P, F],  # 5/8 = 0.625, 5 flips
        "investigate": [P, F, P, F, P, F],  # 3/6 = 0.5 (not > 0.5)
        # the window keeps the 10 newest rows: 2/10 = 0.2; with the three older
        # FAILED rows it would be 5/13 = 0.38 (INVESTIGATE)
        "monitor": [F, F, F] + [P, P, P, P, P, P, P, F, P, F],
        "broken_flaky": [P, B, P, B, P, B],  # BROKEN counts as failing
        "regression": [P, P, P, P, F, F],  # one flip only
        "always_failing": [F, F, F, F, F, F],  # fail rate 1.0
        "skipped_between": [S, F, S, F, S, F],  # fails whenever it runs: a skip is no result
        "fails_two_ways": [P, F, B, F, B, F],  # failed, broken and back: broke once
        # the 10-row window keeps the 10 NEWEST rows: all FAILED. The older
        # alternating rows would make it flaky if the order were ascending.
        "window": [P, F, P, F, P] + [F] * 10,
        "short": [P, F],  # < ANOMALY_MIN_HISTORY_RUNS rows here
        "passes_now": [F, P, F, P, F, P],  # flaky, but passed in this run
        "stale": [F, F, F],  # alternated, but 40 days ago
    }
    current = (await world.series(p, history, newest=NOW - timedelta(hours=1)))[-1]
    # Another project's alternating history for the same fingerprints: it would
    # make "always_failing" flaky and give "short" enough rows if it leaked in.
    await world.series(
        other,
        {"always_failing": [P, F, P, F, P, F], "short": [P, F, P, F, P]},
        newest=NOW - timedelta(minutes=30),
    )
    # Alternation older than ANOMALY_FLAKY_LOOKBACK_DAYS (30) does not count.
    await world.series(
        p, {"stale": [P, F, P, F, P, F]}, newest=NOW - timedelta(days=40)
    )

    found = await _agent(monkeypatch)._find_flaky_tests_in_run(
        world.db, str(current), str(p)
    )
    by_fp = {f["fingerprint"]: f for f in found}

    assert set(by_fp) == {"quarantine", "investigate", "monitor", "broken_flaky"}
    assert by_fp["quarantine"]["recommendation"] == "QUARANTINE"
    assert by_fp["quarantine"]["failure_rate"] == 0.625
    assert by_fp["investigate"]["recommendation"] == "INVESTIGATE"
    assert by_fp["broken_flaky"]["recommendation"] == "INVESTIGATE"
    assert by_fp["monitor"]["recommendation"] == "MONITOR"
    assert by_fp["monitor"]["history_window"] == 10
    assert by_fp["monitor"]["failure_rate"] == 0.2
    assert by_fp["investigate"]["transition_count"] == 5
    assert by_fp["quarantine"]["name"] == "name::quarantine"


async def test_flaky_scan_of_a_run_without_failures_is_empty(world, monkeypatch):
    p = await world.project("p")
    run_id = (await world.series(p, {"x": [P, F, P, F, P]}, newest=NOW))[-1]
    assert (
        await _agent(monkeypatch)._find_flaky_tests_in_run(
            world.db, str(run_id), str(p)
        )
        == []
    )


# ── _generate_summary / _deterministic_summary ───────────────────────────────

ANOMALIES = [
    {
        "type": "new_failures",
        "severity": "HIGH",
        "description": "3 test(s) failed for the first time this run",
    },
    {
        "type": "persistent_failures",
        "severity": "LOW",
        "description": "1 test(s) continued failing",
    },
    {
        "type": "performance_spike",
        "severity": "HIGH",
        "description": "2 test(s) ran significantly slower",
    },
]


def test_deterministic_summary_states_count_severity_pass_rate_and_top_issue():
    text = AnomalyDetectionAgent._deterministic_summary(ANOMALIES, 72.345, 40)
    assert text.startswith("⚠️ 3 anomaly(ies) detected (2 high-severity).")
    assert "Pass rate: 72.3%." in text
    assert text.endswith("Top issue: 3 test(s) failed for the first time this run")


def test_deterministic_summary_of_a_clean_run():
    assert AnomalyDetectionAgent._deterministic_summary([], 100.0, 12) == (
        "✅ No anomalies detected. Pass rate: 100.0% across 12 tests."
    )


async def test_summary_of_a_clean_run_makes_no_llm_call(monkeypatch):
    get_llm = AsyncMock()
    monkeypatch.setattr(anomaly_agent, "get_llm", get_llm)
    text, calls = await AnomalyDetectionAgent()._generate_summary([], 99.0, 7)
    assert (text, calls) == (
        "✅ No anomalies detected. Pass rate: 99.0% across 7 tests.",
        0,
    )
    get_llm.assert_not_awaited()


async def test_summary_prompt_carries_capped_findings_and_returns_the_llm_text(
    monkeypatch,
):
    prompts = []

    class FakeLLM:
        async def ainvoke(self, prompt):
            prompts.append(prompt)
            return SimpleNamespace(content="  Fix the new failures first.  \n")

    monkeypatch.setattr(anomaly_agent, "get_llm", AsyncMock(return_value=FakeLLM()))
    monkeypatch.setattr(anomaly_agent.settings, "ANOMALY_SUMMARY_MAX_ITEMS", 2)

    text, calls = await AnomalyDetectionAgent()._generate_summary(ANOMALIES, 61.24, 80)

    assert (text, calls) == ("Fix the new failures first.", 1)
    (prompt,) = prompts
    assert "Pass rate: 61.2%" in prompt
    assert "Total tests: 80" in prompt
    assert "- [HIGH] 3 test(s) failed for the first time this run" in prompt
    assert "- [LOW] 1 test(s) continued failing" in prompt
    assert "ran significantly slower" not in prompt  # third item is past the cap


async def test_summary_falls_back_to_the_template_when_the_llm_fails(monkeypatch):
    monkeypatch.setattr(
        anomaly_agent, "get_llm", AsyncMock(side_effect=RuntimeError("offline"))
    )
    text, calls = await AnomalyDetectionAgent()._generate_summary(ANOMALIES, 50.0, 10)
    assert calls == 0
    assert text == AnomalyDetectionAgent._deterministic_summary(ANOMALIES, 50.0, 10)


# ── run(): every check against one seeded project ────────────────────────────


async def _pipeline_world(world):
    """Four prior runs at 90% and a current run at 50%, with one test of each
    failure kind, a duration spike and a flaky test, plus a second project with
    overlapping fingerprints, and a run of this project on another branch
    between the two newest main runs with every status flipped (the "run before
    the previous one" must come from the branch baseline, not from it)."""
    p, other = await world.project("p"), await world.project("other")
    times = [NOW - timedelta(hours=h) for h in (5, 4, 3, 2, 1)]
    runs = [
        await world.run(p, t, pass_rate=rate, branch="main")
        for t, rate in zip(times, (90.0, 90.0, 90.0, 90.0, None))
    ]
    statuses = {  # oldest -> current
        "brand_new": [P, P, P, P, F],
        "reopened": [P, P, F, P, F],  # fail -> pass -> fail; flaky too
        "since_last_run": [P, P, P, F, F],  # failing two runs in a row
        "persistent": [F, F, F, F, F],
        "flaky": [F, P, F, P, F],  # reopened as well
        "steady": [P, P, P, P, P],
    }
    # Off-branch, no history rows (so the flaky and duration scans ignore it).
    side_at = NOW - timedelta(hours=2, minutes=30)
    side = await world.run(p, side_at, pass_rate=100.0, branch="feature")
    for fp, cells in statuses.items():
        await world.case(side, side_at, fp, P if cells[2] == F else F, history=False)
    current_ids = {}
    for i, (rid, at) in enumerate(zip(runs, times)):
        for fp, cells in statuses.items():
            ms = 5000 if (fp == "steady" and i == 4) else 1000
            cid = await world.case(rid, at, fp, cells[i], duration_ms=ms)
            if i == 4:
                current_ids[fp] = str(cid)
    # The other project: all green, interleaved in time.
    orun = await world.run(
        other, NOW - timedelta(hours=2, minutes=30), pass_rate=100.0, branch="main"
    )
    for fp in statuses:
        await world.case(
            orun, NOW - timedelta(hours=2, minutes=30), fp, P, duration_ms=1
        )
    await world.db.commit()
    return SimpleNamespace(
        project=p, current=runs[-1], prior=runs[:-1], ids=current_ids
    )


async def test_run_reports_every_finding_from_the_real_queries(
    world, sessions, monkeypatch
):
    w = await _pipeline_world(world)
    agent = _agent(monkeypatch, sessions)

    result = await agent.run(
        {
            "pipeline_run_id": PIPELINE,
            "test_run_id": str(w.current),
            "project_id": str(w.project),
            "pass_rate": 40.0,
            "total_tests": 5,
            "branch": "main",
            "_cost_budget_mode_override": "rules",
        }
    )

    assert result["errors"] == []
    contract = result["agent_contracts"]["anomaly_detection"]
    assert "contract_validation_error" not in contract
    assert contract["decision_reason"] == "regression_signals_detected"
    by_type = {a["type"]: a for a in result["anomalies"]}
    assert set(by_type) == {
        "pass_rate_regression",
        "new_failures",
        "reopened_failures",
        "persistent_failures",
        "performance_spike",
        "flaky_tests",
    }
    regression = by_type["pass_rate_regression"]
    assert regression["value"] == 50.0 and regression["severity"] == "HIGH"
    assert regression["baseline_run_id"] == str(w.prior[-1])
    assert (
        regression["baseline_type"] == "branch=main" and regression["sample_size"] == 3
    )
    assert result["is_regression"] is True
    # Only a test that was green in both earlier runs is a new failure; "flaky"
    # and "reopened" failed two runs ago, so they are reopened, not new.
    assert result["regression_tests"] == [w.ids["brand_new"]]
    assert set(by_type["reopened_failures"]["test_ids"]) == {
        w.ids["reopened"],
        w.ids["flaky"],
    }
    assert set(by_type["persistent_failures"]["test_ids"]) == {
        w.ids["persistent"],
        w.ids["since_last_run"],
    }
    assert by_type["performance_spike"]["tests"] == ["name::steady"]
    assert set(by_type["flaky_tests"]["test_ids"]) == {w.ids["reopened"], w.ids["flaky"]}
    summary = result["anomaly_summary"]
    assert summary.startswith("⚠️ 6 anomaly(ies) detected (2 high-severity).")
    assert "Pass rate: 40.0%." in summary
    assert "50.0 percentage points below the 90.0% median of 3 prior runs of this suite" in summary

    decisions = agent._stage_decisions[PIPELINE]
    assert [d["decision_point"] for d in decisions] == ["pass_rate_regression"]
    assert decisions[0]["chosen"] == "regression"
    done = agent.mark_stage_done.await_args.kwargs
    assert done["result_data"] == {
        "anomaly_count": 6,
        "is_regression": True,
        "new_failure_count": 1,
    }
    assert done["llm_calls_count"] == 0


async def test_run_with_a_small_drop_and_llm_summary(world, sessions, monkeypatch):
    w = await _pipeline_world(world)
    agent = _agent(monkeypatch, sessions)

    class FakeLLM:
        async def ainvoke(self, prompt):
            return SimpleNamespace(content="narrative")

    monkeypatch.setattr(anomaly_agent, "get_llm", AsyncMock(return_value=FakeLLM()))
    result = await agent.run(
        {
            "pipeline_run_id": PIPELINE,
            "test_run_id": str(w.current),
            "project_id": str(w.project),
            "pass_rate": 85.0,
            "total_tests": 5,
            "test_run_data": {"branch": "main"},
        }
    )

    assert result["is_regression"] is False
    assert "pass_rate_regression" not in {a["type"] for a in result["anomalies"]}
    assert result["anomaly_summary"] == "narrative"
    assert agent._stage_decisions[PIPELINE][0]["chosen"] == "within_tolerance"
    assert agent.mark_stage_done.await_args.kwargs["llm_calls_count"] == 1


async def test_run_without_history_says_no_baseline(world, sessions, monkeypatch):
    p = await world.project("p")
    cur = await world.run(p, NOW)
    await world.case(cur, NOW, "a", F)
    await world.db.commit()
    agent = _agent(monkeypatch, sessions)

    result = await agent.run(
        {
            "pipeline_run_id": PIPELINE,
            "test_run_id": str(cur),
            "project_id": str(p),
            "pass_rate": 0.0,
            "total_tests": 1,
            "_cost_budget_mode_override": "ml",
        }
    )

    assert result["anomalies"] == [] and result["is_regression"] is False
    assert (
        result["anomaly_summary"]
        == "✅ No anomalies detected. Pass rate: 0.0% across 1 tests."
    )
    (decision,) = agent._stage_decisions[PIPELINE]
    assert (decision["decision_point"], decision["chosen"]) == (
        "baseline_availability",
        "no_baseline",
    )
    assert "this project" in decision["rationale"]


async def test_run_reports_a_database_failure_as_an_error_not_a_clean_run(monkeypatch):
    def broken_session():
        raise RuntimeError("database is down")

    agent = _agent(monkeypatch, broken_session)
    result = await agent.run(
        {
            "pipeline_run_id": PIPELINE,
            "test_run_id": str(uuid.uuid4()),
            "project_id": str(uuid.uuid4()),
        }
    )

    assert result["errors"] == ["Anomaly agent error: database is down"]
    assert result["anomalies"] == [] and result["anomaly_summary"] is None
    assert agent._stage_decisions[PIPELINE][-1]["chosen"] == "failed"
    assert (
        agent.mark_stage_done.await_args.kwargs["error_category"]
        == "anomaly_agent_exception"
    )


async def test_reopened_failures_description_matches_the_tests_it_lists(
    world, sessions, monkeypatch
):
    """The anomaly says its tests "passed last run but failed again". Until
    2026-12 it listed tests that had FAILED last run (and passed the run
    before), and a real fail -> pass -> fail test was reported as a first-time
    failure."""
    w = await _pipeline_world(world)
    agent = _agent(monkeypatch, sessions)
    result = await agent.run(
        {
            "pipeline_run_id": PIPELINE,
            "test_run_id": str(w.current),
            "project_id": str(w.project),
            "pass_rate": 40.0,
            "total_tests": 5,
            "branch": "main",
            "_cost_budget_mode_override": "rules",
        }
    )
    reopened = next(a for a in result["anomalies"] if a["type"] == "reopened_failures")
    assert "passed last run" in reopened["description"]

    async def statuses_in(run_id):
        async with sessions() as db:
            rows = await db.execute(
                TestCase.__table__.select().where(TestCase.test_run_id == run_id)
            )
            return {row.test_fingerprint: row.status for row in rows.all()}

    last_run, run_before = await statuses_in(w.prior[-1]), await statuses_in(w.prior[-2])
    assert reopened["test_names"], "the fixture has two fail -> pass -> fail tests"
    for name in reopened["test_names"]:
        fp = name.removeprefix("name::")
        assert last_run[fp] == "PASSED", f"{name} is listed as 'passed last run' but was {last_run[fp]}"
        assert run_before[fp] in ("FAILED", "BROKEN"), f"{name} was {run_before[fp]} two runs ago"
