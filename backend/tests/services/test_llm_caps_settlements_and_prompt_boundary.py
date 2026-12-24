"""Before a model is called: may this project still spend, was the last stage booked, is the prompt safe to send.

The spending rows are real. A cap that fires too late costs money, one that fires on another project's spending stops
the wrong team, and a prompt that cannot be read must never be sent.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage
from langchain_core.prompt_values import StringPromptValue
from sqlalchemy import select

from app.core.config import settings
from app.models.postgres import ProjectLlmQuota, ProjectLlmUsage
from app.services import feature_flags, llm_cost_budget, webhook_service
from app.services import pipeline_budget_service as ledger
from app.services.llm_factory import BudgetedLLM
from app.services.llm_policy_service import LLMPolicyViolation, sanitize_invocation
from tests.agents.agent_sqlite import aware_datetimes, sqlite_sessions

APRIL, MAY, JUNE = (datetime(2026, month, 1, tzinfo=timezone.utc) for month in (4, 5, 6))


# ── the monthly spending cap of a project ────────────────────────────────────


@pytest.fixture
async def budget(monkeypatch):
    """One metered project in May; ``events`` holds what was announced to the project's webhooks."""
    aware_datetimes(monkeypatch)
    project_id, events = uuid.uuid4(), []

    async def is_enabled(key, *, db=None, project_id=None):
        return (key, project_id) == ("llm_cost_budget", metered.project_id)

    async def emit_event(event_type, *, project_id, payload):
        events.append((event_type, project_id, payload["utilization_pct"]))

    monkeypatch.setattr(feature_flags, "is_enabled", is_enabled)
    monkeypatch.setattr(webhook_service, "emit_event", emit_event)
    monkeypatch.setattr(llm_cost_budget, "current_period_bounds", lambda now=None: (MAY, JUNE))
    monkeypatch.setattr(settings, "LLM_DEFAULT_HARD_CAP_USD", 0)
    async with sqlite_sessions(ProjectLlmQuota, ProjectLlmUsage) as maker:
        monkeypatch.setattr(llm_cost_budget, "AsyncSessionLocal", maker)
        metered = SimpleNamespace(maker=maker, project_id=project_id, events=events)
        yield metered


async def _add(budget, *rows):
    async with budget.maker() as db:
        db.add_all(rows)
        await db.commit()


def _quota(budget, **values) -> ProjectLlmQuota:
    return ProjectLlmQuota(**{
        "project_id": budget.project_id, "enabled": True, "hard_cap_usd": 10.0, "soft_warn_threshold_pct": 80,
        "at_cap_action": "AUTO_DOWNGRADE_TO_ML", **values,
    })


def _spent(project_id, usd, month=MAY) -> ProjectLlmUsage:
    return ProjectLlmUsage(project_id=project_id, period_start=month, period_end=JUNE, total_cost_usd=usd)


async def _cap_hits(budget) -> list[tuple[float, int]]:
    async with budget.maker() as db:
        rows = (await db.execute(select(ProjectLlmUsage).order_by(ProjectLlmUsage.total_cost_usd))).scalars()
        return [(row.total_cost_usd, row.cap_hits) for row in rows]


@pytest.mark.parametrize(
    ("spent", "configured", "action", "mode", "blocked"),
    [
        (7.99, "AUTO_DOWNGRADE_TO_ML", "UNLIMITED", None, False),
        (8.0, "AUTO_DOWNGRADE_TO_ML", "AUTO_DOWNGRADE_TO_ML", "ml", False),
        (8.0, "AUTO_DOWNGRADE_TO_RULES", "AUTO_DOWNGRADE_TO_RULES", "rules", False),
        (8.0, "SOFT_WARN", "SOFT_WARN", None, False),
        (8.0, "HARD_BLOCK", "HARD_BLOCK", None, True),
        (8.0, "SOMETHING_NEW", "UNLIMITED", None, False),
        # The cap itself is a wall, whatever was configured for the way there.
        (9.99, "SOFT_WARN", "SOFT_WARN", None, False),
        (10.0, "SOFT_WARN", "HARD_BLOCK", None, True),
    ],
)
async def test_the_configured_action_starts_at_the_threshold_and_the_cap_always_blocks(
    budget, spent, configured, action, mode, blocked,
):
    await _add(budget, _quota(budget, at_cap_action=configured), _spent(budget.project_id, spent))

    decision = await llm_cost_budget.check_and_apply_cap(str(budget.project_id))

    assert (decision.action, decision.mode_override, decision.block) == (action, mode, blocked)
    assert await _cap_hits(budget) == [(spent, 0 if action == "UNLIMITED" else 1)]
    if action != "UNLIMITED":
        assert decision.utilization_pct == pytest.approx(spent * 10)  # percent, as the billing page shows it
    # Only a cap that was reached is announced; a downgrade on the way there is not.
    assert budget.events == ([("quota.exceeded", budget.project_id, 100.0)] if spent >= 10 else [])


@pytest.mark.parametrize(
    ("quota", "default_cap", "action"),
    [
        ({"enabled": False}, 0, "UNLIMITED"),
        ({"hard_cap_usd": 0.0}, 0, "UNLIMITED"),
        (None, 0, "UNLIMITED"),
        (None, 50.0, "HARD_BLOCK"),             # nobody configured this project: the deployment's default applies
        ({"enabled": False}, 50.0, "UNLIMITED"),  # a project that turned its cap off stays off
    ],
)
async def test_which_cap_applies_to_a_project(budget, monkeypatch, quota, default_cap, action):
    monkeypatch.setattr(settings, "LLM_DEFAULT_HARD_CAP_USD", default_cap)
    await _add(budget, _spent(budget.project_id, 50.0), *([_quota(budget, **quota)] if quota is not None else []))
    assert (await llm_cost_budget.check_and_apply_cap(budget.project_id)).action == action


async def test_only_this_projects_spending_of_this_month_counts(budget):
    await _add(budget, _quota(budget), _spent(budget.project_id, 99.0, APRIL), _spent(uuid.uuid4(), 98.0))
    assert (await llm_cost_budget.check_and_apply_cap(budget.project_id)).action == "UNLIMITED"


async def test_a_cap_that_starts_at_nothing_is_counted_before_anything_was_spent(budget):
    await _add(budget, _quota(budget, soft_warn_threshold_pct=0))
    decision = await llm_cost_budget.check_and_apply_cap(budget.project_id)
    assert (decision.mode_override, await _cap_hits(budget)) == ("ml", [(0.0, 1)])


async def test_a_project_outside_the_rollout_or_an_unreadable_meter_is_not_capped(budget, monkeypatch):
    other = uuid.uuid4()
    await _add(budget, _quota(budget), _spent(budget.project_id, 50.0),
               _quota(budget, project_id=other), _spent(other, 50.0))
    assert (await llm_cost_budget.check_and_apply_cap(other)).action == "UNLIMITED"
    assert (await llm_cost_budget.check_and_apply_cap("not-a-project")).action == "UNLIMITED"
    assert (await llm_cost_budget.check_and_apply_cap(budget.project_id)).block is True

    def refuse():
        raise ConnectionError("no database")

    monkeypatch.setattr(llm_cost_budget, "AsyncSessionLocal", refuse)
    assert (await llm_cost_budget.check_and_apply_cap(budget.project_id)).action == "UNLIMITED"


# ── booking what a pipeline stage really used ────────────────────────────────


def _pipeline(**used_tokens) -> dict:
    """Stages that each reserved 100 tokens and finished; ``used_tokens`` is what each one really used."""
    metadata = {"run_budget": {"max_llm_calls": 10, "max_tokens": 1000, "max_cost_usd": 1.0, "max_seconds": 60}}
    for stage, tokens in used_tokens.items():
        common = {"reservation_id": stage, "stage_name": stage, "attempt": 1}
        assert ledger.reserve_stage_in_metadata(metadata, **common, llm_calls=1, tokens=100, cost_usd=0.1).allowed
        assert ledger.queue_stage_settlement(
            metadata, **common, actual_llm_calls=1, actual_tokens=tokens, actual_cost_usd=0.05,
        ) == "budget_settlement_pending"
    return metadata


def test_a_stage_settles_its_own_receipt_and_leaves_the_others_waiting():
    metadata = _pipeline(summary=60, release_risk=70)

    assert ledger.retry_pending_stage_settlements(metadata, reservation_id="release_risk") == {"release_risk": "settled"}

    assert list(metadata["pending_settlements"]) == list(metadata["budget_spend"]["reservations"]) == ["summary"]
    assert (metadata["budget_spend"]["tokens"], metadata["budget_spend"]["reserved_tokens"]) == (70, 100)


def test_a_stage_that_used_more_than_it_reserved_is_booked_in_full_and_flagged():
    metadata = _pipeline(summary=101)

    assert ledger.retry_pending_stage_settlements(metadata) == {"summary": "budget_overrun"}

    spend = metadata["budget_spend"]
    assert (metadata["pending_settlements"], spend["tokens"], spend["reserved_tokens"]) == ({}, 101, 0)
    assert spend["budget_stop_reasons"] == ["budget_overrun"]


def test_a_receipt_that_cannot_be_read_waits_and_marks_the_budget_once():
    metadata = _pipeline(summary=60, release_risk=70)
    metadata["pending_settlements"]["summary"]["actual_tokens"] = -5
    metadata["pending_settlements"]["release_risk"] = "lost"

    unreadable = {"summary": "budget_ledger_invalid", "release_risk": "budget_ledger_invalid"}
    assert ledger.retry_pending_stage_settlements(metadata) == unreadable
    assert ledger.retry_pending_stage_settlements(metadata) == unreadable

    spend = metadata["budget_spend"]
    assert metadata["pending_settlements"]["summary"]["settlement_attempts"] == 2
    assert metadata["pending_settlements"]["release_risk"] == "lost"
    assert spend["budget_stop_reasons"] == ["budget_settlement_failed"]
    assert (spend["tokens"], spend["reserved_tokens"]) == (0, 200)  # still held back, never guessed


def test_a_receipt_of_a_stage_that_was_already_charged_is_not_charged_again():
    metadata = _pipeline(summary=60)
    ledger.reconcile_pipeline_budget(metadata, reason="pipeline_reaped")  # charged with what it had reserved

    assert ledger.retry_pending_stage_settlements(metadata) == {"summary": "budget_reservation_missing"}
    assert (metadata["pending_settlements"], metadata["budget_spend"]["tokens"]) == ({}, 100)
    assert ledger.retry_pending_stage_settlements({}) == {}


@pytest.mark.parametrize("without_own_ledger", [{"budget_authority": "investigator_ledger"}, {"run_budget": None}])
def test_a_pipeline_without_its_own_ledger_is_left_alone(without_own_ledger):
    metadata = {**_pipeline(summary=60), **without_own_ledger}
    used = {"actual_llm_calls": 1, "actual_tokens": 60, "actual_cost_usd": 0.05}
    assert ledger.settle_stage_in_metadata(metadata, reservation_id="summary", **used) is None
    assert (metadata["budget_spend"]["tokens"], list(metadata["budget_spend"]["reservations"])) == (0, ["summary"])


# ── what leaves for the model ────────────────────────────────────────────────


def test_every_shape_of_prompt_is_redacted_and_counted():
    stats, mail = {"redacted_strings": 0}, "ask ada.tester@example.com"
    prompt = [("human", mail), StringPromptValue(text=mail), HumanMessage(content=[{"type": "text", "text": mail}]), 7]

    pair, text, message, number = sanitize_invocation(prompt, stats=stats)

    assert pair == ("human", "ask [REDACTED_EMAIL]")  # still a (role, text) pair
    assert text.to_string() == "ask [REDACTED_EMAIL]"
    assert message.content == [{"type": "text", "text": "ask [REDACTED_EMAIL]"}]
    assert (number, stats) == (7, {"redacted_strings": 3})


class _Unreadable:
    """A prompt object of a kind the sanitizer cannot look into."""

    def to_string(self):
        return "ask ada.tester@example.com"


class _Uncopyable(_Unreadable):
    messages = ("ask ada.tester@example.com",)

    def model_copy(self, *, update):
        raise TypeError("frozen")


@pytest.mark.parametrize(("prompt", "reason"), [
    (_Unreadable(), "llm_prompt_sanitization_unsupported"), (_Uncopyable(), "llm_prompt_sanitization_failed"),
])
def test_a_prompt_that_cannot_be_redacted_never_reaches_the_model(prompt, reason):
    sent = []
    model = BudgetedLLM(SimpleNamespace(invoke=lambda *args, **_kw: sent.append(args)))
    with pytest.raises(LLMPolicyViolation, match=reason):
        model.invoke(prompt)
    assert sent == []
