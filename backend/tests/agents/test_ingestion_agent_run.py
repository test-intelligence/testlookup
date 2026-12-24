"""IngestionAgent.run on real runs, cases and stage rows (in-memory SQLite)."""
from __future__ import annotations

import uuid
from datetime import datetime

import pytest
from sqlalchemy import select, update

from app.agents import base, ingestion_agent
from app.agents.ingestion_agent import IngestionAgent
from app.models.postgres import AgentPipelineRun, AgentStageResult, TestCase, TestRun
from tests.agents.agent_sqlite import EventLog, accept_str_uuids, sqlite_sessions

RUN, OTHER_RUN, PIPELINE = uuid.UUID(int=1 << 99), uuid.UUID(int=2 << 99), uuid.UUID(int=3 << 99)
FAILED, BROKEN, PASSED, ELSEWHERE = (uuid.UUID(int=n << 98) for n in (11, 13, 15, 17))


@pytest.fixture
async def db(monkeypatch):
    accept_str_uuids(monkeypatch)

    async def quiet(*_a, **_k):
        return None

    monkeypatch.setattr(base, "emit_event", EventLog().emit)
    monkeypatch.setattr(base.BaseAgent, "broadcast_progress", quiet)
    async with sqlite_sessions(AgentPipelineRun, AgentStageResult, TestCase, TestRun) as sessions:
        monkeypatch.setattr(base, "AsyncSessionLocal", sessions)
        monkeypatch.setattr(ingestion_agent, "AsyncSessionLocal", sessions)
        async with sessions() as session:
            session.add(AgentPipelineRun(id=PIPELINE, test_run_id=RUN, status="running"))
            session.add(AgentStageResult(pipeline_run_id=PIPELINE, stage_name="ingestion"))
            for run_id in (RUN, OTHER_RUN):
                session.add(TestRun(id=run_id, project_id=uuid.uuid4(), build_number="b-7", branch="main",
                                    total_tests=3, passed_tests=1, failed_tests=1, broken_tests=1, pass_rate=33.3))
            for case_id, run_id, status in ((FAILED, RUN, "FAILED"), (BROKEN, RUN, "BROKEN"),
                                            (PASSED, RUN, "PASSED"), (ELSEWHERE, OTHER_RUN, "FAILED")):
                session.add(TestCase(id=case_id, test_run_id=run_id, test_name="t", status=status,
                                     test_fingerprint=str(case_id)[:32]))
            await session.commit()
        yield sessions


async def run(run_id=RUN, **state):
    return await IngestionAgent().run(
        {"pipeline_run_id": str(PIPELINE), "test_run_id": str(run_id), "project_id": "p", **state})


async def stage(db):
    async with db() as session:
        return (await session.execute(select(AgentStageResult))).scalar_one()


async def test_failed_and_broken_tests_of_this_run_go_to_the_later_stages(db):
    out = await run()
    assert set(out["failed_test_ids"]) == {str(FAILED), str(BROKEN)}
    assert (out["total_tests"], out["pass_rate"], out["branch"]) == (3, 33.3, "main")
    assert out["ingestion_enriched"] is True and out["errors"] == []
    row = await stage(db)
    assert (row.status, row.result_data) == ("completed", {"total_tests": 3, "failed_count": 2})


async def test_the_failures_are_read_in_one_order_whatever_order_the_database_returns(db):
    """A capped analysis takes the first ones, so a second read of the run has to give the same first ones."""
    early, late = uuid.UUID(int=99 << 98), uuid.UUID(int=1 << 98)
    async with db() as session:
        for case_id, minute in ((late, 9), (early, 1)):
            session.add(TestCase(id=case_id, test_run_id=OTHER_RUN, test_name="t", status="FAILED",
                                 test_fingerprint=str(case_id)[:32], created_at=datetime(2026, 5, 1, 12, minute)))
        await session.execute(update(TestCase).where(TestCase.id == ELSEWHERE).values(created_at=datetime(2026, 5, 1, 12, 5)))
        same_minute = uuid.UUID(int=16 << 98)
        session.add(TestCase(id=same_minute, test_run_id=OTHER_RUN, test_name="t", status="BROKEN",
                             test_fingerprint="same-minute", created_at=datetime(2026, 5, 1, 12, 5)))
        await session.commit()

    out = await run(OTHER_RUN)

    assert out["failed_test_ids"] == [str(early), str(same_minute), str(ELSEWHERE), str(late)]


async def test_a_configured_subset_narrows_the_tests_not_the_run_fingerprint(db):
    everything = await run()
    out = await run(run_overrides={"failure_ids": [str(BROKEN), str(PASSED), str(ELSEWHERE)]})
    assert out["failed_test_ids"] == [str(BROKEN)], "a subset may only name this run's failures"
    assert out["run_input_fingerprint"] == everything["run_input_fingerprint"]
    row = await stage(db)
    assert row.result_data == {"total_tests": 3, "failed_count": 1, "failed_count_full": 2}
    assert row.decision_log[-1]["chosen"] == "subset"


@pytest.mark.parametrize("overrides", [None, {}, {"failure_ids": []}, {"failure_ids": "all"}, "x"])
async def test_without_a_usable_subset_every_failure_is_analysed(db, overrides):
    assert len((await run(run_overrides=overrides))["failed_test_ids"]) == 2


async def test_a_run_that_cannot_be_read_is_a_failed_stage_not_a_clean_run(db):
    out = await run(uuid.uuid4())
    assert out["ingestion_enriched"] is False
    assert out["errors"] and "not found" in out["errors"][0]
    row = await stage(db)
    assert row.status == "failed" and "not found" in row.error
    assert row.decision_log[-1]["chosen"] == "failed"
