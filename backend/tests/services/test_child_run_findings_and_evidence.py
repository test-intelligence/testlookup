"""What a cluster investigation contributes to the run view (``agentic_runtime_service``).

The view under a pipeline run lists what each investigation found, how sure it was and on what evidence. The hypotheses
come out of a JSON column written by several versions of the investigator, so any shape may turn up, and the lists are
bounded because one page shows them all. Task ids, budgets and the plan are in ``test_agentic_runtime.py``.
"""
from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.agents.investigator import hypotheses as investigator
from app.services import agentic_runtime_service as runtime
from tests.services.test_agentic_runtime import _runtime_pipeline, _runtime_stage

RUN = UUID(int=1)


def child(*, hypotheses=(), verdict=None, stages=("hypothesis_infra", "investigator_synthesis"), cluster="cl_1"):
    """One finished investigation of the run: its pipeline, its stages and its row."""
    return (_runtime_pipeline(run_id=RUN), [_runtime_stage(name) for name in stages], SimpleNamespace(
        id=uuid4(), run_id=RUN, parent_task_id=None, cluster_id=cluster, hypotheses=hypotheses, verdict=verdict))


def project(*children):
    return runtime.build_recursive_agentic_run_projection(_runtime_pipeline(run_id=RUN, workflow_type="deep"), [], children)


def stage_of(view, task_id: str) -> str:
    return next(task.stage_name for task in view.tasks if task.task_id == task_id)


def test_evidence_is_shown_by_its_type_name_and_text_in_every_stored_form():
    view = project(child(hypotheses=[{"id": "infra", "summary": "Runner is full", "evidence": [
        {"type": "log", "id": "pod-7", "statement": "OOMKilled"},
        {"kind": "metric", "label": "CPU", "value": "97%"},
        {"kind": "log", "label": "events", "description": "3 evictions", "value": "ignored"},
        "just a sentence",
        {"kind": "cluster"},
    ]}]))

    assert [(item.kind, item.label, item.description) for item in view.evidence] == [
        ("log", "pod-7", "OOMKilled"), ("metric", "CPU", "97%"), ("log", "events", "3 evictions"),
        ("observation", "Evidence 4", "just a sentence"), ("cluster", "Evidence 5", "{'kind': 'cluster'}")]
    (finding,) = view.findings
    assert finding.evidence_ids == tuple(item.evidence_id for item in view.evidence)
    assert len(set(finding.evidence_ids)) == 5


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "product bug: _child_findings_and_evidence reads description, statement or value, but the investigator stores the text "
    "of its evidence as `detail`, so every item of a real investigation is described by the whole record as Python text"))
def test_the_investigators_own_evidence_is_described_by_its_sentence():
    stored = investigator._ev("metric", "CPU", "97% of the pods were throttled", "/runs/7")
    (item,) = project(child(hypotheses=[{"id": "infra", "evidence": [stored]}])).evidence
    assert (item.kind, item.label, item.description) == ("metric", "CPU", "97% of the pods were throttled")


def test_evidence_that_had_to_be_cleaned_is_marked_restricted():
    view = project(child(hypotheses=[{"id": "infra", "evidence": [
        {"kind": "log", "label": "a", "value": "password=hunter2 refused"}, {"kind": "log", "label": "b", "value": "refused"}]}]))
    assert [item.classification for item in view.evidence] == ["restricted", "internal"]
    assert "hunter2" not in view.model_dump_json()


def test_a_finding_hangs_on_the_step_that_made_it_or_on_the_investigation_itself():
    view = project(child(
        hypotheses=["not a hypothesis", {"id": "infra", "title": "Infrastructure"}, {"id": "product", "summary": "Bad deploy"}, {}],
        verdict={"primary_cause": "product", "recommended_actions": ["Roll back", ""]}))

    assert [(stage_of(view, finding.task_id), finding.kind, finding.statement, finding.classification) for finding in view.findings] == [
        ("hypothesis_infra", "hypothesis.infra", "Infrastructure", "inference"),
        ("pipeline", "hypothesis.product", "Bad deploy", "inference"),
        ("pipeline", "hypothesis.unknown-3", "Hypothesis unknown-3 produced no summary.", "inference"),
        ("investigator_synthesis", "investigation.verdict", "Primary cause: product.", "inference"),
        ("investigator_synthesis", "recommended_action", "Roll back", "recommendation"),
        ("investigator_synthesis", "recommended_action", "Review investigation output.", "recommendation"),
    ]
    for task in view.tasks:
        assert task.finding_ids == tuple(finding.finding_id for finding in view.findings if finding.task_id == task.task_id)


@pytest.mark.parametrize(("stored", "shown"), [
    (90, 0.9), (0.9, 0.9), (0, 0.0), (100, 1.0), (250, 1.0), (-5, 0.0), ("85", 0.85), ("high", None), (None, None), ([90], None)])
def test_a_confidence_is_shown_between_0_and_1_or_not_at_all(stored, shown):
    view = project(child(hypotheses=[{"id": "infra", "confidence": stored}],
                         verdict={"confidence": stored, "recommended_actions": ["Look"]}))
    assert [finding.confidence for finding in view.findings] == [shown] * 3
    assert view.findings[1].statement == "Primary cause: unknown."


def test_an_investigation_that_reached_no_verdict_claims_none():
    assert project(child(hypotheses=None, verdict=None)).findings == ()


def test_the_lists_are_bounded_over_all_investigations_and_no_task_points_past_the_end():
    many = [{"id": f"h{n}", "evidence": [f"{n}-{i}" for i in range(3)]} for n in range(60)]
    view = project(child(hypotheses=many), child(hypotheses=many, verdict={"recommended_actions": ["Look"]}))

    assert (len(view.findings), len(view.evidence)) == (100, 200)
    findings, evidence = {item.finding_id for item in view.findings}, {item.evidence_id for item in view.evidence}
    assert set().union(*(task.finding_ids for task in view.tasks)) == findings
    assert set().union(*(task.evidence_ids for task in view.tasks)) == evidence


def test_one_investigation_alone_cannot_pass_the_limits_either():
    view = project(child(hypotheses=[{"id": "infra", "evidence": [str(n) for n in range(201)]}],
                         verdict={"recommended_actions": [f"step {n}" for n in range(120)]}))
    assert (len(view.findings), len(view.evidence)) == (100, 200)
    assert view.findings[-1].statement == "step 97"


def test_an_investigation_that_does_not_fit_is_left_out_and_said_so(monkeypatch):
    monkeypatch.setattr(runtime, "MAX_RECURSIVE_TASKS", 5)
    first, cut, left_out = child(cluster="one"), child(cluster="two"), child(cluster="three")

    view = project(first, cut, left_out)

    assert (len(view.tasks), view.tasks_truncated, view.observed_child_runs) == (5, True, 3)
    assert view.child_agentic_run_ids == (f"agentic:{first[0].id}", f"agentic:{cut[0].id}")
    assert project(first).tasks_truncated is False


def test_the_same_pipeline_is_not_shown_twice():
    pipeline, stages, investigation = child(hypotheses=[{"id": "infra"}])
    view = project((pipeline, stages, investigation), (pipeline, stages, investigation))
    assert (len(view.tasks), len(view.findings), view.child_agentic_run_ids) == (4, 1, (f"agentic:{pipeline.id}",))


# -- What a step says about itself ------------------------------------------------


@pytest.mark.parametrize(("fields", "reason"), [
    ({"status": "failed", "error": "Token BUDGET reached"}, "budget_exhausted"),
    ({"status": "failed", "error": "Timeout after 60 s"}, "timeout"),
    ({"status": "failed", "error": None}, "capability_error"),
    ({"status": "skipped", "skipped_reason": "policy"}, "policy_skip"),
    ({"status": "skipped"}, "not_selected"),
    ({"status": "cancelled"}, "cancelled"),
    ({"status": "partial"}, "partial"),
    ({"status": "completed"}, "completed"),
    ({"status": "RUNNING"}, None),
    ({"status": "exploded"}, "capability_error"),
], ids=str)
def test_a_step_says_why_it_stopped(fields, reason):
    task = runtime.build_agentic_run_projection(_runtime_pipeline(), [_runtime_stage("summary", **fields)]).tasks[1]
    assert task.stop_reason == reason


def test_an_unreadable_limit_is_no_limit_and_a_negative_one_is_zero():
    budget = {"max_llm_calls": "many", "max_tokens": -5, "max_cost_usd": "free", "max_seconds": "60", "max_retries": None}
    task = runtime.build_agentic_run_projection(_runtime_pipeline(), [_runtime_stage("summary", allocated_budget=budget)]).tasks[1]
    assert task.budget.model_dump(exclude={"schema_version"}) == {
        "max_llm_calls": None, "max_tokens": 0, "max_cost_usd": None, "max_seconds": 60, "max_retries": None}


@pytest.mark.parametrize("stored", [["summary"], "a plan", {"stages": "all"}])
def test_a_stored_plan_that_cannot_be_read_is_reported_as_damaged_and_not_as_an_old_one(stored):
    pipeline = _runtime_pipeline()
    pipeline.execution_metadata = {"workflow_plan": stored}
    damaged = runtime.build_agentic_run_projection(pipeline, [])
    old = runtime.build_agentic_run_projection(_runtime_pipeline(), [])
    assert (damaged.planner_version, damaged.plan_integrity_status) == ("malformed", "failed")
    assert (old.planner_version, old.plan_integrity_status) == ("legacy", "legacy_unhashed")
