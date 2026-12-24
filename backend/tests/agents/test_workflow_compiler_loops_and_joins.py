"""Workflow definitions that look right in the editor: which ones the compiler refuses, and how joins and loops run.

``test_workflow_compiler_refusals.py`` covers conditions, edges and configs; here it is the shape of the graph. The run
tests execute the compiled graph itself, with steps that only note that they ran.
"""
from __future__ import annotations

from typing import Any

import pytest

from app.agents import workflow_compiler
from app.agents.workflow_compiler import compile_workflow, evaluate_condition
from app.services.agent_config_service import default_config
from app.services.workflow_definition_service import WorkflowBodyV1
from tests.agents.test_workflow_compiler_refusals import BASE, ELSE, PLAIN, errors_of, errors_when, third_step

RETRY = {"field": "fallback_used", "op": "is_true"}
REGRESSED = {"field": "is_regression", "op": "is_true"}


def with_steps(*agents: str, edges: list[dict[str, Any]], loops: tuple[dict[str, Any], ...] = ()) -> dict[str, Any]:
    """The base definition with one more step per agent; the step has the agent's short name."""
    more = [{"id": name, "agent_id": f"agent.{name}.v1"} for name in agents]
    return {**BASE, "steps": [*BASE["steps"], *more], "edges": edges, "loops": list(loops)}


def loop(source: str, to: str, when: dict[str, Any] = RETRY, turns: int = 1) -> dict[str, Any]:
    return {"from": source, "to": to, "when": when, "max_iterations": turns}


async def ran(definition: dict[str, Any], **state: Any) -> list[str]:
    """The steps in the order in which the compiled graph ran them."""
    steps: list[str] = []

    def noting(name: str) -> Any:
        async def execute(_state: Any) -> dict[str, Any]:
            steps.append(name)
            return {}
        return execute

    body = WorkflowBodyV1.model_validate(definition)
    graph = compile_workflow(body, node_executors={step.id: noting(step.id) for step in body.steps}).graph
    await graph.compile().ainvoke({"total_tests": 1, **state})
    return steps


# ── refused ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("agent", ["agent.cluster_investigation.v1", "agent.workflow.v1"])
def test_work_that_another_step_starts_cannot_be_drawn_as_a_step(agent):
    refused = errors_of(lambda d: d["steps"].append({"id": "extra", "agent_id": agent}))
    assert f"step extra: capability '{agent}' cannot be a top-level workflow step" in refused


def test_the_same_tool_twice_is_refused():
    config = default_config("agent.root_cause_analysis.v1")
    tool = config.tools.allowlist[0]
    analysis = {"id": "analysis", "agent_id": "agent.root_cause_analysis.v1", "tools": [tool]}
    edges = [PLAIN, {"from": "ingest", "to": "analysis"}]
    assert errors_of(lambda d: d.update(steps=[*d["steps"], analysis], edges=edges)) == ""
    twice = {**analysis, "tools": [tool, tool]}
    assert errors_of(lambda d: d.update(steps=[*d["steps"], twice], edges=edges)) == "step analysis: tools must be unique"


@pytest.mark.parametrize(("permission", "mode", "allowed"), [
    ("mutating", "suggest", False), ("mutating", "act", True), ("propose_action", "shadow", False), ("propose_action", "suggest", True),
])
def test_a_tool_that_may_do_more_than_the_agent_is_refused(permission, mode, allowed, monkeypatch):
    agent = "agent.root_cause_analysis.v1"
    tool = default_config(agent).tools.allowlist[0]
    config = default_config(agent).model_copy(update={"mode": mode})
    monkeypatch.setitem(workflow_compiler.AGENT_TOOL_PERMISSIONS, tool, permission)
    analysis = {"id": "analysis", "agent_id": agent, "tools": [tool]}
    refused = errors_of(lambda d: d.update(steps=[*d["steps"], analysis], edges=[PLAIN, {"from": "ingest", "to": "analysis"}]),
                        agent_configs={agent: config})
    assert refused == ("" if allowed else f"step analysis: tool {tool!r} permission {permission!r} is not allowed by mode {mode!r}")


def test_steps_that_only_wait_for_each_other_are_named():
    refused = errors_of(lambda d: d.update(with_steps("anomaly_detection", "test_health", edges=[
        PLAIN, {"from": "anomaly_detection", "to": "test_health"}, {"from": "test_health", "to": "anomaly_detection"}])))
    assert "step 'anomaly_detection' is unreachable from entry 'ingest'" in refused
    assert "step 'test_health' is unreachable from entry 'ingest'" in refused
    assert "contain a cycle" in refused


ANOMALY = {"from": "summary", "to": "anomaly"}


@pytest.mark.parametrize(("edges", "reason"), [
    ([PLAIN, {"from": ["ingest", "summary"], "to": "anomaly", "join": "all"}], "cannot also participate in a multi-source edge"),
    ([PLAIN, ANOMALY, {"from": "summary", "to": "__end__"}], "requires one unconditional continuation"),
    ([PLAIN, ANOMALY, {"from": "summary", "to": "__end__", "when": REGRESSED}], "requires one unconditional continuation"),
    ([PLAIN, ANOMALY], ""),
    ([PLAIN, {**ANOMALY, "when": REGRESSED}, {**ELSE, "from": "summary"}], ""),
], ids=["part of a join", "two ways on", "a way on and a branch", "one way on", "a full branch"])
def test_a_step_that_may_loop_back_has_one_clear_way_on(edges, reason):
    def change(document: dict[str, Any]) -> None:
        third_step(*edges)(document)
        document["loops"] = [loop("summary", "ingest")]

    refused = errors_of(change)
    assert reason in refused and bool(reason) == bool(refused)


# ── conditions ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("condition", "verdict", "expected"), [
    ({"field": "review_verdict", "op": "ne", "value": "pass"}, "reject", True),
    ({"field": "review_verdict", "op": "ne", "value": "pass"}, "pass", False),
    ({"field": "review_verdict", "op": "ne", "value": None}, None, False),
    ({"field": "review_verdict", "op": "eq", "value": None}, None, True),
    ({"not": {"op": "else"}}, "pass", False),
    ({"any": [{"field": "review_verdict", "op": "eq", "value": "reject"}, {"op": "else"}]}, "pass", True),
])
def test_a_condition_on_a_verdict_that_may_be_missing(condition, verdict, expected):
    assert errors_when(condition) == ""
    state = {} if verdict is None else {"review_verdict": {"verdict": verdict}}
    assert evaluate_condition(condition, state=state, config={}) is expected


# ── the compiled graph ───────────────────────────────────────────────────────


async def test_a_step_behind_an_all_join_runs_once_after_every_source():
    order = await ran(with_steps("anomaly_detection", "gap_detection", "test_health", edges=[
        PLAIN, {"from": "ingest", "to": "anomaly_detection"}, {"from": "summary", "to": "gap_detection"},
        {"from": ["anomaly_detection", "gap_detection"], "to": "test_health", "join": "all"}]))
    assert order[0] == "ingest" and order[-1] == "test_health"
    assert sorted(order) == ["anomaly_detection", "gap_detection", "ingest", "summary", "test_health"]


@pytest.mark.parametrize(("used", "turns", "rounds"), [(False, 2, 1), (True, 2, 3), (True, 1, 2)])
async def test_a_loop_on_the_last_step_ends_the_run_when_it_is_done(used, turns, rounds):
    definition = with_steps(edges=[PLAIN], loops=(loop("summary", "ingest", turns=turns),))
    assert await ran(definition, fallback_used=used) == ["ingest", "summary"] * rounds


@pytest.mark.xfail(strict=True, raises=KeyError, reason=(
    "BUG: compile_workflow (workflow_compiler.py:746) takes the 'else' of the LOOP for a way on, so the graph has no way "
    "to its end: the definition is accepted, every step runs, then the run fails with KeyError '__end__'"))
async def test_a_loop_that_always_repeats_ends_the_run_when_its_turns_are_used_up():
    definition = with_steps(edges=[PLAIN], loops=(loop("summary", "ingest", {"op": "else"}),))
    assert errors_of(lambda d: d.update(definition)) == ""
    assert await ran(definition) == ["ingest", "summary"] * 2


async def test_a_loop_that_always_repeats_goes_on_to_the_next_step_after_its_turns():
    definition = with_steps("anomaly_detection", edges=[PLAIN, {"from": "summary", "to": "anomaly_detection"}],
                            loops=(loop("summary", "ingest", {"op": "else"}, turns=2),))
    assert await ran(definition) == [*["ingest", "summary"] * 3, "anomaly_detection"]
