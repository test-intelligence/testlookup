"""A tool-free generation contract. The job supplies a budgeted model call.

No database connections or credentials are passed to the model. Reject a
whole answer before saving any of it, and never echo the model's reply into
a retry, an exception, or a snapshot reason.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.postgres import ChangeRequestSettings, ChangeSnapshot, User
from app.services import change_snapshots, pr_draft_author, pr_draft_material
from app.services.inline_input_vocab import UNTRUSTED_CLOSE, UNTRUSTED_OPEN
from app.services.pr_draft_context import DraftContext
from app.services.prompt_registry import get_prompt_text
from app.services.untrusted_input import scrub

PROMPT = "pr_test_drafts"
MAX_ANSWER_BYTES = 65_536
MAX_EXCERPT = 1000
INVALID = "The model returned invalid pull request drafts twice. Check the model and try again."
CallModel = Callable[[str, str], Awaitable[str]]


class InvalidDraftOutput(ValueError):
    """An unusable reply. A provider or budget failure is never a parse error."""


def _safe_text(value: str) -> str:
    if (
        UNTRUSTED_OPEN in value
        or UNTRUSTED_CLOSE in value
        or any(
            unicodedata.category(c) in {"Cc", "Cf", "Cs"} and c not in "\n\t"
            for c in value
        )
        or scrub(value) != value
    ):
        raise ValueError("Unsafe output text")
    return value


Text = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
    AfterValidator(_safe_text),
]
OptionalText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=2000),
    AfterValidator(_safe_text),
]
Short = Annotated[Text, Field(max_length=500)]
BehaviourID = Annotated[str, Field(pattern=r"^B[1-8]$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Citation(_Strict):
    id: str = Field(pattern=r"^E[1-9][0-9]{0,2}$")
    first: int = Field(ge=1, le=2**31 - 1)
    last: int = Field(ge=1, le=2**31 - 1)

    def excerpt(self, context: DraftContext) -> str:
        # The server owns source, side, coordinates and text. The model
        # can only select a subrange of an ID it actually received.
        item = context.items.get(self.id)
        if not item or not item.first <= self.first <= self.last <= item.last:
            raise InvalidDraftOutput
        lines = item.text.split("\n")
        text = "\n".join(lines[self.first - item.first : self.last - item.first + 1])
        if not text.strip() or len(text) > MAX_EXCERPT:
            raise InvalidDraftOutput
        return text


class _Supported(_Strict):
    evidence: list[Citation] = Field(min_length=1, max_length=8)


class Behaviour(_Supported):
    id: BehaviourID
    description: Text
    change_type: Literal["added", "changed", "fixed", "removed"]


class Step(_Strict):
    step_number: int = Field(ge=1, le=20)
    action: Text
    expected_result: Text


class DraftCase(_Supported):
    behaviour_id: BehaviourID
    title: Annotated[Short, Field(min_length=3)]
    objective: Text
    preconditions: OptionalText
    steps: list[Step] = Field(min_length=1, max_length=20)
    expected_result: Text
    test_data: OptionalText
    feature_area: Short
    test_type: Literal[
        "functional",
        "unit",
        "integration",
        "e2e",
        "smoke",
        "regression",
        "security",
        "performance",
    ]
    priority: Literal["critical", "high", "medium", "low"]
    severity: Literal["blocker", "critical", "major", "minor", "trivial"]
    tags: list[Annotated[Text, Field(max_length=64)]] = Field(max_length=10)
    confidence_note: Short


class DraftAnswer(_Strict):
    behaviours: list[Behaviour] = Field(max_length=8)
    cases: list[DraftCase] = Field(max_length=8)
    reason: Short | None

    def check(self, context: DraftContext, max_cases: int) -> None:
        if len(self.cases) > max_cases or bool(self.cases) == bool(self.reason):
            raise InvalidDraftOutput
        ids = {b.id for b in self.behaviours}
        if len(ids) != len(self.behaviours) or ids != {
            c.behaviour_id for c in self.cases
        }:
            raise InvalidDraftOutput
        for item in (*self.behaviours, *self.cases):
            seen = set()
            for ref in item.evidence:
                ref.excerpt(context)
                key = (ref.id, ref.first, ref.last)
                if key in seen:
                    raise InvalidDraftOutput
                seen.add(key)
        for case in self.cases:
            if any(
                step.step_number != number for number, step in enumerate(case.steps, 1)
            ):
                raise InvalidDraftOutput


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    values = dict(pairs)
    if len(values) != len(pairs):
        raise InvalidDraftOutput
    return values


def _non_json_number(_: str) -> None:
    raise InvalidDraftOutput


def parse_answer(raw: str, context: DraftContext, max_cases: int) -> DraftAnswer:
    if type(max_cases) is not int or not 1 <= max_cases <= 8:
        raise ValueError("Expected a case limit from one to eight")
    try:
        if (
            type(raw) is not str
            or len(raw) > MAX_ANSWER_BYTES
            or len(raw.encode()) > MAX_ANSWER_BYTES
        ):
            raise InvalidDraftOutput
        data = json.loads(
            raw, object_pairs_hook=_unique_object, parse_constant=_non_json_number
        )
        result = DraftAnswer.model_validate(data)
        result.check(context, max_cases)
        return result
    except ValueError, RecursionError, OverflowError:
        pass
    # Outside the except block so diagnostic traceback chains contain no PR text.
    raise InvalidDraftOutput("Invalid PR draft answer")


async def require_generation(
    db: AsyncSession,
    project_id: UUID,
    snapshot_id: UUID,
    revision: int,
    context: DraftContext,
) -> tuple[User, ChangeSnapshot, int]:
    author = await pr_draft_author.resolve_author(db, project_id)
    policy = await db.get(ChangeRequestSettings, project_id)
    if (
        not policy
        or not 1 <= policy.max_cases <= 8
        or context.digest
        != pr_draft_material.generation_digest(context, policy, author)
    ):
        raise change_snapshots.StaleSnapshot
    snapshot = await change_snapshots.lock_generation(
        db, project_id, snapshot_id, revision, context.digest
    )
    return author, snapshot, policy.max_cases


async def generate(
    context: DraftContext, get_limit: Callable[[], Awaitable[int]], call: CallModel
) -> DraftAnswer:
    """Shared production and offline benchmark contract. The caller guards each invocation."""
    for attempt in range(2):
        limit = await get_limit()
        prefix = f"Case limit {limit}.\n"
        if attempt:
            prefix += "The last answer did not pass validation. Return the exact JSON shape with valid evidence ranges.\n"
        raw = await call(get_prompt_text(PROMPT), prefix + context.payload)
        try:
            return parse_answer(raw, context, limit)
        except InvalidDraftOutput:
            continue
    raise InvalidDraftOutput(INVALID)


async def generate_for_snapshot(
    sessions: async_sessionmaker[AsyncSession],
    project_id: UUID,
    snapshot_id: UUID,
    revision: int,
    context: DraftContext,
    call: CallModel,
) -> DraftAnswer:
    """One initial call and at most one correction, with a fresh guard each time."""

    async def get_limit() -> int:
        async with sessions.begin() as db:
            _, _, limit = await require_generation(
                db, project_id, snapshot_id, revision, context
            )
        return limit

    try:
        return await generate(context, get_limit, call)
    except InvalidDraftOutput:
        pass
    async with sessions.begin() as db:
        await require_generation(db, project_id, snapshot_id, revision, context)
        await change_snapshots.advance(
            db, project_id, snapshot_id, revision, "failed", reason=INVALID
        )
    raise InvalidDraftOutput(INVALID)
