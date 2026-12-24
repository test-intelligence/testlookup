"""What the nightly and quarter-hourly maintenance jobs leave behind, and what they say when they fail.

Each test runs the real task and the real service below it on real rows, then reads the rows back. Replaced:
Redis (the locks and the flag cache) and, where a test needs a failure, the one call that fails.
"""
from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.postgres import (
    AIEvalShadowPair, DuplicateTestCaseCandidate, FeatureFlag, ManagedTestCase, NightlyJobObservation, NotificationLog,
    NotificationPreference, PerfBaseline, ProjectMember, RunCadence, RunCadenceWindow, SettingsAuditLog, User,
)
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.worker import tasks
from app.worker.nightly_schedule import PERF_BASELINE_REFRESH, SCHEDULE_HEADER, SLOT_HEADER, latest_due
from tests.worker_session_fakes import WorkerDb
from tests.worker_task_fakes import LockRedis

EARLIER = datetime(2026, 5, 4, 3, 0, tzinfo=timezone.utc)


@pytest.fixture
def db(monkeypatch):
    redis = LockRedis()
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: redis)
    database = WorkerDb([
        "projects", "users", "project_members", "app_settings", "feature_flags", "test_runs", "test_cases",
        "perf_baselines", "nightly_job_observations", "managed_test_cases", "duplicate_test_case_candidates",
        "dismissed_duplicate_pairs", "run_cadences", "run_cadence_windows", "notification_preferences",
        "notification_logs", "project_activity_events", "ai_eval_shadow_pairs", "settings_audit_log",
    ], monkeypatch)
    yield database
    database.close()


# ── how long each test usually takes ─────────────────────────────────────────


def _run_with(db: WorkerDb, project: uuid.UUID, at: datetime = EARLIER, status: str = "PASSED", **durations: int) -> None:
    """One run whose results were saved together: PostgreSQL gives them all the same time."""
    run = uuid.uuid4()
    db.add(RunRow(id=run, project_id=project, build_number=str(run)[:8]))
    db.add(*[CaseRow(id=uuid.uuid4(), test_run_id=run, test_fingerprint=name, test_name=name, status=status,
                     duration_ms=ms, created_at=at) for name, ms in durations.items()])


def _nightly_slot() -> tuple[dict[str, Any], datetime]:
    """The headers the scheduler puts on the message, and the time slot they stand for."""
    slot = latest_due(PERF_BASELINE_REFRESH, datetime.now(timezone.utc))
    return {SCHEDULE_HEADER: PERF_BASELINE_REFRESH.key, SLOT_HEADER: int(slot.timestamp())}, slot


def test_the_usual_duration_of_a_test_counts_each_result_once(db):
    db.add(FeatureFlag(key="perf_regression_detection", enabled_global=True, rollout_percent=100),
           NightlyJobObservation(schedule_key=PERF_BASELINE_REFRESH.key))
    project, (headers, slot) = db.project("shop"), _nightly_slot()
    _run_with(db, project, checkout=100)
    _run_with(db, project, EARLIER + timedelta(hours=1), checkout=300)
    _run_with(db, project, EARLIER + timedelta(hours=2), "SKIPPED", checkout=9_000)

    first = tasks.refresh_perf_baselines.apply(headers=headers).get()
    again = tasks.refresh_perf_baselines.apply(headers=headers).get()

    assert (first["observed"], first["baselines"], again["observed"]) == (2, 1, 0)
    (baseline,) = db.all(PerfBaseline)
    assert (baseline.project_id, baseline.sample_count, baseline.mean_ms) == (project, 2, 200.0)
    (seen,) = db.all(NightlyJobObservation)
    assert (seen.last_attempt_slot_at, seen.last_success_slot_at) == (slot, slot), "the overdue alert stays quiet"


def test_a_switched_off_duration_job_changes_nothing_and_is_not_recorded_as_a_success(db):
    db.add(FeatureFlag(key="perf_regression_detection", enabled_global=False),
           NightlyJobObservation(schedule_key=PERF_BASELINE_REFRESH.key))
    _run_with(db, db.project("shop"), checkout=100)
    headers, slot = _nightly_slot()
    assert tasks.refresh_perf_baselines.apply(headers=headers).get() == {"observed": 0, "baselines": 0, "skipped": 1}
    assert db.all(PerfBaseline) == []
    (seen,) = db.all(NightlyJobObservation)
    assert (seen.last_attempt_slot_at, seen.last_success_slot_at) == (slot, None)


@pytest.mark.xfail(strict=True, reason=(
    "BUG: services/perf_regression_service.py refresh_baselines reads 5000 results ordered by created_at and then goes "
    "on with 'created_at > last one'. The results of one run share created_at, so the rest of the run at the cut is "
    "never counted: after the feature is switched on, those tests are missing history for ever"))
def test_a_backlog_larger_than_one_batch_is_counted_completely(db, monkeypatch):
    monkeypatch.setattr("app.services.perf_regression_service._REFRESH_BATCH_SIZE", 2)
    db.add(FeatureFlag(key="perf_regression_detection", enabled_global=True, rollout_percent=100))
    _run_with(db, db.project("shop"), basket=10, checkout=20, login=30)
    for _night in range(3):
        tasks.refresh_perf_baselines.apply().get()
    assert {baseline.test_fingerprint for baseline in db.all(PerfBaseline)} == {"basket", "checkout", "login"}


# ── authored test cases that say the same ────────────────────────────────────


def _authored(db: WorkerDb, project: uuid.UUID, *titles: str) -> None:
    db.add(*[ManagedTestCase(id=uuid.uuid4(), project_id=project, title=title, status="approved",
                             steps=[{"step_number": 1, "action": "open the basket", "expected_result": "it opens"}],
                             created_at=EARLIER + timedelta(minutes=index)) for index, title in enumerate(titles)])


def test_the_nightly_duplicate_scan_gives_every_project_its_own_task(db, monkeypatch):
    queued: list[dict[str, Any]] = []
    monkeypatch.setattr(tasks.run_duplicate_detection, "delay", lambda **kwargs: queued.append(kwargs))
    projects = {str(db.project("shop")), str(db.project("bank"))}
    assert tasks.run_duplicate_detection.run() == {"mode": "fan_out", "projects_enqueued": 2}
    assert {kwargs["project_id"] for kwargs in queued} == projects


def test_a_duplicate_scan_saves_the_pairs_of_its_own_project(db):
    shop, bank = db.project("shop"), db.project("bank")
    for project in (shop, bank):
        _authored(db, project, "Pay with a saved card", "Pay with a saved card", "Reset the password by e-mail")
    result = tasks.run_duplicate_detection.run(project_id=str(shop))
    assert (result["projects_scanned"], result["cases_scanned"], result["errors"]) == (1, 3, 0)
    assert result["candidates_created"] == 1 and result["sampled_projects"] == 0
    assert [(pair.project_id, pair.band) for pair in db.all(DuplicateTestCaseCandidate)] == [(shop, "exact")]


def test_a_duplicate_scan_says_when_it_did_not_look_at_every_case(db, monkeypatch):
    monkeypatch.setattr("app.services.duplicate_detection_service._MAX_CASES_PER_PROJECT", 2)
    shop = db.project("shop")
    _authored(db, shop, "Pay with a saved card", "Reset the password by e-mail", "Pay with a saved card")
    result = tasks.run_duplicate_detection.run(project_id=str(shop))
    assert (result["cases_scanned"], result["sampled_projects"], result["candidates_created"]) == (2, 1, 0)


def test_a_duplicate_scan_that_breaks_is_counted_and_saves_nothing(db, monkeypatch):
    def broken(_views: Any) -> None:
        raise MemoryError("too many pairs")

    monkeypatch.setattr("app.services.duplicate_detection_service._generate_candidate_pairs", broken)
    shop = db.project("shop")
    _authored(db, shop, "Pay with a saved card", "Pay with a saved card")
    result = tasks.run_duplicate_detection.run(project_id=str(shop))
    assert (result["errors"], result["projects_scanned"], result["candidates_created"]) == (1, 0, 0)
    assert db.all(DuplicateTestCaseCandidate) == []
    assert {case.dup_fingerprint for case in db.all(ManagedTestCase)} == {None}


# ── a run that was expected and did not come ─────────────────────────────────


def _expects_a_run_an_hour_ago(db: WorkerDb, project: uuid.UUID) -> datetime:
    deadline = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(hours=1)
    db.add(RunCadence(project_id=project, mode="weekly", weekdays=127, expected_by=time(deadline.hour, deadline.minute),
                      timezone="UTC", grace_minutes=0, effective_from=deadline - timedelta(days=3),
                      checked_through=deadline - timedelta(hours=1)))
    return deadline


def test_a_missed_run_is_announced_once_however_often_the_check_runs(db):
    shop, closed = db.project("shop"), db.project("closed", active=False)
    reader = uuid.uuid4()
    db.add(User(id=reader, email="ana@example.test", username="ana", hashed_password="-"),
           ProjectMember(user_id=reader, project_id=shop),
           NotificationPreference(user_id=reader, project_id=shop, channel="email", enabled=True, events=["run.missed"]))
    deadline = _expects_a_run_an_hour_ago(db, shop)
    _expects_a_run_an_hour_ago(db, closed)

    first, second = (tasks.check_run_cadences.apply().get() for _ in range(2))

    assert (first["projects"], first["missed"], first["alerts"], first["failed"]) == (1, 1, 1, 0)
    assert (second["missed"], second["alerts"], second["failed"]) == (0, 0, 0)
    (window,) = db.all(RunCadenceWindow)
    assert (window.outcome, window.deadline) == ("missed", deadline)
    (message,) = db.all(NotificationLog)
    assert (message.user_id, message.project_id, message.event_type) == (reader, shop, "run.missed")


def test_a_run_that_came_in_time_is_not_announced(db):
    shop = db.project("shop")
    deadline = _expects_a_run_an_hour_ago(db, shop)
    db.add(RunRow(id=uuid.uuid4(), project_id=shop, build_number="7", created_at=deadline - timedelta(minutes=5)))
    outcome = tasks.check_run_cadences.apply().get()
    assert (outcome["decided"], outcome["missed"], outcome["alerts"]) == (1, 0, 0)
    assert [window.outcome for window in db.all(RunCadenceWindow)] == ["met"]


# ── models that learn from what people decided ───────────────────────────────


@pytest.mark.parametrize("result", [
    {"status": "insufficient_data", "sample_count": 12},
    {"status": "below_threshold", "auc": 0.61, "sample_count": 240},
    {"status": "error", "message": "ML dependencies not installed"},
], ids=lambda result: result["status"])
def test_flaky_model_training_reports_why_there_is_no_new_model(db, monkeypatch, result):
    async def train() -> dict[str, Any]:
        return dict(result)

    monkeypatch.setattr("app.services.ml.flaky_confidence.train_flaky_confidence_model", train)
    outcome = tasks.train_flaky_confidence_model.apply()
    assert outcome.successful() and outcome.result == result


@pytest.mark.parametrize("audit_works", [True, False])
def test_a_trained_classifier_is_reported_even_if_the_audit_entry_cannot_be_written(db, monkeypatch, audit_works):
    result = {"status": "trained", "version": "20260504", "accuracy": 0.91, "sample_count": 300}

    async def train(*, task_id: str, triggered_by: str) -> SimpleNamespace:
        return SimpleNamespace(result=result, audit={
            "setting_key": "ml_classifier", "action": "trained", "changed_fields": [f"by:{triggered_by}"]})

    async def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise ConnectionError("postgres went away")

    monkeypatch.setattr("app.services.ml.training_job.run_training_job", train)
    if not audit_works:
        monkeypatch.setattr("app.services.settings_audit_service.log_settings_change", refuse)
    assert tasks.train_ml_classifier.apply(kwargs={"triggered_by": "user:ana"}).get() == result
    entries = [(row.setting_key, row.action, row.changed_fields) for row in db.all(SettingsAuditLog)]
    assert entries == ([("ml_classifier", "trained", ["by:user:ana"])] if audit_works else [])


# ── two models compared on the same input ────────────────────────────────────


@pytest.fixture
def advisory_locks(db):
    """PostgreSQL's transaction lock as a no-op: these tests run one task at a time."""
    async def register() -> None:
        async with db.engine.connect() as connection:
            raw = await connection.get_raw_connection()
            await raw.driver_connection.create_function("pg_advisory_xact_lock", 1, lambda _key: None)

    db.run(register())


def _keep_pair(project: uuid.UUID, sample: str, tokens: int, budget: int = 1_000) -> dict[str, Any]:
    return tasks.persist_ai_eval_shadow_pair.run(
        project_id=str(project), agent_id="summary", sample_key=sample, incumbent_tier="llm", candidate_tier="slm",
        incumbent_output={"text": "Two tests failed"}, candidate_output={"text": "2 failures"},
        incumbent_tokens=tokens, candidate_tokens=0, daily_token_budget=budget)


def test_a_sampled_pair_is_kept_for_labelling_until_the_project_has_used_its_budget(db, advisory_locks):
    shop, bank = db.project("shop"), db.project("bank")
    kept = _keep_pair(shop, "a", 600)
    assert _keep_pair(shop, "b", 401) == {"stored": False, "pair_id": None}, "over the budget of the day"
    assert _keep_pair(shop, "c", 400)["stored"] and _keep_pair(bank, "a", 1_000)["stored"], "exactly at it, and elsewhere"
    pairs = {(pair.project_id, pair.sample_key): pair for pair in db.all(AIEvalShadowPair)}
    assert set(pairs) == {(shop, "a"), (shop, "c"), (bank, "a")}
    first = pairs[shop, "a"]
    assert (str(first.id), first.label_status, first.total_tokens) == (kept["pair_id"], "pending", 600)
    assert first.incumbent_output == {"text": "Two tests failed"}


# ── failures name their kind, never the connection string ────────────────────


def _broken(*_args: Any, **_kwargs: Any) -> Any:
    raise ConnectionError("could not connect to db.internal:5432")


@pytest.mark.parametrize(("task", "args", "breaks", "message"), [
    (tasks.reconcile_stale_eval_runs, [], "app.services.ai_eval_runner.reconcile_stale_runs", "eval run reconcile failed"),
    (tasks.expire_unlabelled_shadow_pairs, [], "app.services.shadow_pair_service.expire_unlabelled_batch",
     "shadow pair expiry failed"),
    (tasks.run_candidate_evaluation, [str(uuid.UUID(int=7))], "app.db.postgres.get_session_factory",
     "candidate evaluation failed"),
], ids=["reconcile", "expiry", "candidate evaluation"])
def test_an_evaluation_job_that_fails_does_not_publish_the_database_address(db, monkeypatch, task, args, breaks, message):
    monkeypatch.setattr(breaks, _broken)
    outcome = task.apply(args=args)
    assert outcome.failed() and str(outcome.result) == f"ConnectionError: {message}"
    assert "db.internal" not in str(outcome.traceback).split("RuntimeError")[-1]


def test_a_weekly_debt_review_that_could_not_be_sent_is_a_failed_task(db, monkeypatch):
    monkeypatch.setattr("app.services.flaky_debt_review.deliver_flaky_debt_reviews", _broken)
    assert tasks.dispatch_weekly_flaky_debt_reviews.apply().failed()
