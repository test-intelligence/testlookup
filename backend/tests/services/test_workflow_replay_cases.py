"""The recorded runs a workflow definition is evaluated against (in-memory SQLite, the real query)."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import pytest
from sqlalchemy import select

from app.models.postgres import (
    AgentInvocation,
    AgentPipelineRun,
    AgentStageResult,
    ReviewRequest,
    TestRun,
    WorkflowReplayCorpus,
)
from app.services import workflow_evaluation_service as svc
from tests.agents.agent_sqlite import sqlite_sessions

P, Q = uuid.UUID(int=1 << 99), uuid.UUID(int=2 << 99)
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
async def db():
    async with sqlite_sessions(AgentInvocation, AgentPipelineRun, AgentStageResult, ReviewRequest, TestRun,
                               WorkflowReplayCorpus) as sessions:
        async with sessions() as session:
            yield session


async def pipeline(db, *, project=P, minute=0, metadata=None, **kw):
    run = TestRun(id=uuid.uuid4(), project_id=project, build_number="1", status="PASSED")
    row = AgentPipelineRun(**{"id": uuid.uuid4(), "test_run_id": run.id, "workflow_type": "offline",
                              "status": "completed", "execution_metadata": metadata or {},
                              "created_at": T0 + timedelta(minutes=minute), **kw})
    db.add_all([run, row])
    await db.flush()
    return row


async def stage(db, run, text="input", *, attempt=1, seconds=2, output=None, receipt=True, **kw):
    output = {"summary": text} if output is None else output
    checksum = svc._checksum(output)
    replay = {
        "input_checksum_sha256": sha256(text.encode()).hexdigest(), "output_checksum_sha256": checksum,
        "runtime_versions": {"workflow": "v1"}, "attempt": attempt,
        "attempt_idempotency_key": svc._checksum({"pipeline_run_id": str(run.id), "stage_name": "summary",
                                                  "attempt": attempt, "output_checksum_sha256": checksum})}
    row = AgentStageResult(**{
        "pipeline_run_id": run.id, "stage_name": "summary", "capability_id": "agent.summary.v1", "attempt": attempt,
        "status": "completed", "started_at": T0, "completed_at": T0 + timedelta(seconds=seconds),
        "checkpoint_data": output, "result_data": {"_replay": replay} if receipt else {"text": "x"},
        "cost_usd": 0.25, **kw})
    db.add(row)
    await db.flush()
    return row


async def load(db, limit=20):
    return await svc._load_replay_cases(db, project_id=P, base="offline", sample_limit=limit)


async def test_a_project_without_runs_has_no_cases(db):
    await stage(db, await pipeline(db, project=Q))
    assert await load(db) == []


async def test_only_this_projects_finished_runs_of_the_same_base_count_newest_first(db):
    oldest, newest = await pipeline(db, minute=1), await pipeline(db, minute=3)
    failed = await pipeline(db, minute=2, status="failed")
    await pipeline(db, project=Q, minute=9)
    await pipeline(db, workflow_type="deep", minute=9)
    await pipeline(db, status="running", minute=9)
    assert [case.case_id for case in await load(db)] == [str(r.id) for r in (newest, failed, oldest)]
    assert [case.case_id for case in await load(db, limit=1)] == [str(newest.id)]


async def test_a_case_carries_what_the_run_cost_and_how_it_ended(db):
    run = await pipeline(db, metadata={"workflow_verification": {"status": "passed"}})
    await stage(db, run)
    db.add(ReviewRequest(project_id=P, kind="report", ai_disclaimer_version="1", subject_type="pipeline_run", subject_id=str(run.id),
                         pipeline_run_id=run.id, state="rejected", reason_code="other", reviewed_at=T0))
    await db.flush()
    [case] = await load(db)
    assert (case.baseline_cost_usd, case.baseline_latency_ms) == (0.25, 2000)
    assert (case.baseline_plan_passed, case.baseline_degraded, case.reviewer_rejected) == (True, False, True)
    [entry] = case.entries
    assert (entry.output, entry.step_id, entry.latency_ms) == ({"summary": "input"}, "summary", 2000)


@pytest.mark.parametrize("fields", [{"receipt": False}, {"checkpoint_data": {"summary": "edited"}},
                                    {"capability_id": None}])
async def test_a_stage_without_a_valid_receipt_is_not_evidence(db, fields):
    await stage(db, await pipeline(db), **fields)
    [case] = await load(db)
    assert case.entries == ()
    assert (await db.execute(select(WorkflowReplayCorpus))).scalars().all() == []


async def test_a_failed_stage_or_degraded_run_is_a_degraded_baseline(db):
    await stage(db, await pipeline(db, minute=2), status="failed")
    await stage(db, await pipeline(db, minute=1, metadata={"stage_quality": "degraded"}), "other")
    cases = await load(db)
    assert [case.baseline_degraded for case in cases] == [True, True]
    assert [case.entries[0].degraded for case in cases] == [True, True]


async def test_loading_twice_stores_each_output_once(db):
    await stage(db, await pipeline(db))
    first, second = await load(db), await load(db)
    assert first == second
    [row] = (await db.execute(select(WorkflowReplayCorpus))).scalars().all()
    assert (row.project_id, row.output) == (P, {"summary": "input"})


async def test_a_changed_prompt_is_a_different_key(db):
    for minute, prompt in enumerate(("v1", "v2")):
        await stage(db, await pipeline(db, minute=minute, metadata={"prompt_versions": {"summary": prompt}}))
    entries = [case.entries[0] for case in await load(db)]
    assert entries[0].prompt_version != entries[1].prompt_version
    assert entries[0].input_hash != entries[1].input_hash
