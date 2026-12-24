"""The graph's stage wrapper and its row writers against real stage rows (in-memory SQLite).

``_make_checkpointed_node`` decides what ``agent_stage_results`` says about a stage. The rule under test: the
row says what happened. A stage that raised is ``failed`` and leaves no checkpoint, one that ran is
``completed`` with a checkpoint a later attempt can restore, one that was not started is ``skipped`` with the
reason, and a worker whose lease was taken over writes nothing.
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.agents import workflow as wf
from app.db import postgres as pg
from app.models.postgres import AgentInvocation, AgentPipelineRun, AgentStageResult
from app.services.pipeline_lease import LeaseLost
from tests.agents.agent_sqlite import EventLog, accept_str_uuids, sqlite_sessions

STAGE = "summary"


@pytest.fixture
def events(monkeypatch):
    log = EventLog()
    monkeypatch.setattr(wf, "emit_event", log.emit)
    return log


@pytest.fixture
async def db(monkeypatch, events):
    accept_str_uuids(monkeypatch)
    async with sqlite_sessions(AgentPipelineRun, AgentStageResult, AgentInvocation) as sessions:
        monkeypatch.setattr(wf, "AsyncSessionLocal", sessions)
        monkeypatch.setattr(pg, "AsyncSessionLocal", sessions)
        yield sessions


async def seed(sessions, *, stages=(STAGE,), test_run_id=None, workflow_type="offline", **pipeline):
    pipeline_id = uuid.uuid4()
    async with sessions() as session:
        session.add(AgentPipelineRun(id=pipeline_id, test_run_id=test_run_id or uuid.uuid4(),
                                     workflow_type=workflow_type, **{"status": "running", **pipeline}))
        for stage in stages:
            fields = {"stage_name": stage} if isinstance(stage, str) else stage
            session.add(AgentStageResult(pipeline_run_id=pipeline_id, **fields))
        await session.commit()
    return str(pipeline_id)


async def stage_row(sessions, pipeline_id, name=STAGE):
    async with sessions() as session:
        return (await session.execute(select(AgentStageResult).where(
            AgentStageResult.pipeline_run_id == pipeline_id, AgentStageResult.stage_name == name,
        ))).scalar_one()


async def set_fields(sessions, model, row_id, **values):
    async with sessions() as session:
        row = await session.get(model, uuid.UUID(str(row_id)))
        for key, value in values.items():
            setattr(row, key, value)
        await session.commit()


def node(result=None, *, raises=None, calls=None):
    async def summary_node(state):
        if calls is not None:
            calls.append(state)
        if raises is not None:
            raise raises
        return result if result is not None else {"completed_stages": [STAGE]}

    return wf._make_checkpointed_node(summary_node, STAGE)


# ── What a run stage leaves behind ───────────────────────────────────────────


async def test_a_stage_that_raises_is_failed_without_a_checkpoint(db, events):
    pipeline_id = await seed(db)

    with pytest.raises(RuntimeError, match="boom"):
        await node(raises=RuntimeError("boom"))({"pipeline_run_id": pipeline_id})

    row = await stage_row(db, pipeline_id)
    assert row.status == "failed"
    assert row.error.startswith("summary failed: ")
    assert row.completed_at is not None
    assert (row.checkpoint_data, row.idempotency_key) == (None, None)
    assert events.types(STAGE) == ["stage_failed"]


async def test_a_stage_that_raises_after_reporting_success_ends_failed(db):
    """An agent can call mark_stage_done and then fail on its way out."""
    pipeline_id = await seed(db)

    async def summary_node(_state):
        row = await stage_row(db, pipeline_id)
        await set_fields(db, AgentStageResult, row.id, status="completed")
        raise ValueError("contract refused")

    with pytest.raises(ValueError):
        await wf._make_checkpointed_node(summary_node, STAGE)({"pipeline_run_id": pipeline_id})
    assert (await stage_row(db, pipeline_id)).status == "failed"


async def test_a_stage_its_agent_recorded_as_failed_is_not_turned_into_a_success(db):
    pipeline_id = await seed(db)

    async def summary_node(_state):
        row = await stage_row(db, pipeline_id)
        await set_fields(db, AgentStageResult, row.id, status="failed", error="model refused")
        return {"completed_stages": [STAGE], "errors": ["model refused"]}

    await wf._make_checkpointed_node(summary_node, STAGE)({"pipeline_run_id": pipeline_id})
    row = await stage_row(db, pipeline_id)
    assert (row.status, row.error, row.checkpoint_data) == ("failed", "model refused", None)


async def test_a_stage_that_ran_is_completed_and_restorable_by_the_next_attempt(db, events):
    test_run, output = uuid.uuid4(), {"completed_stages": [STAGE], "executive_summary": "3 failures"}
    first = await seed(db, test_run_id=test_run)
    assert await node(output)({"pipeline_run_id": first}) == output

    row = await stage_row(db, first)
    assert (row.status, row.checkpoint_data) == ("completed", output)
    assert row.started_at and row.completed_at
    assert row.result_data["_replay"]["attempt"] == 1

    await set_fields(db, AgentPipelineRun, first, status="failed", started_at=datetime.now(timezone.utc))
    checkpoint = await wf._load_checkpoint(str(test_run), "offline")
    assert checkpoint["_checkpoint_stages"] == [STAGE]
    assert checkpoint["executive_summary"] == "3 failures"

    # The second attempt reuses the stage instead of running (and paying for) it again.
    second, calls = await seed(db, test_run_id=test_run), []
    delta = await node(calls=calls)({"pipeline_run_id": second, **checkpoint})
    assert calls == []
    assert delta == {"completed_stages": [STAGE], "current_stage": STAGE}
    restored = await stage_row(db, second)
    assert restored.status == "completed" and restored.result_data["restored_from_checkpoint"] is True
    assert restored.route_rationale == "Restored from previous pipeline checkpoint"
    assert events.types() == ["checkpoint_restored"]


async def test_the_step_outputs_are_kept_when_the_workflow_routes_on_them(db):
    pipeline_id = await seed(db)
    out = await node({"pass_rate": 90})({"pipeline_run_id": pipeline_id, "_workflow_step_outputs": {}})
    assert out == {"pass_rate": 90, "_workflow_step_outputs": {STAGE: {"pass_rate": 90}}}


async def test_a_restored_stage_gets_its_own_replay_key_and_keeps_its_start(db):
    started = datetime(2026, 1, 2, tzinfo=timezone.utc)
    checksum = "a" * 64
    stage = {"stage_name": STAGE, "status": "completed", "started_at": started,
             "result_data": {"kept": 1, "_replay": {"attempt": 2, "output_checksum_sha256": checksum}}}
    one, two = await seed(db, stages=[stage]), await seed(db, stages=[stage])
    await wf._mark_stage_restored(one, STAGE)
    await wf._mark_stage_restored(two, STAGE)

    first, second = await stage_row(db, one), await stage_row(db, two)
    assert first.result_data["kept"] == 1
    assert first.result_data["_replay"]["restored_into_pipeline_run_id"] == one
    assert first.idempotency_key == first.result_data["_replay"]["attempt_idempotency_key"]
    assert first.idempotency_key != second.idempotency_key, "two pipelines share one attempt key"
    assert first.started_at.replace(tzinfo=timezone.utc) == started


# ── A checkpoint is only restored when it can be trusted ─────────────────────


async def checkpointed(db, test_run, **pipeline):
    pipeline_id = await seed(db, test_run_id=test_run, **pipeline)
    await node({"completed_stages": [STAGE], "executive_summary": "x"})({"pipeline_run_id": pipeline_id})
    await set_fields(db, AgentPipelineRun, pipeline_id, status="failed", started_at=datetime.now(timezone.utc))
    return pipeline_id


async def test_a_checkpoint_edited_after_it_was_written_is_run_again(db):
    test_run = uuid.uuid4()
    row = await stage_row(db, await checkpointed(db, test_run))
    await set_fields(db, AgentStageResult, row.id, checkpoint_data={"executive_summary": "forged"})
    assert await wf._load_checkpoint(str(test_run), "offline") is None


@pytest.mark.parametrize("other", ["test run", "workflow", "clean pipeline"])
async def test_a_checkpoint_is_not_restored_from(db, other):
    test_run = uuid.uuid4()
    pipeline_id = await checkpointed(db, test_run)
    if other == "clean pipeline":
        await set_fields(db, AgentPipelineRun, pipeline_id, status="completed", execution_metadata={})
    asked = str(uuid.uuid4()) if other == "test run" else str(test_run)
    assert await wf._load_checkpoint(asked, "deep" if other == "workflow" else "offline") is None


async def test_an_unreadable_checkpoint_store_means_run_everything(db, monkeypatch):
    def down():
        raise ConnectionError("database went away")

    monkeypatch.setattr(wf, "AsyncSessionLocal", down)
    assert await wf._load_checkpoint(str(uuid.uuid4()), "offline") is None


async def test_a_failed_stage_is_never_checkpointed(db):
    pipeline_id = await seed(db, stages=[{"stage_name": STAGE, "status": "failed"}])
    await wf._checkpoint_stage(pipeline_id, STAGE, {"a": 1})
    assert (await stage_row(db, pipeline_id)).checkpoint_data is None


async def test_an_output_holding_a_datetime_is_still_checkpointed(db):
    pipeline_id = await seed(db)
    await node({"completed_stages": [STAGE], "seen_at": datetime(2026, 1, 2, tzinfo=timezone.utc)})(
        {"pipeline_run_id": pipeline_id})
    data = (await stage_row(db, pipeline_id)).checkpoint_data
    assert data is not None and data["seen_at"].startswith("2026-01-02")


def test_a_value_json_refuses_is_stored_as_text_and_the_rest_is_kept():
    loop: list = []
    loop.append(loop)
    cleaned = wf._safe_serialize({"ok": [1], "loop": loop})
    assert cleaned == {"ok": [1], "loop": "[[...]]"}


# ── A stage that was not started ─────────────────────────────────────────────


async def test_a_stage_past_the_deadline_is_skipped_and_degrades_the_report(db, events):
    pipeline_id, calls = await seed(db), []
    delta = await node(calls=calls)({
        "pipeline_run_id": pipeline_id, "pipeline_deadline_ts": time.monotonic() - 1,
    })
    assert calls == []
    assert (delta["stage_quality"], delta["skipped_stages"]) == ("degraded", [STAGE])
    assert STAGE in delta["stage_errors"]
    row = await stage_row(db, pipeline_id)
    assert (row.status, row.stop_reason, row.execution_path) == (
        "skipped", "pipeline_deadline_exceeded", wf.ExecutionPath.DEADLINE_SKIP.value)
    assert events.types(STAGE) == ["stage_skipped"]


async def test_a_stage_the_planner_did_not_select_is_skipped_with_its_reason(db, events):
    pipeline_id, calls = await seed(db), []
    await node(calls=calls)({"pipeline_run_id": pipeline_id, "initial_workflow_plan": {
        "stages": [{"stage": STAGE, "planned": False, "rationale": "no failures"}]}})
    assert calls == []
    row = await stage_row(db, pipeline_id)
    assert (row.status, row.stop_reason) == ("skipped", "planner_not_selected")
    assert row.skipped_reason == "Planner did not select stage: no failures"
    assert events.types(STAGE) == ["stage_skipped"]


async def test_a_cancelled_run_starts_no_further_stage(db):
    pipeline_id, calls = await seed(db, cancel_requested=True), []
    with pytest.raises(wf.PipelineCancelled):
        await node(calls=calls)({"pipeline_run_id": pipeline_id})
    assert calls == []
    assert (await stage_row(db, pipeline_id)).status == "pending"


async def test_an_unreadable_cancel_flag_does_not_stop_the_run(monkeypatch):
    asked = []

    def down():
        asked.append("cancel flag")
        raise ConnectionError("database went away")

    monkeypatch.setattr(wf, "AsyncSessionLocal", down)
    await wf._raise_if_pipeline_cancelled(str(uuid.uuid4()))
    assert asked == ["cancel flag"]


# ── A worker that lost its lease ─────────────────────────────────────────────


async def test_a_worker_whose_row_was_taken_over_writes_no_result(db):
    pipeline_id = await seed(db, fencing_token="new-attempt")
    with pytest.raises(LeaseLost):
        await node()({"pipeline_run_id": pipeline_id, "_fencing_token": "old-attempt"})
    row = await stage_row(db, pipeline_id)
    assert (row.status, row.checkpoint_data) == ("pending", None)


async def test_the_lease_holder_does_write_its_result(db):
    pipeline_id = await seed(db, fencing_token="mine")
    await node()({"pipeline_run_id": pipeline_id, "_fencing_token": "mine"})
    row = await stage_row(db, pipeline_id)
    assert row.status == "completed" and row.checkpoint_data


async def test_a_lease_lost_mid_stage_stops_the_stage(db, monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager

    lost, stopped = asyncio.Event(), []

    @asynccontextmanager
    async def lease(_pipeline_id, _token):
        yield lost

    async def summary_node(_state):
        lost.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            stopped.append(True)
            raise

    monkeypatch.setattr(wf, "held_lease", lease)
    pipeline_id = await seed(db, fencing_token="mine")
    with pytest.raises(LeaseLost):
        await asyncio.wait_for(
            wf._make_checkpointed_node(summary_node, STAGE)(
                {"pipeline_run_id": pipeline_id, "_fencing_token": "mine"}), timeout=10)
    assert stopped == [True]
    assert (await stage_row(db, pipeline_id)).status == "pending", "the new holder owns this row"


async def test_a_superseded_worker_cannot_fail_the_new_attempts_stage(db):
    pipeline_id = await seed(db, stages=[{"stage_name": STAGE, "status": "completed"}], fencing_token="new-attempt")
    with pytest.raises(RuntimeError):
        await node(raises=RuntimeError("late"))({"pipeline_run_id": pipeline_id, "_fencing_token": "old-attempt"})
    assert (await stage_row(db, pipeline_id)).status == "completed"


@pytest.mark.parametrize("state", [
    lambda: {"pipeline_deadline_ts": time.monotonic() - 1},
    lambda: {"initial_workflow_plan": {"stages": [{"stage": STAGE, "planned": False}]}},
    lambda: {"_checkpoint_stages": [STAGE]},
], ids=["past its deadline", "stage not planned", "restoring a checkpoint"])
async def test_a_superseded_worker_cannot_close_the_new_attempts_stage(db, state):
    pipeline_id = await seed(db, fencing_token="new-attempt")
    with pytest.raises(LeaseLost):
        await node()({"pipeline_run_id": pipeline_id, "_fencing_token": "old-attempt", **state()})
    assert (await stage_row(db, pipeline_id)).status == "pending"


@pytest.mark.parametrize("run, state", [
    (wf.analysis_node, {}), (wf.cluster_node, {}), (wf.gap_detection_node, {}), (wf.report_refinement_node, {}),
], ids=["analysis", "clustering", "gap detection", "report refinement"])
async def test_a_stage_that_skips_itself_checks_the_lease_first(db, monkeypatch, run, state):
    async def off(*_a, **_k):
        return False

    monkeypatch.setattr("app.services.feature_flags.is_enabled", off)
    pipeline_id = await seed(db, fencing_token="new-attempt")
    with pytest.raises(LeaseLost):
        await run({"pipeline_run_id": pipeline_id, "_fencing_token": "old-attempt", "test_run_id": str(uuid.uuid4()),
                   "project_id": str(uuid.uuid4()), "failed_test_ids": [], **state})


# ── The bookkeeping itself failing ───────────────────────────────────────────


async def test_a_database_outage_does_not_hide_the_stages_own_error(db, monkeypatch):
    def down():
        raise ConnectionError("database went away")

    monkeypatch.setattr(wf, "AsyncSessionLocal", down)
    with pytest.raises(RuntimeError, match="the real cause"):
        await node(raises=RuntimeError("the real cause"))({"pipeline_run_id": str(uuid.uuid4())})


async def test_a_database_outage_while_recording_does_not_lose_the_stages_output(db, monkeypatch):
    def down():
        raise ConnectionError("database went away")

    monkeypatch.setattr(wf, "AsyncSessionLocal", down)
    assert await node({"pass_rate": 90})({"pipeline_run_id": str(uuid.uuid4())}) == {"pass_rate": 90}
    # A restore or a skip whose row cannot be written still reports the stage to the graph.
    restored = await node()({"pipeline_run_id": str(uuid.uuid4()), "_checkpoint_stages": [STAGE]})
    skipped = await node()({"pipeline_run_id": str(uuid.uuid4()), "pipeline_deadline_ts": time.monotonic() - 1})
    assert restored["completed_stages"] == skipped["skipped_stages"] == [STAGE]


# ── Execution context ────────────────────────────────────────────────────────

MODE = {"requested": "auto", "resolved": "ml"}


async def test_the_execution_context_is_added_to_what_the_run_already_recorded(db):
    pipeline_id = await seed(db, execution_metadata={"workflow_id": "w-1", "ai_config_snapshot": {"v": 1}})
    await wf._persist_execution_context(pipeline_id, MODE, {"action": "ALLOW"}, ai_context={
        "gap_refinement_settings": {"enabled": True}, "ai_config_snapshot": "not a dict", "unknown": {"x": 1}})
    async with db() as session:
        metadata = (await session.get(AgentPipelineRun, uuid.UUID(pipeline_id))).execution_metadata
    assert metadata == {
        "workflow_id": "w-1", "ai_config_snapshot": {"v": 1}, "gap_refinement_settings": {"enabled": True},
        "analysis_mode_requested": "auto", "analysis_mode_resolved": "ml", "analysis_mode_resolution": MODE,
        "cost_budget_decision": {"action": "ALLOW"},
    }


async def test_the_execution_context_touches_no_other_pipeline(db):
    other = await seed(db, execution_metadata={"workflow_id": "w-1"})
    await wf._persist_execution_context(str(uuid.uuid4()), MODE)
    async with db() as session:
        assert (await session.get(AgentPipelineRun, uuid.UUID(other))).execution_metadata == {"workflow_id": "w-1"}
