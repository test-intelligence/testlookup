"""Advisory PR labels. Never use them for access, approval or billing."""

from __future__ import annotations

import asyncio
import re
from typing import Literal, Protocol
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import ChangeRequest, User
from app.services import pr_draft_decisions
from app.services.activity.service import ActorRef, record
from app.services.change_source import FetchedChange
from app.core.deps import api_key_grant

Label = Literal["agent", "person", "unknown"]
REASONS = {
    "manual": "Corrected by a project reviewer",
    "project": "Listed project agent account",
    "bot": "Git host bot account",
    "branch": "Recognized agent branch prefix",
    "trailer": "Agent credit in the head commit",
    "user": "User account without a recognized agent signal",
    "insufficient": "Insufficient author information",
}
_BRANCH = re.compile(r"^(?:codex|copilot|claude|dependabot|renovate|cursor)/[^/]", re.I)
_CREDIT = re.compile(
    r"^(?:co-authored-by|generated-by|assisted-by|authored-by):[ \t]*(?:openai[ -])?(?:codex|claude(?: code)?|(?:github )?copilot|cursor)(?=$|[ \t<\[])",
    re.I,
)


def trailer(data: object, head: str, key: str) -> bool | None:
    """Inspect only the final Git trailer paragraph of an exact head commit."""
    if not isinstance(data, dict) or data.get(key) != head:
        return None
    message = data.get("message")
    if not isinstance(message, str) or not message.strip() or len(message) > 65536:
        return None
    blocks = re.split(r"\n[ \t]*\n", message.replace("\r\n", "\n").strip())
    if len(blocks) < 2:
        return False
    lines = blocks[-1].splitlines()
    return all(re.match(r"^(?:[\w-]+:|[ \t])", line) for line in lines) and any(
        _CREDIT.match(line) for line in lines
    )


class Source(Protocol):
    async def agent_credit(self, repository: str, head: str) -> bool | None: ...


async def with_credit(source: Source, fetched: FetchedChange) -> FetchedChange:
    info = fetched.change
    if info.account_type == "bot" or info.state not in {"open", "merged"}:
        return fetched
    try:
        async with asyncio.timeout(5):
            value = await source.agent_credit(info.repository, info.head_sha)
    except Exception:
        # This optional read cannot invalidate the actual diff or produce a person label.
        return fetched
    return (
        fetched.model_copy(update={"agent_trailer": value})
        if type(value) is bool
        else fetched
    )


def classify(fetched: FetchedChange, accounts: list[str]) -> tuple[Label, str]:
    info = fetched.change
    login = (info.author_login or "").lower()
    if info.provider not in {"github", "gitlab", "bitbucket_dc", "bitbucket_cloud"}:
        return "unknown", "insufficient"
    if login and login in accounts:
        return "agent", "project"
    if login.endswith("[bot]") or info.account_type == "bot":
        return "agent", "bot"
    if fetched.agent_trailer is True:
        return "agent", "trailer"
    if _BRANCH.match(fetched.head_branch):
        return "agent", "branch"
    if login and info.account_type == "user" and fetched.agent_trailer is False:
        return "person", "user"
    return "unknown", "insufficient"


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    head: str = Field(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")
    previous: Label
    previous_reason: str = Field(max_length=20)
    label: Label


async def correct(
    db: AsyncSession, project: UUID, identity: UUID, change: Correction, user: User
) -> None:
    if api_key_grant(user) is not None or not await pr_draft_decisions.can_decide(
        db, user, project
    ):
        raise HTTPException(403, "A human project reviewer must correct this label.")
    row = await db.scalar(
        select(ChangeRequest)
        .filter_by(project_id=project, id=identity)
        .with_for_update()
    )
    if not row:
        raise HTTPException(404, "Pull request not found.")
    if row.login_erased or (row.head_sha, row.authorship, row.authorship_reason) != (
        change.head,
        change.previous,
        change.previous_reason,
    ):
        raise HTTPException(
            409, "The pull request changed. Refresh before editing the label."
        )
    if row.authorship == change.label and row.authorship_reason == "manual":
        return
    before = row.authorship
    row.authorship, row.authorship_reason = change.label, "manual"
    await record(
        db,
        project_id=project,
        event_type="test_library.pr_authorship_changed",
        actor=ActorRef.from_user(user),
        entity_id=row.id,
        entity_label=str(row.number),
        context={"previous": before, "label": change.label},
        strict=True,
    )
