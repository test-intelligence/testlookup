"""Bounded, add-only model contracts for manual review of description drafts."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Literal
from uuid import UUID

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from app.core.config import settings
from app.services import case_generation as cases
from app.services.llm_cost_reservation import cost_budget_scope
from app.services.llm_factory import get_llm, llm_call_timeout
from app.services.llm_pricing import SELF_HOSTED_PROVIDERS, generation_price
from app.services.prompt_registry import get_prompt_text
from app.services.rag_redaction_service import redact_prompt

CHALLENGE = "test_case_challenge"
SETTLE = "test_case_settle"
MAX_GAPS = 8


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Gap(Contract):
    title: str = Field(min_length=3, max_length=500)
    category: Literal["negative", "boundary", "authz", "state", "data"]
    severity: Literal["high", "med", "low"]
    rationale: str = Field(min_length=1, max_length=600)

    @field_validator("severity", mode="before")
    @classmethod
    def canonical_severity(cls, value: Any) -> Any:
        return "med" if value == "medium" else value


class Challenge(Contract):
    gaps: list[Gap] = Field(max_length=MAX_GAPS)
    verdict: Literal["gaps_found", "plan_is_sound"]
    scenarios_reviewed: int


class Step(Contract):
    step_number: int = Field(ge=1)
    action: str = Field(min_length=1)
    expected_result: str = Field(min_length=1)


class Decision(Contract):
    gap_id: str
    reason: str = Field(min_length=1, max_length=600)
    case: dict | None
    question: str | None = Field(default=None, min_length=1, max_length=400)

    @model_validator(mode="before")
    @classmethod
    def empty_rejection_question(cls, value: Any) -> Any:
        if (
            isinstance(value, dict)
            and "case" in value
            and value["case"] is None
            and value.get("question") == ""
        ):
            return {**value, "question": None}
        return value


class Settlement(Contract):
    decisions: list[Decision] = Field(min_length=1, max_length=MAX_GAPS)


def _redacted(value: Any) -> Any:
    # Redact individual values before encoding. Redacting a serialized JSON
    # object can remove a closing quote or obscure the rest of an entire case.
    if isinstance(value, dict):
        return {k: _redacted(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redacted(v) for v in value]
    return redact_prompt(value)[0] if isinstance(value, str) else value


def proposals(raw: dict, draft_count: int) -> list[dict]:
    try:
        result = Challenge.model_validate(_redacted(raw))
    except ValidationError:
        raise cases.AICasesNotBuilt(cases.INVALID) from None
    if result.scenarios_reviewed != draft_count or bool(result.gaps) != (
        result.verdict == "gaps_found"
    ):
        raise cases.AICasesNotBuilt(cases.INVALID)
    return [
        dict(gap_id=f"G{i}", **item.model_dump())
        for i, item in enumerate(result.gaps, 1)
    ]


def additions(raw: dict, gaps: list[dict], confirmed: dict, project_id: UUID) -> dict:
    """Every proposal must be accounted for. Never accept edits or unknown links."""
    try:
        result = Settlement.model_validate(_redacted(raw))
    except ValidationError:
        raise cases.AICasesNotBuilt(cases.INVALID) from None
    titles = {gap["gap_id"]: gap["title"] for gap in gaps}
    if len(result.decisions) != len(gaps) or {
        row.gap_id for row in result.decisions
    } != set(titles):
        raise cases.AICasesNotBuilt(cases.INVALID)

    new, rejected, questions = [], [], []
    for row in result.decisions:
        if row.case is None:
            rejected.append({"title": titles[row.gap_id], "reason": row.reason})
            if row.question:
                questions.append(row.question)
            continue
        if row.question or row.case.keys() - cases.FIELDS - {
            "title",
            "verification",
            "requirement_refs",
        }:
            raise cases.AICasesNotBuilt(cases.INVALID)
        try:
            steps = [Step.model_validate(s) for s in row.case.get("steps") or []]
        except TypeError, ValidationError:
            raise cases.AICasesNotBuilt(cases.INVALID) from None
        if (
            not steps
            or len(steps) > 50
            or any(step.step_number != i for i, step in enumerate(steps, 1))
        ):
            raise cases.AICasesNotBuilt(cases.INVALID)
        if "estimated_duration_minutes" in row.case:
            minutes = row.case["estimated_duration_minutes"]
            # Both the draft and its immutable snapshot use PostgreSQL INTEGER.
            if type(minutes) is not int or not 1 <= minutes <= 2_147_483_647:
                raise cases.AICasesNotBuilt(cases.INVALID)
        if any(
            key in row.case and not isinstance(row.case[key], str)
            for key in ("priority", "severity", "test_type")
        ):
            raise cases.AICasesNotBuilt(cases.INVALID)
        (item,) = cases.prepare({"test_cases": [row.case]}, project_id, confirmed)
        if (
            not item["requirement_refs"]
            or item["requirement_refs"] != row.case["requirement_refs"]
        ):
            raise cases.AICasesNotBuilt(cases.INVALID)
        new.append(dict(item, review_reason=row.reason))
    return {"test_cases": new, "rejected": rejected, "open_questions": questions}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("ambiguous JSON")
    return data


def _input_size(chat: list[SystemMessage | HumanMessage]) -> int:
    return sum(len(str(message.content).encode()) for message in chat) + 128


def messages(prompt_id: str, payload: dict) -> list[SystemMessage | HumanMessage]:
    """Build the same redacted, byte-bounded messages for generation and evaluation."""
    system = get_prompt_text(prompt_id)
    human = json.dumps(_redacted(payload), ensure_ascii=False, separators=(",", ":"))
    chat: list[SystemMessage | HumanMessage] = [
        SystemMessage(content=system),
        HumanMessage(content=human),
    ]
    if _input_size(chat) > 64_000:
        raise cases.AICasesNotBuilt(cases.LONG)
    return chat


def _response_text(response: Any) -> str:
    # A proposed tool invocation is never a completed review, even if another
    # block contains JSON that looks like a clean verdict.
    extra = getattr(response, "additional_kwargs", None)
    if (
        getattr(response, "tool_calls", None)
        or getattr(response, "invalid_tool_calls", None)
        or (
            isinstance(extra, dict)
            and (extra.get("tool_calls") or extra.get("function_call"))
        )
    ):
        raise cases.AICasesNotBuilt(cases.INVALID)
    content = getattr(response, "content", None)
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                block = block.get("text")
            if not isinstance(block, str):
                raise cases.AICasesNotBuilt(cases.INVALID)
            parts.append(block)
        content = "".join(parts)
    if not isinstance(content, str) or len(content.encode()) > 64_000:
        raise cases.AICasesNotBuilt(cases.INVALID)
    return content


async def ask(project_id: UUID, prompt_id: str, payload: dict) -> dict:
    chat = messages(prompt_id, payload)
    try:
        with cost_budget_scope(project_id):
            llm: Any = await get_llm()
            if (
                llm._provider not in SELF_HOSTED_PROVIDERS
                and generation_price(llm._provider, llm._model) is None
            ):
                raise cases.AICasesNotBuilt(cases.UNPRICED)
            if llm._provider == "ollama":
                window = getattr(llm._inner, "num_ctx", None) or settings.OLLAMA_NUM_CTX
                output = (
                    getattr(llm._inner, "num_predict", None) or settings.LLM_MAX_TOKENS
                )
                if output <= 0 or _input_size(chat) > window - output:
                    raise cases.AICasesNotBuilt(cases.LONG)
            async with asyncio.timeout(llm_call_timeout(llm, cap=115)):
                response = await llm.ainvoke(chat)
    except cases.AICasesNotBuilt:
        raise
    except TimeoutError:
        raise cases.AICasesNotBuilt(cases.TIMEOUT) from None
    except Exception:
        raise cases.AICasesNotBuilt(cases.UNAVAILABLE) from None
    try:
        data = json.loads(_response_text(response), object_pairs_hook=_unique_object)
        if not isinstance(data, dict):
            raise cases.AICasesNotBuilt(cases.INVALID)
        return data
    except ValueError, RecursionError:
        raise cases.AICasesNotBuilt(cases.INVALID) from None
