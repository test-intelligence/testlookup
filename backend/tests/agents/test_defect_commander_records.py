"""DefectCommander: the defect row it writes and the stage record around it (in-memory SQLite).

Real: cluster selection, scoring, the approval policy, the duplicate lookup, the insert with its constraints.
Replaced: the ticket text (scripted, as a model would answer), the memory / vector lookup and the cache bump.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.agents import base
from app.agents import defect_commander as module
from app.models.postgres import (
    AgentPipelineRun,
    AgentStageResult,
    AIAnalysis,
    Defect,
    FailureCluster,
    TestCase,
)
from app.services.pipeline_lease import LeaseLost
from tests.agents.agent_sqlite import EventLog, accept_str_uuids, sqlite_sessions

RUN, PIPELINE, CASE = uuid.UUID(int=1 << 99), uuid.UUID(int=3 << 99), uuid.UUID(int=5 << 99)
PROJECT = str(uuid.UUID(int=7 << 99))


@pytest.fixture
async def world(monkeypatch):
    accept_str_uuids(monkeypatch)
    ticket = {"title": "Checkout times out", "description": "d", "component": "checkout", "owner_team": "payments",
              "labels": ["x"]}

    async def quiet(*_a, **_k):
        return None

    async def ticket_text(_self, _state, _cluster, _analyses):
        return dict(ticket)

    async def no_duplicate(**_k):
        return None, False

    monkeypatch.setattr(base, "emit_event", EventLog().emit)
    monkeypatch.setattr(base.BaseAgent, "broadcast_progress", quiet)
    monkeypatch.setattr("app.services.cache_service.bump_analytics_epoch", quiet)
    monkeypatch.setattr(module.DefectCommander, "_jira_content_for_state", ticket_text)
    monkeypatch.setattr(module, "_find_duplicate_semantic", no_duplicate)
    async with sqlite_sessions(
        AgentPipelineRun, AgentStageResult, AIAnalysis, Defect, FailureCluster, TestCase
    ) as sessions:
        monkeypatch.setattr(base, "AsyncSessionLocal", sessions)
        monkeypatch.setattr(module, "AsyncSessionLocal", sessions)
        async with sessions() as db:
            db.add(AgentPipelineRun(id=PIPELINE, test_run_id=RUN, status="running"))
            db.add(AgentStageResult(pipeline_run_id=PIPELINE, stage_name="defect_commander"))
            db.add(TestCase(id=CASE, test_run_id=RUN, test_name="t", status="FAILED", test_fingerprint="fp"))
            db.add(AIAnalysis(test_case_id=CASE, failure_category="PRODUCT_BUG", confidence_score=90))
            db.add(FailureCluster(test_run_id=RUN, pipeline_run_id=PIPELINE, cluster_id="cl_001",
                                  label="Timeouts in checkout", size=1, member_test_ids=[str(CASE)]))
            await db.commit()
        yield type("World", (), {"sessions": sessions, "ticket": ticket})


async def run(**state):
    return await module.DefectCommander().run({
        "pipeline_run_id": str(PIPELINE), "test_run_id": str(RUN), "project_id": PROJECT,
        "failure_clusters": [{"cluster_id": "cl_001", "size": 1}], **state})


async def rows(world, model):
    async with world.sessions() as db:
        return (await db.execute(select(model))).scalars().all()


async def test_the_largest_cluster_becomes_one_open_defect_awaiting_review(world):
    out = await run()
    [defect] = await rows(world, Defect)
    assert (out["defect_promotion"]["defect_id"], defect.ai_confidence_score) == (str(defect.id), 90)
    assert defect.policy_evaluation["confidence_score"] == 90, "the approver reads how sure it is, not the risk"
    assert (str(defect.project_id), defect.test_case_id, defect.cluster_id) == (PROJECT, CASE, "cl_001")
    assert (defect.resolution_status, defect.approval_status) == ("OPEN", "pending_review")
    assert (defect.title, defect.owner_team, defect.failure_category) == (
        "Checkout times out", "payments", "PRODUCT_BUG")
    assert defect.is_duplicate is False
    assert out["defect_promotion"]["jira_blocked_reason"] == "no_jira_project_key"
    [stage] = await rows(world, AgentStageResult)
    assert (stage.status, stage.result_data["defect_id"]) == ("completed", str(defect.id))


@pytest.mark.parametrize("member", ["not-a-uuid", str(uuid.UUID(int=9 << 99))], ids=["bad id", "deleted case"])
async def test_a_cluster_whose_member_is_gone_still_gets_its_defect(world, member):
    async with world.sessions() as db:
        cluster = (await db.execute(select(FailureCluster))).scalar_one()
        out = await module.DefectCommander()._persist_defect(
            test_run_id=str(RUN), project_id=PROJECT, analyses=[], dim_scores={"diagnosis_conf": 12.4}, severity="LOW",
            jira_content={}, cluster=type("C", (), {"cluster_id": "cl_001", "label": cluster.label,
                                                    "member_test_ids": [member]}))
    [defect] = await rows(world, Defect)
    assert defect.id == out and defect.test_case_id is None
    assert (defect.title, defect.ai_confidence_score) == ("Timeouts in checkout", 88), "it stores the risk, 100 minus how sure"


async def test_no_cluster_is_a_result_with_no_defect(world):
    out = await run(failure_clusters=[])
    assert (out["defect_promotion"], out["errors"]) == (None, [])
    assert await rows(world, Defect) == []
    [stage] = await rows(world, AgentStageResult)
    assert (stage.status, stage.fallback_reason) == ("completed", "no_failure_cluster")


async def test_a_failed_promotion_is_a_failed_stage(world):
    out = await run(cluster_id="cl_404")
    assert out["defect_promotion"] is None and "cl_404" in out["errors"][0]
    [stage] = await rows(world, AgentStageResult)
    assert stage.status == "failed" and "cl_404" in stage.error
    assert stage.decision_log[-1]["chosen"] == "not_promoted"


async def test_a_promotion_that_times_out_is_a_failed_stage(world, monkeypatch):
    async def timeout(_self, _state):
        raise TimeoutError()

    monkeypatch.setattr(module.DefectCommander, "_promote", timeout)
    assert (await run())["errors"] == ["TimeoutError"], "an error without text is named by its type"
    [stage] = await rows(world, AgentStageResult)
    assert (stage.status, stage.error) == ("failed", "TimeoutError")


async def test_a_lost_lease_is_not_recorded_as_a_failed_promotion(world, monkeypatch):
    async def lost(_self, _state):
        raise LeaseLost(str(PIPELINE), "old")

    monkeypatch.setattr(module.DefectCommander, "_promote", lost)
    with pytest.raises(LeaseLost):
        await run()
    [stage] = await rows(world, AgentStageResult)
    assert stage.status == "running", "the new holder owns this row"


async def test_the_saved_title_fits_its_column(world):
    world.ticket["title"] = "t" * 300
    await run()
    [defect] = await rows(world, Defect)
    assert len(defect.title) <= Defect.__table__.c.title.type.length


async def test_running_the_stage_again_reports_the_existing_defect(world, monkeypatch):
    made = (await run())["defect_promotion"]
    first = made["defect_id"]

    async def not_again(_self, _state, _cluster, _analyses):
        raise AssertionError("no ticket text is paid for when nothing will be created")

    monkeypatch.setattr(module.DefectCommander, "_jira_content_for_state", not_again)
    out = await run()
    promotion = out["defect_promotion"]
    assert out["errors"] == [] and len(await rows(world, Defect)) == 1
    assert (promotion["defect_id"], promotion["duplicate_defect_id"], promotion["duplicate_detected"]) == (
        first, first, True)
    assert (promotion["title"], promotion["approval_status"], promotion["requires_approval"]) == (
        "Checkout times out", "pending_review", True)
    assert (promotion["jira_ticket"], promotion["jira_blocked_reason"]) == (None, "duplicate_detected")
    assert promotion["composite_score"] == made["composite_score"] > 0
    [stage] = await rows(world, AgentStageResult)
    assert stage.status == "completed" and stage.decision_log[-1]["chosen"] == "already_open"


@pytest.mark.parametrize("change", [
    {"resolution_status": "RESOLVED"}, {"test_case_id": uuid.UUID(int=6 << 99)},
    {"resolution_status": "IN_PROGRESS", "project_id": uuid.UUID(int=8 << 99)},
], ids=["closed", "another test", "another project"])
async def test_a_defect_that_does_not_cover_this_cluster_does_not_stop_it(world, change):
    saved = {"project_id": uuid.UUID(PROJECT), "test_case_id": CASE, "cluster_id": "cl_001", "title": "old",
             "resolution_status": "OPEN", **change}
    async with world.sessions() as db:
        db.add(Defect(**saved))
        await db.commit()
    promotion = (await run())["defect_promotion"]
    assert promotion["title"] == "Checkout times out" and len(await rows(world, Defect)) == 2
