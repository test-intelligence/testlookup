"""TestHealthAgent.run on real test cases and stage rows; only the Mongo payload store is replaced."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.agents import base
from app.agents import test_health_agent as module
from app.models.postgres import AgentPipelineRun, AgentStageResult, TestCase
from tests.agents.agent_sqlite import EventLog, accept_str_uuids, sqlite_sessions

CLEAN = "def test_total():\n    order = checkout(cart)\n    assert order.total == 10, 'wrong total'\n"
SLEEPY = CLEAN.replace("    assert", "    time.sleep(5)\n    assert")
SWALLOWS = "public void pay() { try { charge(); } catch (Exception e) {} assertTrue(paid); }"


class Mongo:
    """The one collection the agent reads."""

    def __init__(self):
        self.docs, self.fail = {}, False

    def __getitem__(self, _name):
        return self

    async def find_one(self, query, _projection):
        if self.fail:
            raise ConnectionError("mongo is down")
        return self.docs.get(query["test_case_id"])


@pytest.fixture
async def world(monkeypatch):
    accept_str_uuids(monkeypatch)
    mongo, messages = Mongo(), []

    async def broadcast(_self, _project, payload):
        messages.append(payload)

    monkeypatch.setattr(base, "emit_event", EventLog().emit)
    monkeypatch.setattr(base.BaseAgent, "broadcast_progress", broadcast)
    monkeypatch.setattr("app.db.mongo.get_mongo_db", lambda: mongo)
    async with sqlite_sessions(AgentPipelineRun, AgentStageResult, TestCase) as sessions:
        monkeypatch.setattr(base, "AsyncSessionLocal", sessions)
        monkeypatch.setattr(module, "AsyncSessionLocal", sessions)
        pipeline = uuid.uuid4()
        async with sessions() as db:
            db.add(AgentPipelineRun(id=pipeline, test_run_id=uuid.uuid4(), status="running"))
            db.add(AgentStageResult(pipeline_run_id=pipeline, stage_name="test_health"))
            await db.commit()

        async def case(source=None, error="AssertionError: 1 != 2"):
            case_id = uuid.uuid4()
            async with sessions() as db:
                db.add(TestCase(id=case_id, test_run_id=uuid.uuid4(), test_name="test_total", status="FAILED", test_fingerprint="fp",
                                error_message=error))
                await db.commit()
            if source is not None:
                mongo.docs[str(case_id)] = {"analysis": source}
            return str(case_id)

        async def run(*ids, category="AUTOMATION_DEFECT"):
            return await module.TestHealthAgent().run({
                "pipeline_run_id": str(pipeline), "project_id": "p",
                "analyses": {i: {"failure_category": category} for i in ids}})

        async def stage():
            async with sessions() as db:
                return (await db.execute(select(AgentStageResult))).scalar_one()

        yield type("World", (), dict(case=staticmethod(case), run=staticmethod(run), stage=staticmethod(stage),
                                     mongo=mongo, messages=messages))


@pytest.mark.parametrize("source,score,critical,warning", [
    ({"test_source": CLEAN}, 90, 0, 0),
    ({"source_code": SLEEPY}, 70, 0, 1),
    ({"test_source": SWALLOWS}, 30, 1, 0),
    ({"test_source": SWALLOWS.replace("assertTrue(paid);", "")}, 20, 2, 0),
], ids=["clean", "one warning", "one critical", "two criticals"])
async def test_the_health_score_follows_the_worst_problem_in_the_source(world, source, score, critical, warning):
    case_id = await world.case(source)
    [finding] = (await world.run(case_id))["test_health_findings"]
    assert (finding["health_score"], finding["critical_count"], finding["warning_count"]) == (score, critical, warning)
    assert (finding["test_case_id"], finding["test_name"]) == (case_id, "test_total")
    assert finding["source_status"] == "source_available"


async def test_an_error_message_is_not_scored_as_if_it_were_the_source(world):
    case_id = await world.case()
    [finding] = (await world.run(case_id))["test_health_findings"]
    assert finding["source_status"] == "insufficient_source_context"
    assert finding["violations"] == [], "an unread test must not be accused of an anti-pattern"
    stage = await world.stage()
    assert stage.result_data == {"analyzed": 1, "with_violations": 0, "insufficient_source": 1}
    assert [d["decision_point"] for d in stage.decision_log] == [
        "test_health_scope", "source_context_availability"]


async def test_an_error_message_that_holds_the_test_code_is_used(world):
    [finding] = (await world.run(await world.case(error=SLEEPY)))["test_health_findings"]
    assert (finding["source_status"], finding["warning_count"]) == ("source_available", 1)


async def test_an_unreachable_source_store_is_missing_source_not_a_failed_stage(world):
    case_id = await world.case({"test_source": SWALLOWS})
    world.mongo.fail = True
    [finding] = (await world.run(case_id))["test_health_findings"]
    assert finding["source_status"] == "insufficient_source_context"
    assert (await world.stage()).status == "completed"


async def test_only_automation_defects_are_examined(world):
    out = await world.run(await world.case({"test_source": SWALLOWS}), category="PRODUCT_BUG")
    assert out["test_health_findings"] == []
    stage = await world.stage()
    assert (stage.status, stage.result_data) == ("completed", {"analyzed": 0})
    assert stage.decision_log[0]["chosen"] == "skip_no_automation_defects"


async def test_a_deleted_test_yields_no_finding(world):
    out = await world.run(str(uuid.uuid4()))
    assert out["test_health_findings"] == []
    assert (await world.stage()).result_data["analyzed"] == 0


async def test_the_cap_of_fifteen_is_stated_in_the_trail(world):
    ids = [await world.case({"test_source": CLEAN}) for _ in range(16)]
    out = await world.run(*ids)
    assert [f["test_case_id"] for f in out["test_health_findings"]] == ids[:15]
    [scope] = (await world.stage()).decision_log
    assert scope["context"] == {"candidates": 16, "analyzed": 15, "capped": True}
    assert "1 not examined" in scope["rationale"]
