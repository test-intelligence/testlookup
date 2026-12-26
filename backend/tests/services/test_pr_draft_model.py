"""Provider admission, capacity, usage reporting and task wiring."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.services import pr_draft_model as model

pytestmark = pytest.mark.asyncio


@pytest.fixture
def configured(monkeypatch):
    data = {
        "provider": "openai",
        "model": "gpt-4o-mini",
        "openai_api_key": "fake",
        "temperature": 0.0,
        "max_tokens": 512,
    }
    monkeypatch.setattr(model.settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(model.settings, "LLM_PRICE_OVERRIDES", "")
    monkeypatch.setattr(
        model.ai_config_resolver,
        "get_effective_ai_config",
        AsyncMock(return_value=data),
    )
    monkeypatch.setattr(model.llm_factory, "get_llm", AsyncMock())
    model.llm_pricing.reset_price_cache()
    yield data
    model.llm_pricing.reset_price_cache()


def wrap(config):
    inner = SimpleNamespace(num_ctx=16384, num_predict=2048)
    client = model.llm_factory.BudgetedLLM(
        inner, provider=config["provider"], model=config["model"]
    )
    client.ainvoke = AsyncMock()
    model.llm_factory.get_llm.return_value = client
    return client


@pytest.mark.parametrize(
    "changes",
    [
        {"model": "gpt-6.3-astra"},
        {"openai_api_key": None},
        {"offline_mode": True},
        {"provider": "unconfigured"},
        {"model": "gpt-4o-mini\nextra"},
    ],
)
async def test_paid_admission_precedes_client_creation(configured, changes):
    configured.update(changes)
    with pytest.raises(model.ModelRefused):
        await model.DraftModel.for_project(uuid4())
    model.ai_config_resolver.get_effective_ai_config.assert_awaited_once_with(
        fresh=True, fail_closed=True
    )
    model.llm_factory.get_llm.assert_not_awaited()


async def test_factory_and_invocation_charge_the_same_project(configured):
    client = wrap(configured)
    seen = []
    project = uuid4()

    async def factory(**kwargs):
        seen.append(model.budget.current_cost_scope())
        return client

    async def invoke(messages):
        seen.append(model.budget.current_cost_scope())
        return SimpleNamespace(
            content="ok", usage_metadata={"input_tokens": 4, "output_tokens": 1}
        )

    model.llm_factory.get_llm.side_effect = factory
    client.ainvoke.side_effect = invoke
    with model.budget.cost_budget_scope("outer"):
        draft = await model.DraftModel.for_project(project)
        assert model.budget.current_cost_scope() == "outer"
        assert await draft("system", "data") == "ok"
        assert model.budget.current_cost_scope() == "outer"
    assert seen == [str(project), str(project)]


async def test_verified_rate_required_on_every_attempt(configured, monkeypatch):
    configured["model"] = "test-version"
    rate = dict(input_per_mtok=1, output_per_mtok=2)
    monkeypatch.setattr(
        model.settings,
        "LLM_PRICE_OVERRIDES",
        json.dumps({"openai:^test-version$": rate}),
    )
    model.llm_pricing.reset_price_cache()
    client = wrap(configured)
    project = uuid4()
    app = await model.DraftModel.for_project(project)
    assert "fake" not in repr(app)
    client.ainvoke.return_value = SimpleNamespace(
        content=[{"type": "text", "text": "ok"}],
        usage_metadata={"input_tokens": 10, "output_tokens": 2},
    )
    assert await app("system", "data") == "ok"
    assert app.tokens == 12 and not app.estimated
    assert app.cost_usd == pytest.approx(14 / 1_000_000)
    monkeypatch.setattr(
        model.settings, "LLM_PRICE_OVERRIDES", json.dumps({"openai:.*": rate})
    )
    model.llm_pricing.reset_price_cache()
    with pytest.raises(model.ModelRefused, match="price"):
        await app("system", "data")
    client.ainvoke.assert_awaited_once()


async def test_environment_ceiling_blocks_paid_endpoint_even_with_private_git(
    monkeypatch, configured
):
    monkeypatch.setattr(model.settings, "AI_OFFLINE_MODE", True)
    monkeypatch.setattr(
        model.settings,
        "INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_GITHUB",
        "https://git.corp.example",
    )
    configured["offline_mode"] = False
    with pytest.raises(model.ModelRefused):
        await model.DraftModel.for_project(uuid4())
    model.llm_factory.get_llm.assert_not_called()


async def test_local_context_capacity_and_offline_pin(configured, monkeypatch):
    configured.update(provider="ollama", model="local")
    client = wrap(configured)
    app = await model.DraftModel.for_project(uuid4())
    assert 128 < app.context_budget() < 16384 - 2048
    with pytest.raises(model.ModelRefused, match="long"):
        await app("!", "é" * 8192)
    for unbounded in (-1, 0):
        client._inner.num_predict = unbounded
        with pytest.raises(model.ModelRefused, match="long"):
            app.context_budget()
    monkeypatch.setattr(model.settings, "AI_OFFLINE_MODE", True)
    with pytest.raises(model.ModelRefused, match="unavailable"):
        await app("system", "data")
    client.ainvoke.assert_not_awaited()


async def test_never_substitute_a_different_client(configured):
    client = wrap(configured)
    client._model = "gpt-4o"
    with pytest.raises(model.ModelRefused):
        await model.DraftModel.for_project(uuid4())
    client.ainvoke.assert_not_awaited()
    model.llm_factory.get_llm.return_value = SimpleNamespace(ainvoke=AsyncMock())
    with pytest.raises(model.ModelRefused):
        await model.DraftModel.for_project(uuid4())


async def test_discard_tool_request_even_with_valid_text(configured):
    client = wrap(configured)
    app = await model.DraftModel.for_project(uuid4())
    client.ainvoke.return_value = SimpleNamespace(
        content="{}", tool_calls=[{"name": "read"}]
    )
    assert await app("system", "data") == ""
    assert app.estimated and app.tokens and app.calls == 1


async def test_beat_fetch_and_generate_use_ai_queue():
    from app.worker.celery_app import celery_app
    from app.worker.queue_inventory import AI_ANALYSIS_QUEUE
    from app.worker.tasks import refresh_github_pull_requests, generate_pr_drafts
    from app.services.pr_draft_queue import LEASE

    for name, task in [
        ("github-pr-refresh", refresh_github_pull_requests),
        ("generate-pr-drafts", generate_pr_drafts),
    ]:
        entry = celery_app.conf.beat_schedule[name]
        assert entry["task"] == task.name
        assert entry["options"]["queue"] == task.queue == AI_ANALYSIS_QUEUE
        assert entry["options"]["expires"] <= entry["schedule"]
        assert celery_app.conf.task_routes[task.name]["queue"] == AI_ANALYSIS_QUEUE
    assert (
        generate_pr_drafts.soft_time_limit
        < generate_pr_drafts.time_limit
        < LEASE.total_seconds()
    )
