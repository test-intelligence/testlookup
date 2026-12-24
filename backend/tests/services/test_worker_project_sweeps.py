"""The beat sweeps that walk every project: who is selected, what one bad project costs, what is reported.

Real task bodies on an in-memory database. The heavy per-project analysis is
replaced; the services that STORE its result are the real ones, so a project
that fails after staging must leave no row and must not take a neighbour with it.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest

from app.models.postgres import (
    AgentConfig,
    AppSetting,
    FlakyClassifierCalibration,
    FlakyDetectionState,
    FlakyScore,
    Release,
    SettingsAuditLog,
)
from app.services.flaky_classifier_calibration import CalibrationResult
from app.services.flaky_score_service import FlakinessScore
from app.services.flaky_screening_service import ScreeningCandidate
from app.worker import tasks
from tests.session_factory_fakes import use_sessions
from tests.worker_task_fakes import LockRedis, TaskDb

SEEN = datetime(2026, 11, 1, tzinfo=timezone.utc)
ZERO = {"skipped_flag_off": 0, "errors": 0}


async def _nothing(*_a: Any, **_kw: Any) -> None:
    return None


@pytest.fixture
def db(monkeypatch):
    database = TaskDb(
        ["projects", "app_settings", "settings_audit_log", "flaky_score", "flaky_detection_state",
         "flaky_classifier_calibration", "agent_configs", "releases"], monkeypatch,
    )
    yield database
    database.close()


@pytest.fixture
def flag_off(monkeypatch):
    """Projects that did not opt in to the ``flaky_detection_timing`` flag."""
    off: set[uuid.UUID] = set()

    async def is_enabled(key: str, *, db: Any, project_id: uuid.UUID) -> bool:
        assert key == "flaky_detection_timing"
        return project_id not in off

    monkeypatch.setattr("app.services.feature_flags.is_enabled", is_enabled)
    return off


# ── screening (tier 1) ───────────────────────────────────────────────────────


def _candidate(fingerprint: str, reason: str) -> ScreeningCandidate:
    return ScreeningCandidate(test_fingerprint=fingerprint, test_name=f"test {fingerprint}", reason=reason,
                              first_seen_at=SEEN, first_seen_is_exact=True, observation_count=1)


def test_screening_stores_each_opted_in_active_project_and_counts_by_reason(db, flag_off, monkeypatch):
    first, second, declined = db.project("a"), db.project("b"), db.project("c")
    deleted = db.project("d", active=False)
    flag_off.add(declined)
    screened = {first: [_candidate("f1", "new_test"), _candidate("f2", "modified_test")],
                second: [_candidate("f1", "new_test")], declined: [_candidate("f9", "new_test")],
                deleted: [_candidate("f9", "new_test")]}

    async def screen(_db: Any, pid: uuid.UUID) -> list[ScreeningCandidate]:
        return screened[pid]

    monkeypatch.setattr("app.services.flaky_screening_service.screen_project", screen)
    assert tasks.screen_new_test_fingerprints.run() == {
        "projects": 3, "screened": 3, "new_tests": 2, "modified_tests": 1, "skipped_flag_off": 1, "errors": 0,
    }
    rows = db.all(FlakyDetectionState)
    assert {(r.project_id, r.test_fingerprint) for r in rows} == {(first, "f1"), (first, "f2"), (second, "f1")}


def test_a_project_that_fails_screening_keeps_nothing_and_does_not_stop_the_sweep(db, flag_off, monkeypatch):
    bad, good = db.project("bad"), db.project("good")
    from app.services import flaky_detection_timing_service as timing

    store = timing.record_screening

    async def screen(_db: Any, _pid: uuid.UUID) -> list[ScreeningCandidate]:
        return [_candidate("f1", "new_test")]

    async def record(session: Any, pid: uuid.UUID, candidates: Any) -> int:
        written = await store(session, pid, candidates)
        if pid == bad:
            raise RuntimeError("duplicate fingerprint")
        return written

    monkeypatch.setattr("app.services.flaky_screening_service.screen_project", screen)
    monkeypatch.setattr(timing, "record_screening", record)
    result = tasks.screen_new_test_fingerprints.run()
    assert result["errors"] == 1 and result["screened"] == 1 and result["new_tests"] == 1
    assert [r.project_id for r in db.all(FlakyDetectionState)] == [good]


def test_screening_one_named_project_ignores_the_others(db, flag_off, monkeypatch):
    chosen, _other = db.project("a"), db.project("b")

    async def screen(_db: Any, _pid: uuid.UUID) -> list[ScreeningCandidate]:
        return [_candidate("f1", "new_test")]

    monkeypatch.setattr("app.services.flaky_screening_service.screen_project", screen)
    assert tasks.screen_new_test_fingerprints.run(project_id=str(chosen))["projects"] == 1
    assert [r.project_id for r in db.all(FlakyDetectionState)] == [chosen]


# ── the corpus sweep (tier 2), with the real per-project pass ────────────────


def _score(pid: uuid.UUID, fingerprint: str, confidence: str = "high") -> FlakyScore:
    return FlakyScore(project_id=pid, test_fingerprint=fingerprint, test_name=fingerprint, score=0.5,
                      observation_count=40, confidence=confidence, computed_at=SEEN)


def test_the_corpus_sweep_adopts_scored_tests_once_and_only_in_opted_in_projects(db, flag_off):
    active, declined, deleted = db.project("a"), db.project("b"), db.project("c", active=False)
    flag_off.add(declined)
    db.add(_score(active, "f1"), _score(active, "f2", "none"), _score(declined, "f1"), _score(deleted, "f1"))

    assert tasks.sweep_flaky_detection.run() == {
        "projects": 2, "swept": 2, "adopted": 2, "newly_scored": 1, "skipped_flag_off": 1, "errors": 0,
    }
    states = {s.test_fingerprint: s for s in db.all(FlakyDetectionState)}
    assert {s.project_id for s in states.values()} == {active}
    assert states["f1"].first_scored_at == SEEN and states["f2"].first_scored_at is None

    again = tasks.sweep_flaky_detection.run()
    assert (again["swept"], again["adopted"], again["newly_scored"]) == (2, 0, 0)


def test_a_failing_project_in_the_corpus_sweep_is_rolled_back_and_counted(db, flag_off, monkeypatch):
    from app.services import flaky_detection_timing_service as timing

    bad, good = db.project("bad"), db.project("good")
    db.add(_score(bad, "f1"), _score(good, "f1"))
    real = timing.sweep_project

    async def sweep(session: Any, pid: uuid.UUID) -> dict[str, int]:
        result = await real(session, pid)
        if pid == bad:
            raise RuntimeError("lost connection")
        return result

    monkeypatch.setattr(timing, "sweep_project", sweep)
    result = tasks.sweep_flaky_detection.run()
    assert (result["projects"], result["adopted"], result["errors"]) == (2, 1, 1)
    assert [s.project_id for s in db.all(FlakyDetectionState)] == [good]


def test_no_projects_is_not_an_error(db, flag_off):
    assert tasks.sweep_flaky_detection.run() == {"projects": 0, "swept": 0, "adopted": 0, "newly_scored": 0, **ZERO}
    assert tasks.screen_new_test_fingerprints.run() == {
        "projects": 0, "screened": 0, "new_tests": 0, "modified_tests": 0, **ZERO}


# ── the nightly score and the classifier calibration ─────────────────────────


def test_scores_are_stored_per_project_and_unscored_tests_are_skipped_not_zero(db, monkeypatch):
    good, bad, deleted = db.project("a"), db.project("b"), db.project("c", active=False)

    async def score(_db: Any, pid: uuid.UUID) -> list[FlakinessScore]:
        if pid == bad:
            raise RuntimeError("window read failed")
        return [FlakinessScore("f1", 0.4, observation_count=30, confidence="medium"),
                FlakinessScore("f2", None, observation_count=2)]

    monkeypatch.setattr("app.services.flaky_score_service.score_project", score)
    assert tasks.recompute_flaky_scores.run() == {
        "projects": 2, "scored": 1, "skipped_insufficient": 1, "errors": 1}
    [row] = db.all(FlakyScore)
    assert (row.project_id, row.test_fingerprint, row.score, row.window_days) == (good, "f1", 0.4, 30)

    assert tasks.recompute_flaky_scores.run(project_id=str(deleted))["projects"] == 1
    assert {r.project_id for r in db.all(FlakyScore)} == {good, deleted}


def _calibration(pid: uuid.UUID, specificity: float | None) -> CalibrationResult:
    return CalibrationResult(project_id=pid, method="signature", specificity=specificity, sample_count=12,
                             true_negatives=9, false_positives=3,
                             insufficient_reason=None if specificity is not None else "too few", window_days=90)


def test_calibration_counts_measured_unmeasured_and_failed_projects_apart(db, monkeypatch):
    measured, thin, bad = db.project("a"), db.project("b"), db.project("c")
    db.project("d", active=False)

    async def calibrate(_db: Any, pid: uuid.UUID) -> CalibrationResult:
        if pid == bad:
            raise RuntimeError("query cancelled")
        return _calibration(pid, 0.0 if pid == measured else None)

    monkeypatch.setattr("app.services.flaky_classifier_calibration.calibrate_project", calibrate)
    assert tasks.calibrate_flaky_classifiers.run() == {
        "projects": 3, "measured": 1, "insufficient": 1, "errors": 1}, "a measured 0.0 is measured"
    rows = {r.project_id: r for r in db.all(FlakyClassifierCalibration)}
    assert set(rows) == {measured, thin}
    assert rows[measured].specificity == 0.0 and rows[thin].insufficient_reason == "too few"

    assert tasks.calibrate_flaky_classifiers.run(project_id=str(thin))["projects"] == 1
    assert len(db.all(FlakyClassifierCalibration)) == 2, "a second run updates the row"


# ── unassigned failures and the credentials of deleted projects ──────────────


class Backfill:
    """The three services of ``backfill_unassigned_failures``, each staging a row."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.broken: set[Any] = set()
        self.calls: list[tuple[uuid.UUID, int]] = []
        monkeypatch.setattr("app.services.default_qa_lead_service.backfill_default_qa_lead_for_all_projects",
                            self._pass("leads", {"provisioned": 2}))
        monkeypatch.setattr(
            "app.services.project_access_revocation_service.reconcile_deleted_project_credentials",
            self._pass("revoke", {"qa_lead_accounts": 1, "api_keys": 3, "report_share_links": 4}))
        monkeypatch.setattr("app.services.failed_test_assignment_service.backfill_unassigned_failures", self._assign)

    def _pass(self, name: str, answer: dict[str, int]) -> Any:
        async def step(session: Any) -> dict[str, int]:
            await self._stage(session, name)
            return answer

        return step

    async def _stage(self, session: Any, name: Any) -> None:
        session.add(AppSetting(key=str(name), value={}))
        await session.flush()
        if name in self.broken:
            raise RuntimeError("synthetic outage")

    async def _assign(self, session: Any, pid: uuid.UUID, *, max_runs: int) -> dict[str, int]:
        self.calls.append((pid, max_runs))
        await self._stage(session, pid)
        return {"runs": 2, "assigned": 5, "unassigned": 1}


def test_the_backfill_reports_and_commits_every_pass(db, monkeypatch):
    work = Backfill(monkeypatch)
    projects = [db.project("a"), db.project("b")]
    assert tasks.backfill_unassigned_failures.run(max_runs_per_project=7) == {
        "projects_scanned": 2, "default_leads_provisioned": 2, "credentials_revoked_accounts": 1,
        "credentials_revoked_api_keys": 3, "credentials_revoked_report_share_links": 4,
        "runs": 4, "assigned": 10, "unassigned": 2, "errors": 0,
    }
    assert sorted(work.calls) == sorted((pid, 7) for pid in projects)
    assert {r.key for r in db.all(AppSetting)} == {"leads", "revoke", *map(str, projects)}


@pytest.mark.parametrize("broken", ["leads", "revoke", "project"])
def test_each_backfill_pass_fails_alone_and_is_counted(broken, db, monkeypatch):
    work = Backfill(monkeypatch)
    bad, good = db.project("a"), db.project("b")
    failed = bad if broken == "project" else broken
    work.broken = {failed}
    totals = tasks.backfill_unassigned_failures.run()
    assert totals["errors"] == 1
    assert {r.key for r in db.all(AppSetting)} == {"leads", "revoke", str(bad), str(good)} - {str(failed)}
    assert totals["projects_scanned"] == (1 if broken == "project" else 2)
    assert totals["default_leads_provisioned"] == (0 if broken == "leads" else 2)
    assert totals["credentials_revoked_api_keys"] == (0 if broken == "revoke" else 3)


# ── releases: the active-release invariant and the sort keys ─────────────────


def _release(pid: uuid.UUID, name: str, **values: Any) -> Release:
    return Release(id=uuid.uuid4(), project_id=pid, name=name, status=values.pop("status", "planning"), **values)


def test_a_project_without_an_active_release_gets_one_and_the_finding_is_audited(db):
    healthy, missing, deleted = db.project("a"), db.project("b"), db.project("c", active=False)
    db.add(_release(healthy, "2.0", is_active=True, sort_key="k"))
    assert tasks.reconcile_active_releases.run() == {"checked": True, "violations": 1, "repaired": 1, "failed": 0}

    active = [r for r in db.all(Release) if r.is_active]
    assert sorted(r.project_id for r in active) == sorted([healthy, missing])
    assert deleted not in {r.project_id for r in db.all(Release)}
    assert [row.setting_key for row in db.all(SettingsAuditLog)
            if row.action == "release.invariant_violation_detected"] == [f"release.active_missing:{missing}"]
    assert tasks.reconcile_active_releases.run()["violations"] == 0


def test_a_repair_that_fails_stays_on_the_record_and_does_not_stop_the_next(db, monkeypatch):
    from app.services import release_lifecycle_service as lifecycle

    bad, good = db.project("a"), db.project("b")
    real = lifecycle.get_or_create_active_release

    async def repair(session: Any, pid: uuid.UUID, *, reason: str) -> Any:
        release = await real(session, pid, reason=reason)
        if pid == bad:
            raise RuntimeError("name collision")
        return release

    monkeypatch.setattr(lifecycle, "get_or_create_active_release", repair)
    assert tasks.reconcile_active_releases.run() == {"checked": True, "violations": 2, "repaired": 1, "failed": 1}
    assert [r.project_id for r in db.all(Release)] == [good]
    detected = {r.setting_key for r in db.all(SettingsAuditLog)
                if r.action == "release.invariant_violation_detected"}
    assert detected == {f"release.active_missing:{bad}", f"release.active_missing:{good}"}


def test_missing_sort_keys_are_filled_in_version_order_and_existing_ones_kept(db, monkeypatch):
    from app.services import release_linker

    pid = db.project("a")
    candidate, final = _release(pid, "2.4.0-rc1"), _release(pid, "2.4.0")
    kept, broken = _release(pid, "1.0", sort_key="hand-set"), _release(pid, "9.9")
    db.add(candidate, final, kept, broken)
    real = release_linker.sync_release_sort_key

    async def sync(session: Any, release_id: uuid.UUID) -> Any:
        if release_id == broken.id:
            raise RuntimeError("row lock timeout")
        return await real(session, release_id)

    monkeypatch.setattr(release_linker, "sync_release_sort_key", sync)
    assert tasks.reconcile_release_sort_keys.run() == {"checked": True, "missing": 3, "filled": 2, "failed": 1}
    keys = {r.id: r.sort_key for r in db.all(Release)}
    assert keys[candidate.id] < keys[final.id], "a release candidate sorts before its release"
    assert keys[kept.id] == "hand-set" and keys[broken.id] is None


# ── scheduled Fixer runs ─────────────────────────────────────────────────────


@pytest.fixture
def fixer(db, monkeypatch):
    from app.services import fixer_service

    redis = LockRedis()
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: redis)
    monkeypatch.setattr(fixer_service, "has_active_fixer_run", _never_active)
    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr(tasks.run_fixer_run_task, "delay", lambda *args: sent.append(args))
    return sent, redis


async def _never_active(_db: Any, _pid: uuid.UUID) -> bool:
    return False


def _policy(pid: uuid.UUID, schedule: str, *, enabled: bool = True, agent_id: str = "fixer",
            mode: str = "shadow") -> AgentConfig:
    return AgentConfig(id=uuid.uuid4(), project_id=pid, agent_id=agent_id, enabled=enabled, mode=mode,
                       config={"extensions": {"fixer": {"schedule": schedule}}})


def test_only_enabled_fixer_policies_on_this_schedule_are_dispatched(db, fixer):
    sent, _redis = fixer
    daily, weekly = db.project("a"), db.project("b")
    db.add(_policy(daily, "daily"), _policy(weekly, "weekly"),
           _policy(weekly, "daily", agent_id="investigator"),
           _policy(db.project("c"), "daily", enabled=False))
    assert tasks.dispatch_scheduled_fixer_runs.run(schedule="daily") == {"schedule": "daily", "dispatched": 1}
    [(project_id, run_id, trigger)] = sent
    assert (project_id, trigger) == (str(daily), "scheduled:daily") and uuid.UUID(run_id)


def test_a_project_already_running_is_skipped_and_a_gate_fault_costs_only_its_own_slot(db, fixer, monkeypatch):
    from app.services import fixer_service

    sent, _redis = fixer
    running, faulty, fine = db.project("a"), db.project("b"), db.project("c")
    db.add(*[_policy(pid, "daily") for pid in (running, faulty, fine)])

    async def active(_db: Any, pid: uuid.UUID) -> bool:
        if pid == faulty:
            raise RuntimeError("database fault")
        return pid == running

    monkeypatch.setattr(fixer_service, "has_active_fixer_run", active)
    assert tasks.dispatch_scheduled_fixer_runs.run(schedule="daily")["dispatched"] == 1
    assert [args[0] for args in sent] == [str(fine)]


def test_a_dead_broker_frees_the_dispatch_lock_so_the_next_run_is_not_refused(db, fixer, monkeypatch):
    _sent, redis = fixer
    db.add(_policy(db.project("a"), "daily"))

    def refuse(*_args: Any) -> None:
        raise ConnectionError("broker down")

    monkeypatch.setattr(tasks.run_fixer_run_task, "delay", refuse)
    assert tasks.dispatch_scheduled_fixer_runs.run(schedule="daily")["dispatched"] == 0
    assert redis.data == {}


def test_a_deleted_project_gets_no_scheduled_fixer_run(db, fixer):
    sent, _redis = fixer
    db.add(_policy(db.project("gone", active=False), "daily"))
    tasks.dispatch_scheduled_fixer_runs.run(schedule="daily")
    assert sent == []


# ── the weekly / daily jobs that own one commit ──────────────────────────────


def test_knowledge_resync_commits_the_reaped_rows_and_caps_and_staggers_the_batch(db, monkeypatch):
    from types import SimpleNamespace

    stale = [SimpleNamespace(id=uuid.uuid4()) for _ in range(4)]

    async def reap(session: Any) -> list[int]:
        session.add(AppSetting(key="reaped", value={}))
        await session.flush()
        return [1]

    async def listed(session: Any) -> list[Any]:
        assert await session.get(AppSetting, "reaped") is not None
        return stale

    without_vectors = uuid.uuid4()

    async def lost(_session: Any) -> list[uuid.UUID]:
        return [stale[0].id, without_vectors]

    sent: list[dict[str, Any]] = []
    monkeypatch.setattr("app.services.knowledge_sync_service.reap_stuck_syncing_sources", reap)
    monkeypatch.setattr("app.services.knowledge_sync_service.list_stale_sources", listed)
    monkeypatch.setattr("app.services.knowledge_sync_service.list_sources_missing_vectors", lost)
    monkeypatch.setattr("app.core.config.settings.KNOWLEDGE_RESYNC_BATCH_CAP", 3, raising=False)
    monkeypatch.setattr(tasks.sync_knowledge_source, "apply_async", lambda **kw: sent.append(kw))
    assert tasks.resync_stale_knowledge_sources.run() == {
        "enqueued": 4, "total_stale": 4, "vectors_missing": 2, "reaped_stuck_syncing": 1}
    assert [r.key for r in db.all(AppSetting)] == ["reaped"]
    assert [s["kwargs"]["source_id"] for s in sent] == [*(str(s.id) for s in stale[:3]), str(without_vectors)]
    assert [s["countdown"] for s in sent] == [0, 2, 4, 6]


def test_the_stores_of_a_reset_project_are_purged_and_the_purge_is_audited(db, monkeypatch):
    pid = uuid.uuid4()

    async def purge(project: uuid.UUID, runs: list[str], prefixes: list[str]) -> dict[str, int]:
        assert (project, runs, prefixes) == (pid, ["r1", "r2"], ["uploads/r1/"])
        return {"objects": 9, "vectors": 4}

    monkeypatch.setattr("app.services.project_reset_stores.purge", purge)
    assert tasks.purge_reset_run_stores.run(str(pid), ["r1", "r2"], ["uploads/r1/"]) == {"objects": 9, "vectors": 4}
    [row] = db.all(SettingsAuditLog)
    assert (row.setting_key, row.action) == ("project_reset.stores", "purge")
    assert row.changed_fields == {"project_id": str(pid), "runs": 2, "objects": 9, "vectors": 4}

    use_sessions(monkeypatch, _no_database)
    assert tasks.purge_reset_run_stores.run(str(pid), ["r1", "r2"], ["uploads/r1/"])["objects"] == 9


def _no_database() -> Any:
    raise ConnectionError("database down")
