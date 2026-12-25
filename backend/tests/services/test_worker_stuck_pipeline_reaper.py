"""Reclaiming agent pipelines whose worker died, on real rows.

``tests/test_pipeline_reaper_lease.py`` hands the sweep a prepared list of rows, so it cannot see which
rows the query selects or what survives the commit. Here the rows are in a database: what is reclaimed,
what is left alone, and what a failure in the middle of the sweep leaves behind for the next one.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.postgres import AgentPipelineRun
from app.services.pipeline_budget_service import reserve_stage_in_metadata
from app.services.workflow_run_state import public_status
from app.worker import tasks
from tests.session_factory_fakes import use_sessions
from tests.worker_task_fakes import TaskDb


@pytest.fixture
def world(monkeypatch):
    """A database of pipeline runs and a broker that records (or refuses) each queued resume."""
    db = TaskDb(["agent_pipeline_runs"], monkeypatch)
    box = SimpleNamespace(db=db, resumes=[], refuse=set(), investigator=None)

    async def investigations() -> dict[str, int]:
        if box.investigator:
            raise box.investigator
        return {"checked": 2, "reaped": 1}

    def queue(*, kwargs: dict[str, Any], queue: str, countdown: int = 0) -> None:
        if kwargs["pipeline_run_id"] in box.refuse:
            raise ConnectionError("broker unavailable")
        box.resumes.append((kwargs["pipeline_run_id"], kwargs["expected_attempt"], countdown, queue))

    def add(**fields: Any) -> str:
        now = datetime.now(timezone.utc)
        row = {"id": uuid.uuid4(), "test_run_id": uuid.uuid4(), "status": "running", "attempt": 1, "max_attempts": 5,
               "started_at": now - timedelta(minutes=2), "lease_owner": "host:1", "fencing_token": "old-holder",
               "lease_expires_at": now - timedelta(seconds=5), "created_at": now - timedelta(hours=1), **fields}
        db.add(AgentPipelineRun(**row))
        return str(row["id"])

    monkeypatch.setattr("app.agents.investigator.workflow.reap_stale_investigations", investigations)
    monkeypatch.setattr(tasks.resume_agent_pipeline, "apply_async", queue)
    box.add = add
    box.rows = lambda: {str(row.id): row for row in db.all(AgentPipelineRun)}
    yield box
    db.close()


def _ago(**span: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(**span)


def test_only_a_running_pipeline_without_a_live_holder_is_reclaimed(world):
    lapsed = world.add()
    never_leased = world.add(lease_expires_at=None, started_at=_ago(minutes=31))
    untouched = {
        world.add(lease_expires_at=datetime.now(timezone.utc) + timedelta(seconds=30), started_at=_ago(hours=3)),
        world.add(lease_expires_at=None, started_at=_ago(minutes=5)),
        world.add(lease_expires_at=None, started_at=None),
        world.add(status="pending"), world.add(status="completed"), world.add(status="retry_wait"),
    }
    before = {key: row.status for key, row in world.rows().items() if key in untouched}

    result = tasks.reap_stuck_agent_pipelines.run()
    assert result == {"reaped_to_retry": 2, "reaped_to_failed": 0, "errors": 0,
                      "investigator": {"checked": 2, "reaped": 1}}
    rows = world.rows()
    assert {rows[lapsed].status, rows[never_leased].status} == {"retry_wait"}
    assert "old-holder" not in {rows[lapsed].fencing_token, rows[never_leased].fencing_token}, "late writes are refused"
    assert {key: rows[key].status for key in untouched} == before
    assert {rows[key].fencing_token for key in untouched} == {"old-holder"}
    assert {(run, attempt, queue) for run, attempt, _, queue in world.resumes} == {
        (lapsed, 2, "ai_analysis"), (never_leased, 2, "ai_analysis")}


def test_the_age_limit_applies_to_runs_that_never_held_a_lease_only(world):
    world.add(lease_expires_at=None, started_at=_ago(minutes=12))
    world.add(lease_expires_at=datetime.now(timezone.utc) + timedelta(seconds=30), started_at=_ago(minutes=12))
    assert tasks.reap_stuck_agent_pipelines.run(stale_minutes=15)["reaped_to_retry"] == 0
    assert tasks.reap_stuck_agent_pipelines.run(stale_minutes=10)["reaped_to_retry"] == 1


def test_a_reclaimed_run_waits_for_its_backoff_and_is_charged_for_the_stage_it_died_in(world):
    ledger: dict[str, Any] = {"run_budget": {"max_llm_calls": 10, "max_tokens": 5000, "max_cost_usd": 2.0,
                                             "max_seconds": 600}}
    assert reserve_stage_in_metadata(ledger, reservation_id="summary:2", stage_name="summary", attempt=2,
                                     llm_calls=3, tokens=900, cost_usd=0.4).allowed
    run = world.add(attempt=2, execution_metadata=ledger)
    started = datetime.now(timezone.utc)
    tasks.reap_stuck_agent_pipelines.run()
    row = world.rows()[run]
    [(_, attempt, countdown, _)] = world.resumes
    assert attempt == 3 and 48 <= countdown <= 72, "the second attempt waits 60 s, give or take 20%"
    assert abs((row.next_retry_at - started).total_seconds() - countdown) < 5
    spend = row.execution_metadata["budget_spend"]
    assert (spend["reservations"], spend["reserved_llm_calls"], spend["reserved_tokens"]) == ({}, 0, 0)
    assert (spend["llm_calls"], spend["tokens"], spend["cost_usd"]) == (3, 900, 0.4), "nobody knows what was used"
    assert spend["budget_stop_reasons"] == ["pipeline_reaped"]


def test_a_failed_investigator_recovery_is_reported_and_the_pipelines_are_still_reclaimed(world):
    run = world.add()
    world.investigator = RuntimeError("ledger table locked")
    result = tasks.reap_stuck_agent_pipelines.run()
    assert (result["errors"], result["reaped_to_retry"]) == (1, 1)
    assert result["investigator"] == {"checked": 0, "reaped": 0}
    assert world.rows()[run].status == "retry_wait"


def test_one_run_that_cannot_be_rescheduled_does_not_stop_the_others(world):
    first, second, third = world.add(), world.add(), world.add(attempt=5)
    world.refuse = {first}
    result = tasks.reap_stuck_agent_pipelines.run()
    assert (result["reaped_to_retry"], result["reaped_to_failed"], result["errors"]) == (1, 1, 1)
    rows = world.rows()
    assert rows[second].status == "retry_wait" and rows[third].status == "failed"
    assert [run for run, *_ in world.resumes] == [second]


def test_a_sweep_that_cannot_commit_reports_it_and_leaves_every_run_for_the_next_one(world, monkeypatch):
    class CommitFails(AsyncSession):
        async def commit(self) -> None:
            raise ConnectionError("server closed the connection")

    run = world.add()
    with monkeypatch.context() as broken:
        use_sessions(broken, async_sessionmaker(world.db.engine, class_=CommitFails, expire_on_commit=False, autoflush=False))
        assert tasks.reap_stuck_agent_pipelines.run()["errors"] == 1
    row = world.rows()[run]
    assert (row.status, row.fencing_token, row.next_retry_at) == ("running", "old-holder", None)
    assert tasks.reap_stuck_agent_pipelines.run()["reaped_to_retry"] == 1


@pytest.mark.parametrize("ran_for", [{"hours": 3}, {"minutes": 2}], ids=["for hours", "for two minutes"])
def test_a_run_whose_resume_could_not_be_queued_is_not_forgotten(ran_for, world):
    """It was parked before its resume was queued; with the broker down it read as in progress for good."""
    run = world.add(started_at=_ago(**ran_for))
    world.refuse = {run}
    tasks.reap_stuck_agent_pipelines.run()
    world.refuse = set()
    tasks.reap_stuck_agent_pipelines.run()
    resumed = [queued for queued, *_ in world.resumes] == [run]
    assert resumed or public_status(world.rows()[run].status) == "failed", "the broker is back, and the run is still 'in progress'"


def test_a_cancelled_run_whose_worker_died_ends_as_cancelled(world):
    """It was parked for a retry that is refused because it was cancelled, so it read as in progress for good."""
    run = world.add(cancel_requested=True)
    tasks.reap_stuck_agent_pipelines.run()
    row = world.rows()[run]
    assert public_status(row.status) == "failed" and row.error.startswith("cancelled:")
    assert world.resumes == []


# ── a retry nobody started ───────────────────────────────────────────────────


def test_a_retry_whose_message_got_lost_is_queued_again(world):
    """Nothing read a waiting run: without its message it was 'in progress' until somebody cancelled it."""
    lost = world.add(status="retry_wait", attempt=2, next_retry_at=_ago(minutes=11), lease_expires_at=None)
    world.add(status="retry_wait", next_retry_at=_ago(minutes=9), lease_expires_at=None)
    assert tasks.reap_stuck_agent_pipelines.run()["reaped_to_retry"] == 1
    assert [(run, attempt, queue) for run, attempt, _, queue in world.resumes] == [(lost, 3, "ai_analysis")]
    row = world.rows()[lost]
    assert row.status == "retry_wait" and row.next_retry_at > _ago(minutes=1)
    assert tasks.reap_stuck_agent_pipelines.run()["reaped_to_retry"] == 0, "it has its message, and time to be taken"


@pytest.mark.parametrize(("fields", "error"), [
    ({"started_at": _ago(hours=25)}, "The retry due at 2"), ({"cancel_requested": True}, "cancelled: by request"),
], ids=["a day old", "cancelled"])
def test_a_lost_retry_that_is_old_or_was_cancelled_ends(fields, error, world):
    run = world.add(status="retry_wait", next_retry_at=_ago(minutes=30), lease_expires_at=None, **fields)
    result = tasks.reap_stuck_agent_pipelines.run()
    assert (result["reaped_to_retry"], result["reaped_to_failed"], result["errors"]) == (0, 1, 0)
    row = world.rows()[run]
    assert (row.status, row.next_retry_at) == ("failed", None) and row.error.startswith(error)
    assert row.completed_at is not None and world.resumes == []


def test_a_lost_retry_that_cannot_be_queued_yet_does_not_stop_the_others(world):
    first, second = (world.add(status="retry_wait", next_retry_at=_ago(minutes=30), lease_expires_at=None) for _ in range(2))
    world.refuse = {first}
    result = tasks.reap_stuck_agent_pipelines.run()
    assert (result["reaped_to_retry"], result["errors"]) == (1, 1)
    world.refuse = set()
    tasks.reap_stuck_agent_pipelines.run()
    assert [run for run, *_ in world.resumes] == [second, first]
