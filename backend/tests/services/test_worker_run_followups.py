"""Work a finished run leaves behind: suite comparisons, invoked agents, webhooks, abandoned live sessions."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.postgres import AgentInvocation, AppSetting, LiveSession, TestCase, TestRun
from app.services.pipeline_cancellation import PipelineCancelled
from app.worker import tasks
from tests.worker_task_fakes import LockRedis, TaskDb


@pytest.fixture
def db(monkeypatch):
    database = TaskDb(["projects", "app_settings", "test_runs", "test_cases", "agent_invocations", "live_sessions"],
                      monkeypatch)
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda redis=LockRedis(): redis)
    yield database
    database.close()


async def _stage(session: Any, key: str) -> None:
    session.add(AppSetting(key=key, value={}))
    await session.flush()


def _keys(db: TaskDb) -> set[str]:
    return {row.key for row in db.all(AppSetting)}


# ── suite comparisons ────────────────────────────────────────────────────────


@pytest.fixture
def suites(db, monkeypatch):
    """A run with three suites; each service call stages a row named after its suite."""
    box = SimpleNamespace(run=uuid.uuid4(), project=db.project("a"), no_baseline=set(), broken=set(), gap=set(),
                          ready=set(), capped=False, reports=[])
    db.add(TestRun(id=box.run, project_id=box.project, build_number="b", primary_suite_name=" API "),
           *[TestCase(id=uuid.uuid4(), test_run_id=box.run, test_fingerprint=name, test_name=name, status="PASSED",
                      suite_name=suite) for name, suite in (("t1", "api"), ("t2", "checkout"), ("t3", "web"),
                                                            ("t4", "  "), ("t5", None))])

    async def pair(_db: Any, *, suite_name: str, **_kw: Any) -> Any:
        if suite_name.lower() in box.no_baseline:
            raise LookupError("first run")
        return (SimpleNamespace(id=uuid.uuid4(), branch="main"), SimpleNamespace(id=box.run, branch="main"))

    async def ready(_db: Any, *, suite_name: str, **_kw: Any) -> bool:
        return suite_name.lower() in box.ready

    async def compare(_db: Any, _left: Any, _right: Any, *, suite_name: str, **_kw: Any) -> dict[str, Any]:
        return {"data_gap": suite_name.lower() in box.gap}

    async def cap(_pid: uuid.UUID) -> Any:
        return SimpleNamespace(action="ALLOW", mode_override=None, is_capped=lambda: box.capped)

    async def generate(session: Any, *, suite_name: str, deterministic_only: bool, **_kw: Any) -> None:
        name = suite_name.lower()
        await _stage(session, f"report:{name}")
        box.reports.append((name, deterministic_only))
        if name in box.broken:
            raise RuntimeError("model down")
        box.ready.add(name)

    async def failed(session: Any, *, suite_name: str, **_kw: Any) -> None:
        if await session.get(AppSetting, f"failed:{suite_name.lower()}") is None:
            await _stage(session, f"failed:{suite_name.lower()}")

    monkeypatch.setattr("app.services.run_compare_service.resolve_suite_pair_for_run", pair)
    monkeypatch.setattr("app.services.run_compare_service.compare_runs", compare)
    monkeypatch.setattr("app.services.run_compare_ai_service.is_report_ready", ready)
    monkeypatch.setattr("app.services.run_compare_ai_service.generate_and_save_report", generate)
    monkeypatch.setattr("app.services.run_compare_ai_service.mark_failed", failed)
    monkeypatch.setattr("app.services.llm_cost_budget.check_and_apply_cap", cap)
    return box


def _precompute(box: SimpleNamespace) -> Any:
    return tasks.precompute_suite_comparisons_for_run.apply(args=[str(box.run), str(box.project)])


def test_each_suite_is_compared_once_whatever_the_spelling_and_blank_names_are_ignored(db, suites):
    result = _precompute(suites).get()
    assert (result["generated"], result["deterministic_fallbacks"]) == (3, 0)
    assert sorted(name for name, _ in suites.reports) == ["api", "checkout", "web"]
    assert _keys(db) == {"report:api", "report:checkout", "report:web"}
    again = _precompute(suites).get()
    assert (again["generated"], again["already_ready"], len(suites.reports)) == (0, 3, 3)


def test_suites_that_cannot_be_compared_are_counted_apart(suites):
    suites.no_baseline, suites.gap = {"api"}, {"web"}
    result = _precompute(suites).get()
    assert (result["generated"], result["skipped_no_baseline"], result["skipped_incomplete"]) == (1, 1, 1)


def test_over_the_budget_the_report_is_written_without_a_model(suites):
    suites.capped = True
    assert _precompute(suites).get()["deterministic_fallbacks"] == 3
    assert {deterministic for _, deterministic in suites.reports} == {True}


def test_one_broken_suite_is_recorded_retried_and_does_not_cost_the_others(db, suites):
    suites.broken = {"checkout"}
    outcome = _precompute(suites)
    assert outcome.failed() and "checkout" in str(outcome.result) and "web" not in str(outcome.result)
    assert _keys(db) == {"report:api", "report:web", "failed:checkout"}
    names = [name for name, _ in suites.reports]
    assert names.count("web") == 1 and names.count("checkout") > 1, "a retry repeats only the failed suite"


# ── an agent invoked by a person ─────────────────────────────────────────────


@pytest.fixture
def invoked(db, monkeypatch):
    box = SimpleNamespace(calls=[], error=None, scheduled=None)

    def pipeline(kind: str) -> Any:
        async def run(**kwargs: Any) -> dict[str, Any]:
            box.calls.append((kind, kwargs))
            if box.error:
                raise box.error
            return {"completed_stages": ["summary"]}

        return run

    async def schedule(**_kw: Any) -> Any:
        return box.scheduled

    monkeypatch.setattr("app.agents.workflow.run_offline_pipeline", pipeline("offline"))
    monkeypatch.setattr("app.agents.workflow.run_deep_pipeline", pipeline("deep"))
    monkeypatch.setattr(tasks, "_schedule_pipeline_retry", schedule)
    return box


def _invocation(db: TaskDb, **values: Any) -> str:
    pid, run_id, invocation_id = db.project(uuid.uuid4().hex[:8]), uuid.uuid4(), uuid.uuid4()
    db.add(TestRun(id=run_id, project_id=pid, build_number="b9"),
           AgentInvocation(**{"id": invocation_id, "project_id": pid, "test_run_id": run_id, "agent_id": "summary",
                              "pipeline_run_id": uuid.uuid4(), "stage_name": "summary", "workflow_type": "offline",
                              "cancel_requested": False, **values}))
    return str(invocation_id)


@pytest.mark.parametrize("kind", ["offline", "deep"])
def test_an_invocation_runs_its_own_stage_under_the_id_the_api_returned(kind, db, invoked):
    pipeline_id = uuid.uuid4()
    invocation = _invocation(db, workflow_type=kind, pipeline_run_id=pipeline_id)
    assert tasks.run_agent_invocation.apply(args=[invocation]).get()["completed_stages"] == ["summary"]
    [(ran, kwargs)] = invoked.calls
    assert (ran, kwargs["invocation_stage"], kwargs["build_number"]) == (kind, "summary", "b9")
    assert kwargs["pipeline_run_id"] == str(pipeline_id) and kwargs["create_if_missing"] is True


def test_a_cancelled_or_unknown_invocation_does_not_run(db, invoked):
    cancelled = _invocation(db, cancel_requested=True)
    assert tasks.run_agent_invocation.apply(args=[cancelled]).get()["status"] == "cancelled"
    assert tasks.run_agent_invocation.apply(args=[str(uuid.uuid4())]).get()["status"] == "not_found"
    assert invoked.calls == []


def test_a_failed_invocation_reports_its_retry_or_fails_without_the_message(db, invoked):
    invocation = _invocation(db)
    invoked.error, invoked.scheduled = RuntimeError("private detail"), {"next_attempt": 2}
    result = tasks.run_agent_invocation.apply(args=[invocation]).get()
    assert (result["retry_scheduled"], result["next_attempt"]) == (True, 2)
    invoked.scheduled = None
    outcome = tasks.run_agent_invocation.apply(args=[invocation])
    assert outcome.failed() and str(outcome.result) == "RuntimeError: agent invocation failed"
    invoked.error = PipelineCancelled("stopped")
    assert tasks.run_agent_invocation.apply(args=[invocation]).get()["status"] == "cancelled"


# ── outbound webhooks ────────────────────────────────────────────────────────


@pytest.mark.parametrize("answer", [{"retry": True}, ConnectionError("database down")])
def test_a_webhook_is_retried_by_exactly_one_owner(answer, monkeypatch):
    calls: list[Any] = []

    async def deliver(_delivery: uuid.UUID, *, dispatch_token: uuid.UUID | None) -> dict[str, Any]:
        calls.append(dispatch_token)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("app.services.webhook_service.deliver", deliver)
    leased = tasks.deliver_webhook.apply(args=[str(uuid.uuid4()), str(uuid.uuid4())])
    assert leased.get()["deferred_to_relay"] is True and len(calls) == 1, "the relay owns a leased delivery"
    calls.clear()
    assert tasks.deliver_webhook.apply(args=[str(uuid.uuid4())]).failed()
    assert calls == [None] * 6, "without a lease Celery retries five times"


# ── live sessions nobody closed ──────────────────────────────────────────────


def test_one_session_that_cannot_be_closed_does_not_keep_the_others_open(db, monkeypatch):
    pid, started = db.project("a"), datetime(2020, 1, 1, tzinfo=timezone.utc)
    bad, good, done = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    db.add(*[LiveSession(id=sid, project_id=pid, run_id=str(sid), client_name="c", status=status, started_at=started,
                         session_token_hash=str(sid))
             for sid, status in ((bad, "active"), (good, "active"), (done, "completed"))])
    bumped: list[Any] = []

    async def no_state(_run_id: str) -> None:
        return None

    async def close(session: Any, session_id: str) -> uuid.UUID:
        (await session.get(LiveSession, uuid.UUID(session_id))).status = "completed"
        await session.flush()
        if session_id == str(bad):
            raise RuntimeError("counter mismatch")
        return pid

    async def quiet(*_a: Any, **_kw: Any) -> None:
        return None

    async def bump(projects: list[Any]) -> None:
        bumped.extend(projects)

    monkeypatch.setattr("app.streams.live_run_state.RedisLiveRunState.get", no_state)
    monkeypatch.setattr("app.services.stream_service.close_session", close)
    monkeypatch.setattr("app.services.stream_service.finalize_closed_session_redis", quiet)
    monkeypatch.setattr("app.worker.downstream_dispatch.publish_staged_now", quiet)
    monkeypatch.setattr("app.services.cache_service.bump_analytics_epochs", bump)
    result = tasks.close_stale_live_sessions.run()
    assert (result["checked"], result["closed"], result["errors"]) == (2, 1, 1)
    assert {s.id: s.status for s in db.all(LiveSession)} == {
        bad: "active", good: "completed", done: "completed"}, "the failed close is rolled back"
    assert bumped == [pid]


def test_a_beat_task_runs_without_tracing(monkeypatch):
    def broken(_name: str) -> Any:
        raise ImportError("no tracing SDK")

    async def deliver() -> dict[str, int]:
        return {"sent": 1}

    monkeypatch.setattr("app.core.tracing.get_tracer", broken)
    monkeypatch.setattr("app.services.flaky_debt_review.deliver_flaky_debt_reviews", deliver)
    assert tasks.dispatch_weekly_flaky_debt_reviews.apply().get() == {"sent": 1}
