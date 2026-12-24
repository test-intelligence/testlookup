"""Candidate step authority for workflow evaluation (G4 replay binding).

``_candidate_step_authority`` hashes, per workflow step, every input that can
change that step's output: the resolved agent config, the endpoint identity,
the specialist and deep-only feature flags, the frozen confidence threshold,
the run budget and the plan built from them. Replay evidence only counts for a
candidate whose authority matches, so the property under test is that each of
those inputs moves the hash (and only where it should), never that the hash
has a particular value.

The planner, the behaviour-plan hash, the capability registry and
``step_execution_authority`` run for real. Only the database-backed resolvers
and the feature-flag lookups are replaced, and they record the project they
were asked about.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.postgres import WorkflowDefinition
from app.services import (
    agent_config_resolver,
    agent_investigation_service,
    agent_planner,
    ai_config_resolver,
    cluster_investigation_orchestrator,
    feature_flags,
)
from app.services import workflow_evaluation_service as svc

PROJECT_ID = uuid.uuid4()

DEEP_ONLY_FLAGS = {"async_decision_report_supersession", "aiq_gap_refinement"}
SPECIALIST_FLAGS = {
    "contract_validation",
    "log_intelligence",
    "regression_watchman",
    "change_ownership",
    "defect_commander",
}


def _definition(base: str, steps: list[dict], edges: list[dict] | None = None) -> dict:
    return {
        "workflow_id": "wf.custom.authority",
        "version": 1,
        "project_id": str(PROJECT_ID),
        "base": base,
        "steps": steps,
        "edges": edges or [],
        "loops": [],
        "retry_policy": {"max_attempts": 5, "base_seconds": 30, "cap_seconds": 600},
        "review_policy": "human_required",
        "deadline_seconds": 1500,
    }


def _step(step_id: str, agent: str) -> dict:
    return {"id": step_id, "agent_id": f"agent.{agent}.v1", "tools": [], "reviews": []}


def _row(definition: dict) -> WorkflowDefinition:
    now = datetime.now(timezone.utc)
    return WorkflowDefinition(
        id=uuid.uuid4(),
        project_id=PROJECT_ID,
        workflow_id=definition["workflow_id"],
        version=definition["version"],
        name="Authority workflow",
        description=None,
        base=definition["base"],
        definition=definition,
        status="draft",
        eval_regression_accepted=False,
        created_at=now,
        updated_at=now,
    )


TWO_STEPS = [_step("summarise", "summary"), _step("contracts", "contract_validation")]


class World:
    """The facts the resolvers report; tests change one and compare hashes."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.flags: dict[str, bool] = {}
        self.agent_enabled: dict[str, bool] = {}
        self.endpoint: dict[str, str] = {}
        self.threshold = 80
        self.cluster_enabled = False
        self.run_budget = {
            "max_llm_calls": 10, "max_tokens": 1000, "max_cost_usd": 1.0, "max_seconds": 60,
        }
        self.flag_calls: list[tuple[str, Any]] = []
        self.resolve_calls: list[tuple[Any, str]] = []
        self.cluster_calls: list[Any] = []
        self.policy_calls: list[Any] = []
        self.plans: list[dict] = []

        async def get_effective_ai_config(*, db: Any, fresh: bool) -> dict:
            assert fresh is True
            return {"confidence_threshold": self.threshold, "confidence_threshold_source": "ai_config"}

        async def resolve_for_project(db, project_id, agent_id, *, global_ai_config=None):
            self.resolve_calls.append((project_id, agent_id))
            return SimpleNamespace(agent_id=agent_id)

        def freeze_for_invocation(resolved) -> dict:
            enabled = self.agent_enabled.get(resolved.agent_id, True)
            return {"agent_id": resolved.agent_id, "config": {"enabled": enabled}}

        def endpoint_authority_fingerprint(resolved) -> str:
            return self.endpoint.get(resolved.agent_id, "endpoint-default")

        async def is_enabled(flag: str, *, db: Any, project_id: Any, fresh: bool) -> bool:
            assert fresh is True
            self.flag_calls.append((flag, project_id))
            return self.flags.get(flag, False)

        async def resolve_cluster_child_settings(db, project_id, *, fresh_feature_flags):
            self.cluster_calls.append(project_id)
            return {
                "enabled": self.cluster_enabled,
                "feature_flag_enabled": self.cluster_enabled,
                "policy_enabled": self.cluster_enabled,
                "mode": "shadow",
                "max_children": 3 if self.cluster_enabled else 0,
                "max_members": 50,
                "max_active_per_project": 1,
                "max_children_per_day": 5,
                "aggregate_budget": {
                    "max_llm_calls": 4, "max_tokens": 400, "max_cost_usd": 0.4, "max_seconds": 40,
                },
            }

        async def get_effective_policy(db, project_id):
            self.policy_calls.append(project_id)
            return SimpleNamespace()

        real_plan_hash = agent_planner.compute_workflow_behavior_plan_hash

        def spy_plan_hash(plan: dict) -> str:
            self.plans.append(plan)
            return real_plan_hash(plan)

        monkeypatch.setattr(ai_config_resolver, "get_effective_ai_config", get_effective_ai_config)
        monkeypatch.setattr(agent_config_resolver, "resolve_for_project", resolve_for_project)
        monkeypatch.setattr(agent_config_resolver, "freeze_for_invocation", freeze_for_invocation)
        monkeypatch.setattr(
            agent_config_resolver, "endpoint_authority_fingerprint", endpoint_authority_fingerprint
        )
        monkeypatch.setattr(feature_flags, "is_enabled", is_enabled)
        monkeypatch.setattr(
            cluster_investigation_orchestrator,
            "resolve_cluster_child_settings",
            resolve_cluster_child_settings,
        )
        monkeypatch.setattr(agent_investigation_service, "get_effective_policy", get_effective_policy)
        monkeypatch.setattr(
            agent_investigation_service, "run_budget_from_policy", lambda _policy: dict(self.run_budget)
        )
        monkeypatch.setattr(agent_planner, "compute_workflow_behavior_plan_hash", spy_plan_hash)

    async def authority(self, definition: dict) -> dict[str, str]:
        return await svc._candidate_step_authority(
            object(), project_id=PROJECT_ID, row=_row(definition)
        )

    def last_plan_stage(self, step_id: str) -> dict:
        return next(s for s in self.plans[-1]["stages"] if s["stage"] == step_id)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


# --- shape and determinism ---------------------------------------------------


async def test_one_sha256_per_step_and_stable_for_unchanged_inputs(world: World) -> None:
    definition = _definition("offline", TWO_STEPS)

    first = await world.authority(definition)
    second = await world.authority(definition)

    assert set(first) == {"summarise", "contracts"}
    assert all(len(value) == 64 and int(value, 16) >= 0 for value in first.values())
    assert first == second
    assert first["summarise"] != first["contracts"]


async def test_every_lookup_is_for_the_evaluated_project(world: World) -> None:
    await world.authority(_definition("deep", TWO_STEPS))

    assert {project for project, _agent in world.resolve_calls} == {PROJECT_ID}
    assert sorted(agent for _p, agent in world.resolve_calls) == [
        "agent.contract_validation.v1",
        "agent.summary.v1",
    ]
    assert {project for _flag, project in world.flag_calls} == {PROJECT_ID}
    assert world.cluster_calls == [PROJECT_ID]
    assert world.policy_calls == [PROJECT_ID]


async def test_an_agent_used_by_two_steps_is_resolved_once(world: World) -> None:
    steps = [_step("first", "summary"), _step("second", "summary")]

    authority = await world.authority(_definition("offline", steps))

    assert [agent for _p, agent in world.resolve_calls] == ["agent.summary.v1"]
    assert set(authority) == {"first", "second"}


# --- which settings each base reads -------------------------------------------


async def test_offline_base_never_reads_deep_only_settings(world: World) -> None:
    await world.authority(_definition("offline", TWO_STEPS))

    read = {flag for flag, _project in world.flag_calls}
    assert read == SPECIALIST_FLAGS
    assert world.cluster_calls == []


async def test_offline_hash_ignores_deep_only_settings(world: World) -> None:
    definition = _definition("offline", TWO_STEPS)
    before = await world.authority(definition)

    world.flags.update({flag: True for flag in DEEP_ONLY_FLAGS})
    world.cluster_enabled = True

    assert await world.authority(definition) == before


async def test_deep_base_reads_the_deep_only_settings(world: World) -> None:
    await world.authority(_definition("deep", TWO_STEPS))

    read = {flag for flag, _project in world.flag_calls}
    assert read == SPECIALIST_FLAGS | DEEP_ONLY_FLAGS


@pytest.mark.parametrize("flag", sorted(DEEP_ONLY_FLAGS))
async def test_deep_only_flag_changes_every_step_hash(world: World, flag: str) -> None:
    definition = _definition("deep", TWO_STEPS)
    before = await world.authority(definition)

    world.flags[flag] = True
    after = await world.authority(definition)

    assert all(after[step] != before[step] for step in before)


async def test_cluster_children_setting_changes_every_deep_step_hash(world: World) -> None:
    definition = _definition("deep", TWO_STEPS)
    before = await world.authority(definition)

    world.cluster_enabled = True
    after = await world.authority(definition)

    assert all(after[step] != before[step] for step in before)


# --- what moves the hash ------------------------------------------------------


@pytest.mark.parametrize("flag", sorted(SPECIALIST_FLAGS))
async def test_specialist_flag_changes_every_step_hash(world: World, flag: str) -> None:
    definition = _definition("offline", TWO_STEPS)
    before = await world.authority(definition)

    world.flags[flag] = True
    after = await world.authority(definition)

    assert all(after[step] != before[step] for step in before)


async def test_specialist_flag_decides_whether_its_stage_is_planned(world: World) -> None:
    definition = _definition("deep", TWO_STEPS)

    await world.authority(definition)
    assert world.last_plan_stage("contracts")["planned"] is False

    world.flags["contract_validation"] = True
    await world.authority(definition)
    assert world.last_plan_stage("contracts")["planned"] is True


async def test_endpoint_change_moves_only_the_steps_of_that_agent(world: World) -> None:
    definition = _definition("offline", TWO_STEPS)
    before = await world.authority(definition)

    world.endpoint["agent.contract_validation.v1"] = "endpoint-rotated"
    after = await world.authority(definition)

    assert after["contracts"] != before["contracts"]
    assert after["summarise"] == before["summarise"]


async def test_a_disabled_agent_is_planned_off_with_its_rationale(world: World) -> None:
    definition = _definition("offline", TWO_STEPS)
    before = await world.authority(definition)

    world.agent_enabled["agent.summary.v1"] = False
    after = await world.authority(definition)

    stage = world.last_plan_stage("summarise")
    assert stage["planned"] is False
    assert stage["rationale"] == agent_planner.agent_disabled_rationale("agent.summary.v1")
    # The plan is shared, so a disabled agent moves every step's authority.
    assert all(after[step] != before[step] for step in before)


async def test_a_disabled_agent_on_an_unplanned_stage_keeps_the_planner_rationale(
    world: World,
) -> None:
    # contract_validation's flag is off, so the planner already skips the stage;
    # the agent switch must not overwrite the planner's own reason.
    world.agent_enabled["agent.contract_validation.v1"] = False
    await world.authority(_definition("deep", TWO_STEPS))

    stage = world.last_plan_stage("contracts")
    assert stage["planned"] is False
    assert stage["rationale"] != agent_planner.agent_disabled_rationale(
        "agent.contract_validation.v1"
    )


async def test_stored_confidence_threshold_changes_the_authority(world: World) -> None:
    definition = _definition("offline", TWO_STEPS)
    before = await world.authority(definition)

    world.threshold = 65
    after = await world.authority(definition)

    assert all(after[step] != before[step] for step in before)


async def test_run_budget_changes_the_authority(world: World) -> None:
    definition = _definition("offline", TWO_STEPS)
    before = await world.authority(definition)

    world.run_budget = {**world.run_budget, "max_llm_calls": 11}
    after = await world.authority(definition)

    assert all(after[step] != before[step] for step in before)


# --- plan shape ---------------------------------------------------------------


async def test_plan_stages_follow_the_definition_and_carry_its_identity(world: World) -> None:
    steps = [_step("summarise", "summary"), _step("triage_step", "triage")]
    await world.authority(_definition("offline", steps))

    plan = world.plans[-1]
    assert [s["stage"] for s in plan["stages"]] == ["summarise", "triage_step"]
    assert [s["capability_id"] for s in plan["stages"]] == [
        "agent.summary.v1",
        "agent.triage.v1",
    ]
    assert plan["workflow_id"] == "wf.custom.authority"
    assert plan["workflow_version"] == 1
    assert plan["workflow_ref"] == "wf.custom.authority@1"


async def test_dependencies_come_from_incoming_edges(world: World) -> None:
    steps = [
        _step("ingest", "ingestion"),
        _step("detect", "anomaly_detection"),
        _step("summarise", "summary"),
    ]
    edges = [
        {"from": "ingest", "to": "detect"},
        {"from": ["ingest", "detect"], "to": "summarise"},
    ]
    await world.authority(_definition("offline", steps, edges))

    assert world.last_plan_stage("ingest")["dependencies"] == []
    assert world.last_plan_stage("detect")["dependencies"] == ["ingest"]
    assert world.last_plan_stage("summarise")["dependencies"] == ["ingest", "detect"]


async def test_an_edge_change_moves_the_authority(world: World) -> None:
    steps = [_step("ingest", "ingestion"), _step("summarise", "summary")]
    chained = await world.authority(
        _definition("offline", steps, [{"from": "ingest", "to": "summarise"}])
    )
    unchained = await world.authority(_definition("offline", steps))

    assert chained["summarise"] != unchained["summarise"]
    assert chained["ingest"] != unchained["ingest"]


async def test_an_unregistered_capability_fails_closed(world: World, monkeypatch) -> None:
    # The registry changed between validation and evaluation: evaluation must
    # refuse rather than hash a step nothing can run.
    from app.services import agent_capability_registry

    registry = dict(agent_capability_registry.CAPABILITY_REGISTRY)
    registry.pop("contract_validation")
    monkeypatch.setattr(agent_capability_registry, "CAPABILITY_REGISTRY", registry)

    with pytest.raises(ValueError, match="unregistered workflow capability: contract_validation"):
        await world.authority(_definition("offline", TWO_STEPS))


# --- the historical side of the same fact (W04 AGT-16) -------------------------


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"gap_refinement_settings": {"enabled": True}}, True),
        ({"gap_refinement_settings": {"enabled": False}}, False),
        # A stored value wins over the frozen plan.
        (
            {
                "gap_refinement_settings": {"enabled": False},
                "initial_workflow_plan": {"stages": [{"stage": "gap_detection", "planned": True}]},
            },
            False,
        ),
        # Not a bool: fall back to what the frozen plan decided.
        (
            {
                "gap_refinement_settings": {"enabled": "yes"},
                "initial_workflow_plan": {"stages": [{"stage": "gap_detection", "planned": True}]},
            },
            True,
        ),
        ({"initial_workflow_plan": {"stages": [{"stage": "gap_detection", "planned": True}]}}, True),
        ({"initial_workflow_plan": {"stages": [{"stage": "gap_detection", "planned": False}]}}, False),
        # planned must be exactly True.
        ({"initial_workflow_plan": {"stages": [{"stage": "gap_detection", "planned": 1}]}}, False),
        # An offline plan has no gap stage; legacy rows have no plan.
        ({"initial_workflow_plan": {"stages": [{"stage": "summary", "planned": True}]}}, False),
        ({}, False),
        ({"initial_workflow_plan": "corrupt"}, False),
        ({"initial_workflow_plan": {"stages": "corrupt"}}, False),
        ({"initial_workflow_plan": {"stages": ["corrupt", {"stage": "gap_detection", "planned": True}]}}, True),
    ],
)
def test_historical_gap_refinement_settings(metadata: dict, expected: bool) -> None:
    assert svc._historical_gap_refinement_settings(metadata) == {"enabled": expected}
