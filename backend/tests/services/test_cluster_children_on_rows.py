"""Staging, dispatching and cancelling cluster children on real rows (in-memory SQLite).

``tests/integration/test_cluster_child_outbox_postgres.py`` holds the locking races; these are the refusals, the
capacity rules and the retry bookkeeping.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.postgres import (
    AgentChildDispatchOutbox,
    AgentInvestigation,
    AgentPipelineRun,
    AgentStageResult,
    FailureCluster,
    Project,
    TestCase,
    TestRun,
)
from app.services import cluster_investigation_orchestrator as orch
from tests.agents.agent_sqlite import accept_str_uuids, sqlite_sessions

P, Q, RUN, PARENT = (uuid.UUID(int=n << 99) for n in (1, 2, 3, 4))
SETTINGS = {
    "enabled": True, "max_children": 2, "max_members": 50, "max_active_per_project": 5, "max_children_per_day": 20,
    "aggregate_budget": {"max_llm_calls": 6, "max_tokens": 12000, "max_cost_usd": 2.0, "max_seconds": 180}}


class World:
    def __init__(self, sessions):
        self.sessions = sessions

    async def add(self, *rows):
        async with self.sessions() as db:
            db.add_all(rows)
            await db.commit()

    async def all(self, model):
        async with self.sessions() as db:
            return (await db.execute(select(model))).scalars().all()

    async def change(self, model, **fields):
        async with self.sessions() as db:
            for row in (await db.execute(select(model))).scalars():
                for name, value in fields.items():
                    setattr(row, name, value)
            await db.commit()

    async def parent(self, settings=SETTINGS, clusters=2, **kw):
        cases = [TestCase(id=uuid.UUID(int=(10 + i) << 90), test_run_id=RUN, test_name=f"t{i}", status="FAILED",
                          test_fingerprint=f"fp{i}") for i in range(clusters)]
        await self.add(
            TestRun(id=RUN, project_id=P, build_number="1", status="FAILED"),
            AgentPipelineRun(**{"id": PARENT, "test_run_id": RUN, "workflow_type": "deep", "status": "running",
                                "spawn_depth": 0, "execution_metadata": {"cluster_child_settings": settings}, **kw}),
            *cases,
            *[FailureCluster(test_run_id=RUN, pipeline_run_id=PARENT, cluster_id=f"cl_{i + 1:03}", label="x",
                             member_test_ids=[str(case.id)]) for i, case in enumerate(cases)])

    async def stage(self, settings=SETTINGS, project=P):
        return await orch.stage_cluster_investigations(
            parent_pipeline_run_id=str(PARENT), project_id=str(project), run_id=str(RUN), frozen_settings=settings)


@pytest.fixture
async def world(monkeypatch):
    accept_str_uuids(monkeypatch)
    async with sqlite_sessions(AgentChildDispatchOutbox, AgentInvestigation, AgentPipelineRun, AgentStageResult,
                               FailureCluster, Project, TestCase, TestRun) as sessions:
        monkeypatch.setattr(orch, "AsyncSessionLocal", sessions)
        yield World(sessions)


@pytest.fixture
def broker(monkeypatch):
    """The Celery task; set ``fail`` to refuse deliveries."""
    from app.worker import tasks

    sent = SimpleNamespace(ids=[], fail=None)

    def apply_async(*, args, **_options):
        if sent.fail:
            raise sent.fail
        sent.ids.append(args[0])

    monkeypatch.setattr(tasks, "run_agent_child_investigation", SimpleNamespace(apply_async=apply_async))
    return sent


# ── Staging ──────────────────────────────────────────────────────────────────


async def test_each_child_gets_a_row_a_task_and_a_delivery_once(world):
    await world.parent()
    first, again = await world.stage(), await world.stage()
    assert (first["status"], first["dispatched_count"], again["dispatched_count"]) == ("dispatched", 2, 2)
    children = await world.all(AgentInvestigation)
    assert len(children) == len(await world.all(AgentChildDispatchOutbox)) == 2
    assert {(c.project_id, c.run_id, c.status, c.mode, c.spawn_depth) for c in children} == {
        (P, RUN, "queued", "shadow", 1)}
    assert sum(c.budget["max_llm_calls"] for c in children) <= 6
    assert [s.status for s in await world.all(AgentStageResult) if s.selected] == ["pending", "pending"]


async def test_another_projects_parent_is_refused(world):
    await world.parent()
    with pytest.raises(ValueError, match="parent_pipeline_authority_invalid"):
        await world.stage(project=Q)
    assert await world.all(AgentInvestigation) == []


@pytest.mark.parametrize("kw", [{"spawn_depth": 1}, {"workflow_type": "offline"}])
async def test_only_a_top_level_deep_run_may_have_children(world, kw):
    await world.parent(**kw)
    with pytest.raises(ValueError, match="authority_invalid"):
        await world.stage()


async def test_a_member_that_is_not_a_failure_of_the_run_is_refused(world):
    await world.parent()
    await world.change(TestCase, status="PASSED")
    with pytest.raises(ValueError, match="cluster_member_authority_invalid"):
        await world.stage()
    assert await world.all(AgentInvestigation) == []


@pytest.mark.parametrize("change", [{"enabled": False}, {"max_children": 0},
                                    {"aggregate_budget": {**SETTINGS["aggregate_budget"], "max_seconds": 0}}])
async def test_a_disabled_or_timeless_policy_starts_no_child(world, change):
    settings = {**SETTINGS, **change}
    await world.parent(settings)
    assert (await world.stage(settings))["dispatched_count"] == 0
    assert await world.all(AgentInvestigation) == []


@pytest.mark.parametrize("limit", ["max_active_per_project", "max_children_per_day"])
async def test_a_project_at_its_limit_skips_the_rest_and_says_so(world, limit):
    settings = {**SETTINGS, limit: 1}
    await world.parent(settings)
    result = await world.stage(settings)
    assert (result["status"], result["dispatched_count"]) == ("capacity_degraded", 1)
    assert [s["skip_reason"] for s in result["dispatch_capacity_skips"]] == ["project_child_capacity_exhausted"]
    assert sorted(s.status for s in await world.all(AgentStageResult)) == ["pending", "skipped"]


# ── Delivery ─────────────────────────────────────────────────────────────────


async def test_a_delivery_is_sent_once(world, broker):
    await world.parent()
    await world.stage()
    assert await orch.relay_child_dispatch_outbox() == {"claimed": 2, "sent": 2, "failed": 0}
    assert await orch.relay_child_dispatch_outbox() == {"claimed": 0, "sent": 0, "failed": 0}
    assert sorted(broker.ids) == sorted(str(row.id) for row in await world.all(AgentInvestigation))


async def test_a_refused_delivery_waits_and_is_retried(world, broker):
    await world.parent(clusters=1)
    await world.stage()
    broker.fail = ConnectionError("broker at user@example.com is down")
    assert (await orch.relay_child_dispatch_outbox())["failed"] == 1
    [row] = await world.all(AgentChildDispatchOutbox)
    assert (row.status, row.attempts) == ("pending", 1)
    assert "ConnectionError" in row.last_error and "user@example.com" not in row.last_error
    broker.fail = None
    assert (await orch.relay_child_dispatch_outbox())["claimed"] == 0, "it must wait before the next try"
    await world.change(AgentChildDispatchOutbox, next_attempt_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    assert (await orch.relay_child_dispatch_outbox())["sent"] == 1


async def test_the_tenth_refusal_ends_the_child_as_failed(world, broker):
    await world.parent(clusters=1)
    await world.stage()
    await world.change(AgentChildDispatchOutbox, attempts=9)
    broker.fail = ConnectionError("down")
    await orch.relay_child_dispatch_outbox()
    [outbox], [child] = await world.all(AgentChildDispatchOutbox), await world.all(AgentInvestigation)
    assert (outbox.status, child.status, child.error) == ("failed", "failed", "cluster_child_dispatch_exhausted")
    assert [s.status for s in await world.all(AgentStageResult)] == ["failed"]


# ── Joining and cancelling ───────────────────────────────────────────────────


async def test_the_join_reports_every_child_as_it_ended(world, broker):
    await world.parent()
    await world.stage()
    one, two = await world.all(AgentInvestigation)
    async with world.sessions() as db:
        (await db.get(AgentInvestigation, one.id)).status = "completed"
        (await db.get(AgentInvestigation, two.id)).status = "failed"
        await db.commit()
    result = await orch.wait_for_cluster_children(parent_pipeline_run_id=str(PARENT), timeout_seconds=0)
    assert (result["status"], result["selected_count"], result["completed_count"]) == ("degraded", 2, 1)
    assert result["stop_reasons"] == ["cluster_child_failed"]
    assert sorted(s.status for s in await world.all(AgentStageResult)) == ["completed", "failed"]


async def test_a_join_that_times_out_cancels_what_has_not_finished(world, broker):
    await world.parent()
    await world.stage()
    one, two = await world.all(AgentInvestigation)
    async with world.sessions() as db:
        (await db.get(AgentInvestigation, one.id)).status = "running"
        await db.commit()
    result = await orch.wait_for_cluster_children(parent_pipeline_run_id=str(PARENT), timeout_seconds=0)
    assert result["stop_reasons"] == ["cluster_child_join_timeout"]
    after = {row.id: row for row in await world.all(AgentInvestigation)}
    assert (after[one.id].status, after[one.id].cancel_requested) == ("running", True)
    assert after[two.id].status == "cancelled"


async def test_cancelling_a_parent_leaves_finished_children_and_other_parents_alone(world):
    await world.parent()
    await world.stage()
    one, two = await world.all(AgentInvestigation)
    async with world.sessions() as db:
        (await db.get(AgentInvestigation, one.id)).status = "completed"
        await db.commit()
    assert await orch.cancel_cluster_children(str(uuid.uuid4()), reason="x") == 0
    assert await orch.cancel_cluster_children(str(PARENT), reason="stopped by user") == 1
    after = {row.id: row.status for row in await world.all(AgentInvestigation)}
    assert after == {one.id: "completed", two.id: "cancelled"}
    assert {row.status for row in await world.all(AgentChildDispatchOutbox)} == {"failed"}
