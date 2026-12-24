"""Who retries what after a run: transition messages and the agent pipeline.

Tasks run through ``.apply()``, so Celery's own retry rules decide how often a body runs. Pipeline rows are
real; the outbox row is the recording ``Fence`` and Redis the in-memory lock store.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.postgres import AgentPipelineRun
from app.services.notification_transitions import TransitionOrderPending
from app.services.workflow_run_state import public_status
from app.worker import tasks
from tests.services.test_worker_ingest_failures import Fence
from tests.worker_session_fakes import WorkerDb
from tests.worker_task_fakes import LockRedis

RUN, PROJECT = str(uuid.UUID(int=0x51)), str(uuid.UUID(int=0x52))


# ── transition messages ──────────────────────────────────────────────────────


@pytest.fixture
def transitions(monkeypatch):
    box = SimpleNamespace(asked=[], errors=[], stability={"tracked": 0})

    async def track(_run: uuid.UUID) -> dict[str, int]:
        if isinstance(box.stability, Exception):
            raise box.stability
        return box.stability

    async def evaluate(run: uuid.UUID, *, auto_investigate: bool) -> dict[str, int]:
        box.asked.append((str(run), auto_investigate))
        if box.errors:
            raise box.errors.pop(0)
        return {"events": 2}

    monkeypatch.setattr("app.services.flaky_quarantine_service.update_quarantine_stability", track)
    monkeypatch.setattr("app.services.notification_transitions.evaluate_run_transitions", evaluate)
    return box


@pytest.mark.parametrize("stability", [{"tracked": 3}, ConnectionError("db restarting")], ids=["tracked", "failed"])
def test_quarantine_tracking_never_costs_the_transition_message(stability, transitions):
    transitions.stability = stability
    assert tasks.dispatch_transition_notifications.apply(args=[RUN], kwargs={"run_ai": False}).get() == {"events": 2}
    assert transitions.asked == [(RUN, False)], "evaluated once, and a run uploaded without AI starts no Investigator"


def test_a_run_waits_for_an_older_one_far_longer_than_an_ordinary_error_is_retried(transitions):
    transitions.errors = [TransitionOrderPending("an older run is unresolved")] * 40
    assert tasks.dispatch_transition_notifications.apply(args=[RUN]).get() == {"events": 2}
    assert len(transitions.asked) == 41

    transitions.asked.clear()
    transitions.errors = [ConnectionError("db restarting")] * 40
    outcome = tasks.dispatch_transition_notifications.apply(args=[RUN])
    assert isinstance(outcome.result, ConnectionError) and len(transitions.asked) == 3


@pytest.mark.parametrize(("error", "recorded"), [
    (TransitionOrderPending("an older run is unresolved"), ("defer", "task_TransitionOrderPending")),
    (ConnectionError("db restarting"), ("fail", "task_ConnectionError")),
], ids=["waiting its turn", "failed"])
def test_waiting_for_an_older_run_does_not_use_up_a_delivery_attempt(error, recorded, transitions, monkeypatch):
    fence = Fence(monkeypatch)
    transitions.errors = [error]
    result = tasks.dispatch_transition_notifications.apply(args=[RUN], headers=fence.ids).get()
    assert result["deferred"] is True and len(transitions.asked) == 1
    assert fence.seen == [("begin", None), recorded]


# ── the agent pipeline ───────────────────────────────────────────────────────


class BrokenRedis(LockRedis):
    """Loses the connection for the named commands."""

    down: tuple[str, ...] = ()

    async def expire(self, key: str, seconds: int) -> bool:
        self._check("expire")
        return await super().expire(key, seconds)

    async def delete(self, *keys: str) -> int:
        self._check("delete")
        return await super().delete(*keys)

    def _check(self, command: str) -> None:
        if command in self.down:
            raise ConnectionError("redis down")


@pytest.fixture
def pipeline(monkeypatch):
    db = WorkerDb(["agent_pipeline_runs"], monkeypatch)
    box = SimpleNamespace(db=db, redis=BrokenRedis(), error=None, started=[], resumes=[], broker=None, activity=[])

    async def run(**kwargs: Any) -> dict[str, Any]:
        box.started.append(kwargs)
        if box.error:
            raise box.error
        return {"completed_stages": ["summary"], "errors": []}

    async def activity(event: str, **_kw: Any) -> None:
        box.activity.append(event)

    async def nothing_to_repair(*_a: Any, **_kw: Any) -> None:
        return None

    def queue(**options: Any) -> None:
        if box.broker:
            raise box.broker
        box.resumes.append(options)

    def failed_attempt(**fields: Any) -> str:
        """A pipeline row as the workflow leaves it when a stage raises, and the error it raises."""
        row = AgentPipelineRun(**{"id": uuid.uuid4(), "test_run_id": uuid.UUID(RUN), "workflow_type": "offline",
                                  "status": "failed", "attempt": 1, "max_attempts": 5, **fields})
        box.error = RuntimeError("model timed out")
        box.error.pipeline_run_id = str(row.id)
        row_id = str(row.id)
        db.add(row)
        return row_id

    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: box.redis)
    monkeypatch.setattr("app.agents.workflow.run_offline_pipeline", run)
    monkeypatch.setattr("app.services.run_downstream_outbox.repair_terminal_ai_summary_operation", nothing_to_repair)
    monkeypatch.setattr(tasks, "_record_worker_activity", activity)
    monkeypatch.setattr(tasks, "_capture_ai_history_after_pipeline", lambda *_a: None)
    monkeypatch.setattr(tasks, "_enqueue_snapshot_rebuild", lambda *_a: True)
    monkeypatch.setattr(tasks.resume_agent_pipeline, "apply_async", queue)
    box.failed_attempt = failed_attempt
    box.rows = lambda: {str(row.id): row for row in db.all(AgentPipelineRun)}
    yield box
    db.close()


ARGS = {"test_run_id": RUN, "project_id": PROJECT, "build_number": "b7"}


def test_a_failed_attempt_is_resumed_under_its_own_id_even_when_the_lock_cannot_be_extended(pipeline):
    row = pipeline.failed_attempt()
    pipeline.redis.down = ("expire",)
    answer = tasks.run_agent_pipeline.apply(kwargs=ARGS).get()
    assert (answer["retry_scheduled"], answer["pipeline_run_id"], answer["next_attempt"]) == (True, row, 2)
    [resume] = pipeline.resumes
    assert resume["kwargs"] == {"pipeline_run_id": row, "build_number": "b7", "expected_attempt": 2}
    assert resume["countdown"] == answer["delay_seconds"] and resume["queue"] == "ai_analysis"
    assert pipeline.rows()[row].status == "retry_wait"
    assert pipeline.activity == [] and pipeline.redis.stream == []


def test_a_run_cancelled_during_its_failing_attempt_is_not_brought_back(pipeline):
    row = pipeline.failed_attempt(cancel_requested=True)
    assert tasks.run_agent_pipeline.apply(kwargs=ARGS).failed()
    assert pipeline.resumes == [] and pipeline.rows()[row].status == "failed"


@pytest.mark.xfail(strict=True, reason=(
    "BUG: tasks.py _schedule_pipeline_retry commits retry_wait before it queues the resume. When the broker "
    "refuses the resume nothing is queued and no sweep reads retry_wait rows, so the run stays in progress"))
def test_a_run_whose_resume_could_not_be_queued_does_not_stay_in_progress(pipeline):
    row = pipeline.failed_attempt()
    pipeline.broker = ConnectionError("broker unavailable")
    assert tasks.run_agent_pipeline.apply(kwargs=ARGS).failed()
    assert public_status(pipeline.rows()[row].status) != "in_progress"


def test_a_delivery_from_the_outbox_leaves_its_retry_to_the_outbox_and_keeps_its_identity(pipeline, monkeypatch):
    fence = Fence(monkeypatch)
    row = pipeline.failed_attempt()
    for _ in range(2):
        assert tasks.run_agent_pipeline.apply(kwargs=ARGS, headers=fence.ids).get()["deferred"] is True
    assert fence.seen == [("begin", None), ("fail", "task_RuntimeError")] * 2
    first, second = (call["pipeline_run_id"] for call in pipeline.started)
    assert first == second and all(call["create_if_missing"] for call in pipeline.started)
    assert pipeline.resumes == [] and pipeline.rows()[row].status == "failed"
    assert pipeline.activity == [] and pipeline.redis.stream == [], "it has not failed for good"


@pytest.mark.parametrize("fails", [False, True], ids=["finished", "failed"])
def test_a_key_that_cannot_be_released_does_not_change_the_outcome(fails, pipeline):
    pipeline.redis.down = ("delete",)
    if fails:
        pipeline.failed_attempt(attempt=5)
    outcome = tasks.run_agent_pipeline.apply(kwargs={**ARGS, "requested_by": "ann"})
    if not fails:
        assert outcome.get() == {"completed_stages": ["summary"], "error_count": 0}
        assert pipeline.redis.stream == []
    else:
        assert str(outcome.result) == "RuntimeError: agent pipeline failed"
        assert pipeline.activity == ["analysis.failed"] and len(pipeline.redis.stream) == 1, "still parked for replay"
