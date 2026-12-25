"""What the workflow planner refuses and what its verifier reports (``agent_planner``).

A plan is an authority: its budgets, member ids and switches decide what the agents may read and spend, and its hash is
what a reader trusts. A value that is not exactly what it should be is refused by name, never rounded or guessed.
The plans themselves are in ``test_agent_planner.py``.
"""
from __future__ import annotations

import math
import uuid

import pytest

from app.services import agent_planner as planner

PROJECT, RUN, PIPELINE, FAILURE = (uuid.UUID(int=n) for n in (1, 2, 3, 4))
ONE, TWO = str(uuid.UUID("00000000-0000-0000-0000-0000000000aa")), str(uuid.UUID(int=12))
BUDGET = {"max_llm_calls": 5, "max_tokens": 100, "max_cost_usd": 0.5, "max_seconds": 60}


def cluster(name="cl_a", members=(ONE,), **fields) -> dict:
    return {"failure_cluster_id": str(uuid.uuid5(uuid.NAMESPACE_URL, str(name))), "cluster_id": name,
            "member_test_ids": list(members), **fields}


def expansion(clusters=None, **fields) -> dict:
    return planner.build_cluster_investigation_plan(**{
        "parent_pipeline_run_id": PIPELINE, "project_id": PROJECT, "run_id": RUN,
        "clusters": [cluster()] if clusters is None else clusters, "aggregate_budget": BUDGET, **fields})


def workflow(**fields) -> dict:
    return planner.build_workflow_plan(**{"workflow_type": "offline", "failed_test_ids": ["t1"], "threshold": 70, **fields})


@pytest.mark.parametrize(("change", "status"), [
    ({}, "verified"), ({"triage_threshold": 0}, "failed"), ({"plan_sha256": None}, "failed"), ({"plan_id": "other"}, "verified"),
    ({"stages": "lost"}, "failed"), ({"schema_version": "two"}, "failed"), ({"schema_version": 1}, "legacy_unhashed"),
], ids=["as built", "changed later", "hash removed", "only its name", "no stages", "unreadable version", "older than hashes"])
def test_a_plan_that_was_changed_after_it_was_made_is_told_apart(change, status):
    assert planner.workflow_plan_integrity_status({**workflow(), **change})[0] == status


# -- Budgets --------------------------------------------------------------------


@pytest.mark.parametrize("build", [
    lambda budget: expansion(aggregate_budget=budget),
    lambda budget: workflow(decision_graph_aggregate_budget=budget),
    lambda budget: workflow(workflow_type="deep", cluster_children_aggregate_budget=budget),
], ids=["clusters", "decision graph", "cluster children"])
@pytest.mark.parametrize(("budget", "says"), [
    ({**BUDGET, "max_llm_calls": -1}, "aggregate_budget.max_llm_calls must be a nonnegative integer"),
    ({**BUDGET, "max_llm_calls": True}, "aggregate_budget.max_llm_calls must be a nonnegative integer"),
    ({**BUDGET, "max_tokens": 1.5}, "aggregate_budget.max_tokens must be a nonnegative integer"),
    ({**BUDGET, "max_seconds": "60"}, "aggregate_budget.max_seconds must be a nonnegative integer"),
    ({**BUDGET, "max_cost_usd": -0.01}, "aggregate_budget.max_cost_usd must be nonnegative and finite"),
    ({**BUDGET, "max_cost_usd": math.inf}, "aggregate_budget.max_cost_usd must be nonnegative and finite"),
    ({**BUDGET, "max_cost_usd": math.nan}, "aggregate_budget.max_cost_usd must be nonnegative and finite"),
    ({**BUDGET, "max_cost_usd": True}, "aggregate_budget.max_cost_usd must be nonnegative and finite"),
    ({key: BUDGET[key] for key in list(BUDGET)[:3]}, "must contain exactly max_llm_calls, max_tokens, max_cost_usd, max_seconds"),
    ({**BUDGET, "max_retries": 1}, "must contain exactly"),
    ([5, 100, 0.5, 60], "must contain exactly"),
], ids=["negative", "a switch", "a fraction", "text", "negative cost", "no limit", "not a number", "cost as a switch",
        "one missing", "one too many", "a list"])
def test_a_budget_that_is_not_four_plain_amounts_is_refused(build, budget, says):
    with pytest.raises(ValueError, match=says):
        build(budget)


def test_a_budget_of_nothing_is_a_budget():
    nothing = dict.fromkeys(BUDGET, 0)
    plan = workflow(workflow_type="deep", cluster_children_aggregate_budget=nothing, decision_graph_aggregate_budget=nothing)
    assert plan["cluster_children_aggregate_budget"] == plan["decision_graph_aggregate_budget"] == nothing


# -- Which tests a cluster is about ---------------------------------------------


@pytest.mark.parametrize("bad", ["run-7", "", None, True, 7])
@pytest.mark.parametrize("position", ["project_id", "run_id", "parent_pipeline_run_id", "failure_cluster_id", "member_test_id"])
def test_a_scope_is_only_hashed_over_real_ids(position, bad):
    ids = {"project_id": PROJECT, "run_id": RUN, "parent_pipeline_run_id": PIPELINE, "failure_cluster_id": FAILURE,
           "member_test_id": ONE, position: bad}
    with pytest.raises(ValueError, match=f"{position} must be a UUID"):
        planner.compute_cluster_scope_sha256(*list(ids.values())[:4], [ids["member_test_id"]])


@pytest.mark.parametrize("members", [[], [ONE, ONE.upper()]], ids=["nobody", "the same test twice"])
def test_a_scope_names_each_test_once_and_at_least_one(members):
    with pytest.raises(ValueError, match="member_test_ids must be non-empty and unique"):
        planner.compute_cluster_scope_sha256(PROJECT, RUN, PIPELINE, FAILURE, members)


@pytest.mark.parametrize("bad", [
    "cl_a", {**cluster(), "label": "Checkout"}, {k: v for k, v in cluster().items() if k != "cluster_id"},
    cluster("cl a"), cluster("c" * 21), cluster(""), {**cluster(), "cluster_id": 7}, cluster(members=[]),
    {**cluster(), "member_test_ids": ONE}, cluster(members=["t1"]), cluster(failure_cluster_id="fc-1"),
], ids=["text", "an extra field", "no name", "a space", "name too long", "empty name", "a number", "no members",
        "members as text", "member id", "cluster id"])
def test_a_cluster_that_is_not_described_exactly_is_skipped_and_said_so(bad):
    plan = expansion([bad, cluster("c" * 20, [TWO])], max_children=5)

    assert [task["cluster_id"] for task in plan["selected"]] == ["c" * 20]
    (skipped,) = plan["skipped"]
    assert (skipped["skip_reason"], skipped["cluster_id"], skipped["budget"]["max_llm_calls"]) == ("candidate_malformed", None, 0)


def test_a_cluster_listed_twice_is_not_investigated_twice():
    twice = cluster("cl_a")
    plan = expansion([twice, {**twice, "cluster_id": "cl_b", "member_test_ids": [TWO]}, cluster("cl_c", [str(uuid.UUID(int=13))])],
                     max_children=5)
    assert [task["cluster_id"] for task in plan["selected"]] == ["cl_c"]
    assert {(task["cluster_id"], task["skip_reason"]) for task in plan["skipped"]} == {
        ("cl_a", "duplicate_failure_cluster_id"), ("cl_b", "duplicate_failure_cluster_id")}


@pytest.mark.parametrize(("cost", "children"), [(0.999999, 2), (0.250003, 3), (0.000013, 5)])
def test_the_shares_of_a_cost_never_add_up_to_more_than_the_whole(cost, children):
    """In whole millionths they do not; read back as decimals, 0.500000 + 0.499999 is more than 0.999999."""
    plan = expansion([cluster(f"cl_{n}", [str(uuid.UUID(int=20 + n))]) for n in range(children)], max_children=children,
                     aggregate_budget={**BUDGET, "max_cost_usd": cost})
    shares = [task["budget"]["max_cost_usd"] for task in plan["selected"]]
    assert len(shares) == children and sum(shares) <= cost
    assert sum(shares) == pytest.approx(cost, abs=1e-9), "money was left out"


@pytest.mark.parametrize(("limits", "says"), [
    ({"max_children": -1}, "max_children must be a nonnegative integer"),
    ({"max_children": True}, "max_children must be a nonnegative integer"),
    ({"max_children": "2"}, "max_children must be a nonnegative integer"),
    ({"max_members": 0}, "max_members must be a positive integer"),
    ({"max_members": True}, "max_members must be a positive integer"),
    ({"clusters": {"cl_a": 1}}, "clusters must be a bounded list or tuple"),
    ({"clusters": ["x"] * 501}, "clusters exceeds the 500 candidate scan limit"),
], ids=str)
def test_the_limits_of_an_expansion_are_checked_before_its_clusters(limits, says):
    with pytest.raises(ValueError, match=says):
        expansion(**limits)


def test_five_hundred_clusters_may_be_looked_at_and_none_opened():
    plan = expansion([cluster(f"cl_{n}", [uuid.UUID(int=n + 100)]) for n in range(500)], max_children=0)
    assert (plan["selected"], {item["skip_reason"] for item in plan["skipped"]}, len(plan["skipped"])) == (
        [], {"max_children_reached"}, 500)


# -- Is this the plan that was made? ---------------------------------------------


@pytest.mark.parametrize("plan", [
    None, [], {}, {"tasks": "all"}, {**expansion(), "schema_version": 2}, {**expansion(), "note": object()},
], ids=["nothing", "a list", "empty", "no task list", "another schema", "not JSON"])
def test_an_expansion_that_cannot_be_read_is_not_verified(plan):
    assert planner.cluster_investigation_plan_integrity_status(plan) == ("failed", None)


def test_an_edited_expansion_is_not_the_one_that_was_made():
    made = expansion()
    assert planner.cluster_investigation_plan_integrity_status(made) == ("verified", made["expansion_sha256"])
    status, actual = planner.cluster_investigation_plan_integrity_status({**made, "max_children": 9})
    assert status == "failed" and actual not in (None, made["expansion_sha256"])


@pytest.mark.parametrize(("plan", "status"), [
    (None, "failed"), ({"stages": {}}, "failed"), ({**workflow(), "schema_version": "two"}, "failed"),
    ({**workflow(), "note": object()}, "failed"), ({"stages": []}, "legacy_unhashed"),
    ({**workflow(), "schema_version": 1}, "legacy_unhashed"),
], ids=["nothing", "no stage list", "schema in words", "not JSON", "no schema", "before plans were hashed"])
def test_a_workflow_plan_without_a_readable_hash_is_never_verified(plan, status):
    assert planner.workflow_plan_integrity_status(plan) == (status, None)


# -- Switches and stages ----------------------------------------------------------


@pytest.mark.parametrize("switch", [
    "cluster_children_enabled", "contract_validation_enabled", "log_intelligence_enabled", "regression_watchman_enabled",
    "change_ownership_enabled", "defect_commander_enabled", "gap_refinement_enabled",
])
def test_a_switch_written_as_text_is_refused_because_the_word_false_would_be_on(switch):
    with pytest.raises(ValueError, match=f"{switch} must be a boolean"):
        workflow(workflow_type="deep", **{switch: "false"})


@pytest.mark.parametrize(("fields", "says"), [
    ({"workflow_type": "nightly"}, "unsupported workflow_type: nightly"),
    ({"invocation_stage": "decision_report"}, "invocation_stage 'decision_report' is not a offline stage"),
])
def test_a_graph_or_stage_that_does_not_exist_is_refused(fields, says):
    with pytest.raises(ValueError, match=says):
        workflow(**fields)


def test_a_verdict_with_an_unreadable_confidence_is_not_triaged():
    analyses = {"sure": {"confidence_score": 70}, "text": {"confidence_score": "high"}, "none": {"confidence_score": None},
                "list": {"confidence_score": [90]}, "unsure": {"confidence_score": 69},
                "flaky": {"confidence_score": 95, "is_flaky": True}, "digits": {"confidence_score": "71"}}
    assert workflow(analyses=analyses)["triageable_test_ids"] == ["digits", "sure"]


# -- Verification -----------------------------------------------------------------


def verified(name: str, state: dict) -> dict:
    result = planner.verify_workflow_execution(workflow(), {"completed_stages": ["ingestion", "summary"], **state})
    return next(check for check in result["checks"] if check["name"] == name)


@pytest.mark.parametrize(("result", "violations"), [
    ({"action": "comment", "ticket_key": "PAY-1", "approval_status": "executed"}, []),
    ({"action": "comment", "approval_status": None}, []),
    ("not a result", []),
    ({"action": "comment", "ticket_key": "PAY-1", "approval_status": "approved"},
     [{"test_case_id": None, "action": "comment", "reason": "ticket-bearing result lacks executed approval status"}]),
    ({"test_case_id": "t1", "mutating_action": "jira_ticket_creation", "approval_status": "pending_review", "requires_approval": True}, []),
    ({"test_case_id": "t1", "mutating_action": "jira_ticket_creation", "approval_status": "pending_review", "requires_approval": "yes"},
     [{"test_case_id": "t1", "reason": "jira mutation was not staged for review"}]),
    ({"test_case_id": "t1", "mutating_action": "jira_ticket_creation", "approval_status": "executed", "requires_approval": True},
     [{"test_case_id": "t1", "reason": "jira mutation was not staged for review"}]),
], ids=["filed after approval", "no ticket", "unreadable", "filed before it was executed", "staged", "review not required", "not reviewed"])
def test_a_ticket_without_its_approval_fails_the_run(result, violations):
    check = verified("mutating_actions_policy_aligned", {"triage_results": [result]})
    assert (check["status"], check["details"]["violations"]) == ("fail" if violations else "pass", violations)


GOOD_DECISION = {"recommendation": "GO", "risk_score": 0, "score_model_version": "v1"}


@pytest.mark.parametrize(("decision", "status", "missing"), [
    (GOOD_DECISION, "pass", []),
    ({"recommendation": ""}, "warn", ["recommendation", "risk_score", "score_model_version"]),
    ({**GOOD_DECISION, "policy_id": "p1"}, "warn", ["policy_evaluation"]),
    ({**GOOD_DECISION, "policy_id": "p1", "policy_evaluation": {"passed": True}}, "pass", []),
], ids=["a risk of zero is a score", "nothing behind it", "policy not evaluated", "policy evaluated"])
def test_a_release_decision_says_what_it_rests_on(decision, status, missing):
    check = verified("release_decision_policy_trace", {"release_decision": decision})
    assert (check["status"], check["details"]["missing"]) == (status, missing)


def test_a_run_without_a_release_decision_has_nothing_to_trace():
    check = verified("release_decision_policy_trace", {})
    assert (check["status"], check["details"]) == ("pass", {"release_decision_present": False})
