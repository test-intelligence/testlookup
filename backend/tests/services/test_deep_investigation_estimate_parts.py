"""The parts of a deep investigation's estimate: matching groups, stage medians, and price."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import deep_investigation_insights_service as insights


def test_a_group_belongs_to_the_cluster_holding_most_of_its_members():
    clusters = [("cl_2", "timeouts", {"a", "b"}), ("cl_1", "nulls", {"c"}), ("cl_0", "others", {"d", "e"})]
    assert insights._refine(["a", "b", "c"], clusters) == ("cl_2", "timeouts")
    assert insights._refine(["a", "c"], clusters) == ("cl_1", "nulls")  # a tie: the lower id
    assert insights._refine(["c", "d"], list(reversed(clusters))) == ("cl_0", "others")
    assert insights._refine(["z"], clusters) == insights._refine([], clusters) == (None, None)


def _stage(name, **values):
    return {"stage_name": name, "samples": 3, "secs_p50": None, "in_p50": None, "out_p50": None, "secs_pf_p50": None,
            "in_pf_p50": None, "out_pf_p50": None, **values}


def test_only_the_per_failure_stage_grows_with_the_failures():
    [root], [shared] = insights.PER_FAILURE_STAGES, ["summary"]
    stages, added = insights._stage_rows([
        _stage(None, secs_p50=99),
        _stage(root, secs_p50=20, in_p50=1, out_p50=1, secs_pf_p50=2.5, in_pf_p50=100, out_pf_p50=10),
        _stage(shared, secs_p50=4, in_p50=50, out_p50=5, secs_pf_p50=1, in_pf_p50=1, out_pf_p50=1),
        _stage("untimed"),
    ], failures_analysed=12)
    assert [(s["stage_name"], s["duration_seconds_p50"], s["input_tokens_p50"], s["output_tokens_p50"],
             s["per_failure"]) for s in stages] == [
        (root, 30.0, 1200, 120, True), (shared, 4.0, 50, 5, False), ("untimed", None, None, None, False)]
    assert added == 10.0


def test_an_unmeasured_per_failure_stage_adds_no_time():
    [root] = insights.PER_FAILURE_STAGES
    stages, added = insights._stage_rows([_stage(root, secs_p50=20)], failures_analysed=12)
    assert (stages[0]["duration_seconds_p50"], added) == (None, 0.0)


def _resolved(tier="slm", **endpoints):
    return SimpleNamespace(
        config=SimpleNamespace(model=SimpleNamespace(tier=tier)),
        endpoints={k: SimpleNamespace(provider=p, model=m) for k, (p, m) in endpoints.items()})


def _cost(resolved, *, measured=True, input_tokens=1_000_000, output_tokens=1_000_000):
    return insights._cost(resolved, measured=measured, input_tokens=input_tokens, output_tokens=output_tokens)


def test_rules_and_local_models_are_free():
    rules = _cost(_resolved("deterministic"))
    assert (rules["priced"], rules["usd"], rules["local_model"]) == (True, 0.0, False)
    local = _cost(_resolved(slm=(" Ollama ", "llama3")), measured=False)
    assert (local["priced"], local["usd"], local["local_model"]) == (True, 0.0, True)


def test_a_hosted_model_is_priced_per_million_tokens_once_measured():
    resolved = _resolved("llm", llm=("openai", "gpt-4o"))
    assert _cost(resolved)["usd"] == pytest.approx(12.5)
    assert _cost(resolved, input_tokens=1000, output_tokens=0)["usd"] == pytest.approx(0.0025)
    unmeasured = _cost(resolved, measured=False)
    assert (unmeasured["priced"], unmeasured["usd"], unmeasured["model"]) == (True, None, "gpt-4o")


def test_an_unknown_price_or_a_missing_endpoint_is_no_number():
    unknown = _cost(_resolved(slm=("openai", "house-model")))
    assert (unknown["priced"], unknown["usd"]) == (False, None) and "house-model" in unknown["note"]
    missing = _cost(_resolved("llm", slm=("openai", "gpt-4o")))
    assert (missing["priced"], missing["usd"], missing["model"]) == (False, None, None) and "llm" in missing["note"]


def test_the_automatic_tier_uses_the_root_cause_agents_own_tier():
    from app.services.agent_capability_registry import DEFAULT_TIERS

    tier = DEFAULT_TIERS.get("root_cause_analysis", "slm")
    assert _cost(_resolved("auto", **{tier: ("openai", "gpt-4o")}))["model"] == "gpt-4o"
