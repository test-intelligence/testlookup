"""Generation must decide before invoking the model. Metering can still estimate."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.services import case_generation as cases
from app.services import llm_pricing as pricing
from app.services import rag_generation_service as rag
from app.services import test_case_ai_agent as ai
from app.services.llm_factory import BudgetedLLM


@pytest.fixture(autouse=True)
def no_site_rates(monkeypatch):
    monkeypatch.setattr(pricing, "_overrides", lambda: [])


@pytest.mark.parametrize(
    "provider,model",
    [
        ("openrouter", "vendor/unlisted"),
        ("openrouter", "other/mistral-nemo"),
        ("openrouter", "mistralai/mistral-nemo-preview"),
        ("openai", "gpt-4o-unlisted"),
        ("openai", "other-model"),
        ("gemini", "unlisted-pro"),
    ],
)
@pytest.mark.parametrize("extract", [True, False])
async def test_unknown_model_never_invoked(monkeypatch, provider, model, extract):
    llm = BudgetedLLM(SimpleNamespace(), provider=provider, model=model)
    call = AsyncMock(return_value=SimpleNamespace(content="{}"))
    monkeypatch.setattr(llm, "ainvoke", call)
    monkeypatch.setattr(ai, "get_llm", AsyncMock(return_value=llm))
    with pytest.raises(cases.AICasesNotBuilt, match="price"):
        await ai.run_tool_for_project(
            ai.generate_test_cases_tool,
            {"requirements": "Limit", "extract": extract},
            uuid4(),
        )
    call.assert_not_awaited()


@pytest.mark.parametrize(
    "provider,model",
    [
        ("ollama", "any"),
        ("openai", "gpt-4o-mini"),
        ("openrouter", "mistralai/mistral-nemo"),
        ("openrouter", "anthropic/claude-haiku-5.5"),
    ],
)
async def test_known_and_local_models_can_generate(monkeypatch, provider, model):
    llm = BudgetedLLM(SimpleNamespace(), provider=provider, model=model)
    call = AsyncMock(return_value=SimpleNamespace(content='{"test_cases":[]}'))
    monkeypatch.setattr(llm, "ainvoke", call)
    monkeypatch.setattr(ai, "get_llm", AsyncMock(return_value=llm))
    assert await ai.ai_generate_test_cases("Limit", project_id=uuid4()) == {
        "test_cases": []
    }
    call.assert_awaited_once()


async def test_document_drafts_do_not_pay_a_fallback_rate(monkeypatch):
    llm = BudgetedLLM(SimpleNamespace(), provider="openrouter", model="vendor/unknown")
    assert pricing.resolve_price("openrouter", "vendor/unknown") is not None
    call = AsyncMock(
        return_value=SimpleNamespace(content='{"test_cases":[{"title":"Oops"}]}')
    )
    monkeypatch.setattr(llm, "ainvoke", call)
    monkeypatch.setattr(ai, "get_llm", AsyncMock(return_value=llm))
    monkeypatch.setattr(
        "app.services.llm_factory.live_llm_timeout_seconds", AsyncMock(return_value=30)
    )
    with pytest.raises(rag.RagGenerationUnavailable):
        await rag._call_llm_generate("requirements", None, project_id=uuid4())
    call.assert_not_awaited()


@pytest.mark.parametrize(
    "pattern,rate,ok",
    [
        (r"^vendor/model-1\.2$", 1, True),
        (r"^vendor/model\-1\.2$", 1, True),
        (".*", 1, False),
        ("^vendor/model-1.2$", 1, False),
        (r"^vendor/model-1\.2$", 0, False),
        (r"^vendor/model-1\.2$", -1, False),
        (r"^vendor/model-1\.2$", float("nan"), False),
        (r"^vendor/model-1\.2$", float("inf"), False),
    ],
)
def test_exact_finite_positive_override(monkeypatch, pattern, rate, ok):
    price = pricing.ModelPrice(rate, 2)
    monkeypatch.setattr(pricing, "_overrides", lambda: [("openrouter", pattern, price)])
    assert pricing.generation_price("openrouter", "vendor/model-1.2") is (
        price if ok else None
    )


def test_first_matching_rule_is_also_used_for_admission(monkeypatch):
    rules = [
        ("openai", ".*", pricing.ModelPrice(1, 2)),
        ("openai", "^gpt-4o$", pricing.ModelPrice(3, 4)),
    ]
    monkeypatch.setattr(pricing, "_overrides", lambda: rules)
    assert pricing.resolve_price("openai", "gpt-4o") is rules[0][2]
    assert pricing.generation_price("openai", "gpt-4o") is None


@pytest.mark.parametrize("field", ["cached_input_per_mtok", "cache_write_per_mtok"])
@pytest.mark.parametrize("rate", [0, -1, float("nan"), float("inf"), float("-inf")])
async def test_invalid_cache_rate_stops_generation_before_dispatch(
    monkeypatch, field, rate
):
    price = pricing.ModelPrice(1, 2, **{field: rate})
    monkeypatch.setattr(pricing, "_overrides", lambda: [("openai", "^gpt-4o$", price)])
    llm = BudgetedLLM(SimpleNamespace(), provider="openai", model="gpt-4o")
    call = AsyncMock(return_value=SimpleNamespace(content="{}"))
    monkeypatch.setattr(llm, "ainvoke", call)
    monkeypatch.setattr(ai, "get_llm", AsyncMock(return_value=llm))
    with pytest.raises(cases.AICasesNotBuilt, match="price"):
        await ai.ai_generate_test_cases("Limit", project_id=uuid4())
    call.assert_not_awaited()
    assert pricing.generation_price("openai", "gpt-4o", require_override=True) is None


@pytest.mark.parametrize(
    "read,write", [(None, None), (0.01, None), (None, 1.2), (0.01, 1.2)]
)
def test_positive_or_omitted_cache_rates_are_accepted(monkeypatch, read, write):
    price = pricing.ModelPrice(1, 2, read, write)
    monkeypatch.setattr(pricing, "_overrides", lambda: [("openai", "^gpt-4o$", price)])
    assert pricing.generation_price("openai", "gpt-4o", require_override=True) is price
