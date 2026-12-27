"""QA lead visibility decisions and strictly aggregate sandbox outcomes."""

from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import api_key_grant, holds_role_for_project_write
from app.models.postgres import (
    ChangeSnapshot,
    GeneratedTestFile as File,
    GenerationBatch,
    ManagedTestCase as Case,
    Project,
    User,
    UserRole,
)
from app.services import change_request_settings, pr_draft_comment_queue
from app.services.activity.service import ActorRef, record


class Visibility(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    case_version: int = Field(ge=1)
    previous: bool
    hidden: bool


async def can_manage(db: AsyncSession, user: User, project: UUID) -> bool:
    return (
        change_request_settings.human_sponsor(user)
        and api_key_grant(user) is None
        and await holds_role_for_project_write(db, user, project, UserRole.QA_LEAD)
        and bool(
            await db.scalar(select(Project.is_active).where(Project.id == project))
        )
    )


async def set_visibility(
    db: AsyncSession, project: UUID, case_id: UUID, user: User, change: Visibility
) -> None:
    if not await can_manage(db, user, project):
        raise HTTPException(
            403, "Only a signed-in project QA lead can change visibility."
        )
    case = await db.scalar(
        select(Case)
        .filter_by(project_id=project, id=case_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not case:
        raise HTTPException(404, "Case not found.")
    if (
        case.version != change.case_version
        or case.hidden_from_agents != change.previous
    ):
        raise HTTPException(
            409, "This case changed. Refresh before updating visibility."
        )
    if case.pr_draft_decision != "accepted":
        raise HTTPException(
            409, "Only accepted pull request cases support this setting."
        )
    if change.hidden == change.previous:
        return
    if change.hidden and case.pr_delivery_started:
        raise HTTPException(
            409, "Repository delivery has started. This test cannot be made private."
        )
    case.hidden_from_agents = change.hidden
    await record(
        db,
        project_id=project,
        event_type="test_case.agent_visibility_changed",
        actor=ActorRef.from_user(user),
        entity_id=case.id,
        entity_label=str(case.id),
        context={"visibility": "hidden" if change.hidden else "visible"},
        strict=True,
    )
    snapshot = await db.scalar(
        select(ChangeSnapshot)
        .join(GenerationBatch, GenerationBatch.change_snapshot_id == ChangeSnapshot.id)
        .where(
            GenerationBatch.id == case.generation_batch_id,
            GenerationBatch.project_id == project,
        )
    )
    if snapshot:
        await pr_draft_comment_queue.schedule(db, snapshot, project)


async def outcomes(
    db: AsyncSession, project: UUID, snapshot_id: UUID
) -> tuple[int, int]:
    """Latest checked file per hidden case for this exact attempt and current version."""
    # Count-only projection. No case, test name, source text or tool output is loaded.
    cases = Case.__table__.c
    files = File.__table__.c
    snapshot = ChangeSnapshot.__table__.c
    batches = GenerationBatch.__table__.c
    latest = (
        select(
            files.state,
            files.digest,
            files.checked_digest,
            files.checks["stability"].as_string().label("stability"),
            files.checks["bug"]["base_result"].as_string().label("repeated"),
        )
        .select_from(File.__table__)
        .join(Case.__table__, cases.id == files.case_id)
        # Accepting a file detaches the expiring snapshot FK. The originating
        # generation batch still pins the exact change, attempt and case.
        .join(GenerationBatch.__table__, batches.id == cases.generation_batch_id)
        .join(ChangeSnapshot.__table__, snapshot.id == batches.change_snapshot_id)
        .where(
            cases.project_id == project,
            cases.hidden_from_agents,
            files.project_id == project,
            cases.pr_draft_decision == "accepted",
            batches.project_id == project,
            batches.change_attempt == snapshot.attempt,
            snapshot.id == snapshot_id,
            files.head_sha == snapshot.head_sha,
            files.base_sha == snapshot.base_sha,
            files.attempt == snapshot.attempt,
            files.case_version == cases.version,
        )
        .distinct(files.case_id)
        .order_by(files.case_id, files.created_at.desc(), files.id.desc())
        .subquery()
        .c
    )
    passed, failed = (
        await db.execute(
            select(
                func.count().filter(latest.stability == "passed"),
                func.count().filter(
                    latest.stability == "failed", latest.repeated.is_not(None)
                ),
            ).where(
                latest.checked_digest == latest.digest,
                latest.digest.is_not(None),
                latest.state.not_in(("pending", "erased", "rejected")),
            )
        )
    ).one()
    return passed, failed
