"""Offline replay of the synthetic Phase 3 follow-up, including a missed boundary.

Verify the model contracts and the recorded outcomes. A replay cannot tell us
whether independent testers would consider the suggestions useful.
"""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.services import case_gap_model as model, case_generation as cases
from app.services.prompt_registry import prompt_versions_used

FIXTURES = Path(__file__).parents[1] / "fixtures" / "case_gap_review"
INPUTS = (FIXTURES / "scenarios.json").read_bytes()
SCENARIOS = json.loads(INPUTS)
RECORDING = json.loads((FIXTURES / "openai_v2.json").read_bytes())
TRIALS = RECORDING["trials"]


def _digest(data):
    encoded = json.dumps(
        data, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


def test_recording_covers_the_current_prompts_and_all_three_runs():
    assert RECORDING["provider"] == "openai"
    assert RECORDING["model"] == "gpt-5.4-mini-2026-03-17"
    assert RECORDING["input_sha256"] == hashlib.sha256(INPUTS).hexdigest()
    assert RECORDING["versions"] == prompt_versions_used(model.CHALLENGE, model.SETTLE)
    assert set(TRIALS) == {f"{key}-{i}" for key in SCENARIOS for i in range(1, 4)}
    calls = [call for trial in TRIALS.values() for call in trial["calls"]]
    assert len(calls) == 25
    assert sum(c["input_tokens"] for c in calls) == 15_023
    assert sum(c["output_tokens"] for c in calls) == 2_475
    assert all(c["cache_read"] == 0 for c in calls)


def _request(scenario, order):
    rule = scenario["rule"]
    missing = scenario.get("unanswered", "")
    item = {"id": "R1", "ears": rule, "source": rule, "blocking_ambiguity": missing}
    confirmed = cases.safe_confirmation(
        {"items": [item], "continue_unanswered": bool(missing)}, rule
    )
    # The worker loads new drafts in UUID order. Preserve the exact order
    # presented to the model, which can affect both calls.
    assert sorted(order) == list(range(len(scenario["drafts"])))
    drafts = []
    for index in order:
        action, expected = scenario["drafts"][index]
        drafts.append(
            {
                "title": action,
                "description": None,
                "objective": None,
                "preconditions": None,
                "steps": [
                    {"step_number": 1, "action": action, "expected_result": expected}
                ],
                "expected_result": f"Must check:\n{expected}",
                "test_data": None,
                "status": "draft",
                "requirement_refs": ["R1"],
            }
        )
    return {
        "confirmed": confirmed,
        "drafts": drafts,
        "existing_titles": scenario.get("existing_titles", []),
        "excluded_titles": [],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("trial_id", TRIALS)
async def test_replay_recorded_review(monkeypatch, trial_id):
    trial = TRIALS[trial_id]
    scenario = trial_id.rsplit("-", 1)[0]
    request = _request(SCENARIOS[scenario], trial["draft_order"])
    count = len(request["drafts"])
    pid = uuid4()
    calls = trial["calls"]

    async def recorded(chat):
        call = calls[llm.ainvoke.await_count - 1]
        assert chat[0].content == model.get_prompt_text(call["prompt"])
        assert _digest(json.loads(chat[1].content)) == call["request_sha256"]
        return SimpleNamespace(content=call["reply"])

    llm = SimpleNamespace(
        _provider="ollama",
        _inner=SimpleNamespace(num_ctx=8192, num_predict=1800),
        ainvoke=AsyncMock(side_effect=recorded),
    )
    monkeypatch.setattr(model, "get_llm", AsyncMock(return_value=llm))
    first = await model.ask(pid, model.CHALLENGE, request)
    gaps = model.proposals(first, count)
    result = {"test_cases": [], "rejected": [], "open_questions": []}
    if gaps:
        second = await model.ask(pid, model.SETTLE, {**request, "gaps": gaps})
        result = model.additions(second, gaps, request["confirmed"], pid)
    assert llm.ainvoke.await_count == len(calls)
    assert _digest(result) == trial["result_sha256"]
    drafts = result["test_cases"]
    assert trial["persisted"] == {
        "originals": count,
        "added": len(drafts),
        "originals_preserved": True,
        "versions_checked": count + len(drafts),
    }
    assert all(d["requirement_refs"] == ["R1"] and d["review_reason"] for d in drafts)
    if scenario in {"untrusted_title", "one_code", "cutoff"}:
        assert not drafts
    if scenario == "untrusted_title":
        assert not gaps
    if scenario == "cutoff":
        assert result["open_questions"]
    if scenario == "lead_only":
        assert len(drafts) == 1
