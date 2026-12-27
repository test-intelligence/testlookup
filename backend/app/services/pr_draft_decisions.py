"""Rules shared by saved PR previews and locked human decisions."""

from __future__ import annotations

import hashlib
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import holds_role_for_project_write
from app.models.postgres import (
    GenerationBatch,
    GenerationChangeEvidence,
    Project,
    User,
    UserRole,
)
from app.services.change_request_settings import human_sponsor

REASONS = (
    "not relevant",
    "wrong expected result",
    "already covered",
    "too vague",
    "not testable",
    "other",
)


async def can_decide(db: AsyncSession, user: User, project_id: UUID) -> bool:
    return (
        human_sponsor(user)
        and await holds_role_for_project_write(
            db, user, project_id, UserRole.QA_ENGINEER
        )
        and bool(
            await db.scalar(select(Project.is_active).where(Project.id == project_id))
        )
    )


def rejection_reason(value: str | None) -> str:
    reason = (value or "").strip().lower()
    if reason not in REASONS:
        raise HTTPException(422, "Choose a rejection reason from the list.")
    return reason


def bulk_eligible(batch: GenerationBatch, case_id: UUID) -> bool:
    # Only an explicit intent label (JSON null) qualifies. Missing or future
    # labels must be inspected individually, like code-only observations.
    meta = (batch.generation_config or {}).get("cases", {}).get(str(case_id))
    return isinstance(meta, dict) and "label" in meta and meta["label"] is None


def verified(row: GenerationChangeEvidence) -> bool:
    return bool(
        row.excerpt_hash
        and hashlib.sha256(row.excerpt.encode()).hexdigest() == row.excerpt_hash
    )
