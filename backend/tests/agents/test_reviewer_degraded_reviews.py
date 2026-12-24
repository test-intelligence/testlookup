# ruff: noqa: F811 - the ``world`` fixture is imported from the workflow tests and requested by name
"""The reviewer when something is missing: a silent model, unreadable settings, a broken input, no calls left.

Real: the reviewer, its settings as frozen in the pipeline's own row (SQLite), the supervisor and the step budget; in the
last part whole pipelines with a review step (``world``: real tables, compiler and graph). Scripted: the two models and
the other agents. ``test_reviewer_agent.py`` and ``test_reviewer_model_supervisor.py`` cover the checks themselves.
"""
from __future__ import annotations

import json
import uuid
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import pytest

from app.agents import reviewer_agent as module
from app.agents import workflow as wf
from app.models import postgres as m
from app.models.agent_contracts import (
    AnalysisAgentOutput, AnomalyDetectionAgentOutput, SummaryAgentOutput, validate_agent_contract,
)
from app.services import agent_config_resolver
from app.services import workflow_definition_service as definitions
from app.services.agent_config_resolver import freeze_for_invocation
from app.services.pipeline_budget_service import reset_pipeline_budget_context, set_pipeline_budget_context
from tests.agents.agent_sqlite import accept_str_uuids, sqlite_sessions
from tests.agents.test_reviewer_model_supervisor import _payload, _resolved
from tests.agents.test_workflow_frozen_definition_runs import world  # noqa: F401

PROJECT = uuid.UUID(int=0xA1)
REVIEWER = "agent.reviewer.v1"
SMALL, LARGE = "qwen-7b", "llama-70b"
CLAIMS = {"reference_ids": ["tc-1"], "numeric_facts": {"failed_tests": 2}}
AGREES = {"agreement_score": 0.91, "unsupported_claims": [], "blocking_unsupported_claims": []}
BLOCKS = {**AGREES, "agreement_score": 0.2, "blocking_unsupported_claims": ["the release is safe"]}


@pytest.fixture
async def desk(monkeypatch):
    accept_str_uuids(monkeypatch)
    box = SimpleNamespace(agent=module.ReviewerAgent(), said={SMALL: CLAIMS, LARGE: AGREES}, asked=[], trail=[])

    async def model(*, endpoint: Any) -> Any:
        async def ainvoke(_prompt: str) -> Any:
            box.asked.append(endpoint.model)
            answer = box.said[endpoint.model]
            if isinstance(answer, Exception):
                raise answer
            return SimpleNamespace(content=answer if isinstance(answer, str) else json.dumps(answer))

        return SimpleNamespace(ainvoke=ainvoke)

    async def global_config() -> dict[str, Any]:
        return {"provider": "ollama", "model": "global-model", "offline_mode": True, "offline_mode_source": "env",
                "offline_mode_env_pinned": True}

    async def nothing(*_a: Any, **_kw: Any) -> None:
        return None

    async def decide(_pipeline: str, point: str, chosen: str, _why: str, **_details: Any) -> None:
        box.trail.append((point, chosen))

    monkeypatch.setattr(module, "get_llm", model)
    monkeypatch.setattr(agent_config_resolver, "get_effective_ai_config", global_config)
    monkeypatch.setattr(box.agent, "log_decision", decide)
    for name in ("mark_stage_running", "mark_stage_done"):
        monkeypatch.setattr(box.agent, name, nothing)
    async with sqlite_sessions(m.AgentPipelineRun, m.ReviewRequest) as sessions:
        monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", sessions)

        async def pipeline(settings: Any = None, agent_id: str = REVIEWER) -> str:
            """A run whose row holds the reviewer's settings as they were when it started."""
            frozen = freeze_for_invocation(settings or _resolved())
            row = m.AgentPipelineRun(id=uuid.uuid4(), test_run_id=uuid.uuid4(), workflow_type="offline",
                                     status="running", execution_metadata={"resolved_agent_configs": {agent_id: frozen}})
            async with sessions() as db:
                db.add(row)
                await db.commit()
            return str(row.id)

        async def review(payload: Any = None, *, pipeline_id: str | None = None, **state: Any) -> dict[str, Any]:
            return await box.agent.run({
                "pipeline_run_id": pipeline_id or await pipeline(), "project_id": str(PROJECT),
                "reviewer_input": _payload() if payload is None else payload,
                "step_llm_budget": {"limit": 1, "used": 0, "reasons": []}, **state})

        box.pipeline, box.review = pipeline, review
        yield box


def failed(answer: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {check["name"]: check for check in answer["review_verdict"]["checks"] if not check["passed"]}


def outcome(answer: dict[str, Any]) -> tuple[str, str]:
    return answer["review_verdict"]["verdict"], answer["supervisor"]["route"]


# ── whose settings apply ─────────────────────────────────────────────────────


async def test_a_review_follows_the_settings_frozen_for_its_own_run(desk):
    quiet = _resolved()
    quiet.config.review.policy, quiet.config.review.auto_reviewer = "human_required", False
    with_models, without = await desk.pipeline(), await desk.pipeline(quiet)
    answer = await desk.review(pipeline_id=with_models)
    assert answer["review_verdict"]["second_model"] == {"provider": "ollama", "model": LARGE, "agreement_score": 0.91}
    assert desk.asked == [SMALL, LARGE] and outcome(answer) == ("pass", "continue")
    desk.asked.clear()
    answer = await desk.review(pipeline_id=without)
    assert desk.asked == [] and outcome(answer) == ("pass", "continue")
    assert desk.trail == [("model_review", "pass"), ("deterministic_review", "pass")]


@pytest.mark.parametrize("trouble", ["no project", "a project id that is none", "settings of another agent", "no database"])
async def test_without_readable_settings_the_fixed_checks_still_decide(trouble, desk, monkeypatch):
    changes: dict[str, Any] = {}
    if trouble == "no project":
        changes = {"project_id": None}
    elif trouble == "a project id that is none":
        changes = {"project_id": "checkout"}
    elif trouble == "settings of another agent":
        frozen = _resolved()
        frozen.agent_id = "agent.summary.v1"
        changes = {"pipeline_id": await desk.pipeline(frozen)}
    else:
        changes = {"pipeline_id": await desk.pipeline()}

        def unreachable() -> Any:
            raise ConnectionError("connection refused")

        monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", unreachable)
    invented = _payload()
    invented["reviewed_steps"][0]["output"]["analyses"]["tc-1"]["test_case_id"] = "tc-404"
    assert outcome(await desk.review(**changes)) == ("pass", "continue")
    assert outcome(await desk.review(invented, **changes)) == ("reject", "finalize")
    assert desk.asked == []


@pytest.mark.parametrize(("tier", "missing"), [("slm", "self_consistency_budgeted"), ("llm", "independent_second_model")])
async def test_a_tier_the_deployment_does_not_have_is_named_and_a_person_looks_at_it(tier, missing, desk):
    settings = _resolved()
    settings.endpoints[tier] = None
    answer = await desk.review(pipeline_id=await desk.pipeline(settings))
    assert list(failed(answer)) == [missing] and outcome(answer) == ("pass_with_flags", "continue")
    assert answer["supervisor"]["requires_human_review"] is True
    assert desk.asked == [{"slm": LARGE, "llm": SMALL}[tier]], "the other model is still asked"


# ── what the reviewer is given ───────────────────────────────────────────────


OWN = _payload()["reviewed_steps"][0]["output"]["contract"]


@pytest.mark.parametrize(("contracts", "verdict"), [
    ({"other": {}, "root_cause_analysis": OWN}, "pass"), ({"first_look": OWN}, "pass"),
    ({"other": OWN, "another": OWN}, "reject"), ({}, "reject"),
], ids=["its own of two", "the only one", "none of two is its own", "none"])
async def test_a_step_is_checked_with_the_record_it_left_and_not_with_another_steps(contracts, verdict, desk):
    payload = _payload()
    del payload["reviewed_steps"][0]["output"]["contract"]
    payload["reviewed_steps"][0]["output"]["agent_contracts"] = contracts
    answer = await desk.review(payload)
    assert outcome(answer)[0] == verdict and ("output_schema_valid" in failed(answer)) == (verdict == "reject")


@pytest.mark.parametrize("change", [
    {"reviewed_steps": []}, {"reviewed_steps": _payload()["reviewed_steps"] * 2}, {"numeric_facts": {"failed_tests": float("nan")}},
    {"verdict": "pass"},
], ids=["nothing to review", "one step twice", "a fact that is no number", "an answer of its own"])
async def test_a_broken_input_ends_the_review_as_a_rejection(change, desk):
    answer = await desk.review({**_payload(), **change})
    assert outcome(answer) == ("reject", "finalize") and desk.asked == []
    assert (answer["supervisor"]["status"], answer["supervisor"]["error_code"]) == ("failed", "validation_failed")


@pytest.mark.parametrize("step", ["decision_report", "decision_report_critic"])
async def test_a_release_verdict_is_held_against_its_own_risk_score(step, desk):
    release = {"recommendation": "GO", "risk_score": 95, "reasoning": "The release is low risk."}
    payload = {"reviewed_steps": [{"step_name": step, "output": {"decision_intelligence": {"release_decision": release}}}]}
    answer = await desk.review(payload)
    found = [item["kind"] for item in answer["review_verdict"]["disagreements"]]
    assert "narrative_vs_score_band" in found and "recommendation_vs_score" in found
    release.update(recommendation="NO_GO", reasoning="The release is high risk.")
    assert (await desk.review(payload))["review_verdict"]["disagreements"] == []


# ── what a model answers ─────────────────────────────────────────────────────


@pytest.mark.parametrize("said", [
    TimeoutError("no answer from 10.0.0.5"), "I would rather not say.", {**CLAIMS, "reference_ids": ["x" * 201]},
    {**CLAIMS, "reference_ids": [""]}, '{"reference_ids": [], "numeric_facts": {"failed_tests": 1e999}}',
    {**CLAIMS, "numeric_facts": {f"fact_{n}": n for n in range(101)}}, {**CLAIMS, "verdict": "pass"},
], ids=["silent", "prose", "long id", "empty id", "infinite", "101 facts", "own verdict"])
async def test_a_first_model_without_a_usable_answer_costs_only_its_own_check(said, desk):
    desk.said[SMALL] = said
    answer = await desk.review()
    assert list(failed(answer)) == ["self_consistency_available"] and outcome(answer) == ("pass_with_flags", "continue")
    assert answer["supervisor"]["requires_human_review"] is True and "10.0.0.5" not in str(answer)
    assert answer["review_verdict"]["second_model"]["agreement_score"] == 0.91


@pytest.mark.parametrize("said", [
    ConnectionError("no route to 10.0.0.5"), "Looks fine.", {**AGREES, "agreement_score": 1.2},
    {**AGREES, "unsupported_claims": ["x" * 501]}, {**AGREES, "blocking_unsupported_claims": [""]},
], ids=["silent", "prose", "score over 1", "long claim", "empty claim"])
async def test_a_second_model_without_a_usable_answer_is_not_reported_as_an_opinion(said, desk):
    desk.said[LARGE] = said
    answer = await desk.review()
    assert list(failed(answer)) == ["second_model_available"] and outcome(answer) == ("pass_with_flags", "continue")
    assert answer["review_verdict"]["second_model"] is None and "10.0.0.5" not in str(answer)


@pytest.mark.parametrize(("facts", "offending"), [
    ({"failed_tests": 2.015}, []), ({"failed_tests": 2.03}, ["numeric:failed_tests:2.03!=2"]),
    ({"skipped_tests": 1}, ["numeric:skipped_tests:unsupported"]),
])
async def test_a_number_the_evidence_does_not_hold_is_named(facts, offending, desk):
    desk.said[SMALL] = {**CLAIMS, "numeric_facts": facts}
    answer = await desk.review()
    assert [check["offending_refs"] for check in failed(answer).values()] == ([offending] if offending else [])


# ── one more try, if there is a call left for it ─────────────────────────────


@pytest.mark.parametrize(("state", "route"), [
    ({}, "retry"), ({"step_llm_budget": {"limit": 1, "used": 1, "reasons": []}}, "finalize"),
    ({"step_llm_budget": {"limit": 1, "used": 2, "reasons": []}}, "finalize"), ({"step_llm_budget": "plenty"}, "finalize"),
    ({"review_retry_count": 1}, "finalize"), ({"review_retry_count": "0"}, "finalize"), ({"review_retry_count": -3}, "retry"),
], ids=["a call left", "used up", "forged", "unreadable", "second time", "count unreadable", "count below zero"])
async def test_a_blocked_claim_is_tried_again_once_and_only_with_a_call_left(state, route, desk):
    desk.said[LARGE] = BLOCKS
    answer = await desk.review(**state)
    assert answer["supervisor"]["route"] == route
    assert (answer["supervisor"]["tier_override"] == "llm") == (route == "retry")
    assert ("review_retry" in answer["step_llm_budget"]["reasons"]) == (route == "retry")


@pytest.mark.parametrize(("spent", "route"), [
    ({"observed_llm_calls": 4}, "retry"), ({"observed_llm_calls": 5}, "finalize"), ({"blocked": True}, "finalize"),
    ({"observed_llm_calls": "none"}, "finalize"), ({"observed_llm_calls": -1}, "finalize"),
], ids=["one left", "none left", "blocked", "unreadable", "below zero"])
async def test_a_retry_counts_against_the_calls_of_the_whole_run(spent, route, desk):
    settings = _resolved()
    settings.config.budget.max_llm_calls_per_run = 5
    desk.said[LARGE] = BLOCKS
    token = set_pipeline_budget_context(**spent)
    try:
        answer = await desk.review(pipeline_id=await desk.pipeline(settings), step_llm_budget=None, review_max_iterations=1)
    finally:
        reset_pipeline_budget_context(token)
    assert answer["supervisor"]["route"] == route


# ── a review step in a workflow ──────────────────────────────────────────────


DONE = {
    "root_cause_analysis": validate_agent_contract(
        AnalysisAgentOutput, {"analyses": {"t-1": {"confidence_score": 90, "is_flaky": False}},
                              "completed_stages": ["root_cause_analysis"]}, agent_name="root_cause_analysis", confidence=90),
    "summary": validate_agent_contract(
        SummaryAgentOutput, {"executive_summary": "One test failed.", "completed_stages": ["summary"]},
        agent_name="summary", confidence=90),
    "anomaly_detection": validate_agent_contract(
        AnomalyDetectionAgentOutput, {"anomalies": [], "is_regression": False, "completed_stages": ["anomaly_detection"]},
        agent_name="anomaly_detection", confidence=90),
}


async def run_with_review(world: Any, reviewed: str, stage: str, *, answer: Any = None) -> Any:
    """A published workflow ingestion -> ``reviewed`` (does ``stage``) -> review, run once with a healthy step."""
    item = deepcopy(definitions.builtin("offline"))
    item["definition"].update(
        steps=[{"id": "ingestion", "agent_id": "agent.ingestion.v1"}, {"id": reviewed, "agent_id": f"agent.{stage}.v1"},
               {"id": "review", "agent_id": REVIEWER, "reviews": [reviewed]}],
        edges=[{"from": "ingestion", "to": reviewed}, {"from": reviewed, "to": "review"}, {"from": "review", "to": "__end__"}],
        loops=[{"from": "review", "to": reviewed, "max_iterations": 1,
                "when": {"field": "supervisor_route", "op": "eq", "value": "retry"}}])
    async with world.sessions() as db:
        body = definitions.WorkflowForkV1(workflow_id="wf.reviewed", name="Reviewed")
        await definitions.publish_definition(db, await definitions.fork_definition(db, world.project, item, body, actor_id=None))
        await db.commit()
    world.answers.update(deepcopy({**DONE, stage: answer or DONE[stage]}))
    await wf.run_offline_pipeline(**world.fresh, workflow_id="wf.reviewed")
    [run] = await world.pipelines()
    return run


async def test_a_step_that_passes_its_review_lets_the_run_finish(world):
    run = await run_with_review(world, "root_cause_analysis", "root_cause_analysis")
    assert run.error is None and run.status in ("completed", "passed", "pending_review")
    assert world.ran == ["ingestion", "root_cause_analysis"]


@pytest.mark.parametrize(("reviewed", "stage"), [
    ("summary", "summary"), ("first_look", "root_cause_analysis"), ("anomaly_detection", "anomaly_detection"),
])
async def test_a_healthy_step_passes_its_review_whatever_stage_it_is(reviewed, stage, world):
    """The reviewer looked the schema up by the step's own name, got the runtime's notes as part of the answer, or
    knew no model for the stage: such a workflow ended with 'validation_failed' on every run."""
    run = await run_with_review(world, reviewed, stage)
    assert run.error is None and run.status in ("completed", "passed", "pending_review")
    assert world.ran == ["ingestion", stage]


async def test_a_step_that_lost_its_contract_is_still_refused(world):
    healthy = DONE["anomaly_detection"]
    broken = {key: value for key, value in healthy.items() if key != "agent_contracts"}
    with pytest.raises(ValueError, match="validation_failed"):
        await run_with_review(world, "anomaly_detection", "anomaly_detection", answer=broken)
    [run] = await world.pipelines()
    assert run.status == "failed"
