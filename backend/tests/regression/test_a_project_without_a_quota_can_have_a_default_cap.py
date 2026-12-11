"""A project nobody configured can still run under an LLM hard cap.

The cost budget is per project and starts empty: a new project spent without
a ceiling until someone opened its budget page. ``LLM_DEFAULT_HARD_CAP_USD``
(opt-in) is the monthly cap such a project runs under.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.models.postgres import ProjectLlmQuota, QuotaCapAction
from app.services import llm_cost_budget as budget
from app.services import llm_cost_reservation as reservation

PROJECT = uuid.uuid4()


class _Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False


@pytest.fixture
def world(monkeypatch):
    state = SimpleNamespace(stored=None, spent=0.0)

    async def load_quota(_db, _project):
        return state.stored

    async def load_usage(_db, _project, _period_start):
        return SimpleNamespace(
            total_cost_usd=state.spent, total_input_tokens=0, total_output_tokens=0, total_llm_calls=0, cap_hits=0,
        )

    monkeypatch.setattr(budget, "_load_quota", load_quota)
    monkeypatch.setattr(budget, "_load_usage_row", load_usage)
    monkeypatch.setattr(budget, "_feature_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(budget, "_increment_cap_hit", AsyncMock())
    monkeypatch.setattr(budget, "AsyncSessionLocal", _Session)
    monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", _Session)
    monkeypatch.setattr("app.services.feature_flags.is_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr("app.services.webhook_service.emit_event", AsyncMock())
    monkeypatch.setattr(settings, "LLM_DEFAULT_HARD_CAP_USD", 25.0)
    return state


def test_there_is_no_default_cap_unless_one_is_set():
    assert type(settings).model_fields["LLM_DEFAULT_HARD_CAP_USD"].default == 0.0


async def test_without_the_setting_an_unconfigured_project_has_no_quota(world, monkeypatch):
    monkeypatch.setattr(settings, "LLM_DEFAULT_HARD_CAP_USD", 0.0)
    assert await budget.effective_quota(None, PROJECT) is None
    assert (await budget.get_current_usage(None, PROJECT))["status"] == "UNLIMITED"
    world.spent = 1000.0
    assert (await budget.check_and_apply_cap(PROJECT)).is_capped() is False


async def test_an_unconfigured_project_runs_under_the_default_cap(world):
    quota = await budget.effective_quota(None, PROJECT)
    assert (quota.project_id, quota.enabled, quota.hard_cap_usd) == (PROJECT, True, 25.0)
    assert quota.at_cap_action == QuotaCapAction.AUTO_DOWNGRADE_TO_ML.value

    world.spent = 10.0
    usage = await budget.get_current_usage(None, PROJECT)
    assert (usage["hard_cap_usd"], usage["status"], usage["utilization_pct"]) == (25.0, "OK", 40.0)
    assert (await budget.check_and_apply_cap(PROJECT)).is_capped() is False

    world.spent = 25.0
    assert (await budget.get_current_usage(None, PROJECT))["status"] == "CAPPED"
    decision = await budget.check_and_apply_cap(PROJECT)
    assert decision.block is True and decision.action == QuotaCapAction.HARD_BLOCK.value


async def test_the_reservation_sees_the_default_cap_too(world):
    world.spent = 3.0
    context = await reservation._cap_context(PROJECT)
    assert context is not None and context[0] == 25.0


async def test_a_quota_saved_for_the_project_replaces_the_default(world):
    world.stored = ProjectLlmQuota(project_id=PROJECT, enabled=True, hard_cap_usd=500.0, included_usd=0.0,
                                   overage_rate_usd=1.0, soft_warn_threshold_pct=100,
                                   at_cap_action=QuotaCapAction.SOFT_WARN.value)
    assert (await budget.effective_quota(None, PROJECT)).hard_cap_usd == 500.0

    # Someone who turned the cap off for a project keeps it off.
    world.stored = ProjectLlmQuota(project_id=PROJECT, enabled=False, hard_cap_usd=0.0, included_usd=0.0,
                                   overage_rate_usd=1.0, soft_warn_threshold_pct=100,
                                   at_cap_action=QuotaCapAction.SOFT_WARN.value)
    world.spent = 1000.0
    assert (await budget.get_current_usage(None, PROJECT))["status"] == "UNLIMITED"
    assert (await budget.check_and_apply_cap(PROJECT)).is_capped() is False
