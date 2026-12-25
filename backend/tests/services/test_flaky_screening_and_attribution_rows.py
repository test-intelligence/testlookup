"""Flaky screening, detection latency, failure attribution and systemic clusters, over real rows.

All four key on ``test_fingerprint``, which is unique only inside a project, so
each block seeds the same fingerprint in a second project. SQL runs on in-memory
SQLite; run times are relative to the call because the windows end "now".
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import JSON, Column, DateTime, MetaData, Table, UniqueConstraint, event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.postgres import (
    FailureAttribution,
    FlakyClassifierCalibration,
    FlakyDetectionState,
    FlakyScore,
    RunCommitRange,
    SystemicFlakeCluster,
    SystemicFlakeClusterMember,
)
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.services import commit_attribution_service
from app.services import failure_attribution_service as attribution
from app.services import flaky_detection_timing_service as timing
from app.services import flaky_screening_service as screening
from app.services.failure_attribution_service import AttributionVerdict
from app.services.systemic_cluster_service import cluster_project

MODELS = (
    RunRow, CaseRow, RunCommitRange, FlakyDetectionState, FlakyScore, SystemicFlakeCluster,
    SystemicFlakeClusterMember, FlakyClassifierCalibration, FailureAttribution,
)


def _portable(table: Table) -> Table:
    """The table without its PostgreSQL-only checks and defaults; unique constraints stay."""
    columns = [
        Column(
            c.name, JSON() if isinstance(c.type, JSON) else c.type,
            primary_key=c.primary_key, nullable=c.nullable,
            server_default=func.now() if c.server_default is not None and isinstance(c.type, DateTime) else None,
        )
        for c in table.columns
    ]
    uniques = [
        UniqueConstraint(*[c.name for c in k.columns])
        for k in table.constraints if isinstance(k, UniqueConstraint)
    ]
    return Table(table.name, MetaData(), *columns, *uniques)


@pytest.fixture
async def factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )

    # SAVEPOINTs only nest inside a real transaction when the driver does not
    # manage BEGIN itself (SQLAlchemy's documented pysqlite recipe).
    @event.listens_for(engine.sync_engine, "connect")
    def _no_driver_begin(connection, _record):
        connection.isolation_level = None

    @event.listens_for(engine.sync_engine, "begin")
    def _begin(connection):
        connection.exec_driver_sql("BEGIN")

    async with engine.begin() as conn:
        for model in MODELS:
            await conn.run_sync(_portable(model.__table__).create)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def db(factory):
    async with factory() as session:
        yield session


def _ago(**kw) -> datetime:
    return datetime.now(timezone.utc) - timedelta(**kw)


async def _run(db, project_id, at) -> uuid.UUID:
    rid = uuid.uuid4()
    db.add(RunRow(id=rid, project_id=project_id, build_number="1", created_at=at))
    await db.flush()
    return rid


async def _case(db, run_id, fingerprint, status="PASSED", **kw) -> CaseRow:
    row = CaseRow(id=uuid.uuid4(), test_run_id=run_id, test_fingerprint=fingerprint,
                  test_name=kw.pop("name", fingerprint), status=status, **kw)
    db.add(row)
    await db.flush()
    return row


async def _commits(db, project_id, run_id, *files) -> None:
    db.add(RunCommitRange(id=uuid.uuid4(), project_id=project_id, run_id=run_id, source="ci",
                          commits=["not a commit", {"sha": "a", "files": [*files, None]}]))
    await db.flush()


# ── screening ────────────────────────────────────────────────────────────────


async def test_screening_names_new_and_edited_tests_and_leaves_the_rest_to_the_sweep(db):
    project = uuid.uuid4()
    before = await _run(db, project, _ago(days=20))
    now = await _run(db, project, _ago(hours=1))
    for fingerprint, name in (("old", "test_untouched"), ("edited", "test_checkout")):
        await _case(db, before, fingerprint, name=name)
        await _case(db, now, fingerprint, name=name)
    await _case(db, now, "new", name="test_brand_new")
    await _commits(db, project, now, "src/checkout.py")

    found = {c.test_fingerprint: c for c in await screening.screen_project(db, project)}

    assert {fp: c.reason for fp, c in found.items()} == {"edited": "modified_test", "new": "new_test"}
    assert (found["new"].first_seen_is_exact, found["edited"].first_seen_is_exact) == (True, False)


async def test_another_projects_history_does_not_make_a_test_old(db):
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    await _case(db, await _run(db, theirs, _ago(days=30)), "shared")
    await _case(db, await _run(db, mine, _ago(hours=1)), "shared")
    await _case(db, await _run(db, mine, _ago(hours=2)), "shared")
    [candidate] = await screening.screen_project(db, mine)
    assert (candidate.reason, candidate.observation_count) == ("new_test", 2)


async def test_another_projects_commits_do_not_mark_a_test_as_edited(db):
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    await _case(db, await _run(db, mine, _ago(days=20)), "fp", name="test_checkout")
    await _case(db, await _run(db, mine, _ago(hours=1)), "fp", name="test_checkout")
    foreign = await _run(db, theirs, _ago(hours=1))
    await _case(db, foreign, "other", name="test_other")
    await _commits(db, theirs, foreign, "src/checkout.py")
    assert await screening.screen_project(db, mine) == []


async def test_screening_a_quiet_window_finds_nothing(db):
    project = uuid.uuid4()
    await _case(db, await _run(db, project, _ago(hours=30)), "fp")
    assert await screening.screen_project(db, project, window_hours=6) == []


async def test_the_screening_caps_bound_the_answer(db):
    project = uuid.uuid4()
    run_id = await _run(db, project, _ago(hours=1))
    for number in range(4):
        await _case(db, run_id, f"fp-{number}")
    assert len(await screening.screen_project(db, project, max_candidates=2)) == 2
    assert len(await screening.screen_project(db, project, max_rows=3)) == 3


async def test_a_locator_failure_skips_the_edited_test_and_keeps_the_new_one(db, monkeypatch):
    project = uuid.uuid4()
    await _case(db, await _run(db, project, _ago(days=20)), "edited", name="test_checkout")
    now = await _run(db, project, _ago(hours=1))
    await _case(db, now, "edited", name="test_checkout")
    await _case(db, now, "new", name="test_new")
    await _commits(db, project, now, "src/checkout.py")

    def broken(_cases):
        raise ValueError("unparseable stack")

    monkeypatch.setattr(commit_attribution_service, "build_locator", broken)
    assert [c.test_fingerprint for c in await screening.screen_project(db, project)] == ["new"]


# ── recording what was screened ──────────────────────────────────────────────


def _candidate(fingerprint="fp", *, seen=None, count=1, reason="new_test", exact=True):
    return screening.ScreeningCandidate(
        test_fingerprint=fingerprint, test_name="t", reason=reason,
        first_seen_at=seen or datetime(2026, 12, 1, tzinfo=timezone.utc),
        first_seen_is_exact=exact, observation_count=count,
    )


async def _states(db) -> list[FlakyDetectionState]:
    return list((await db.execute(select(FlakyDetectionState))).scalars())


async def test_screening_again_only_adds_observations(db):
    project = uuid.uuid4()
    assert await timing.record_screening(db, project, [_candidate(count=5)]) == 1
    later = _candidate(count=8, reason="modified_test", exact=False, seen=datetime(2026, 12, 9, tzinfo=timezone.utc))
    await timing.record_screening(db, project, [later])
    await timing.record_screening(db, project, [_candidate(count=2)])  # a purge lowered the count
    [row] = await _states(db)
    assert (row.observation_count, row.screen_reason, row.first_seen_is_exact) == (8, "new_test", True)
    assert row.first_seen_at.date().isoformat() == "2026-12-01"


async def test_two_projects_keep_separate_records_of_one_fingerprint(db):
    a, b = uuid.uuid4(), uuid.uuid4()
    await timing.record_screening(db, a, [_candidate(count=9)])
    await timing.record_screening(db, b, [_candidate(count=1)])
    assert {r.project_id: r.observation_count for r in await _states(db)} == {a: 9, b: 1}


async def test_recording_leaves_the_commit_to_the_caller(db):
    await timing.record_screening(db, uuid.uuid4(), [_candidate()])
    await db.rollback()
    assert await _states(db) == []
    assert await timing.record_screening(db, uuid.uuid4(), []) == 0


# ── detection timing ─────────────────────────────────────────────────────────


async def _state(db, project, fingerprint, *, seen=None, scored=None, exact=True, swept=None, count=1):
    db.add(FlakyDetectionState(
        id=uuid.uuid4(), project_id=project, test_fingerprint=fingerprint, first_seen_at=seen or _ago(days=5),
        first_seen_is_exact=exact, screen_reason="new_test", first_scored_at=scored, last_swept_at=swept,
        observation_count=count,
    ))
    await db.flush()


async def test_a_project_without_screening_has_no_latency_rather_than_a_fast_one(db):
    project = uuid.uuid4()
    await _state(db, uuid.uuid4(), "someone-elses")
    payload = await timing.detection_timing(db, project)
    assert payload["available"] is False
    assert "no test fingerprints" in payload["insufficient_data_reason"]


async def test_latency_counts_only_first_appearances_that_were_watched(db):
    project, start = uuid.uuid4(), datetime(2026, 12, 1, tzinfo=timezone.utc)
    await _state(db, project, "ten-hours", seen=start, scored=start + timedelta(hours=10), swept=_ago(hours=1))
    await _state(db, project, "predates-screening", seen=start, scored=start + timedelta(hours=900), exact=False)
    await _state(db, project, "clock-skew", seen=start, scored=start - timedelta(hours=3), swept=_ago(days=9))
    await _state(db, project, "waiting", seen=start)
    await _state(db, uuid.uuid4(), "foreign", seen=start, scored=start + timedelta(hours=500))

    payload = await timing.detection_timing(db, project)

    assert payload["detection_latency_hours"] == {"p50": 10.0, "p90": 10.0, "max": 10.0}
    assert (payload["tracked_fingerprints"], payload["measurable_fingerprints"], payload["excluded_first_appearance_not_observed"]) == (4, 1, 1)
    assert (payload["scored_fingerprints"], payload["awaiting_evidence_floor"]) == (3, 1)
    assert (payload["coverage"]["swept_within_two_intervals"], payload["coverage"]["share"]) == (1, 0.25)


async def test_nothing_measurable_is_none_not_zero_hours(db):
    project = uuid.uuid4()
    await _state(db, project, "waiting")
    payload = await timing.detection_timing(db, project)
    assert payload["detection_latency_hours"]["p50"] is None
    # No run arrived in the window: the wait is unknown, and no cause is blamed.
    assert not any("limited by how often" in note for note in payload["notes"])


async def test_a_project_that_runs_rarely_is_told_run_frequency_is_the_limit(db):
    project = uuid.uuid4()
    await _run(db, project, _ago(days=2))
    for _ in range(50):
        await _run(db, uuid.uuid4(), _ago(days=2))  # other projects' runs are not this one's rate
    await _state(db, project, "waiting", count=0)
    payload = await timing.detection_timing(db, project)
    assert payload["bottleneck"] == timing.DOMINATED_BY_RUN_FREQUENCY
    assert payload["cadence"]["runs_per_day"] == pytest.approx(1 / 30, abs=0.001)


async def test_a_capped_read_says_it_is_a_sample_of_the_stalest(db, monkeypatch):
    monkeypatch.setattr(timing, "MAX_TIMING_ROWS", 2)
    project = uuid.uuid4()
    await _state(db, project, "fresh", swept=_ago(hours=1))
    await _state(db, project, "never", swept=None)
    await _state(db, project, "stale", swept=_ago(days=30))
    payload = await timing.detection_timing(db, project)
    assert (payload["tracked_fingerprints"], payload["coverage"]["swept_within_two_intervals"]) == (2, 0)
    assert "2 stalest" in payload["notes"][0]


# ── attribution ──────────────────────────────────────────────────────────────


async def _failure_after_green(db, project, fingerprint="fp", *, trusted=True):
    """``fingerprint`` failed long ago, passed in the previous run and fails now."""
    await _case(db, await _run(db, project, _ago(days=9)), fingerprint, "FAILED")
    green = await _run(db, project, _ago(days=2))
    await _case(db, green, fingerprint)
    red = await _run(db, project, _ago(days=1))
    case = await _case(db, red, fingerprint, "FAILED", name="test_checkout")
    if trusted:
        db.add(FlakyClassifierCalibration(id=uuid.uuid4(), project_id=project, method="m", specificity=0.99,
                                          sample_count=100))
        await db.flush()
    return green, red, case


async def _score(db, project, fingerprint="fp", score=0.9):
    db.add(FlakyScore(id=uuid.uuid4(), project_id=project, test_fingerprint=fingerprint, score=score,
                      components={}, weights={}, observation_count=50, confidence="high", window_days=30))
    await db.flush()


async def test_a_flaky_history_attributes_a_new_failure(db):
    project = uuid.uuid4()
    green, red, case = await _failure_after_green(db, project)
    await _case(db, red, "still-green")
    await _score(db, project)
    [(attributed, verdict)] = await attribution.attribute_run(db, red)
    assert attributed.id == case.id  # the passing test gets no verdict
    assert verdict.verdict is AttributionVerdict.LIKELY_FLAKY
    assert verdict.inputs.last_green_run_id == str(green)


async def test_an_unmeasured_classifier_states_no_conclusion(db):
    project = uuid.uuid4()
    _, red, _ = await _failure_after_green(db, project, trusted=False)
    await _score(db, project)
    [(_, verdict)] = await attribution.attribute_run(db, red)
    assert (verdict.verdict, verdict.confidence) == (AttributionVerdict.UNCERTAIN, 0.0)


async def test_the_runs_own_commits_attribute_the_failure_to_the_change(db):
    project = uuid.uuid4()
    green, red, _ = await _failure_after_green(db, project)
    await _commits(db, project, green, "docs/other.md")
    await _commits(db, project, red, "src/checkout.py", "src/checkout.py")
    [(_, verdict)] = await attribution.attribute_run(db, red)
    assert verdict.verdict is AttributionVerdict.LIKELY_YOUR_CHANGE
    assert verdict.inputs.changed_files == ("src/checkout.py",)


async def test_a_systemic_cluster_attributes_to_infrastructure(db):
    project, cluster_id = uuid.uuid4(), uuid.uuid4()
    _, red, _ = await _failure_after_green(db, project)
    db.add(SystemicFlakeCluster(id=cluster_id, project_id=project, cluster_key="sfc_001", label="l",
                                cause_family="networking", size=4, co_failure_runs=3, window_days=60))
    db.add(SystemicFlakeClusterMember(id=uuid.uuid4(), cluster_id=cluster_id, test_fingerprint="fp"))
    await db.flush()
    [(_, verdict)] = await attribution.attribute_run(db, red)
    assert verdict.verdict is AttributionVerdict.LIKELY_INFRA


async def test_another_projects_evidence_never_attributes_this_failure(db):
    mine, theirs, cluster_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    _, red, _ = await _failure_after_green(db, mine)
    await _score(db, theirs)
    db.add(SystemicFlakeCluster(id=cluster_id, project_id=theirs, cluster_key="sfc_001", label="l", size=4,
                                co_failure_runs=3, window_days=60))
    db.add(SystemicFlakeClusterMember(id=uuid.uuid4(), cluster_id=cluster_id, test_fingerprint="fp"))
    # Newer than the green run, so an unscoped "previous run" would pick it.
    await _case(db, await _run(db, theirs, _ago(days=1, hours=2)), "fp", "FAILED")
    [(_, verdict)] = await attribution.attribute_run(db, red)
    assert (verdict.inputs.flaky_score, verdict.inputs.cluster_key) == (None, None)
    assert verdict.inputs.previous_outcome == "passed"
    assert verdict.verdict is AttributionVerdict.UNCERTAIN


@pytest.mark.parametrize(("before", "outcome"), [
    (None, "no_previous_run"), ("other", "not_in_previous_run"), ("FAILED", "failed"), ("SKIPPED", "skipped"),
])
async def test_a_failure_that_is_not_new_says_what_the_test_did_before(db, before, outcome):
    project = uuid.uuid4()
    if before:
        previous = await _run(db, project, _ago(days=2))
        await _case(db, previous, "x" if before == "other" else "fp", "PASSED" if before == "other" else before)
    red = await _run(db, project, _ago(days=1))
    await _case(db, red, "fp", "BROKEN")
    [(_, verdict)] = await attribution.attribute_run(db, red)
    assert (verdict.inputs.previous_outcome, verdict.inputs.last_green_run_id) == (outcome, None)
    assert verdict.verdict is AttributionVerdict.UNCERTAIN


async def test_nothing_to_attribute(db):
    green = await _run(db, uuid.uuid4(), _ago(days=1))
    await _case(db, green, "fp")
    assert await attribution.attribute_run(db, green) == []
    assert await attribution.attribute_run(db, uuid.uuid4()) == []


async def test_a_broken_locator_still_leaves_the_other_signals(db, monkeypatch):
    project = uuid.uuid4()
    _, red, _ = await _failure_after_green(db, project)
    await _score(db, project)

    def broken(_cases):
        raise ValueError("bad stack")

    monkeypatch.setattr(commit_attribution_service, "build_locator", broken)
    [(_, verdict)] = await attribution.attribute_run(db, red)
    assert verdict.verdict is AttributionVerdict.LIKELY_FLAKY


async def test_storing_a_verdict_twice_updates_it_and_leaves_the_commit_to_the_caller(db):
    project = uuid.uuid4()
    _, red, case = await _failure_after_green(db, project)
    await db.commit()
    uncertain = await attribution.attribute_run(db, red)
    assert await attribution.store_attributions(db, project, red, uncertain) == 1
    await _score(db, project)
    await attribution.store_attributions(db, project, red, await attribution.attribute_run(db, red))
    [row] = (await db.execute(select(FailureAttribution))).scalars().all()
    assert (row.test_case_id, row.project_id, row.verdict) == (case.id, project, "LIKELY_FLAKY")
    assert row.inputs["flaky_score"] == 0.9
    await db.rollback()
    assert (await db.execute(select(FailureAttribution))).scalars().all() == []


# ── systemic clusters ────────────────────────────────────────────────────────


async def test_tests_that_fail_together_in_this_project_are_one_cluster(db):
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    for day in range(1, 4):
        red = await _run(db, mine, _ago(days=day))
        for fingerprint in ("a", "b"):
            await _case(db, red, fingerprint, "FAILED", error_message="connection refused")
        await _case(db, red, "green", "PASSED")
        foreign = await _run(db, theirs, _ago(days=day))
        for fingerprint in ("a", "c"):
            await _case(db, foreign, fingerprint, "FAILED")
    for day in (90, 91):  # a pattern the window no longer covers
        old = await _run(db, mine, _ago(days=day))
        for fingerprint in ("fixed-1", "fixed-2"):
            await _case(db, old, fingerprint, "FAILED")
    # A second, unrelated failure pattern: silhouette needs something to compare with.
    for day in (10, 11):
        lone = await _run(db, mine, _ago(days=day))
        await _case(db, lone, "loner", "BROKEN")

    [cluster] = await cluster_project(db, mine)

    assert cluster.members == ("a", "b")
    assert cluster.co_failure_runs == 3
    assert cluster.cause_family == "networking"


async def test_the_cluster_read_is_bounded_to_the_newest_failures(db):
    project = uuid.uuid4()
    for day in range(1, 4):
        red = await _run(db, project, _ago(days=day))
        for fingerprint in ("a", "b"):
            await _case(db, red, fingerprint, "FAILED")
    assert await cluster_project(db, project, max_rows=2) == []  # one run each: no pattern yet
    assert await cluster_project(db, uuid.uuid4()) == []
