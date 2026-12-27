"""Short-lived, human-approved delivery of a fixed set of accepted files.

The approval identifier grants no Git access. The dedicated delivery command
needs an independent repository credential and rechecks this approval before
each remote write. The existing activity ledger holds IDs and a digest only.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.core.config import settings
from app.core.deps import holds_role_for_project_write
from app.core.test_library_vocab import RETIRED_STATES
from app.models.postgres import (
    ChangeRequest,
    ChangeRequestSettings,
    GeneratedTestFile as File,
    GenerationBatch as Batch,
    ManagedTestCase as Case,
    ProjectActivityEvent as Activity,
    User,
    UserRole,
)
from app.services import (
    change_hosts,
    draft_hosts,
    generated_test_files as files,
    pr_draft_author,
    pytest_delivery,
)
from app.services.activity.service import ActorRef, record
from app.services.change_source import excluded_path
from app.services.test_management_audit_service import audit_event

TTL = timedelta(minutes=15)
FALLBACK = "This change cannot receive a draft PR. Download the accepted patch instead."


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=1)
    digest: str = Field(pattern="^[0-9a-f]{64}$")


class Preview(BaseModel):
    message: str
    digest: str | None = None
    paths: list[str] = Field(default_factory=list)
    approval_id: UUID | None = None


@dataclass(frozen=True)
class Bundle:
    project: UUID
    request: UUID
    number: int
    repository: str
    api_base: str
    head: str
    base: str
    binding: str
    files: tuple[pytest_delivery.Accepted, ...]

    def digest(self) -> str:
        metadata = [
            self.project,
            self.request,
            self.number,
            self.repository,
            self.api_base,
            self.head,
            self.base,
            self.binding,
            [
                (
                    item.case,
                    item.file,
                    item.path,
                    files.validate_source(item.path, item.content),
                    item.additional,
                )
                for item in self.files
            ],
        ]
        return hashlib.sha256(json.dumps(metadata, default=str).encode()).hexdigest()


async def collect(
    db: AsyncSession, case: Case, user: User, file_id: UUID, revision: int
) -> Bundle:
    files.require_reader(user)
    project = case.project_id
    if not await holds_role_for_project_write(db, user, project, UserRole.QA_LEAD):
        raise HTTPException(403, "A project lead must authorize delivery.")
    if settings.AI_OFFLINE_MODE:
        raise HTTPException(
            409, "Offline mode disables draft PR delivery. Download the patch instead."
        )
    try:
        sponsor, agent = await pr_draft_author.check_authority(db, project)
    except pr_draft_author.DraftAuthorBlocked:
        raise HTTPException(409, FALLBACK) from None
    host = await draft_hosts.selected(db, project)
    policy = await db.get(ChangeRequestSettings, project)
    if (
        not host
        or not agent
        or not policy
        or not policy.target_hash
        or policy.git_provider != "github"
    ):
        raise HTTPException(409, FALLBACK)
    batch = (
        await db.get(Batch, case.generation_batch_id)
        if case.generation_batch_id
        else None
    )
    if not batch or not batch.change_snapshot_id or batch.project_id != project:
        raise HTTPException(409, FALLBACK)
    case, snap = await files.current_case(
        db, project, case.id, batch.change_snapshot_id
    )
    if snap.is_fork:
        raise HTTPException(
            409, "This change comes from a fork. Download the patch instead."
        )
    request = await db.get(ChangeRequest, snap.change_request_id)
    if (
        not request
        or request.state != "open"
        or request.provider != "github"
        or not draft_hosts.matches(
            host, request.provider, request.repository, request.number, request.url
        )
        or (request.author_login or "").lower() in policy.excluded_bots
        or policy.target_hash != draft_hosts.binding(host)
    ):
        raise HTTPException(409, FALLBACK)
    rows = (
        await db.execute(
            select(File, Case)
            .join(Case, File.case_id == Case.id)
            .join(Batch, Case.generation_batch_id == Batch.id)
            .where(
                Batch.change_snapshot_id == snap.id,
                Batch.change_attempt == snap.attempt,
                Batch.project_id == project,
                Batch.generation_mode == "pull_request",
                Batch.status == "complete",
                Case.project_id == project,
                Case.author_id == agent.id,
                Case.pr_draft_decision == "accepted",
                Case.hidden_from_agents.is_(False),
                Case.status.not_in(RETIRED_STATES),
                File.project_id == project,
                File.state == "accepted",
                File.case_version == Case.version,
                File.head_sha == snap.head_sha,
                File.base_sha == snap.base_sha,
                File.attempt == snap.attempt,
            )
            .options(undefer(File.content))
            .order_by(File.path)
            .limit(17)
        )
    ).all()
    if len(rows) > 16 or not any(
        f.id == file_id and f.revision == revision and c.id == case.id for f, c in rows
    ):
        raise HTTPException(409, FALLBACK)
    try:
        accepted = tuple(pytest_delivery.checked(f) for f, _ in rows)
        if (
            any(
                excluded_path(item.path, tuple(policy.excluded_paths))
                for item in accepted
            )
            or len({item.path.casefold() for item in accepted}) != len(accepted)
            or sum(len(item.patch().encode()) for item in accepted) > 524288
        ):
            raise ValueError
        origin = change_hosts.https_base(draft_hosts.base(host))
    except ValueError:
        raise HTTPException(409, FALLBACK) from None
    return Bundle(
        project,
        request.id,
        request.number,
        request.repository,
        origin,
        snap.head_sha,
        snap.base_sha,
        f"{policy.target_hash}/{snap.id}/{snap.attempt}/{agent.id}/{sponsor.id}",
        accepted,
    )


async def review(
    db: AsyncSession,
    case: Case,
    user: User,
    file_id: UUID,
    revision: int,
    approval: Approval | None = None,
) -> Preview:
    try:
        bundle = await collect(db, case, user, file_id, revision)
    except HTTPException as exc:
        if not approval and exc.status_code == 409:
            return Preview(
                message=exc.detail if exc.detail != files.STALE else FALLBACK
            )
        raise
    digest = bundle.digest()
    if not approval:
        return Preview(
            message=f"Authorize these files for a draft PR into the author’s branch of {bundle.repository} #{bundle.number} at {bundle.head[:12]}?",
            digest=digest,
            paths=[item.path for item in bundle.files],
        )
    if digest != approval.digest or revision != approval.revision:
        raise HTTPException(409, FALLBACK)
    identity = uuid4()
    # Record the scope of the authorization, without exposing the short-lived
    # approval ID, source paths or the code in a catalogue audit export.
    await audit_event(
        db,
        "test_case",
        case.id,
        case.project_id,
        "pytest_delivery_authorized",
        user,
        new_values={
            "file_id": str(file_id),
            "revision": revision,
            "digest": digest,
            "count": len(bundle.files),
        },
        details="Authorized a draft pull request for the accepted test files.",
    )
    await record(
        db,
        project_id=case.project_id,
        event_type="test_case.pytest_delivery_authorized",
        actor=ActorRef.from_user(user),
        entity_id=case.id,
        entity_label=str(case.id),
        source_table="generated_test_files",
        source_id=file_id,
        strict=True,
        context={
            "approval_id": str(identity),
            "revision": revision,
            "digest": digest,
            "count": len(bundle.files),
        },
    )
    return Preview(
        message="Send this approval ID to your delivery operator within 15 minutes. No code has been published yet.",
        approval_id=identity,
    )


async def approved(db: AsyncSession, project: UUID, identity: UUID) -> Bundle:
    now = datetime.now(UTC)
    event = await db.scalar(
        select(Activity).where(
            Activity.project_id == project,
            Activity.event_type == "test_case.pytest_delivery_authorized",
            Activity.actor_type == "user",
            Activity.source_table == "generated_test_files",
            Activity.occurred_at.between(now - TTL, now),
            Activity.context["approval_id"].as_string() == str(identity),
        )
    )
    if not event or not event.actor_id or not event.source_id or not event.context:
        raise HTTPException(409, FALLBACK)
    user = await db.get(User, event.actor_id)
    case = await db.get(Case, UUID(event.entity_id))
    if not user or not case or case.project_id != project:
        raise HTTPException(409, FALLBACK)
    bundle = await collect(db, case, user, event.source_id, event.context["revision"])
    if event.context.get("digest") != bundle.digest():
        raise HTTPException(409, FALLBACK)
    # Commit the disclosure boundary before returning any bytes to the operator.
    # A concurrent hide must either win the row lock or be refused.
    ids = {file.case for file in bundle.files}
    cases = (
        await db.scalars(
            select(Case)
            .where(Case.id.in_(ids), Case.project_id == project)
            .order_by(Case.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).all()
    if len(cases) != len(ids) or any(c.hidden_from_agents for c in cases):
        raise HTTPException(409, FALLBACK)
    for item in cases:
        item.pr_delivery_started = True
    await db.flush()
    return bundle
