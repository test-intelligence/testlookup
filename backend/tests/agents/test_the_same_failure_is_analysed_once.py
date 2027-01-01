"""Issue 1010: four tests failed with one error, and the model was asked about each of them.

That was about 30 calls. The run's call budget was gone before the summary, which then blamed an unavailable model and
named a category that no test had. The two stages run for real on real rows; the model is a stub that counts.
"""
from __future__ import annotations

import uuid
from collections import Counter
from typing import Any

import pytest
from sqlalchemy import select, update

from app.agents import analysis_agent as module
from app.agents import summary_agent
from app.agents.summary_agent import FALLBACK_PROGRESS, FALLBACK_SENTENCES, SummaryAgent
from app.models import postgres as m
from app.services import ai_history_core
from app.services.agent import _parse_agent_output
from app.services.category_normalizer import categories_named, normalize_category
from app.services.llm_factory import PipelineBudgetExceeded
from app.services.same_failure import same_failure_key
from tests.agents.test_analysis_agent_decisions import Stage, stage  # noqa: F401 - the fixture of the same stage
from tests.integration_world_fakes import add_run

SAID = "The order service answered 503 to every request, so it is down or overloaded."


def model_answer(**change: Any) -> dict[str, Any]:
    return {
        "root_cause_summary": SAID, "failure_category": "INFRASTRUCTURE", "confidence_score": 85,
        "recommended_actions": ["Check the order service"], "tools_used": ["fetch_logs"], "is_flaky": True,
        "evidence_references": [{"source": "fetch_logs", "kind": "tool_observation", "excerpt": "503",
                                 "producer_attestation": "signed for one test"}],
        "llm_provider": "openrouter", "llm_model": "m",
        "_routing": {"mode_used": "llm", "execution_path": "tiered_root_cause"}, **change,
    }


@pytest.fixture
def asked(stage, monkeypatch):  # noqa: F811
    """What the model was asked, and what it answers (an exception is raised)."""
    here = type("Asked", (), {"tests": [], "answers": [], "default": model_answer()})()

    async def answers(*_a: Any, test_case: dict | None = None, **question: Any) -> dict[str, Any]:
        here.tests.append((test_case or question)["test_name"])
        given = here.answers.pop(0) if here.answers else here.default
        if isinstance(given, Exception):
            raise given
        return dict(given)

    monkeypatch.setattr(module, "run_triage_agent", answers)
    monkeypatch.setattr("app.services.analysis_router.classify_root_cause_tiered", answers)
    return here


async def failing_run(stage: Stage, messages: dict[str, str]) -> list[str]:  # noqa: F811
    run = await add_run(stage.maker, stage.project, {name: ("FAILED", text) for name, text in messages.items()})
    async with stage.maker() as db:
        rows = (await db.execute(select(m.TestCase.id, m.TestCase.test_name).where(m.TestCase.test_run_id == run))).all()
    return [str(row.id) for row in sorted(rows, key=lambda row: row.test_name)]


async def analyse(stage: Stage, cases: list[str], **state: Any) -> dict[str, dict]:  # noqa: F811
    out = await stage.analyse(cases[0], mode="llm", failed_test_ids=cases, **state)
    return out["analyses"]


def orders(count: int = 4) -> dict[str, str]:
    return {f"order_{n}": f"AssertionError: expected 200 but got 503 for order {n}" for n in range(count)}


# ── one question for one failure ─────────────────────────────────────────────


async def test_four_failures_with_one_error_cost_the_calls_of_one(stage, asked):  # noqa: F811
    cases = await failing_run(stage, orders())
    analyses = await analyse(stage, cases)
    assert len(asked.tests) == 1
    assert {analyses[case]["root_cause_summary"] for case in cases} == {SAID}
    assert len({analyses[case]["test_name"] for case in cases}) == 4
    assert [(row.failure_category, row.llm_model) for row in [await stage.stored(case) for case in cases]] == [
        ("INFRASTRUCTURE", "m")] * 4
    assert stage.ended[0]["same_failure_reused"] == 3
    assert [point for point, *_ in stage.trail].count("same_failure_reused") == 3


async def test_the_other_tests_cite_their_own_message_and_name_the_test_that_was_analysed(stage, asked):  # noqa: F811
    cases = await failing_run(stage, orders(2))
    await analyse(stage, cases)
    rows = [await stage.stored(case) for case in cases]
    lead, other = sorted(rows, key=lambda row: "same_failure_as" in row.routing_metadata)
    assert lead.evidence_references[0]["producer_attestation"] == "signed for one test"
    [evidence] = other.evidence_references
    # A tool's observation is attested for the test it was read for.
    assert "producer_attestation" not in evidence and evidence["kind"] == "classifier_input"
    assert "expected 200 but got 503 for order" in evidence["excerpt"]
    assert other.routing_metadata["same_failure_as"]["test_case_id"] == str(lead.test_case_id)
    assert asked.tests[0] in evidence["basis"]
    # Its flakiness is its own history's, never the other test's.
    assert (lead.is_flaky, other.is_flaky) == (False, False)


async def test_a_weak_answer_is_asked_again_once_for_all_of_them(stage, asked):  # noqa: F811
    weak = model_answer(confidence_score=20, _routing={"mode_used": "llm"})
    asked.answers = [weak, model_answer(root_cause_summary=SAID + " Again.", _routing={"mode_used": "llm"})]
    analyses = await analyse(stage, await failing_run(stage, orders()))
    assert len(asked.tests) == 2
    assert {one["root_cause_summary"] for one in analyses.values()} == {SAID + " Again."}


@pytest.mark.parametrize("first", [
    TimeoutError(), ConnectionError("down"), PipelineBudgetExceeded("llm_call_budget_exhausted"),
    model_answer(schema_validated=False, confidence_score=60), model_answer(_routing={"mode_used": "rules"}),
], ids=["timeout", "error", "budget", "unreadable", "rules"])
async def test_what_is_not_a_models_answer_is_not_passed_on(first, stage, asked, monkeypatch):  # noqa: F811
    async def no_quick_answer(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return {"failure_category": "UNKNOWN", "confidence_score": 0, "timed_out": True, "root_cause_summary": "Timed out."}

    monkeypatch.setattr(stage.agent, "_build_progressive_fallback", no_quick_answer)
    asked.answers = [first]
    analyses = await analyse(stage, await failing_run(stage, orders(2)))
    assert len(asked.tests) == 2
    assert sorted(one["root_cause_summary"] == SAID for one in analyses.values())[-1] is True


# ── what is not the same failure ─────────────────────────────────────────────


@pytest.mark.parametrize(("one", "other"), [
    ("AssertionError: expected 200 but got 503", "AssertionError: expected 200 but got 404"),
    ("AssertionError", "AssertionError"),
    ("java.lang.NullPointerException", "java.lang.NullPointerException"),
    ("no such element: css selector " + "x" * 80 + " #pay", "no such element: css selector " + "x" * 80 + " #refund"),
    ("Timeout exceeded.\nwaiting for #pay", "Timeout exceeded.\nwaiting for #refund"),
], ids=["another status", "only a type", "only a class", "after 80 characters", "on the second line"])
async def test_failures_that_differ_are_asked_about_one_by_one(one, other, stage, asked):  # noqa: F811
    await analyse(stage, await failing_run(stage, {"a": one, "b": other}))
    assert len(asked.tests) == 2


def test_a_test_that_flips_is_not_answered_for_by_one_that_has_just_broken():
    message = "AssertionError: the cart total is wrong"
    flips = {"pass_count": 6, "fail_count": 4, "consecutive_failures": 1, "consecutive_passes": 1,
             "intermittency_label": "intermittent", "status_volatility": 0.8}
    assert same_failure_key({"error_message": message}) == same_failure_key({"error_message": message, "flakiness_data": {}})
    assert same_failure_key({"error_message": message}) != same_failure_key({"error_message": message, "flakiness_data": flips})
    assert same_failure_key({"error_message": None}) is None


async def test_a_corrected_test_neither_takes_nor_gives_the_answer(stage, asked):  # noqa: F811
    cases = await failing_run(stage, orders(3))
    async with stage.maker() as db:
        await db.execute(update(m.TestCase).where(m.TestCase.id == uuid.UUID(cases[0])).values(test_fingerprint="corrected"))
        await db.commit()
    await analyse(stage, [cases[0]])
    await stage.correct(cases[0], "TEST_DATA", "The seed order was removed.")
    asked.tests.clear()
    analyses = await analyse(stage, cases)
    assert analyses[cases[0]]["root_cause_summary"] == "The seed order was removed."
    assert len(asked.tests) == 1 and {analyses[case]["root_cause_summary"] for case in cases[1:]} == {SAID}


# ── an answer that names two categories ──────────────────────────────────────


@pytest.mark.parametrize(("given", "names"), [
    ("PRODUCT_BUG", ["PRODUCT_BUG"]), ("product bug", ["PRODUCT_BUG"]), ("infra", ["INFRASTRUCTURE"]),
    ("PRODUCT_BUG | INFRASTRUCTURE", ["PRODUCT_BUG", "INFRASTRUCTURE"]),
    ("Infrastructure or Test Data", ["INFRASTRUCTURE", "TEST_DATA"]),
    ("INFRASTRUCTURE/FLAKY", ["INFRASTRUCTURE", "FLAKY"]), ("FLAKY, FLAKY", ["FLAKY"]),
    ("PRODUCT_BUG | INFRASTRUCTURE | TEST_DATA | AUTOMATION_DEFECT | FLAKY", []),
    ("PRODUCT_BUG | gremlins", []), ("gremlins", []), ("", []), (None, []), (7, []),
])
def test_the_categories_a_value_names(given, names):
    assert categories_named(given) == names
    assert normalize_category(given) == (names[0] if names else "UNKNOWN")


ANSWER = ('{"root_cause_summary": "The order service is down.", "failure_category": "%s", "backend_error_found": true,'
          ' "pod_issue_found": false, "is_flaky": false, "confidence_score": 90, "recommended_actions": ["Look"],'
          ' "evidence_references": []}')


def test_an_answer_with_two_categories_is_kept_as_a_lead_for_a_person():
    read = _parse_agent_output(ANSWER % "PRODUCT_BUG | INFRASTRUCTURE")
    assert (read["failure_category"], read["root_cause_summary"]) == ("PRODUCT_BUG", "The order service is down.")
    assert (read["confidence_score"], read["requires_human_review"]) == (50, True)
    assert read["_category_corrected_from"] == "PRODUCT_BUG | INFRASTRUCTURE"


def test_one_category_in_another_spelling_loses_nothing_and_a_made_up_one_is_refused():
    assert (_parse_agent_output(ANSWER % "infra")["confidence_score"], _parse_agent_output(ANSWER % "infra")["failure_category"]) == (
        90, "INFRASTRUCTURE")
    refused = _parse_agent_output(ANSWER % "gremlins")
    assert (refused["schema_validated"], refused["failure_category"]) == (False, "UNKNOWN")


# ── the summary of that run ──────────────────────────────────────────────────


class Refused:
    async def ainvoke(self, *_a: Any, **_kw: Any) -> None:
        raise PipelineBudgetExceeded("llm_call_budget_exhausted")


async def layered(llm: Any) -> summary_agent.SummaryLLMUnavailable:
    with pytest.raises(summary_agent.SummaryLLMUnavailable) as raised:
        await SummaryAgent()._generate_structured_report({"failed_tests": 1}, "", [], {}, llm=llm, layer_timeout=5)
    return raised.value


async def test_a_call_refused_for_the_budget_is_not_an_unavailable_model():
    refusal = await layered(Refused())
    assert refusal.fallback_kind == "budget"
    assert "budget for this run was used up" in FALLBACK_SENTENCES[refusal.fallback_kind]
    assert "used up" in FALLBACK_PROGRESS[refusal.fallback_kind]


async def test_a_model_that_does_not_answer_still_is_one():
    class Down:
        async def ainvoke(self, *_a: Any, **_kw: Any) -> None:
            raise ConnectionError("refused")

    assert (await layered(Down())).fallback_kind == "model_failed"


def report(analyses: dict[str, dict], kind: str = "budget") -> tuple[str, dict[str, Any]]:
    run = {"build_number": "7", "branch": "main", "total_tests": 20, "passed_tests": 15, "skipped_tests": 1,
           "failed_tests": len(analyses), "pass_rate": 75.0}
    built = SummaryAgent()._build_fallback_structured_report(run, "", [], analyses, error_message="x", fallback_kind=kind)
    return built["layer1_executive_summary"], built["executive_panel"]


@pytest.mark.parametrize("message", [
    "AssertionError: expected 200 but got 503 for order {n}", "ConnectException: Connection refused: orders:8443 (try {n})",
], ids=["a suggestion", "confirmed by the message"])
async def test_the_summary_names_the_category_that_the_tests_tab_shows(message, stage, asked):  # noqa: F811
    cases = await failing_run(stage, {f"order_{n}": message.format(n=n) for n in range(4)})
    analyses = await analyse(stage, cases)
    listed = Counter([(await stage.label(case))[0] or "UNKNOWN" for case in cases]).most_common(1)[0][0]
    sentence, panel = report(analyses)
    dominant = panel["dominant_failure"]
    assert (dominant["category"], dominant["count"]) == (listed, 4)
    if listed == "UNKNOWN":
        assert "No failure category is confirmed yet; the analysis suggests infrastructure for 4 of 4" in sentence
        assert "4 of 4 failures have no confirmed category" in panel["key_takeaways"]
    else:
        assert "The dominant failure category was infrastructure." in sentence
    assert sentence.endswith(FALLBACK_SENTENCES["budget"])


async def test_model_gets_no_withheld_category_and_its_counts_match_tests(stage, asked):  # noqa: F811
    from tests.agents.test_summary_agent_run import GOOD, Model

    cases = await failing_run(stage, orders())
    analyses = await analyse(stage, cases)
    assert len(asked.tests) == 1
    for case in cases:
        assert (await stage.label(case))[0] == "UNKNOWN"
    model = Model(
        executive="Four tests failed. The category is uncertain. Review the order service.",
        incident={**GOOD["incident"], "likely_cause": "Unconfirmed",
                  "failure_breakdown": {"infrastructure": 4}},
    )
    built = await SummaryAgent()._generate_structured_report(
        {"total_tests": 20, "passed_tests": 15, "failed_tests": 4, "skipped_tests": 1, "pass_rate": 78.95},
        "", [], analyses, llm=model,
    )
    assert "INFRASTRUCTURE" not in model.prompts[0][1]
    assert SAID not in model.prompts[0][1]
    assert built["layer1_executive_summary"] == model.answers["executive"]
    incident = built["layer2_incident_view"]
    assert incident["failure_breakdown"]["infrastructure"] == 0
    assert incident["failure_breakdown"]["unknown"] == 4


async def test_an_unreadable_answer_is_saved_for_review_without_a_verdict(stage, asked):  # noqa: F811
    asked.default = {**model_answer(), **_parse_agent_output("no valid JSON"),
                     "failure_category": "PRODUCT_BUG", "confidence_score": 95}
    case = await stage.failing(1, "expected 200 but got 503")
    analyses = await analyse(stage, [case])
    row = await stage.stored(case)
    assert (row.failure_category, row.confidence_score, row.requires_human_review) == ("UNKNOWN", 0, True)
    assert row.routing_metadata["threshold_check"]["passed"] is False
    assert (await stage.label(case))[0] == "UNKNOWN"
    assert "No failure category was determined" in report(analyses)[0]


async def test_invalid_escalated_explanation_does_not_restart_triage_for_every_duplicate(stage, asked):  # noqa: F811
    asked.default = {
        **_parse_agent_output("bad JSON"),
        "_routing": {"mode_used": None, "fallback_from": "llm", "fallback_reason": "invalid_explanation",
                     "execution_path": "tiered_root_cause"},
    }
    cases = await failing_run(stage, orders())
    analyses = await analyse(stage, cases)
    assert len(asked.tests) == 1
    for case in cases:
        row = await stage.stored(case)
        assert (row.failure_category, row.confidence_score, row.requires_human_review) == ("UNKNOWN", 0, True)
        if "same_failure_as" in row.routing_metadata:
            assert "invalid_json" not in row.root_cause_summary
            assert row.llm_model is None
            assert row.evidence_references[0]["source"] == "same_failure"
    assert stage.ended[0]["same_failure_reused"] == 3
    assert "No failure category was determined" in report(analyses)[0]


def test_a_summary_built_from_the_stored_results_carries_no_models_name():
    settings = {"summary_provenance": {"model_config_snapshot": {"provider": "openrouter", "model": "mistral-nemo"}}}
    written = ai_history_core.provenance_from_summary({**settings, "fallback_used": False})
    built = ai_history_core.provenance_from_summary({**settings, "fallback_used": True})
    assert (written["llm_provider"], written["llm_model"]) == ("openrouter", "mistral-nemo")
    assert (built["analysis_mode"], built["llm_provider"], built["llm_model"]) == ("deterministic", None, None)
    digest = {"provenance": {"engine": "llm", "llm_model": "mistral-nemo", "summary_fallback_used": True}}
    assert ai_history_core.provenance_from_digest(digest)["summary_fallback_used"] is True
