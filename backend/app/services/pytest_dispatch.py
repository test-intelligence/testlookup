"""Explicit, single-claim requests for the dedicated pytest worker.

No source, model text, host credential, sandbox command or verdict in the queue.
The request fingerprint is an optimistic concurrency check, never authorization.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.deps import holds_role_for_project_write
from app.models.postgres import (
    ChangeRequest,
    ChangeRequestSettings,
    GeneratedTestJob as Job,
    GeneratedTestFile as File,
    GenerationBatch,
    ManagedTestCase as Case,
    User,
    UserRole,
)
from app.services import (
    draft_hosts,
    generated_test_files as files,
    pr_draft_author,
    pr_draft_decisions,
    pr_draft_model,
    pytest_author as author,
    pytest_sandbox,
)

from app.services.activity.service import ActorRef, record
from app.services.agent_investigation_service import write_agent_run_row
from app.services.prompt_registry import get_prompt, registry_digest
from app.services.test_management_audit_service import audit_event

Sessions = async_sessionmaker[AsyncSession]
WAIT = timedelta(minutes=15)
RUN = timedelta(minutes=40)
ACTIVE = ("queued", "running")


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(pattern=r"^[a-f0-9]{64}$")
    action: Literal["generate", "recheck"]
    file_id: UUID | None = None
    revision: int | None = Field(None, ge=1, strict=True)

    @model_validator(mode="after")
    def target(self) -> Start:
        check = self.action == "recheck"
        if check != (self.file_id is not None) or check != (self.revision is not None):
            raise ValueError("Choose a specific revision only for a recheck.")
        return self


class Status(BaseModel):
    state: Literal[
        "disabled",
        "idle",
        "queued",
        "running",
        "ready",
        "filtered",
        "failed",
        "expired",
        "possible_bug",
    ]
    token: str | None = None
    fork: bool = False
    can_generate: bool = False


@dataclass(frozen=True)
class Plan:
    project: UUID
    snapshot: UUID
    case: UUID
    version: int
    attempt: int
    actor: UUID
    sponsor: UUID
    author: UUID
    provider: str
    repository: str
    number: int
    head: str
    base: str
    fork: bool
    target: str
    paths: tuple[str, ...]
    bots: tuple[str, ...]
    runtime: str
    image: str

    def digest(self, previous: UUID | None = None) -> str:
        data = json.dumps([asdict(self), previous], sort_keys=True, default=str)
        return hashlib.sha256(data.encode()).hexdigest()


def configured() -> bool:
    try:
        pytest_sandbox.image_digest(settings.PYTEST_SANDBOX_IMAGE)
    except pytest_sandbox.UnsafeWorkspace:
        return False
    return settings.PYTEST_SANDBOX_RUNTIME == "docker" or (
        settings.PYTEST_SANDBOX_RUNTIME == "kubernetes"
        and "@sha256:" in settings.PYTEST_SANDBOX_IMAGE
    )


async def authorize(db: AsyncSession, case: Case, user: User) -> Plan:
    files.require_reader(user)
    if not configured():
        raise HTTPException(409, "The isolated pytest worker is disabled.")
    project = case.project_id
    try:
        sponsor, agent = await pr_draft_author.check_authority(db, project)
    except pr_draft_author.DraftAuthorBlocked:
        raise HTTPException(409, files.STALE) from None
    policy = await db.get(ChangeRequestSettings, project)
    snapshot = await db.scalar(
        select(GenerationBatch.change_snapshot_id).where(
            GenerationBatch.id == case.generation_batch_id,
            GenerationBatch.project_id == project,
        )
    )
    if not agent or not snapshot or not policy or not policy.target_hash:
        raise HTTPException(409, files.STALE)
    case, snap = await files.current_case(db, project, case.id, snapshot)
    if not await pr_draft_decisions.can_decide(db, user, project) or (
        snap.is_fork
        and not await holds_role_for_project_write(db, user, project, UserRole.QA_LEAD)
    ):
        raise HTTPException(403, "A project maintainer must start checks for a fork.")
    change = await db.get(ChangeRequest, snap.change_request_id)
    host = await draft_hosts.selected(db, project)
    if (
        agent.id != case.author_id
        or not change
        or not host
        or not draft_hosts.matches(
            host, change.provider, change.repository, change.number, change.url
        )
        or (change.author_login or "").lower() in policy.excluded_bots
    ):
        raise HTTPException(409, files.STALE)
    return Plan(
        project,
        snapshot,
        case.id,
        case.version,
        snap.attempt,
        user.id,
        sponsor.id,
        agent.id,
        change.provider,
        change.repository,
        change.number,
        snap.head_sha,
        snap.base_sha,
        snap.is_fork,
        policy.target_hash,
        tuple(policy.excluded_paths),
        tuple(policy.excluded_bots),
        settings.PYTEST_SANDBOX_RUNTIME,
        settings.PYTEST_SANDBOX_IMAGE,
    )


async def _status(db: AsyncSession, plan: Plan, prior: Job | None) -> Status:
    state = Status.model_validate({"state": prior.state if prior else "idle"}).state
    if prior and state in ACTIVE:
        limit = WAIT if state == "queued" else RUN
        if prior.updated_at + limit > datetime.now(UTC):
            return Status(state=state, fork=plan.fork)
        state = "expired"
    count = await db.scalar(
        select(func.count())
        .select_from(File)
        .filter_by(project_id=plan.project, case_id=plan.case)
        .where(File.state != "erased")
    )
    return Status(
        state=state,
        fork=plan.fork,
        token=plan.digest(prior.id if prior else None),
        can_generate=(count or 0) < files.MAX_FILES,
    )


async def request(
    db: AsyncSession, case: Case, user: User, start: Start | None = None
) -> Status:
    files.require_reader(user)
    if not start and (not configured() or case.pr_draft_decision != "accepted"):
        return Status(state="disabled")
    plan = await authorize(db, case, user)
    prior = await db.scalar(
        select(Job)
        .filter_by(project_id=plan.project, case_id=plan.case)
        .with_for_update()
    )
    status = await _status(db, plan, prior)
    if not start:
        return status
    if status.token != start.token:
        raise HTTPException(409, files.STALE)
    if start.file_id and start.revision:
        _, file = await files.locked_file(
            db, plan.project, plan.case, start.file_id, start.revision, visible=True
        )
        if file.state != "pending":
            raise HTTPException(409, files.STALE)
    elif not status.can_generate:
        raise HTTPException(409, "This case has reached the generated file limit.")
    if prior:
        if prior.state == "running":
            await finish(db, prior, "expired")
        await db.delete(prior)
        await db.flush()
    job = Job(
        project_id=plan.project,
        case_id=plan.case,
        snapshot_id=plan.snapshot,
        user_id=plan.actor,
        file_id=start.file_id,
        revision=start.revision,
        binding=plan.digest(),
        state="queued",
    )
    db.add(job)
    await db.flush()
    # A later request replaces the job row. Retain its identity in the sealed
    # case trail without copying the request token, binding or file contents.
    await audit_event(
        db,
        "test_case",
        plan.case,
        plan.project,
        "generated_test_requested",
        user,
        new_values={
            "job_id": str(job.id),
            "action": start.action,
            "case_version": plan.version,
            "file_id": str(start.file_id) if start.file_id else None,
            "revision": start.revision,
        },
        details=(
            f"Queued a recheck of test file revision {start.revision}."
            if start.file_id
            else "Queued test file generation."
        ),
    )
    await record(
        db,
        project_id=plan.project,
        event_type="test_case.generated_test_requested",
        actor=ActorRef.from_user(user),
        entity_id=plan.case,
        entity_label=str(plan.case),
        context={"action": start.action},
        strict=True,
    )
    return Status(state="queued", fork=plan.fork)


async def claim(sessions: Sessions) -> UUID | None:
    now = datetime.now(UTC)
    async with sessions.begin() as db:
        await db.execute(
            update(Job)
            .where(Job.state == "queued", Job.updated_at <= now - WAIT)
            .values(state="expired")
        )
        interrupted = await db.scalars(
            select(Job)
            .where(Job.state == "running", Job.updated_at <= now - RUN)
            .order_by(Job.updated_at, Job.id)
            .limit(10)
            .with_for_update(skip_locked=True)
        )
        for previous in interrupted:
            await finish(db, previous, "expired")
        row = await db.scalar(
            select(Job)
            .filter_by(state="queued")
            .order_by(Job.updated_at, Job.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if not row:
            return None
        row.state = "running"
        return row.id


async def finish(
    db: AsyncSession,
    row: Job,
    outcome: str,
    model: pr_draft_model.DraftModel | None = None,
) -> None:
    """Finalize a locked request and its usage together. A lost call can be billable."""
    row.state = outcome
    elapsed = (datetime.now(UTC) - row.updated_at).total_seconds()
    version = get_prompt(author.PROMPT).version_tag
    action = "recheck" if row.file_id else "generate"
    entry = await write_agent_run_row(
        db,
        agent_id=author.PROMPT,
        project_id=row.project_id,
        run_id=None,
        mode="suggest",
        trigger="pull_request",
        status="failed" if outcome in ("failed", "expired") else "completed",
        summary=f"pytest {action} · {outcome} · {version} · {model.endpoint.model if model else 'model unavailable'}",
        details_path="/test-management?tab=pull-requests",
        event_source_id=str(row.id),
        stage_name=author.PROMPT,
        tokens=model.tokens if model else 0,
        cost_usd=model.cost_usd if model else 0.0,
        duration_ms=min(2_147_483_647, max(0, int(elapsed * 1000))),
        prompt_registry_digest=registry_digest(),
    )
    if (outcome == "expired" and not row.file_id) or (model and model.uncertain_usage):
        entry.usage_status = "unknown"
    elif model and model.calls:
        entry.usage_status = "estimated" if model.estimated else "reported"
    else:
        entry.usage_status = "no_calls"
