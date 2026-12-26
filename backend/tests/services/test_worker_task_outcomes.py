"""Analysis, pipeline, evaluation and relay tasks: retry, give up, report, release the lock, leave no half-write.

Tasks run through ``.apply()``, so Celery's own retry machinery decides how
often the body runs and which exception ends it; nothing here fakes ``retry``.
"""
from __future__ import annotations

import importlib
import logging
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.postgres import AppSetting, TestCase, TestStrategy
from app.worker import tasks
from tests.session_factory_fakes import use_sessions
from tests.worker_task_fakes import LockRedis, TaskDb


@pytest.fixture
def db(monkeypatch):
    # users, test_case_audit_logs: the strategy task looks its author up and, when found, audits the new strategy.
    database = TaskDb(
        ["projects", "app_settings", "test_cases", "test_strategies", "test_strategy_versions", "managed_test_cases",
         "users", "test_case_audit_logs"], monkeypatch)
    yield database
    database.close()


@pytest.fixture
def redis(monkeypatch):
    fake = LockRedis()
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: fake)
    return fake


async def _stage(session: Any, key: str) -> None:
    session.add(AppSetting(key=key, value={}))
    await session.flush()


def _keys(db: TaskDb) -> set[str]:
    return {row.key for row in db.all(AppSetting)}


# ── analysis of one test ─────────────────────────────────────────────────────


@pytest.fixture
def classifier(monkeypatch):
    box = SimpleNamespace(calls=[], error=None)

    async def classify(**kwargs: Any) -> dict[str, Any]:
        box.calls.append(kwargs)
        if box.error:
            raise box.error
        return {"confidence_score": 88, "failure_category": "PRODUCT_BUG"}

    monkeypatch.setattr("app.services.analysis_router.classify_test", classify)
    return box


def test_live_analysis_classifies_the_stored_failure_text(db, classifier):
    case_id, run_id = uuid.uuid4(), uuid.uuid4()
    db.add(TestCase(id=case_id, test_run_id=run_id, test_fingerprint="f", test_name="test_pay", status="FAILED",
                    error_message="AssertionError: 402", stack_trace="pay.py:9", suite_name="checkout",
                    duration_ms=1200))
    args = [str(case_id), "test_pay", str(run_id), "p1"]
    assert tasks.run_live_test_analysis.apply(args=args).get()["confidence_score"] == 88
    [call] = classifier.calls
    assert call["test_case"]["error_message"] == "AssertionError: 402"
    assert (call["test_case"]["stack_trace"], call["test_case"]["suite_name"]) == ("pay.py:9", "checkout")
    assert call["test_case"]["duration_ms"] == 1200
    assert call["run_context"] == {"run_id": str(run_id), "project_id": "p1"}


def test_live_analysis_still_runs_when_the_failure_text_cannot_be_read(classifier, monkeypatch):
    def refuse() -> Any:
        raise ConnectionError("database down")

    use_sessions(monkeypatch, refuse)
    assert tasks.run_live_test_analysis.apply(args=[str(uuid.uuid4()), "t", "r", "p"]).successful()
    assert classifier.calls[0]["test_case"]["test_name"] == "t"
    assert not classifier.calls[0]["test_case"].get("error_message")


def test_a_failing_classifier_is_retried_twice_then_reported(db, classifier):
    classifier.error = TimeoutError("model timeout")
    outcome = tasks.run_live_test_analysis.apply(args=[str(uuid.uuid4()), "t", "r", "p"])
    assert isinstance(outcome.result, TimeoutError) and len(classifier.calls) == 3
    classifier.calls.clear()
    outcome = tasks.run_ai_analysis.apply(args=["c1", "t"])
    assert isinstance(outcome.result, TimeoutError) and len(classifier.calls) == 3


def test_offline_analysis_builds_the_run_context_from_the_case_unless_one_is_given(classifier):
    tasks.run_ai_analysis.apply(args=["c1", "t"], kwargs={
        "run_id": "r1", "project_id": "p1", "history": {"fail_count": 3}, "mode": "rules"}).get()
    tasks.run_ai_analysis.apply(args=["c1", "t"], kwargs={"run_context": {"run_id": "r2", "hints": []}}).get()
    derived, given = classifier.calls
    assert derived["run_context"] == {"run_id": "r1", "project_id": "p1"}
    assert derived["history"] == {"fail_count": 3} and derived["mode"] == "rules"
    assert given["run_context"] == {"run_id": "r2", "hints": []} and "run_context" not in given["test_case"]


# ── the agent pipeline ───────────────────────────────────────────────────────


class PipelineFailed(RuntimeError):
    pipeline_run_id = "pipe-1"


@pytest.fixture
def pipeline(redis, monkeypatch):
    box = SimpleNamespace(runs=0, scheduled=None, asked=[], activity=[], error=PipelineFailed("private detail"))

    async def run(**_kw: Any) -> dict[str, Any]:
        box.runs += 1
        raise box.error

    async def schedule(**kwargs: Any) -> Any:
        box.asked.append(kwargs)
        return box.scheduled

    async def activity(event: str, **kwargs: Any) -> None:
        box.activity.append((event, kwargs["context"]))

    monkeypatch.setattr("app.agents.workflow.run_offline_pipeline", run)
    monkeypatch.setattr(tasks, "_schedule_pipeline_retry", schedule)
    monkeypatch.setattr(tasks, "_record_worker_activity", activity)
    return box


RUN = "11111111-1111-4111-8111-111111111111"
PIPELINE_ARGS = {"test_run_id": RUN, "project_id": str(uuid.uuid4()), "build_number": "b1"}


def test_a_retryable_pipeline_failure_reports_the_schedule_and_keeps_the_lock(redis, pipeline):
    pipeline.scheduled = {"next_attempt": 2}
    result = tasks.run_agent_pipeline.apply(kwargs=PIPELINE_ARGS).get()
    assert result == {"completed_stages": [], "error_count": 1, "retry_scheduled": True, "next_attempt": 2}
    assert pipeline.asked[0]["pipeline_run_id"] == "pipe-1"
    assert list(redis.data) == [f"testlookup:dedup:pipeline:{RUN}:offline"]
    assert redis.stream == [] and pipeline.activity == [], "the run has not failed while a retry is pending"


def test_a_pipeline_out_of_retries_frees_the_run_and_is_parked_without_the_message(redis, pipeline):
    outcome = tasks.run_agent_pipeline.apply(kwargs={**PIPELINE_ARGS, "requested_by": "u1"})
    assert str(outcome.result) == "PipelineFailed: agent pipeline failed"
    assert redis.data == {}, "the next trigger must not be dropped as a duplicate"
    [entry] = redis.stream
    assert entry["task_name"] == "app.worker.tasks.run_agent_pipeline" and RUN in entry["kwargs"]
    assert "private detail" not in str(entry) and "private detail" not in str(pipeline.activity)
    assert pipeline.activity == [("analysis.failed", {"error": "PipelineFailed", "workflow_type": "offline"})]


def test_a_second_automatic_trigger_of_the_same_run_does_not_run_it_again(redis, pipeline):
    redis.data[f"testlookup:dedup:pipeline:{RUN}:offline"] = "another-task"
    assert tasks.run_agent_pipeline.apply(kwargs=PIPELINE_ARGS).successful()
    assert pipeline.runs == 0
    assert redis.data == {f"testlookup:dedup:pipeline:{RUN}:offline": "another-task"}


# ── the suite owner's e-mail ─────────────────────────────────────────────────


OWNER = {"to_email": "owner@example.test", "test_name": "test_pay", "fail_count": 4, "days": 7,
         "project_id": str(uuid.uuid4())}


@pytest.fixture
def mail(db, redis, monkeypatch):
    box = SimpleNamespace(sent=[], error=None, content=("Recurring failure", "body", {"build_number": "b1"}))

    async def prepare(_db: Any, **kwargs: Any) -> Any:
        assert str(kwargs["project_id"]) == OWNER["project_id"]
        return box.content

    async def send(**kwargs: Any) -> None:
        box.sent.append(kwargs)
        if box.error and len(box.sent) <= box.error[0]:
            raise box.error[1]

    monkeypatch.setattr("app.services.notification.suite_owner_email.prepare_suite_owner_email", prepare)
    monkeypatch.setattr("app.services.notification.email_service.send_notification", send)
    return box


def test_a_double_click_sends_the_owner_one_email(mail, redis):
    assert tasks.notify_test_suite_owner.apply(kwargs=OWNER).get()["queued"] is True
    assert tasks.notify_test_suite_owner.apply(kwargs=OWNER).get() == {"queued": False, "reason": "deduplicated"}
    assert len(mail.sent) == 1 and "owner@example.test" in str(mail.sent[0])
    assert list(redis.ttl.values()) == [300], "the window is five minutes"
    tasks.notify_test_suite_owner.apply(kwargs={**OWNER, "test_name": "test_other"}).get()
    assert len(mail.sent) == 2, "another test is another e-mail"


def test_a_failed_send_releases_the_window_so_the_retry_really_sends(mail):
    mail.error = (1, ConnectionError("smtp down"))
    assert tasks.notify_test_suite_owner.apply(kwargs=OWNER).get()["queued"] is True
    assert len(mail.sent) == 2


def test_an_owner_who_lost_access_gets_nothing(mail):
    mail.content = None
    result = tasks.notify_test_suite_owner.apply(kwargs=OWNER).get()
    assert result["queued"] is False and mail.sent == []


# ── the dedup lock ───────────────────────────────────────────────────────────


async def test_only_the_owner_can_retake_or_release_a_lock(redis):
    assert await tasks._is_duplicate("k", ttl=10, owner="task-1") is False
    assert await tasks._is_duplicate("k", ttl=99, owner="task-1") is False and redis.ttl["k"] == 99
    assert await tasks._is_duplicate("k", owner="task-2") is True
    assert await tasks._is_duplicate("k") is True
    await tasks._release_duplicate_lock("k", "task-2")
    assert redis.data == {"k": "task-1"}
    await tasks._release_duplicate_lock("k", "task-1")
    assert redis.data == {}


# ── comparison report, search index, strategy ────────────────────────────────


@pytest.fixture
def compare(db, redis, monkeypatch):
    box = SimpleNamespace(payload={"data_gap": False}, error=None, selections=[])

    async def compare_runs(_db: Any, _left: Any, _right: Any, **kwargs: Any) -> dict[str, Any]:
        box.selections.append(kwargs["selection"])
        return box.payload

    async def generate(session: Any, **_kw: Any) -> dict[str, str]:
        await _stage(session, "report")
        if box.error:
            raise box.error
        return {"status": "ready"}

    async def failed(session: Any, *, error_message: str, **_kw: Any) -> None:
        if await session.get(AppSetting, "failed") is None:
            session.add(AppSetting(key="failed", value={"error": error_message}))

    async def close(session: Any, **_kw: Any) -> None:
        await _stage(session, "closed")

    monkeypatch.setattr("app.services.run_compare_service.compare_runs", compare_runs)
    monkeypatch.setattr("app.services.run_compare_ai_service.generate_and_save_report", generate)
    monkeypatch.setattr("app.services.run_compare_ai_service.mark_failed", failed)
    monkeypatch.setattr("app.services.run_compare_ai_service.close_incomplete_request", close)
    return box


def _compare(suite: str | None = None) -> Any:
    return tasks.generate_run_compare_report.apply(kwargs={
        "project_id": str(uuid.uuid4()), "left_run_id": str(uuid.uuid4()), "right_run_id": str(uuid.uuid4()),
        "suite_name": suite})


def test_a_comparison_report_is_committed_and_scoped_to_the_suite(db, compare):
    assert _compare("checkout").get() == {"status": "ready"} and _keys(db) == {"report"}
    assert (compare.selections[0]["scope"], compare.selections[0]["suite_name"]) == ("suite", "checkout")


def test_a_comparison_with_missing_detail_is_closed_without_calling_the_model(db, compare):
    compare.payload = {"data_gap": True}
    assert _compare().get()["reason"] == "comparison_detail_incomplete" and _keys(db) == {"closed"}


def test_a_failed_comparison_keeps_no_half_report_and_reaches_the_dead_letter_stream_once(db, compare, redis):
    compare.error = RuntimeError("model unavailable")
    assert _compare().failed()
    [row] = db.all(AppSetting)
    assert (row.key, row.value) == ("failed", {"error": "model unavailable"})
    assert [e["task_name"] for e in redis.stream] == ["app.worker.tasks.generate_run_compare_report"]
    assert len(compare.selections) == 2


def test_an_unmeasured_reindex_is_not_reported_as_zero_documents(db, monkeypatch):
    seen: list[tuple[str, Any]] = []
    count: list[int | None] = [None]

    def index(name: str) -> Any:
        async def run(_db: Any, *, project_id: Any) -> int | None:
            seen.append((name, project_id))
            return count[0]

        return run

    monkeypatch.setattr("app.services.semantic_search.index_test_cases", index("full"))
    monkeypatch.setattr("app.services.semantic_search.index_incremental", index("incremental"))
    partial = tasks.reindex_search.apply(kwargs={"project_id": "p1"}).get()
    assert (partial["indexed_count"], partial["indexing_measured"]) == (None, False)
    outcome = tasks.reindex_search.apply(kwargs={"full": True})
    assert outcome.failed(), "a full rebuild that measured nothing did not complete"
    count[0] = 0
    done = tasks.reindex_search.apply(kwargs={"full": True}).get()
    assert (done["indexed_count"], done["indexing_measured"], done["mode"]) == (0, True, "full")
    assert seen[0] == ("incremental", "p1") and seen[-1] == ("full", None)


@pytest.fixture
def strategist(db, monkeypatch):
    box = SimpleNamespace(answer='{"objective": "ship safely", "exit_criteria": ["no P1"]}', calls=0)

    async def run_tool(_tool: Any, _payload: Any, _project_id: str) -> str:
        box.calls += 1
        return box.answer

    monkeypatch.setattr("app.services.test_case_ai_agent.run_tool_for_project", run_tool)
    return box


def _strategy(pid: uuid.UUID, author: uuid.UUID) -> Any:
    return tasks.generate_ai_strategy_task.apply(kwargs={
        "project_id": str(pid), "author_id": str(author), "project_context": "payments"})


def test_a_generated_strategy_is_a_draft_of_its_project_and_author(db, strategist):
    pid, author = db.project("a"), uuid.uuid4()
    _strategy(pid, author).get()
    [row] = db.all(TestStrategy)
    assert (row.project_id, row.created_by_id, row.status) == (pid, author, "draft")
    assert (row.objective, row.exit_criteria, row.ai_generated) == ("ship safely", ["no P1"], True)


@pytest.mark.parametrize("answer, calls, sentence", [
    ('{"error": "connection refused by 10.0.0.7"}', 2, tasks.AI_STRATEGY_BUSY),
    ('{"error": "401 unauthorized"}', 1, tasks.AI_STRATEGY_NO_ANSWER),
    ('["not", "an", "object"]', 1, tasks.AI_STRATEGY_NO_ANSWER),
], ids=["may-pass-on-retry", "refused", "not-an-object"])
def test_a_failed_model_call_is_a_failed_task_that_saves_nothing(db, strategist, answer, calls, sentence):
    """The page shows the task's own sentence, so the provider's error text must not be in it."""
    strategist.answer = answer
    pid, author = db.project("a"), uuid.uuid4()
    outcome = _strategy(pid, author)
    assert outcome.failed() and type(outcome.result) is tasks.AIPlanNotBuilt
    assert str(outcome.result) == sentence and strategist.calls == calls
    assert db.all(TestStrategy) == []


# ── the scheduled evaluation ─────────────────────────────────────────────────


def _log_level(monkeypatch: pytest.MonkeyPatch, level: int) -> None:
    monkeypatch.setattr(tasks.logger, "level", level)
    tasks.logger.manager._clear_cache()


@pytest.fixture
def evaluation(db, monkeypatch):
    from app.services.eval_verdict import EvalVerdict

    box = SimpleNamespace(statuses=[EvalVerdict.PASS], overall=EvalVerdict.PASS, order=[], change_id=None)

    async def seed(_db: Any) -> list[str]:
        box.order.append("seed")
        return ["golden"]

    async def gate(session: Any, *, change_id: str, **_kw: Any) -> dict[str, Any]:
        box.order.append("gate")
        box.change_id = change_id
        await _stage(session, change_id)
        return {"status": box.overall, "gate_results": [{"status": s} for s in box.statuses], "blocking_gates": []}

    async def rows(_db: Any, **_kw: Any) -> list[int]:
        return [1, 2]

    async def drift(session: Any) -> dict[str, Any]:
        await _stage(session, "drift")
        return {"agents": 3, "reports": ["long"]}

    monkeypatch.setattr("app.services.eval_gate_service.ensure_golden_datasets", seed)
    monkeypatch.setattr("app.services.eval_gate_service.evaluate_agent_stack_release_gate", gate)
    monkeypatch.setattr("app.services.eval_gate_service.persist_nightly_eval_runs", rows)
    monkeypatch.setattr("app.services.reviewer_quality_service.run_nightly_reviewer_quality", rows)
    monkeypatch.setattr("app.services.online_drift_service.run_weekly_online_drift", drift)
    yield box
    monkeypatch.undo()
    tasks.logger.manager._clear_cache()


def test_the_scheduled_evaluation_commits_and_tells_unmeasured_from_regressed(db, evaluation):
    from app.services.eval_verdict import EvalVerdict

    summary = tasks.run_scheduled_agent_eval.apply().get()
    assert evaluation.order == ["seed", "gate"] and _keys(db) == {evaluation.change_id}
    assert (summary["status"], summary["signal"], summary["eval_runs_written"]) == ("pass", "pass", 2)

    evaluation.overall = EvalVerdict.FAIL
    evaluation.statuses = [EvalVerdict.INSUFFICIENT_SAMPLES] * 2
    summary = tasks.run_scheduled_agent_eval.apply(kwargs={"change_id": "rel-1"}).get()
    assert (summary["status"], summary["signal"]) == ("fail", "insufficient_samples")
    assert evaluation.change_id == "rel-1"

    evaluation.statuses = [EvalVerdict.INSUFFICIENT_SAMPLES, EvalVerdict.FAIL]
    summary = tasks.run_scheduled_agent_eval.apply(kwargs={"change_id": "rel-2"}).get()
    assert summary["signal"] == "fail", "one real failure is a regression"


@pytest.mark.parametrize("name", ["run_scheduled_agent_eval", "run_weekly_agent_quality_drift"])
def test_the_evaluation_jobs_finish_at_the_log_level_the_worker_runs_at(name, evaluation, monkeypatch):
    _log_level(monkeypatch, logging.INFO)
    getattr(tasks, name).apply().get()


# ── errors that must not carry their message ─────────────────────────────────


@pytest.mark.parametrize("name, service, args", [
    ("resume_agent_pipeline", "app.agents.workflow.resume_pipeline", ["p1"]),
    ("resume_agent_child_investigation", "app.agents.investigator.workflow.resume_investigation", ["i1"]),
    ("relay_run_downstream_outbox", "app.services.run_downstream_outbox.relay_downstream_outbox", []),
    ("recover_waiting_run_finalizations", "app.services.run_downstream_outbox.recover_waiting_finalizations", []),
    ("relay_pending_webhook_deliveries", "app.services.webhook_service.relay_pending_webhook_deliveries", []),
    ("relay_agent_action_dispatch_outbox",
     "app.services.agent_action_ledger_service.relay_action_dispatch_outbox", []),
])
def test_a_relay_fault_fails_the_task_and_names_only_the_error_type(name, service, args, monkeypatch):
    async def fail(*_a: Any, **_kw: Any) -> None:
        raise ConnectionError("https://hooks.example.test/T0/private-path")

    # The module the task will import: after a test that reloads modules, the path can lead to an older copy.
    module, function = service.rsplit(".", 1)
    monkeypatch.setattr(importlib.import_module(module), function, fail)
    outcome = getattr(tasks, name).apply(args=args)
    assert outcome.failed(), "a broken relay must not look like an empty one"
    assert str(outcome.result).startswith("ConnectionError: ") and "private-path" not in str(outcome.result)


@pytest.mark.parametrize("name, service, args", [
    ("run_agent_investigation", "app.agents.investigator.workflow.run_investigation", ["i1"]),
    ("run_agent_child_investigation", "app.agents.investigator.workflow.run_investigation", ["i1"]),
    ("run_fixer_run_task", "app.agents.fixer.workflow.run_fixer_run", ["p1", "f1"]),
    ("relay_agent_child_dispatch_outbox",
     "app.services.cluster_investigation_orchestrator.relay_child_dispatch_outbox", []),
])
def test_work_that_spends_a_budget_is_never_retried_blindly(name, service, args, monkeypatch):
    calls: list[Any] = []

    async def fail(*call: Any, **_kw: Any) -> None:
        calls.append(call)
        raise RuntimeError("model refused")

    monkeypatch.setattr(service, fail)
    assert getattr(tasks, name).apply(args=args).failed()
    assert len(calls) == 1


def test_a_finished_investigation_reports_its_primary_cause(monkeypatch):
    states = iter([{"verdict": {"primary_cause": "expired certificate"}}, None])

    async def run(_investigation_id: str) -> Any:
        return next(states)

    monkeypatch.setattr("app.agents.investigator.workflow.run_investigation", run)
    assert tasks.run_agent_investigation.run("i1")["primary_cause"] == "expired certificate"
    assert tasks.run_agent_child_investigation.run("i2")["primary_cause"] is None


# ── nightly jobs with several steps, probes and the Jira sync ────────────────


def test_quarantine_maintenance_runs_its_passes_in_order_and_reports_each(monkeypatch):
    order: list[str] = []

    def step(name: str, answer: Any) -> Any:
        async def run() -> Any:
            order.append(name)
            return answer

        return run

    base = "app.services.flaky_quarantine_service."
    monkeypatch.setattr(base + "expire_stale_proposals", step("expire", 1))
    monkeypatch.setattr(base + "schedule_pending_rechecks", step("schedule", 2))
    monkeypatch.setattr(base + "run_recheck_cycle",
                        step("recheck", {"released": 3, "re_quarantined": 4, "insufficient_data": 5}))
    monkeypatch.setattr(base + "mark_stale_quarantines", step("stale", 6))

    async def observe(_schedule: Any, _headers: Any, operation: Any) -> Any:
        return await operation()

    monkeypatch.setattr("app.services.nightly_job_observation.observe_nightly_job", observe)
    assert tasks.run_flaky_quarantine_maintenance.run() == {
        "expired": 1, "rechecks_scheduled": 2, "stale_flagged": 6, "released": 3, "re_quarantined": 4,
        "insufficient_data": 5}
    assert order == ["expire", "schedule", "recheck", "stale"]


def test_probe_results_of_the_deployment_and_of_projects_are_stored_together(monkeypatch):
    stored: list[Any] = []

    async def deployment() -> list[Any]:
        return [SimpleNamespace(status="healthy"), SimpleNamespace(status="skipped")]

    async def projects(*, prune: bool) -> list[Any]:
        assert prune is True
        return [SimpleNamespace(status="down")]

    async def persist(results: list[Any], *, prune: bool) -> None:
        stored.append(([r.status for r in results], prune))

    base = "app.services.integration_probe_service."
    monkeypatch.setattr(base + "run_all_probes", deployment)
    monkeypatch.setattr(base + "run_project_probes", projects)
    monkeypatch.setattr(base + "persist_probe_results", persist)
    tasks.run_integration_health_probes.run()
    assert stored == [(["healthy", "skipped", "down"], True)]


def test_jira_statuses_are_committed(db, monkeypatch):
    async def sync(session: Any) -> dict[str, int]:
        await _stage(session, "jira")
        return {"updated": 1}

    monkeypatch.setattr("app.services.defect_jira_service.sync_external_statuses", sync)
    tasks.sync_jira_defect_statuses.run()
    assert _keys(db) == {"jira"}
