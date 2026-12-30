"""The flaky coach, its ML training rows, the quarantine debt list and batch promotion, over real rows.

The coach writes and reads project-wide tables keyed by a fingerprint that
another project may share; a promotion releases quarantined tests. Both run
their real SQL here on in-memory SQLite.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import JSON, Column, DateTime, MetaData, Table, UniqueConstraint, event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.postgres import (
    FlakyCoachResult,
    FlakyQuarantineRequest,
    Project,
    ServiceOwnershipRule,
    SettingsAuditLog,
    User,
)
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestCaseHistory as HistoryRow
from app.models.postgres import TestHealthRecommendation as HealthRow
from app.models.postgres import TestRun as RunRow
from app.services import cache_service, flaky_debt_review, notification_transitions
from app.services import flaky_quarantine_service as quarantine
from app.services import test_health_coach_service as coach
from app.services.ml import flaky_confidence as ml
from app.services.ml import model_store
from tests.session_factory_fakes import use_sessions

MODELS = (
    FlakyCoachResult, FlakyQuarantineRequest, Project, ServiceOwnershipRule, SettingsAuditLog, User, CaseRow,
    HistoryRow, HealthRow, RunRow,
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


@pytest.fixture(autouse=True)
def _no_trained_model(monkeypatch, tmp_path):
    monkeypatch.setattr(ml.settings, "ML_MODEL_DIR", str(tmp_path))
    monkeypatch.setattr(model_store, "sync_down", AsyncMock())
    ml._reset_cache_for_tests()
    yield
    ml._reset_cache_for_tests()


def _ago(**kw) -> datetime:
    return datetime.now(timezone.utc) - timedelta(**kw)


async def _project(db, **kw) -> uuid.UUID:
    pid = uuid.uuid4()
    db.add(Project(id=pid, name="p", slug=pid.hex, **kw))
    await db.flush()
    return pid


async def _history(db, project, fingerprint, outcomes, *, newest_day=1, release=None, **case) -> None:
    """``outcomes`` newest first, one run a day: P(assed), F(ailed), B(roken), S(kipped)."""
    names = {"P": "PASSED", "F": "FAILED", "B": "BROKEN", "S": "SKIPPED"}
    for offset, letter in enumerate(outcomes):
        at, rid, cid = _ago(days=newest_day + offset), uuid.uuid4(), uuid.uuid4()
        db.add(RunRow(id=rid, project_id=project, build_number="1", created_at=at, primary_release_id=release))
        db.add(CaseRow(**{"id": cid, "test_run_id": rid, "test_fingerprint": fingerprint, "test_name": fingerprint,
                          "suite_name": "checkout", "status": names[letter], "created_at": at, **case}))
        db.add(HistoryRow(id=uuid.uuid4(), test_case_id=cid, test_run_id=rid, test_fingerprint=fingerprint,
                          status=names[letter], created_at=at))
    await db.flush()


async def _results(db) -> dict[str, FlakyCoachResult]:
    rows = (await db.execute(select(FlakyCoachResult))).scalars().all()
    return {f"{r.test_fingerprint}": r for r in rows}


# ── refreshing the leaderboard ───────────────────────────────────────────────


async def test_a_refresh_separates_flakes_from_regressions_and_healthy_tests(db):
    project = await _project(db)
    await _history(db, project, "flake", "FPFPFP", error_message="timeout")
    await _history(db, project, "regression", "FFFFPP", error_message="NullPointer")
    await _history(db, project, "always-green", "PPPP")
    await _history(db, project, "always-red", "BBBB")
    await _history(db, project, "too-new", "FP")

    assert await coach.refresh_flaky_coach(project, db) == 2
    await db.flush()

    rows = await _results(db)
    assert {fp: r.quarantine_recommendation for fp, r in rows.items()} == {
        "flake": "QUARANTINE", "regression": "INVESTIGATE"}
    assert (rows["flake"].failed_runs, rows["flake"].total_runs, rows["flake"].failure_rate) == (3, 6, 0.5)
    assert any("Do NOT quarantine" in action for action in rows["regression"].stabilization_actions)
    # A 50% rate over six runs is weak evidence, and the stored interval says so (0-1 scale).
    assert 0 < rows["flake"].flaky_confidence_low < 0.5 < rows["flake"].flaky_confidence_high < 1
    assert rows["flake"].is_flaky_confidence is None


async def test_a_refresh_reads_and_replaces_only_its_own_project(db):
    mine, other = await _project(db), await _project(db)
    await _history(db, mine, "shared", "PPP")
    await _history(db, other, "shared", "FFF")
    for project, name in ((mine, "stale"), (other, "kept")):
        db.add(FlakyCoachResult(id=uuid.uuid4(), project_id=project, test_fingerprint=name, test_name=name,
                                failure_rate=0.5, total_runs=4, failed_runs=2, impact_score=1.0,
                                quarantine_recommendation="MONITOR"))
    await db.flush()
    # Blended across the two projects, "shared" would look like a 50% flake.
    assert await coach.refresh_flaky_coach(mine, db) == 0
    assert set(await _results(db)) == {"kept"}


@pytest.mark.parametrize(("confidence", "words"), [
    (None, None), (0.70, "confirms"), (0.69, "uncertain"), (0.30, "skeptical (30% confidence)"),
])
def test_the_model_line_says_how_sure_the_model_is(confidence, words):
    lines = coach._ml_confidence_actions(confidence)
    assert (lines == []) if words is None else (len(lines) == 1 and words in lines[0])


# ── reading it ───────────────────────────────────────────────────────────────


async def test_a_first_read_fills_the_cache_in_its_own_transaction(db, factory, monkeypatch):
    use_sessions(monkeypatch, factory)
    project = await _project(db)
    await _history(db, project, "flake", "FPFPFP")
    await _history(db, await _project(db), "foreign", "FPFPFP")
    await db.commit()

    board = await coach.get_flaky_coach(project, db)

    assert [(e.test_fingerprint, e.failure_rate, e.failed_runs) for e in board.entries] == [("flake", 0.5, 3)]
    assert (board.total_flaky, board.quarantine_candidates) == (1, 1)
    assert board.entries[0].status_volatility == 1.0
    assert board.analysis_as_of is not None
    await db.rollback()
    assert set(await _results(db)) == {"flake"}


async def test_a_failing_refresh_shows_an_empty_board_and_stores_nothing(db, factory, monkeypatch):
    use_sessions(monkeypatch, factory)

    async def half_done(project_id, session, **_kw):
        session.add(FlakyCoachResult(id=uuid.uuid4(), project_id=project_id, test_fingerprint="half", test_name="h",
                                     failure_rate=0.5))
        await session.flush()
        raise RuntimeError("lost the database")

    monkeypatch.setattr(coach, "refresh_flaky_coach", half_done)
    board = await coach.get_flaky_coach(uuid.uuid4(), db)
    assert (board.entries, board.total_flaky) == ([], 0)
    assert board.analysis_as_of is None
    assert await _results(db) == {}


async def test_a_persons_flaky_triage_joins_the_board_once(db):
    project, other = await _project(db), await _project(db)
    await _history(db, project, "flake", "FPFPFP")
    marked = {"triage_status": "FLAKY_TEST", "triage_updated_at": _ago(days=1)}
    await _history(db, project, "marked", "FF", **marked)
    await _history(db, project, "flake-2", "FPFP", newest_day=8, **marked)
    await _history(db, other, "foreign-mark", "F", **marked)
    await _history(db, project, "marked-long-ago", "F", triage_status="FLAKY_TEST", triage_updated_at=_ago(days=60))
    await coach.refresh_flaky_coach(project, db)
    await db.flush()

    board = await coach.get_flaky_coach(project, db)

    names = [e.test_fingerprint for e in board.entries]
    assert sorted(names) == ["flake", "flake-2", "marked"]
    manual = board.entries[names.index("marked")]
    assert (manual.quarantine_recommendation, manual.failed_runs) == ("INVESTIGATE", 2)
    assert board.total_flaky == 3


async def test_a_release_filter_selects_tests_that_ran_in_it_and_keeps_their_score(db):
    project, release = await _project(db), uuid.uuid4()
    await _history(db, project, "in", "FPFPFP")
    await _history(db, project, "in", "F", newest_day=20, release=release)
    await _history(db, project, "out", "FPFPFP")
    await _history(db, await _project(db), "out", "P", release=release)
    await coach.refresh_flaky_coach(project, db)
    await db.flush()
    whole = await coach.get_flaky_coach(project, db)
    board = await coach.get_flaky_coach(project, db, release_id=str(release))
    assert [e.test_fingerprint for e in board.entries] == ["in"]
    assert (board.quarantine_candidates, whole.quarantine_candidates) == (1, 2)
    assert board.entries[0].impact_score == next(e for e in whole.entries if e.test_fingerprint == "in").impact_score
    assert (board.scope.membership, board.scope.score) == ("release", "project_window")


# ── test-health findings of one run ──────────────────────────────────────────


async def test_health_findings_are_replaced_per_run_and_averaged(db):
    run, other = uuid.uuid4(), uuid.uuid4()
    finding = {"test_case_id": uuid.uuid4(), "test_name": "t", "health_score": 40,
               "violations": [{"pattern": "Thread.sleep", "severity": "critical"}], "critical_count": 1}
    await coach.persist_test_health_findings(other, [finding], db)
    await coach.persist_test_health_findings(run, [finding], db)
    clean = {"test_case_id": uuid.uuid4(), "test_name": "clean", "health_score": 95}
    assert await coach.persist_test_health_findings(run, [finding, clean, {"test_name": "no id"}], db) == 2
    await db.flush()

    health = await coach.get_run_test_health(run, db)
    assert (health.total_analyzed, health.with_violations, health.avg_health_score) == (2, 1, 67.5)
    assert [f.health_score for f in health.findings] == [40, 95]  # worst first
    assert health.findings[0].anti_patterns == ["timing_dependency"]
    assert (await coach.get_run_test_health(other, db)).total_analyzed == 1


async def test_a_run_nobody_analysed_has_no_average(db):
    health = await coach.get_run_test_health(uuid.uuid4(), db)
    assert (health.total_analyzed, health.avg_health_score) == (0, None)


# ── what the confidence model learns from ────────────────────────────────────


async def _request(db, project, fingerprint="fp", status="APPROVED", **kw) -> FlakyQuarantineRequest:
    row = FlakyQuarantineRequest(**{"id": uuid.uuid4(), "project_id": project, "test_fingerprint": fingerprint,
                                    "test_name": fingerprint, "status": status, "detected_at": _ago(days=1), **kw})
    db.add(row)
    await db.flush()
    return row


async def test_each_decision_is_labelled_with_its_own_projects_history(db, factory, monkeypatch):
    use_sessions(monkeypatch, factory)
    flaky, stable, opted_out = await _project(db), await _project(db), await _project(
        db, exclude_from_model_training=True)
    await _history(db, flaky, "fp", "FPFP")
    await _history(db, stable, "fp", "FFFP")
    await _history(db, opted_out, "fp", "FPFP")
    await _request(db, flaky)
    await _request(db, stable, status="REJECTED")
    await _request(db, opted_out)
    await _request(db, flaky, "undecided", "PROPOSED")
    await _request(db, flaky, "no-history")
    await db.commit()

    samples, labels = await ml._gather_flaky_training_data()

    assert sorted((label, sample["failure_rate"]) for sample, label in zip(samples, labels)) == [(0, 0.75), (1, 0.5)]


async def test_a_database_failure_trains_on_nothing(monkeypatch):
    def refuse():
        raise ConnectionError("no database")

    use_sessions(monkeypatch, refuse)
    result = await ml.train_flaky_confidence_model()
    assert (result["status"], result["sample_count"]) == ("insufficient_data", 0)


async def test_a_model_is_not_trained_from_one_kind_of_decision(monkeypatch):
    monkeypatch.setattr(ml.settings, "ML_MIN_TRAINING_SAMPLES", 2)
    monkeypatch.setattr(ml, "_gather_flaky_training_data", AsyncMock(return_value=([{}, {}], [1, 1])))
    assert (await ml.train_flaky_confidence_model())["status"] == "insufficient_class_diversity"


def _model_file(directory, version, name):
    joblib = pytest.importorskip("joblib")
    path = directory / f"flaky_confidence_v{version}.joblib"
    joblib.dump({"name": name}, path)
    return path


def test_a_newer_model_replaces_the_loaded_one_only_after_the_check_interval(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(ml.time, "monotonic", lambda: clock[0])
    assert ml._load_model() is None
    _model_file(tmp_path, "20260101_000000", "first")
    assert ml._load_model() == {"name": "first"}
    _model_file(tmp_path, "20260201_000000", "second")
    clock[0] += ml._VERSION_CHECK_INTERVAL - 1
    assert ml._load_model() == {"name": "first"}
    clock[0] += 1
    assert ml._load_model() == {"name": "second"}
    # A corrupt newer file must not take the working model away.
    (tmp_path / "flaky_confidence_v20260301_000000.joblib").write_bytes(b"not a model")
    clock[0] += ml._VERSION_CHECK_INTERVAL
    assert ml._load_model() == {"name": "second"}


def test_model_info_without_a_readable_record_is_not_trained(tmp_path):
    info = ml.FlakyConfidenceModel.get_model_info
    assert (info()["status"], info()["auc"]) == ("not_trained", None)
    (tmp_path / ml._METADATA_NAME).write_text("{broken")
    assert info()["status"] == "not_trained"
    (tmp_path / ml._METADATA_NAME).write_text(json.dumps({"status": "trained", "auc": 0.9}))
    assert info() == {"status": "trained", "auc": 0.9}


# ── quarantine debt ──────────────────────────────────────────────────────────


async def test_debt_is_this_projects_standing_and_newly_flaky_quarantines(db):
    ann = User(id=uuid.uuid4(), email="ann@example.com", username="ann", hashed_password="not-a-hash")
    project, other = await _project(db, component_owner_map={"default": "Platform"}), await _project(db)
    db.add(ann)
    db.add(ServiceOwnershipRule(id=uuid.uuid4(), project_id=project, match_type="suite_name", match_pattern="check*",
                                service_name="pay", team_name="Payments", priority=1, is_active=True))
    db.add(ServiceOwnershipRule(id=uuid.uuid4(), project_id=other, match_type="suite_name", match_pattern="*",
                                service_name="x", team_name="Foreign", priority=9, is_active=True))
    since, now = _ago(days=7), _ago(days=0)
    await _request(db, project, "standing", "QUARANTINED", detected_at=_ago(days=40), suite_name="checkout",
                   owner_user_id=ann.id, stale_at=_ago(days=3), ready_to_promote=False)
    await _request(db, project, "new-but-rejected", "REJECTED", detected_at=_ago(days=2), suite_name="search")
    await _request(db, project, "old-and-closed", "RELEASED", detected_at=_ago(days=40))
    await _request(db, other, "foreign", "QUARANTINED")

    entries = await flaky_debt_review.collect_flaky_debt_entries(db, project, since, now)

    assert [(e["test_name"], e["team"], e["owner"], e["active"], e["newly_flaky"]) for e in entries] == [
        ("new-but-rejected", "Platform", None, False, True),
        ("standing", "Payments", "ann@example.com", True, False),
    ]
    assert await flaky_debt_review.collect_flaky_debt_entries(db, uuid.uuid4(), since, now) == []


async def test_one_broken_ownership_rule_leaves_the_test_unassigned_not_unlisted(db, monkeypatch):
    from app.services import ownership_resolver_service

    def broken(*_args):
        raise ValueError("bad glob")

    monkeypatch.setattr(ownership_resolver_service, "resolve_test_ownership", broken)
    project = await _project(db)
    await _request(db, project, "t", "QUARANTINED")
    [entry] = await flaky_debt_review.collect_flaky_debt_entries(db, project, _ago(days=7), _ago(days=0))
    assert entry["team"] == flaky_debt_review.UNASSIGNED_TEAM


# ── promoting a batch out of quarantine ──────────────────────────────────────


async def _ready(db, project, **kw):
    return await _request(db, project, uuid.uuid4().hex, **{
        "status": "QUARANTINED", "ready_to_promote": True, "consecutive_passes": 5, **kw})


async def test_a_ready_batch_is_released_and_not_committed(db):
    project = await _project(db)
    rows = [await _ready(db, project), await _ready(db, project, status="RE_QUARANTINED")]
    await db.commit()
    released, before = await quarantine.stage_promote_ready_batch(
        db, project_id=project, request_ids=[rows[1].id, rows[0].id])
    assert [r.id for r in released] == [rows[1].id, rows[0].id]
    assert {r.status for r in released} == {"RELEASED"} and not any(r.ready_to_promote for r in released)
    assert before[rows[1].id]["status"] == "RE_QUARANTINED"
    await db.rollback()
    stored = (await db.execute(select(FlakyQuarantineRequest.status))).scalars().all()
    assert sorted(stored) == ["QUARANTINED", "RE_QUARANTINED"]


@pytest.mark.parametrize("spoiler", ["other project", "not ready", "already released", "missing"])
async def test_one_target_that_changed_refuses_the_whole_batch(db, spoiler):
    project = await _project(db)
    good = await _ready(db, project)
    bad = {
        "other project": lambda: _ready(db, uuid.uuid4()),
        "not ready": lambda: _ready(db, project, ready_to_promote=False),
        "already released": lambda: _ready(db, project, status="RELEASED"),
    }
    bad_id = uuid.uuid4() if spoiler == "missing" else (await bad[spoiler]()).id
    with pytest.raises(HTTPException) as refused:
        await quarantine.stage_promote_ready_batch(db, project_id=project, request_ids=[good.id, bad_id])
    assert refused.value.status_code == 409
    assert (good.status, good.ready_to_promote) == ("QUARANTINED", True)


async def test_an_empty_or_repeated_batch_is_invalid(db):
    target = uuid.uuid4()
    for ids in ([], [target, target]):
        with pytest.raises(HTTPException) as refused:
            await quarantine.stage_promote_ready_batch(db, project_id=uuid.uuid4(), request_ids=ids)
        assert refused.value.status_code == 422


async def test_a_published_batch_is_audited_per_test_and_announced(db, factory, monkeypatch):
    use_sessions(monkeypatch, factory)
    bumped, announced = AsyncMock(), AsyncMock()
    monkeypatch.setattr(cache_service, "bump_analytics_epoch", bumped)
    monkeypatch.setattr(notification_transitions, "dispatch_quarantine_transitions", announced)
    monkeypatch.setattr(quarantine, "_record_quarantine_activity", AsyncMock())
    project = await _project(db)
    ids = [(await _ready(db, project)).id for _ in range(2)]
    rows, before = await quarantine.stage_promote_ready_batch(db, project_id=project, request_ids=ids)
    await db.commit()

    await quarantine.publish_promoted_batch(
        db, project_id=project, rows=rows, snapshots=before, actor=SimpleNamespace(id=uuid.uuid4(), username="ann"))

    logged = (await db.execute(select(SettingsAuditLog))).scalars().all()
    assert {(a.setting_key, a.action, a.actor_name) for a in logged} == {
        (f"flaky_quarantine:{project}:{i}", "release", "ann") for i in ids}
    bumped.assert_awaited_once_with(project)
    assert [t["test_fingerprint"] for t in announced.await_args.args[2]] == [r.test_fingerprint for r in rows]
