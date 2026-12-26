"""A replaceable, tool-free writer for accepted pull request cases.

The author receives only scrubbed case details and selected source excerpts.
The coordinator owns database access, Git reads and all decisions on results.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from dataclasses import dataclass, field, replace
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from app.services import generated_test_files as files, llm_pricing, pr_draft_model
from app.services.case_generation import LONG, UNAVAILABLE, UNPRICED
from app.services.inline_input_vocab import UNTRUSTED_CLOSE, UNTRUSTED_OPEN
from app.services.prompt_registry import get_prompt_text
from app.services.untrusted_input import neutralise, scrub

PROMPT = "pr_pytest_author"
MAX_CASES = 4
MAX_INPUT = 32_768
MAX_OUTPUT = 65_536
TIME_LIMIT = 120
MAX_USD = 0.50
Failure = Literal["discovery", "stability", "mutation", "added_value", "no_assertion"]


class InvalidProposal(ValueError):
    """No part of the reply may be returned in an exception."""


@dataclass(frozen=True, slots=True)
class AcceptedCase:
    id: UUID
    version: int
    description: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class AuthorInput:
    project: UUID
    snapshot: UUID
    head: str
    base: str
    cases: tuple[AcceptedCase, ...]
    changes: tuple[tuple[str, str], ...] = field(repr=False)
    examples: tuple[tuple[str, str], ...] = field(repr=False)
    reason: Failure | None = None
    previous: str = field(default="", repr=False)
    correction_target: str = field(default="", repr=False)


class SourceFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    case: str = Field(pattern=r"^C[1-4]$")
    path: str = Field(max_length=512, repr=False)
    content: str = Field(max_length=MAX_OUTPUT, repr=False)


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    files: list[SourceFile] = Field(max_length=MAX_CASES, repr=False)
    notes: str = Field(max_length=512, repr=False)


class TestAuthor(Protocol):
    async def write(self, request: AuthorInput) -> Proposal: ...


def _clean(value: str) -> str:
    return neutralise(scrub(value))


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise InvalidProposal
    return obj


def _layout(request: AuthorInput) -> set[str]:
    if request.correction_target:
        return {request.correction_target.rsplit("/", 1)[0]}
    return {"tests"} | {
        path.rsplit("/", 1)[0]
        for path, _ in request.examples
        if re.fullmatch(
            r"tests/(?:[A-Za-z0-9_][A-Za-z0-9_-]{0,80}/)*(?:test_\w+|conftest)\.py",
            path,
        )
    }


def validate(proposal: Proposal, request: AuthorInput) -> None:
    """Also applies to replacement authors. Never import or run model output."""
    try:
        rows = proposal.files
        if (
            (not rows and not proposal.notes.strip())
            or _clean(proposal.notes) != proposal.notes
            or len({item.case for item in rows}) != len(rows)
            or len({item.path.casefold() for item in rows}) != len(rows)
        ):
            raise InvalidProposal
        existing = {
            path.casefold() for path, _ in (*request.changes, *request.examples)
        }
        for item in rows:
            if (
                int(item.case[1:]) > len(request.cases)
                or (
                    request.correction_target and item.path != request.correction_target
                )
                or item.path.casefold() in existing
                or item.path.rsplit("/", 1)[0] not in _layout(request)
                or scrub(item.content) != item.content
                or UNTRUSTED_CLOSE in item.content
                or UNTRUSTED_OPEN in item.content
            ):
                raise InvalidProposal
            files.validate_source(item.path, item.content)
        return
    except ValueError:
        pass
    raise InvalidProposal("The test author returned an unsupported proposal.")


def parse(raw: str, request: AuthorInput) -> Proposal:
    try:
        if (
            type(raw) is not str
            or len(raw) > MAX_OUTPUT
            or len(raw.encode()) > MAX_OUTPUT
        ):
            raise InvalidProposal
        answer = Proposal.model_validate(json.loads(raw, object_pairs_hook=_unique))
        validate(answer, request)
        return answer
    except ValueError, OverflowError, RecursionError:
        pass
    raise InvalidProposal("The test author returned an invalid response.")


def sanitized(request: AuthorInput) -> AuthorInput:
    if not 1 <= len(request.cases) <= MAX_CASES or len(
        {c.id for c in request.cases}
    ) != len(request.cases):
        raise ValueError("Select one to four distinct accepted cases.")
    if not request.changes:
        raise ValueError("No Python changes are available.")

    if request.reason not in {
        None,
        "discovery",
        "stability",
        "mutation",
        "added_value",
        "no_assertion",
    }:
        raise ValueError("Unknown check.")
    if request.correction_target or request.previous or request.reason:
        if not request.reason or not request.previous or len(request.cases) != 1:
            raise ValueError("A correction must identify one failed proposal.")
        files.validate_source(request.correction_target, request.previous)
    pairs = request.changes + request.examples
    size = len(request.previous.encode()) + sum(
        len(c.description.encode()) for c in request.cases
    )
    if (
        len(pairs) > 16
        or size + sum(len(path.encode()) + len(text.encode()) for path, text in pairs)
        > MAX_INPUT
    ):
        raise pr_draft_model.ModelRefused(LONG)

    def clean_pairs(inputs: tuple[tuple[str, str], ...]) -> tuple[tuple[str, str], ...]:
        return tuple((_clean(path), _clean(text)) for path, text in inputs)

    return replace(
        request,
        cases=tuple(
            replace(c, description=_clean(c.description)) for c in request.cases
        ),
        previous=_clean(request.previous),
        changes=clean_pairs(request.changes),
        examples=clean_pairs(request.examples),
    )


def payload(request: AuthorInput) -> str:
    request = sanitized(request)

    def pieces(inputs: tuple[tuple[str, str], ...]) -> list[dict[str, str]]:
        return [{"path": path, "text": text} for path, text in inputs]

    data = {
        "cases": {
            f"C{index}": case.description for index, case in enumerate(request.cases, 1)
        },
        "changes": pieces(request.changes),
        "test_directories": sorted(_layout(request)),
        "test_examples": pieces(request.examples),
        "failed_check": request.reason,
        "previous_file": request.previous,
        "correction_target": request.correction_target,
    }
    text = json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return UNTRUSTED_OPEN + "\n" + text + "\n" + UNTRUSTED_CLOSE


def _limit(model: pr_draft_model.DraftModel, size: int) -> None:
    endpoint = model.endpoint
    if size > MAX_INPUT or not 1 <= endpoint.max_tokens <= 8192:
        raise pr_draft_model.ModelRefused(LONG)
    if endpoint.provider in llm_pricing.SELF_HOSTED_PROVIDERS:
        return
    price = llm_pricing.generation_price(endpoint.provider, endpoint.model)
    if price is None:
        raise pr_draft_model.ModelRefused(UNPRICED)
    # A conservative token per byte plus message framing and the most
    # expensive input tariff. The budget wrapper also reserves project spend.
    rates = (price.input_per_mtok, price.cached_read_rate(), price.cache_write_rate())
    if not all(
        math.isfinite(rate) and rate > 0 for rate in (*rates, price.output_per_mtok)
    ):
        raise pr_draft_model.ModelRefused(UNPRICED)
    worst = (
        (size + 512) * max(rates) + endpoint.max_tokens * price.output_per_mtok
    ) / 1_000_000
    if not math.isfinite(worst) or worst > MAX_USD:
        raise pr_draft_model.ModelRefused("Test author budget exceeded.")


class PytestAuthor:
    """One bounded request per instance. No tools, Git client or model fallback."""

    def __init__(self, model: pr_draft_model.DraftModel):
        self.model = model
        self.used = False

    async def write(self, request: AuthorInput) -> Proposal:
        if self.used or request.project != self.model.project_id:
            raise pr_draft_model.ModelRefused(UNAVAILABLE)
        self.used = True
        async with asyncio.timeout(TIME_LIMIT):
            system = get_prompt_text(PROMPT)
            user = payload(request)
            if await pr_draft_model.configured_endpoint() != self.model.endpoint:
                raise pr_draft_model.ModelRefused(UNAVAILABLE)
            _limit(self.model, len(system.encode()) + len(user.encode()))
            raw = await self.model(system, user)
            return parse(raw, request)
