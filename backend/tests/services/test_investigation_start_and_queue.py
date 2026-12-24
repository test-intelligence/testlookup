"""Starting an investigation: what stops it, and what is left behind when the queue is down (``agent_investigation_service``).

``maybe_auto_trigger`` runs at the end of a run and inside the release gate, so whatever goes wrong here must not reach
them. The routes are in ``tests/test_investigator_api.py``.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import settings
from app.models.postgres import AgentConfig, AgentInvestigation
from app.services import agent_config_service
from app.services import agent_investigation_service as svc
from tests.integration_world_fakes import add_project, add_run, open_world


@pytest.fixture
async def world(monkeypatch):
    """One failed run, and a queue that keeps the ids it was given (``queue.down`` makes it unreachable)."""
    async with open_world() as maker:
        queue = SimpleNamespace(ids=[], down=False, saved_first=[])
        project = await add_project(maker, "Ours")
        run = await add_run(maker, project, {"pay": ("FAILED", "x")})

        def delay(investigation_id: str) -> None:
            if queue.down:
                raise ConnectionError("broker is down")
            queue.ids.append(investigation_id)

        monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", maker)
        monkeypatch.setattr("app.worker.tasks.run_agent_investigation", SimpleNamespace(delay=delay))
        yield SimpleNamespace(maker=maker, project=project, run=run, queue=queue)


async def rows(world) -> list[AgentInvestigation]:
    async with world.maker() as db:
        return list((await db.execute(select(AgentInvestigation).order_by(AgentInvestigation.created_at))).scalars().all())


async def configure(world, *, enabled=True, mode="shadow", **extension) -> None:
    config = agent_config_service.default_config("investigator").model_dump(mode="json", exclude={"agent_id", "enabled", "mode"})
    config["extensions"]["investigator"].update(extension)
    async with world.maker() as db:
        db.add(AgentConfig(project_id=world.project, agent_id="investigator", enabled=enabled, mode=mode, config=config))
        await db.commit()


async def test_a_trigger_saves_the_investigation_and_then_queues_it(world):
    started = await svc.maybe_auto_trigger(world.run, "auto:gate_no_go")

    (row,) = await rows(world)
    assert world.queue.ids == [str(started)] == [str(row.id)]
    assert (row.status, row.mode, row.triggered_by, row.project_id, row.run_id) == (
        "queued", "shadow", "auto:gate_no_go", world.project, world.run)
    assert row.budget == {"max_llm_calls": 30, "max_tokens": 60000, "max_cost_usd": 5.0, "max_seconds": 300}
    assert {hypothesis["status"] for hypothesis in row.hypotheses} == {"pending"}


async def test_when_the_queue_is_down_the_investigation_stays_queued_and_the_caller_goes_on(world):
    world.queue.down = True
    started = await svc.maybe_auto_trigger(world.run, "auto:newly_failing")
    assert [(row.id, row.status) for row in await rows(world)] == [(started, "queued")]
    assert svc.enqueue_investigation_task(started) is False
    world.queue.down = False
    assert svc.enqueue_investigation_task(started) is True and world.queue.ids == [str(started)]


async def test_a_run_under_investigation_is_not_started_again(world):
    first = await svc.maybe_auto_trigger(world.run, "auto:newly_failing")
    assert await svc.maybe_auto_trigger(world.run, "auto:gate_no_go") is None
    assert [row.id for row in await rows(world)] == [first] and world.queue.ids == [str(first)]


async def test_a_project_that_switched_it_off_is_left_alone(world):
    await configure(world, enabled=False)
    assert await svc.maybe_auto_trigger(world.run, "auto:newly_failing") is None
    assert (await rows(world), world.queue.ids) == ([], [])


async def test_the_daily_limit_counts_this_projects_investigations_only(world):
    await configure(world, mode="suggest", budgets={**svc.DEFAULT_BUDGETS, "max_runs_per_day": 2})
    other = await add_project(world.maker, "Theirs")
    for project in (other, world.project, world.project, world.project):
        run = await add_run(world.maker, project, {"pay": ("FAILED", "x")})
        await svc.maybe_auto_trigger(run, "auto:newly_failing")
    assert [(row.project_id == world.project, row.mode) for row in await rows(world)] == [
        (False, "shadow"), (True, "suggest"), (True, "suggest")]


async def test_an_unknown_run_or_a_database_that_is_down_never_stops_the_caller(world, monkeypatch):
    assert await svc.maybe_auto_trigger(uuid.uuid4(), "auto:gate_no_go") is None

    def down():
        raise ConnectionError("database is down")

    monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", down)
    assert await svc.maybe_auto_trigger(world.run, "auto:gate_no_go") is None
    assert (await rows(world), world.queue.ids) == ([], [])


@pytest.mark.parametrize(("stored", "used"), [
    (None, 10), ({}, 10), ({"max_runs_per_day": 3}, 3), ({"max_runs_per_day": 0}, 0), ({"max_runs_per_day": -1}, 10),
    ({"max_runs_per_day": True}, 10), ({"max_runs_per_day": "3"}, 10), ({"max_runs_per_day": 3.9}, 3),
])
def test_a_stored_budget_counts_only_when_it_is_an_amount(stored, used):
    budgets = svc._effective_budgets(stored)
    assert budgets == {**svc.DEFAULT_BUDGETS, "max_runs_per_day": used}
    assert type(budgets["max_runs_per_day"]) is int


# -- A deployment that lowers its ceilings ----------------------------------------


@pytest.mark.xfail(strict=True, raises=ValidationError, reason=(
    "product bug: agent_config_service.default_config builds the investigator and fixer defaults without the clamp it "
    "gives every other agent, and serialize_policy validates a stored row again, so a deployment that lowers "
    "AGENT_MAX_ATTEMPTS_CEILING or AGENT_MAX_TIMEOUT_CEILING below the old values cannot read any project's policy: the "
    "AI pipeline of every run stops at its start, and a new investigation answers 500"))
@pytest.mark.parametrize(("ceiling", "value"), [("AGENT_MAX_ATTEMPTS_CEILING", 2), ("AGENT_MAX_TIMEOUT_CEILING", 45)])
@pytest.mark.parametrize("configured", [False, True], ids=["defaults", "a stored row"])
async def test_a_lowered_ceiling_leaves_the_investigators_policy_readable(world, monkeypatch, ceiling, value, configured):
    if configured:
        await configure(world, mode="suggest")
    monkeypatch.setattr(settings, ceiling, value)
    async with world.maker() as db:
        policy = await svc.get_effective_policy(db, world.project)
    assert (policy["enabled"], policy["mode"]) == (True, "suggest" if configured else "shadow")
    assert policy["budgets"]["max_runs_per_day"] == 10
