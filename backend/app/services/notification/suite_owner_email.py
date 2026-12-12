"""Compose a recurring-failure alert against current suite ownership and report settings."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.postgres import Project
from app.services.notification.report_content import recipient_sections
from app.services.suite_review_service import resolve_test_to_suite_owner


async def prepare_suite_owner_email(
    db: AsyncSession, *, project_id: uuid.UUID, test_name: str, days: int, fail_count: int | None,
    owner_id: str | None, to_email: str, triggered_by: str | None,
) -> tuple[str, str, dict] | None:
    """Only the intended account, at its current mailbox, can receive the alert.

    Older queued jobs have no owner ID. A matching current owner can still
    receive a neutral notice. An owner change, address change or membership
    revocation cancels delivery.
    """
    resolution = await resolve_test_to_suite_owner(db, project_id, test_name, days)
    owner = resolution["owner"]
    if owner is None or owner.email != to_email or (owner_id is not None and str(owner.id) != owner_id):
        return None
    sections = await recipient_sections(db, owner, project_id)
    if sections is None:
        return None
    if owner_id is None:
        sections = frozenset()

    title = "TestLookup notification"
    lines = ["A notification is available in TestLookup."]
    metadata: dict = {}
    if "failures" in sections:
        # A submitted test name may include newlines. Keep the MIME header one line.
        title = f"Recurring failure — {' '.join(test_name.split())[:160]}"
        lines = [f'The test "{test_name}" has been failing repeatedly over the past {days} days.']
        if fail_count is not None:
            lines.append(f"Reported failures: {fail_count}.")
        if triggered_by:
            lines.append(f"Flagged by: {triggered_by}.")
        metadata["dashboard_url"] = f"{settings.public_base_url}/failures?days={days}"
    if "suites" in sections and resolution["suite_name"]:
        lines.append(f"Suite: {resolution['suite_name']}.")
    if "run" in sections and resolution["latest_run_build"]:
        metadata["build_number"] = resolution["latest_run_build"]
    if "project" in sections:
        metadata["project_name"] = await db.scalar(select(Project.name).where(Project.id == project_id))
    return title, "\n".join(lines), metadata
