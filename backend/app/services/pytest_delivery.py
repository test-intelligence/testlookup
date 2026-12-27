"""Reconstitute only accepted, checked bytes. Shared by delivery and patch downloads."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.models.postgres import GeneratedTestFile as File, ManagedTestCase as Case, User
from app.services import generated_test_files as files, pr_draft_decisions
from app.services.pytest_sandbox import SandboxInput


@dataclass(frozen=True)
class Accepted:
    case: UUID
    file: UUID
    head: str
    base: str
    path: str
    content: str = field(repr=False)
    additional: tuple[str, ...]

    def patch(self) -> str:
        text = SandboxInput({}, self.path, self.content).patch()
        return f"diff --git a/{self.path} b/{self.path}\nnew file mode 100644\n{text}"


def checked(row: File) -> Accepted:
    if (
        row.state != "accepted"
        or not row.review_visible
        or not row.path
        or not row.content
        or not row.digest
        or row.checked_digest != row.digest
        or not row.test_fingerprint
    ):
        raise ValueError
    checks = files.CheckResults.model_validate(row.checks)
    if (
        not checks.passed()
        or checks.bug
        or files.validate_source(row.path, row.content) != row.digest
    ):
        raise ValueError
    return Accepted(
        row.case_id,
        row.id,
        row.head_sha,
        row.base_sha,
        row.path,
        row.content,
        tuple(checks.additional),
    )


async def download(
    db: AsyncSession, case: Case, file_id: UUID, revision: int, user: User
) -> bytes:
    files.require_reader(user)
    if not await pr_draft_decisions.can_decide(db, user, case.project_id):
        raise HTTPException(
            403, "Downloading code requires QA engineer access to this project."
        )
    locked = await db.scalar(
        select(Case)
        .filter_by(project_id=case.project_id, id=case.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not locked or locked.hidden_from_agents:
        raise HTTPException(409, "Private tests stay in the isolated runner.")
    row = await db.scalar(
        select(File)
        .filter_by(
            project_id=case.project_id,
            case_id=case.id,
            id=file_id,
            revision=revision,
            state="accepted",
            review_visible=True,
        )
        .options(undefer(File.content))
    )
    if not row:
        raise HTTPException(404, "This accepted revision is unavailable.")
    try:
        return checked(row).patch().encode()
    except ValueError:
        raise HTTPException(409, files.STALE) from None
