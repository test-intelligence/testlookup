"""The definitions the workflow compiler refuses, beyond ``tests/test_workflow_compiler.py``."""
from __future__ import annotations

from copy import deepcopy

import pytest

from app.agents.reviewer_agent import _schema_check
from app.agents.workflow_compiler import WorkflowCompileError, compile_workflow, evaluate_condition, validate_workflow
from app.models import agent_contracts as contracts
from app.services.agent_capability_registry import WORKFLOW_ELIGIBLE
from app.services.agent_config_service import default_config
from app.services.workflow_definition_service import WorkflowBodyV1

ELSE = {"from": "ingest", "to": "__end__", "when": {"op": "else"}}
BASE = {
    "workflow_id": "wf.custom.refusals", "name": "Refusals", "base": "offline",
    "steps": [{"id": "ingest", "agent_id": "agent.ingestion.v1"}, {"id": "summary", "agent_id": "agent.summary.v1"}],
    "edges": [{"from": "ingest", "to": "summary"}],
}


def errors_of(change=None, **kw) -> str:
    document = deepcopy(BASE)
    if change:
        change(document)
    result = validate_workflow(WorkflowBodyV1.model_validate(document), **kw)
    assert result.valid is (not result.errors)
    return " | ".join(result.errors)


def errors_when(condition) -> str:
    return errors_of(lambda d: d.update(edges=[{"from": "ingest", "to": "summary", "when": condition}, ELSE]))


def test_the_unchanged_definition_is_accepted():
    assert errors_of() == ""


@pytest.mark.parametrize("condition, reason", [
    ({"all": [], }, "non-empty list"),
    ({"any": {"op": "else"}}, "non-empty list"),
    ({"all": [{"op": "else"}], "any": [{"op": "else"}]}, "exactly one of all/any/not"),
    ({"not": [1]}, "must be an object"),
    ({"field": "total_tests", "op": "eq", "value": 1, "sql": "x"}, "unknown condition keys ['sql']"),
    ({"field": "total_tests", "op": "matches", "value": 1}, "unknown condition op 'matches'"),
    ({"op": "else", "value": 1}, "else must be exactly"),
    ({"field": "is_regression", "op": "is_true", "value": True}, "does not accept value or ref"),
    ({"field": "total_tests", "op": "is_true"}, "requires a boolean field"),
    ({"field": "total_tests", "op": "eq"}, "exactly one of value or ref"),
    ({"field": "total_tests", "op": "eq", "value": 1, "ref": "mode"}, "exactly one of value or ref"),
    ({"field": "total_tests", "op": "eq", "ref": "thresholds.nope"}, "unknown frozen config ref"),
    ({"field": "total_tests", "op": "eq", "ref": 5}, "unknown frozen config ref"),
    ({"field": "total_tests", "op": "in", "value": 3}, "in requires a list"),
    ({"field": "analyses", "op": "in", "value": ["a"]}, "in requires a scalar field"),
    ({"field": "workflow_type", "op": "in", "value": ["deep", "weekly"]}, "values ['weekly'] are outside"),
    ({"field": "total_tests", "op": "count_gt", "value": 1}, "requires a collection field"),
    ({"field": "analyses", "op": "count_gt", "value": 1.5}, "requires an integer comparison"),
    ({"field": "analyses", "op": "count_gt", "value": True}, "requires an integer comparison"),
    ({"field": "workflow_type", "op": "gt", "value": "deep"}, "requires a numeric field"),
    ({"field": "total_tests", "op": "eq", "value": "1"}, "requires a numeric value or ref"),
    ({"field": "is_regression", "op": "eq", "value": "yes"}, "compares bool with str"),
])
def test_a_condition_the_runtime_could_not_evaluate_is_refused(condition, reason):
    assert reason in errors_when(condition)


@pytest.mark.parametrize("condition", [
    {"field": "analyses", "op": "count_gte", "value": 2.0},
    {"field": "workflow_type", "op": "in", "value": ["deep", "live"]},
    {"field": "review_verdict", "op": "is_null"},
    {"all": [{"field": "fallback_used", "op": "is_true"}] * 32},
])
def test_a_condition_at_the_edge_of_the_rules_is_accepted(condition):
    assert errors_when(condition) == ""


def edges(*items):
    return lambda document: document.update(edges=list(items))


def third_step(*items):
    def change(document):
        document["steps"].append({"id": "anomaly", "agent_id": "agent.anomaly_detection.v1"})
        document["edges"] = list(items)
    return change


PLAIN = {"from": "ingest", "to": "summary"}


@pytest.mark.parametrize("change, reason", [
    (edges({"from": "ghost", "to": "summary"}), "every source must name a workflow step"),
    (edges({"from": [], "to": "summary"}), "every source must name a workflow step"),
    (edges(PLAIN, {"from": "ingest", "to": "ghost"}), "target 'ghost' is not a workflow step"),
    (edges(PLAIN, PLAIN), "duplicate edge"),
    (edges({**PLAIN, "join": "all"}), "join is valid only with multiple sources"),
    (edges(ELSE, {**PLAIN, "when": {"field": "is_regression", "op": "is_true"}}), "must declare else last"),
    (third_step(PLAIN, {"from": ["ingest", "summary"], "to": "anomaly"}), "require join='all' or join='any'"),
    (third_step(PLAIN, {"from": ["ingest", "summary"], "to": "anomaly", "join": "all",
                        "when": {"field": "is_regression", "op": "is_true"}}), "require exactly one source"),
    (third_step(PLAIN), "exactly one entry step"),
])
def test_edges_that_would_not_run_as_drawn_are_refused(change, reason):
    assert reason in errors_of(change)


def step(**fields):
    return lambda document: document["steps"][1].update(fields)


@pytest.mark.parametrize("change, reason", [
    (step(config_ref="agent.triage.v1"), "config_ref must equal its agent_id"),
    (step(tools=["drop_database"]), "unknown tool 'drop_database'"),
    (step(reviews=["ghost"]), "reviews unknown step 'ghost'"),
    (step(reviews=["ingest"]), "only agent.reviewer.v1 may declare reviews"),
    (step(agent_id="agent.investigator.v1"), "agent.investigator.v1"),
    (lambda d: d.update(loops=[{"from": "summary", "to": "ghost", "when": {"op": "else"}, "max_iterations": 1}]),
     "source and target must name workflow steps"),
    (lambda d: d.update(loops=[{"from": "ingest", "to": "summary", "when": {"op": "else"}, "max_iterations": 1}]),
     "must be an upstream ancestor"),
])
def test_steps_and_loops_that_break_a_rule_are_refused(change, reason):
    assert reason in errors_of(change)


def reviewed(*agents):
    """A review of one step per agent, each with a name of its own."""
    steps = [{"id": f"step_{number}", "agent_id": f"agent.{agent}.v1"} for number, agent in enumerate(agents)]
    return lambda document: document["steps"].extend(
        [*steps, {"id": "check", "agent_id": "agent.reviewer.v1", "reviews": [item["id"] for item in steps]}])


# What each agent validates its own answer with. A stage missing here is one that a review cannot check.
ANSWERS = {
    "anomaly_detection": contracts.AnomalyDetectionAgentOutput, "change_ownership": contracts.ChangeOwnershipAgentOutput,
    "contract_validation": contracts.ContractAgentOutput, "decision_report_critic": contracts.DecisionReportCriticAgentOutput,
    "failure_clustering": contracts.ClusterAgentOutput, "flaky_sentinel": contracts.FlakySentinelAgentOutput,
    "gap_detection": contracts.GapDetectionAgentOutput, "log_intelligence": contracts.LogIntelligenceAgentOutput,
    "regression_watchman": contracts.RegressionWatchmanAgentOutput, "release_risk": contracts.ReleaseRiskAgentOutput,
    "report_refinement": contracts.ReportRefinementAgentOutput, "root_cause_analysis": contracts.AnalysisAgentOutput,
    "summary": contracts.SummaryAgentOutput, "test_health": contracts.TestHealthAgentOutput,
    "triage": contracts.DefectTriageAgentOutput,
}


@pytest.mark.parametrize("stage", sorted(WORKFLOW_ELIGIBLE))
def test_a_step_can_be_reviewed_or_its_review_is_refused(stage):
    """A review of a step whose output the reviewer has no model for refused every run, after it had been paid for."""
    refused = "cannot be reviewed" in errors_of(reviewed(stage))
    assert refused == (stage not in ANSWERS)
    if not refused:
        answer = contracts.validate_agent_contract(ANSWERS[stage], {}, agent_name=stage, confidence=90)
        check = _schema_check(contracts.ReviewedStepV1(step_name=stage, output=answer))
        assert check.passed, check.detail


def test_a_review_of_two_steps_that_do_the_same_is_refused():
    assert "reviews more than one step of 'agent.summary.v1'" in errors_of(reviewed("summary", "summary"))
    assert "reviews more than one step" not in errors_of(reviewed("summary", "triage"))


def test_a_config_of_another_agent_or_an_invalid_one_is_refused():
    assert "resolved config belongs to 'agent.ingestion.v1'" in errors_of(
        agent_configs={"agent.summary.v1": default_config("agent.ingestion.v1")})
    assert "agent config is invalid" in errors_of(agent_configs={"agent.summary.v1": {"mode": "root"}})


def test_a_step_without_an_executor_is_not_compiled():
    body = WorkflowBodyV1.model_validate(BASE)
    with pytest.raises(WorkflowCompileError, match="step summary: no runtime executor"):
        compile_workflow(body, node_executors={"agent.ingestion.v1": lambda _state: {}})


@pytest.mark.parametrize("condition, expected", [
    ({"any": [{"field": "total_tests", "op": "gt", "value": 5}, {"field": "pass_rate", "op": "lte", "value": 50}]}, True),
    ({"field": "total_tests", "op": "gt", "value": 5}, False),
    ({"field": "total_tests", "op": "gte", "value": 5}, True),
    ({"field": "failed_test_ids", "op": "count_eq", "value": 2}, True),
    ({"field": "analyses", "op": "count_eq", "value": 0}, True),
    ({"field": "supervisor_route", "op": "eq", "value": "retry"}, True),
    ({"field": "review_verdict", "op": "in", "value": ["reject", "retry"]}, True),
    ({"field": "is_regression", "op": "is_null"}, True),
])
def test_a_condition_reads_the_state_it_names(condition, expected):
    state = {"total_tests": 5, "pass_rate": 50.0, "failed_test_ids": ["a", "b"], "supervisor": {"route": "retry"},
             "review_verdict": {"verdict": "reject"}}
    assert evaluate_condition(condition, state=state, config={}) is expected
