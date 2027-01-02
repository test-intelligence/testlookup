"""The summary stage end to end: which text a run gets when the model answers well, badly or not at all.

``SummaryAgent.run`` runs for real, down to the document stored for the run. Replaced: the chat models (scripted
per report layer), the stage bookkeeping (recorded), the similar-failure lookups and MongoDB.
"""
from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest

from app.agents import summary_agent as module
from app.agents.summary_agent import FALLBACK_SENTENCES, SummaryAgent
from app.models.llm_schemas import IncidentView
from app.services.agent_config_resolver import ResolvedAgentConfig, ResolvedEndpoint
from app.services.agent_config_service import default_config
from app.services.step_llm_budget import StepLLMBudget
from tests.session_factory_fakes import use_sessions

RUN, PIPELINE, PROJECT = (str(uuid.UUID(int=n)) for n in (0x61, 0x62, 0x63))
LAYERS = {"structured incident view": "incident", "evidence pack": "evidence", "action plan": "action"}
GOOD: dict[str, Any] = {
    "executive": "Two checkout tests failed.",
    "incident": {"what_failed": "Checkout", "likely_cause": "Null pointer", "criticality": "HIGH",
                 "release_impact": "NO_GO"},
    "evidence": {"top_stack_traces": ["NPE at Checkout.java:42"], "log_anomalies": [], "data_sources_used": ["logs"]},
    "action": {"immediate_mitigation": "Roll back", "fix_recommendations": ["Guard the null"],
               "validation_steps": ["Re-run checkout"]},
}


class Model:
    """Answers each layer of the report; an answer may be an exception, or a list used up one by one."""

    def __init__(self, **answers: Any) -> None:
        self.answers, self.prompts = {**GOOD, **answers}, []

    async def ainvoke(self, prompt: str) -> Any:
        layer = next((name for marker, name in LAYERS.items() if marker in prompt), "executive")
        self.prompts.append((layer, prompt))
        answer = self.answers[layer]
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(content=answer if isinstance(answer, str) else json.dumps(answer))


class NativeModel(Model):
    """Also returns a schema directly when asked to; ``native`` is what it returns for the incident view."""

    def __init__(self, native: Any, **answers: Any) -> None:
        super().__init__(**answers)
        self.native = native

    def with_structured_output(self, schema: type) -> Any:
        async def answer(_prompt: str) -> Any:
            if schema is not IncidentView:
                raise NotImplementedError
            if isinstance(self.native, Exception):
                raise self.native
            return self.native

        return SimpleNamespace(ainvoke=answer)


def _resolved(tier: str = "auto") -> ResolvedAgentConfig:
    config = default_config("agent.summary.v1")
    config.model.tier = tier
    ends = {name: ResolvedEndpoint(provider="ollama", model=name, temperature=0.1, max_tokens=2048,
                                   base_url="http://127.0.0.1:11434", source="project") for name in ("slm", "llm")}
    return ResolvedAgentConfig(agent_id="agent.summary.v1", source="default", config_version=0, config=config,
                               endpoints=ends, offline_mode=True, offline_mode_source="env", offline_mode_env_pinned=True)


ANALYSES = {
    "t-1": {"confidence_score": 90, "failure_category": "PRODUCT_BUG", "test_name": "test_pay",
            "root_cause_summary": "Checkout handler reads a null cart", "recommended_actions": ["Guard the cart"]},
    "t-2": {"confidence_score": 70, "failure_category": "INFRASTRUCTURE", "test_name": "test_refund",
            "root_cause_summary": "The refund service refused the connection", "recommended_actions": ["Restart it"]},
}


@pytest.fixture
def stage(monkeypatch):
    agent = SummaryAgent()
    box = SimpleNamespace(agent=agent, slm=Model(), llm=Model(), config=_resolved(), budget=1.0, stored=[], pairs=[],
                          decisions=[], done=[], progress=[], memories=[], test_names={}, searches=[], found=[], store_error=None)

    async def running(_pipeline: str) -> None:
        return None

    async def done(_pipeline: str, result_data: Any = None, error: str | None = None) -> None:
        box.done.append((result_data, error))

    async def broadcast(_project: str, event: dict[str, Any]) -> None:
        box.progress.append(event["message"])

    async def decide(_pipeline: str, *, decision_point: str, chosen: str, **details: Any) -> None:
        box.decisions.append((decision_point, chosen, details))

    async def routing(**_kw: Any) -> tuple[Any, float | None, int]:
        return box.config, box.budget, 10

    async def model(*, endpoint: ResolvedEndpoint) -> Model:
        return getattr(box, endpoint.model)

    class Summaries:
        async def update_one(self, where: dict[str, Any], change: dict[str, Any], upsert: bool) -> None:
            if box.store_error:
                raise box.store_error
            assert upsert
            box.stored.append({**where, **change["$set"]})

    async def version(**_kw: Any) -> None:
        return None

    async def test_rows(statement: Any) -> list[Any]:
        asked = {str(item) for value in statement.compile().params.values()
                 for item in (value if isinstance(value, list) else [value])}
        return [SimpleNamespace(id=key, test_name=name) for key, name in box.test_names.items() if key in asked]

    @asynccontextmanager
    async def session() -> Any:
        yield SimpleNamespace(execute=test_rows)

    async def recall(**asked: Any) -> list[dict[str, Any]]:
        box.searches.append(("memory", asked))
        if isinstance(box.memories, Exception):
            raise box.memories
        return box.memories

    async def search(**asked: Any) -> tuple[list[dict[str, Any]], int, int]:
        box.searches.append(("search", asked))
        if isinstance(box.found, Exception):
            raise box.found
        return box.found, len(box.found), 1

    for name, fake in (("mark_stage_running", running), ("mark_stage_done", done), ("broadcast_progress", broadcast),
                       ("log_decision", decide), ("_routing_inputs", routing)):
        monkeypatch.setattr(agent, name, fake)
    monkeypatch.setattr(module, "get_llm", model)
    monkeypatch.setattr(module, "get_mongo_db", lambda: {"run_summaries": Summaries()})
    monkeypatch.setattr("app.services.ai_history_service.record_run_summary_version", version)
    monkeypatch.setattr("app.services.tier_comparison_service.enqueue_shadow_pair", lambda **kw: box.pairs.append(kw))
    use_sessions(monkeypatch, session)
    monkeypatch.setattr("app.services.agent_memory_service.recall_similar", recall)
    monkeypatch.setattr("app.services.semantic_search.semantic_search", search)

    async def run(**changes: Any) -> dict[str, Any]:
        state = {"pipeline_run_id": PIPELINE, "test_run_id": RUN, "project_id": PROJECT, "build_number": "b7",
                 "failed_test_ids": list(ANALYSES), "analyses": ANALYSES, "anomalies": [],
                 "test_run_data": {"build_number": "b7", "branch": "main", "total_tests": 10, "passed_tests": 8,
                                   "failed_tests": 2, "skipped_tests": 0, "pass_rate": 80.0}}
        return await agent.run({**state, **changes})

    box.run = run
    return box


def _chosen(stage: SimpleNamespace, point: str) -> list[str]:
    return [chosen for name, chosen, _ in stage.decisions if name == point]


UNPARSEABLE = "I would rather describe it in words."


# ── the small model, one repair, then the large one ──────────────────────────


async def test_an_invalid_answer_is_repaired_with_its_faults_and_then_given_to_the_large_model(stage):
    stage.slm = Model(incident=UNPARSEABLE, action=TimeoutError(), evidence=ConnectionError("reset"))
    answer = await stage.run(step_llm_budget=StepLLMBudget(limit=2).as_state())
    repair = [prompt for layer, prompt in stage.slm.prompts if layer == "incident"][1]
    assert "REPAIR REQUIREMENT" in repair
    assert "action_plan:timeout" in repair and "evidence_pack:ConnectionError" in repair and "incident_view:" in repair
    assert len(stage.slm.prompts) == 8 and len(stage.llm.prompts) == 4, "two tries of the small model, one of the large"

    assert answer["structured_summary"]["layer2_incident_view"]["what_failed"] == "Checkout"
    assert answer["summary_provenance"]["tier_used"] == "llm" and answer["errors"] == []
    assert answer["step_llm_budget"]["used"] == 1, "the next stage must see that this one escalated"
    [pair] = stage.pairs
    assert pair["incumbent_output"]["layer4_action_plan"]["immediate_mitigation"] == "Roll back"
    assert stage.stored[0]["fallback_used"] is False


async def test_a_large_model_that_also_answers_badly_leaves_a_summary_from_the_stored_results(stage):
    stage.slm, stage.llm = Model(incident=UNPARSEABLE), Model(incident=UNPARSEABLE)
    answer = await stage.run()
    assert "Checkout handler reads a null cart" in answer["structured_summary"]["layer2_incident_view"]["likely_cause"]
    assert (answer["summary_provenance"]["tier_used"], answer["summary_provenance"]["fallback_used"]) == ("llm", True)
    assert answer["errors"] == [] and stage.stored[0]["fallback_used"] is True
    [(result, error)] = stage.done
    assert error is None and result["fallback_reason"].startswith("LLM escalation failed summary validation")
    assert stage.progress[-1] == module.FALLBACK_PROGRESS["model_failed"]


@pytest.mark.parametrize(("mode", "told"), [("rules", "no_model"), ("auto", "model_failed"), (OSError("no file"), "model_failed")],
                         ids=["rules", "auto", "unreadable"])
async def test_in_rules_mode_a_failed_summary_model_is_not_called_the_engine_of_the_installation(mode, told, stage, monkeypatch):
    def analysis_mode() -> str:
        if isinstance(mode, Exception):
            raise mode
        return mode

    monkeypatch.setattr("app.services.analysis_router.get_analysis_mode", analysis_mode)
    stage.slm, stage.llm = Model(incident=UNPARSEABLE), Model(incident=UNPARSEABLE)
    assert FALLBACK_SENTENCES[told] in (await stage.run())["executive_summary"]
    assert stage.progress[-1] == module.FALLBACK_PROGRESS[told]


@pytest.mark.parametrize("budget", [StepLLMBudget(limit=1, used=1).as_state(), {"limit": "many"}],
                         ids=["used up", "unreadable"])
async def test_without_an_extra_call_left_nothing_is_escalated(budget, stage):
    stage.slm = Model(incident=UNPARSEABLE)
    answer = await stage.run(step_llm_budget=budget)
    assert stage.llm.prompts == [] and _chosen(stage, "summary_model_escalation") == []
    assert answer["summary_provenance"]["fallback_used"] is True
    assert answer["step_llm_budget"]["remaining"] == 0


async def test_an_escalation_refused_by_the_budget_says_so(stage):
    """It said that the model was unavailable, and sent the reader to check a model that works."""
    stage.slm = Model(incident=UNPARSEABLE)
    answer = await stage.run(step_llm_budget=StepLLMBudget(limit=0).as_state())
    assert FALLBACK_SENTENCES["budget"] in answer["executive_summary"]


# ── no model call at all, or a stage that breaks ─────────────────────────────


@pytest.mark.parametrize("mode", ["rules", "ml"])
async def test_a_run_over_its_cost_budget_is_summarised_without_any_model(mode, stage):
    answer = await stage.run(_cost_budget_mode_override=mode)
    assert stage.slm.prompts == [] and stage.llm.prompts == []
    assert FALLBACK_SENTENCES["budget"] in answer["executive_summary"]
    assert stage.stored[0]["executive_summary"] == answer["executive_summary"]
    assert answer["structured_summary"]["layer4_action_plan"]["fix_recommendations"] == ["Guard the cart", "Restart it"]
    assert stage.progress[-1] == module.FALLBACK_PROGRESS["budget"]


async def test_a_summary_that_could_not_be_stored_names_the_step_and_keeps_the_budget(stage):
    stage.store_error = ConnectionError("mongo down")
    budget = StepLLMBudget(limit=3, used=1, reasons=["model_escalation"]).as_state()
    answer = await stage.run(step_llm_budget=budget)
    assert answer["errors"] == ["Summary agent error during store_summary [ConnectionError]: mongo down"]
    assert answer["structured_summary"] is None and answer["completed_stages"] == ["summary"]
    assert answer["step_llm_budget"] == budget
    assert stage.done == [(None, answer["errors"][0])], "and the stage is recorded as failed"


# ── what the model is told and what is kept of its answer ────────────────────


async def test_a_degraded_run_says_which_stages_were_incomplete(stage):
    await stage.run(stage_quality="degraded", stage_errors={"anomaly_detection": ["timeout"], "analysis": ["x"]})
    assert all("ANALYSIS QUALITY: DEGRADED" in p and "(anomaly_detection, analysis)" in p for _, p in stage.slm.prompts)
    stage.slm.prompts.clear()
    await stage.run()
    assert not any("DEGRADED" in prompt for _, prompt in stage.slm.prompts)


async def test_the_stated_number_of_confident_root_causes_is_the_number_listed(stage):
    """The line '(N further analysed failures omitted)' was counted as a root cause."""
    unsure = {**ANALYSES["t-2"], "confidence_score": 20}
    await stage.run(analyses={"t-1": ANALYSES["t-1"], "t-2": unsure})
    assert "Top failure root causes (1 above threshold)" in stage.slm.prompts[0][1]


async def test_a_context_cut_to_fit_the_model_is_put_on_record(stage, monkeypatch):
    monkeypatch.setattr(module, "_MAX_CONTEXT_TOKENS", 60)
    await stage.run()
    cuts = [(chosen, details["rationale"]) for point, chosen, details in stage.decisions if point == "context_truncated"]
    assert {layer for layer, _ in cuts} == {"incident_view", "evidence_pack", "action_plan"}
    assert all("exceeded 60 tokens" in why for _, why in cuts)


async def test_an_answer_with_a_wrong_field_is_kept_with_its_fault_on_record(stage):
    half = {**GOOD["incident"], "failure_breakdown": "mostly checkout"}
    stage.config = _resolved("slm")
    stage.slm = Model(incident=half)
    await stage.run()
    faults = [d for point, chosen, d in stage.decisions if (point, chosen) == ("summary_schema_validation", "schema_defaults")]
    assert faults and all(d["context"]["layer"] == "incident_view" and "failure_breakdown" in d["rationale"] for d in faults)


async def test_the_panel_names_three_different_next_steps_at_most(stage):
    analyses = {f"t-{n}": {**ANALYSES["t-1"], "confidence_score": 90 - n, "recommended_actions": actions}
                for n, actions in enumerate([["Guard the cart", " ", "third of one test"], ["Guard the cart", "Restart it"],
                                             ["Add a retry", "Never shown"]])}
    answer = await stage.run(analyses=analyses, failed_test_ids=list(analyses))
    shown = json.dumps(answer["structured_summary"]["executive_panel"])
    assert all(step in shown for step in ("Guard the cart", "Restart it", "Add a retry"))
    assert "Never shown" not in shown and "third of one test" not in shown


# ── provider-native structured answers ───────────────────────────────────────


NATIVE = {"what_failed": "Native", "likely_cause": "c", "criticality": "LOW", "release_impact": None}


@pytest.mark.parametrize("native", [IncidentView(**NATIVE), dict(NATIVE)], ids=["model", "dict"])
async def test_a_complete_native_answer_is_used_without_asking_again(native, stage):
    stage.slm = NativeModel(native)
    answer = await stage.run()
    assert answer["structured_summary"]["layer2_incident_view"]["what_failed"] == "Native"
    assert "incident" not in [layer for layer, _ in stage.slm.prompts]
    assert _chosen(stage, "summary_structured_output") == ["native_schema"]


@pytest.mark.parametrize("native", [
    IncidentView(what_failed="Native"), {"what_failed": "Native"}, {**NATIVE, "what_failed": 7}, "Native",
    ConnectionError("no tool support"),
], ids=["model without a required field", "dict without one", "wrong type", "text", "error"])
async def test_an_unusable_native_answer_costs_one_call_and_never_the_report(native, stage):
    stage.slm = NativeModel(native)
    answer = await stage.run()
    assert answer["structured_summary"]["layer2_incident_view"]["what_failed"] == "Checkout"
    assert answer["summary_provenance"]["fallback_used"] is False
    assert _chosen(stage, "summary_structured_output") == []


# ── failures like this one ───────────────────────────────────────────────────


def _test_id(name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


def _memory(name: str, similarity: float) -> dict[str, Any]:
    row = SimpleNamespace(id=name, entity_id=_test_id(name), payload=None, failure_category="PRODUCT_BUG",
                          root_cause_summary="same cart")
    return {"memory": row, "similarity": similarity}


async def test_the_projects_own_memory_is_asked_first_and_the_closest_matches_are_kept(stage):
    stage.memories = [_memory("far", 0.2), _memory("near", 0.9), {"memory": None, "similarity": 1.0},
                      _memory("its test is gone", 0.8), _memory("b", 0.6), _memory("c", 0.5), _memory("d", 0.4),
                      _memory("e", 0.3)]
    stage.test_names = {_test_id(name): name for name in ("far", "near", "b", "c", "d", "e")}
    answer = await stage.run()
    assert answer["structured_summary"]["layer3_evidence_pack"]["similar_historical_failures"] == [
        "near", "b", "c", "d", "e"]
    [(source, asked)] = stage.searches
    assert source == "memory" and str(asked["project_id"]) == PROJECT
    assert asked["error_signature"] == "Checkout handler reads a null cart", "the most confident root cause"


async def test_without_a_memory_the_failed_tests_of_the_same_project_are_searched(stage):
    stage.found = [{"test_name": "test_pay_twice"}]
    answer = await stage.run()
    assert answer["structured_summary"]["layer3_evidence_pack"]["similar_historical_failures"] == ["test_pay_twice"]
    source, asked = stage.searches[-1]
    assert (source, asked["project_id"], asked["status"], asked["size"]) == ("search", PROJECT, "FAILED", 5)
    assert "test_pay_twice" in stage.slm.prompts[0][1]


@pytest.mark.parametrize("fault", [TimeoutError(), ConnectionError("vector store down")])
@pytest.mark.parametrize("where", ["memories", "found"])
async def test_a_slow_or_broken_lookup_never_costs_the_summary(where, fault, stage):
    setattr(stage, where, fault)
    answer = await stage.run()
    assert answer["errors"] == [] and answer["summary_provenance"]["fallback_used"] is False
    assert answer["structured_summary"]["layer3_evidence_pack"]["similar_historical_failures"] == []


@pytest.mark.parametrize("fault", [TimeoutError(), AttributeError("no attribute 'enable_truncation'")])
@pytest.mark.parametrize("where", ["memories", "found"])
async def test_a_search_that_did_not_happen_is_not_reported_as_nothing_found(where, fault, stage):
    """Issue 1009: with the embedder broken, every run read as if no failure had a precedent."""
    setattr(stage, where, fault)
    answer = await stage.run()
    [stored] = stage.stored
    assert stored["layer3_evidence_pack"]["similar_failures_status"] == "unavailable"
    assert answer["summary_provenance"]["similar_failures_status"] == "unavailable"
    assert "not searched, because the search index did not answer" in answer["summary_markdown"]
    assert all(asked["raise_on_provider_error"] is True for _source, asked in stage.searches)


async def test_a_search_that_found_nothing_or_was_answered_elsewhere_reports_no_outage(stage):
    answer = await stage.run()
    assert "similar_failures_status" not in answer["structured_summary"]["layer3_evidence_pack"]
    assert "similar_failures_status" not in answer["summary_provenance"]
    assert "not searched" not in answer["summary_markdown"]

    # The memory collection failed, and the test search named a past failure all the same.
    stage.memories, stage.found = ValueError("memory collection gone"), [{"test_name": "test_pay_twice"}]
    pack = (await stage.run())["structured_summary"]["layer3_evidence_pack"]
    assert pack["similar_historical_failures"] == ["test_pay_twice"]
    assert "similar_failures_status" not in pack


async def test_nothing_is_looked_up_for_a_run_without_a_usable_root_cause(stage):
    failed = "AI analysis could not complete. Reason: Could not parse structured output from agent"
    await stage.run(analyses={"t-1": {**ANALYSES["t-1"], "root_cause_summary": failed},
                              "t-2": {**ANALYSES["t-2"], "root_cause_summary": "Too short"}})
    assert stage.searches == []


async def test_legacy_failed_explanations_are_not_test_failures_or_causes(stage):
    failed = "AI analysis could not complete. Reason: Could not parse structured output from agent (invalid_json)."
    stage.slm = Model(executive="Tests failed due to an AI explanation step failure.",
                      incident={**GOOD["incident"], "likely_cause": "AI explanation step failure"})
    answer = await stage.run(analyses={key: {**row, "root_cause_summary": failed} for key, row in ANALYSES.items()})
    for _, prompt in stage.slm.prompts:
        assert "AI explanation step" not in prompt and "invalid_json" not in prompt
    assert "AI explanation step" not in answer["summary_markdown"]
    assert "No failure category was determined" in answer["executive_summary"]
    assert answer["structured_summary"]["layer2_incident_view"]["failure_breakdown"]["unknown"] == 2
    assert stage.stored[0]["executive_summary"] == answer["executive_summary"]


@pytest.mark.parametrize("layer", ["executive", "incident", "evidence", "action"])
async def test_the_model_cannot_promote_an_unconfirmed_category_anywhere(stage, layer):
    claim = "The most critical failure was infrastructure-related."
    conflict = {
        "executive": claim, "incident": {**GOOD["incident"], "what_failed": claim},
        "evidence": {**GOOD["evidence"], "log_anomalies": [claim]},
        "action": {**GOOD["action"], "immediate_mitigation": claim},
    }
    stage.slm = Model(**{layer: conflict[layer]})
    withheld = {**ANALYSES["t-2"], "_routing": {"mode_used": "llm"}}
    answer = await stage.run(analyses={"t-1": withheld, "t-2": withheld})
    assert "the analysis suggests infrastructure for 2 of 2" in answer["executive_summary"]
    assert claim not in answer["summary_markdown"]
    assert stage.stored[0]["fallback_used"] is True
    assert stage.progress[-1] == module.FALLBACK_PROGRESS["unverified"]
    assert len(stage.slm.prompts) == 4 and stage.llm.prompts == []


def test_human_correction_survives_but_a_stale_diagnostic_is_not_a_cause():
    corrected = {"human_corrected": True, "failure_category": "TEST_DATA", "schema_validated": False,
                 "root_cause_summary": "AI analysis could not complete. Reason: invalid_json."}
    assert module._confirmed_category(corrected) == "TEST_DATA"
    assert module._usable_root_cause(corrected) == ""


async def test_the_model_cannot_call_a_median_the_previous_run(stage):
    stage.slm = Model(executive="Pass rate dropped from the previous 100%.")
    evidence = {"type": "pass_rate_regression", "baseline_pass_rate": 100.0, "sample_size": 3, "value": 20.0}
    answer = await stage.run(anomalies=[evidence])
    assert "previous" not in answer["executive_summary"]
    assert "100.0% median of 3 prior runs of this suite" in answer["executive_summary"]


async def test_no_comparison_without_a_regression_measurement(stage):
    stage.slm = Model(executive="Pass rate dropped from the previous 100%.")
    answer = await stage.run(anomalies=[])
    assert "100%" not in answer["executive_summary"] and "previous" not in answer["executive_summary"]
    assert "80.0%" in answer["executive_summary"]


# ── the report built from the stored results ─────────────────────────────────


def _fallback(**run_data: Any) -> dict[str, Any]:
    data = {"build_number": "b7", "branch": "main", "total_tests": 200, "skipped_tests": 0, **run_data}
    return SummaryAgent()._build_fallback_structured_report(run_data=data, anomaly_summary="", anomalies=[], analyses={})


@pytest.mark.parametrize(("failed", "pass_rate", "criticality"), [
    (0, 100.0, "LOW"), (20, 90.0, "MEDIUM"), (21, 89.5, "HIGH"), (50, 75.0, "HIGH"), (51, 74.5, "CRITICAL"),
])
def test_the_severity_of_a_run_follows_its_pass_rate(failed, pass_rate, criticality):
    report = _fallback(failed_tests=failed, passed_tests=200 - failed, pass_rate=pass_rate)
    assert report["layer2_incident_view"]["criticality"] == criticality


def test_a_run_whose_tests_broke_is_not_summarised_as_passed():
    """'All 10 tests passed', beside a pass rate of 60%."""
    report = _fallback(total_tests=10, failed_tests=0, broken_tests=4, passed_tests=6, pass_rate=60.0)
    assert "passed" not in report["executive_panel"]["headline"]
    assert report["layer2_incident_view"]["criticality"] != "LOW"
