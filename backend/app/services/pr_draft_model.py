"""One tool-free, metered model for a project draft job."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from uuid import UUID

from langchain_core.messages import HumanMessage, SystemMessage

from app.core.config import settings
from app.services import (
    ai_config_resolver,
    change_request_settings,
    llm_factory,
    llm_pricing,
)
from app.services import llm_cost_reservation as budget
from app.services.agent_config_resolver import ResolvedEndpoint
from app.services.case_generation import LONG, UNAVAILABLE, UNPRICED
from app.services.pr_draft_generation import PROMPT
from app.services.prompt_registry import get_prompt_text
from app.services.untrusted_input import scrub

_MAX_INPUT_BYTES = 32_768
_FRAMING = 128
_RETRY_PREFIX = 192


class ModelRefused(RuntimeError):
    """A fixed message safe to show in the PR list."""


def _admit(provider: str, model: str) -> None:
    if (
        provider not in llm_pricing.SELF_HOSTED_PROVIDERS
        and llm_pricing.generation_price(provider, model) is None
    ):
        raise ModelRefused(UNPRICED)


async def configured_endpoint() -> ResolvedEndpoint:
    """Read fresh settings without retaining any API key in job state."""
    config = await ai_config_resolver.get_effective_ai_config(
        fresh=True, fail_closed=True
    )
    provider = str(config.get("provider") or "").strip().lower()
    model = str(config.get("model") or "").strip()
    if (
        (
            (settings.AI_OFFLINE_MODE or config.get("offline_mode"))
            and provider not in llm_pricing.SELF_HOSTED_PROVIDERS
        )
        or not model
        or not model.isprintable()
        or len(model) > 200
        or scrub(model) != model
    ):
        raise ModelRefused(UNAVAILABLE)
    _admit(provider, model)
    if change_request_settings.model_blockers(config):
        raise ModelRefused(UNAVAILABLE)
    return ResolvedEndpoint(
        provider=provider,
        model=model,
        base_url=config.get("base_url"),
        max_tokens=config["max_tokens"],
        temperature=config["temperature"],
        source="ai_config",
    )


@dataclass
class DraftModel:
    project_id: UUID
    endpoint: ResolvedEndpoint = field(repr=False)
    client: llm_factory.BudgetedLLM = field(repr=False)
    offline: bool = field(default_factory=lambda: settings.AI_OFFLINE_MODE, kw_only=True)
    tokens: int = 0
    cost_usd: float = 0.0
    estimated: bool = False
    calls: int = 0
    uncertain_usage: bool = False

    @classmethod
    async def for_project(cls, project_id: UUID) -> DraftModel:
        offline = settings.AI_OFFLINE_MODE
        endpoint = await configured_endpoint()
        with budget.cost_budget_scope(project_id):
            client = await llm_factory.get_llm(endpoint=endpoint)
        if not isinstance(client, llm_factory.BudgetedLLM):
            raise ModelRefused(UNAVAILABLE)
        instance = cls(project_id, endpoint, client, offline=offline)
        instance._check()
        return instance

    def _check(self) -> None:
        if (
            self.client._provider != self.endpoint.provider
            or self.client._model != self.endpoint.model
            or self.offline != settings.AI_OFFLINE_MODE
            or (
                self.offline
                and self.endpoint.provider not in llm_pricing.SELF_HOSTED_PROVIDERS
            )
        ):
            raise ModelRefused(UNAVAILABLE)
        _admit(self.endpoint.provider, self.endpoint.model)

    def _input_capacity(self) -> int:
        capacity = _MAX_INPUT_BYTES
        if self.endpoint.provider == "ollama":
            inner = self.client._inner
            window = getattr(inner, "num_ctx", None) or settings.OLLAMA_NUM_CTX
            output = getattr(inner, "num_predict", None)
            if output is None:
                output = self.endpoint.max_tokens
            if output <= 0:
                raise ModelRefused(LONG)
            capacity = min(capacity, window - output - _FRAMING)
        return capacity

    def context_budget(self) -> int:
        remaining = (
            self._input_capacity()
            - len(get_prompt_text(PROMPT).encode())
            - _RETRY_PREFIX
        )
        if remaining < 128:
            raise ModelRefused(LONG)
        return remaining

    async def __call__(self, system: str, user: str) -> str:
        """Never bind tools or fall back to another provider. Retry belongs to the parser."""
        self._check()
        if len(system.encode()) + len(user.encode()) > self._input_capacity():
            raise ModelRefused(LONG)
        messages = [SystemMessage(content=system), HumanMessage(content=user)]
        try:
            with budget.cost_budget_scope(self.project_id):
                async with asyncio.timeout(
                    llm_factory.llm_call_timeout(self.client, cap=240)
                ):
                    result = await self.client.ainvoke(messages)
        except (Exception, asyncio.CancelledError) as exc:
            # A read timeout may still be billable. Never label it as zero
            # spend. The provider wrapper holds the reservation in that case.
            self.uncertain_usage = not (
                budget.refused_before_send(exc) or budget.failure_proves_no_request(exc)
            )
            raise
        self.uncertain_usage = True
        self.calls += 1
        usage = llm_pricing.extract_token_usage(
            result,
            fallback_prompt=system + user,
            fallback_completion=str(result.content),
        )
        estimate = llm_pricing.estimate_cost(
            self.endpoint.provider,
            self.endpoint.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cached_input_tokens=usage.cached_input_tokens,
            cache_write_tokens=usage.cache_write_tokens,
        )
        self.tokens += usage.total_tokens
        self.cost_usd += estimate.cost_usd
        self.estimated |= usage.source != "reported"
        self.uncertain_usage = False
        if getattr(result, "tool_calls", None) or getattr(
            result, "invalid_tool_calls", None
        ):
            return ""
        content = result.content
        if isinstance(content, str):
            return content
        if isinstance(content, list) and all(
            isinstance(block, dict)
            and block.get("type") == "text"
            and isinstance(block.get("text"), str)
            for block in content
        ):
            return "".join(block["text"] for block in content)
        return ""
