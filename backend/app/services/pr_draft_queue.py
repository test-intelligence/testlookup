"""Project-serialized claims and crash recovery for PR generation.

A beat message carries no identifiers. The locked settings row serializes the
decision to start work. A durable lease covers HTTP without pinning a connection.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import and_, exists, false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.core import metrics
from app.core.config import settings
from app.services.url_safety import offline_git_origins
from app.models.postgres import (
    ChangeRequest as Request,
    ChangeRequestSettings as Policy,
    ChangeSnapshot as Snapshot,
)
from app.services import change_snapshots as snapshots
from app.services import pr_draft_comment_queue
from app.services.agent_investigation_service import write_agent_run_row
from app.services.pr_draft_generation import PROMPT
from app.services.pr_draft_model import DraftModel
from app.services.prompt_registry import get_prompt, registry_digest

COOLDOWN = timedelta(seconds=20)
LEASE = timedelta(minutes=16)  # longer than the task's hard time limit
INTERRUPTED = "Generation interrupted. Check the project budget before retrying."
Sessions = async_sessionmaker[AsyncSession]


@dataclass(frozen=True)
class Work:
    project: UUID
    snapshot: UUID
    revision: int
    attempt: int
    repository: str
    number: int
    target: str
    paths: tuple[str, ...]
    bots: tuple[str, ...]
    deadline: datetime
    provider: str = "github"

    def matches(self, policy: Policy) -> bool:
        return (
            policy.git_provider == self.provider
            and policy.target_hash == self.target
            and tuple(policy.excluded_paths) == self.paths
            and tuple(policy.excluded_bots) == self.bots
        )


def _due(now: datetime):
    other = aliased(Request)
    lease = aliased(Snapshot)
    busy = exists().where(
        other.project_id == Policy.project_id,
        lease.change_request_id == other.id,
        lease.generation_deadline.is_not(None),
    )
    return (
        select(Policy, Request, Snapshot)
        .join_from(Policy, Request, Request.project_id == Policy.project_id)
        .join_from(Request, Snapshot, Snapshot.change_request_id == Request.id)
        .where(
            Policy.enabled,
            Policy.target_hash.is_not(None),
            Request.state == "open",
            Request.provider == Policy.git_provider,
            Policy.git_provider.in_(
                ("github", "gitlab", "bitbucket_dc", "bitbucket_cloud")
            ),
            Snapshot.head_sha == Request.head_sha,
            Snapshot.state.in_(("received", "ready")),
            Snapshot.updated_at <= now - COOLDOWN,
            ~busy,
            ~snapshots.refresh_pending(),
        )
        .order_by(Snapshot.updated_at, Snapshot.id)
        .limit(1)
    )


async def claim(sessions: Sessions) -> Work | None:
    now = datetime.now(timezone.utc)
    async with sessions.begin() as db:
        due = _due(now)
        if settings.AI_OFFLINE_MODE:
            # Avoid claiming work for a public host when another project's
            # server is listed. Fresh authority and peer checks still apply.
            due = due.where(
                or_(
                    false(),
                    *(
                        and_(
                            Request.provider == host,
                            Request.url.istartswith(origin + "/", autoescape=True),
                        )
                        for host in ("github", "gitlab", "bitbucket_dc")
                        for origin in offline_git_origins(
                            "bitbucket" if host == "bitbucket_dc" else host
                        )
                    ),
                )
            )
        policy = await db.scalar(due.with_for_update(of=Policy, skip_locked=True))
        if not policy:
            return None
        # A transaction can have committed after the first statement's MVCC
        # snapshot. Re-read the project under the settings lock.
        candidate = (
            await db.execute(
                due.where(Policy.project_id == policy.project_id)
                .with_for_update(of=Request, skip_locked=True)
                .execution_options(populate_existing=True)
            )
        ).first()
        if not candidate:
            return None
        policy, request, row = candidate
        await snapshots.lock_current(db, policy.project_id, row.id, row.revision)
        queued = (now - row.updated_at).total_seconds()
        if row.state == "received":
            await snapshots.advance(
                db, policy.project_id, row.id, row.revision, "fetching"
            )
        else:
            row.revision += 1
        row.generation_deadline = now + LEASE
        work = Work(
            policy.project_id,
            row.id,
            row.revision,
            row.attempt,
            request.repository,
            request.number,
            policy.target_hash,
            tuple(policy.excluded_paths),
            tuple(policy.excluded_bots),
            row.generation_deadline,
            request.provider,
        )
    metrics.pr_draft_queue_seconds.observe(max(0, queued))
    return work


async def record(
    db: AsyncSession,
    row: Snapshot,
    project: UUID,
    number: int,
    outcome: str,
    *,
    model: DraftModel | None = None,
    attempt: int | None = None,
) -> None:
    """Release and audit together with the terminal transition."""
    started = (
        row.generation_deadline - LEASE if row.generation_deadline else row.updated_at
    )
    elapsed = (datetime.now(timezone.utc) - started).total_seconds()
    row.generation_deadline = None
    if row.state == "failed" and attempt in (None, row.attempt):
        await pr_draft_comment_queue.schedule(db, row, project)
    version = get_prompt(PROMPT).version_tag
    usage = "usage unavailable" if outcome == "interrupted" else "no calls"
    if model and model.calls:
        usage = f"{model.calls} replies, {'estimated' if model.estimated else 'reported'} tokens"
    if model and model.uncertain_usage:
        usage = (
            "final call usage unavailable"
            if not model.calls
            else f"{usage} · additional usage unknown"
        )
    status = {
        "drafted": "completed",
        "no_tests": "completed",
        "stale": "cancelled",
    }.get(outcome, "failed")
    entry = await write_agent_run_row(
        db,
        agent_id="pr_test_drafts",
        project_id=project,
        run_id=None,
        mode="suggest",
        trigger="pull_request",
        status=status,
        summary=(
            f"PR #{number} · {row.head_sha[:12]} · attempt {attempt or row.attempt} · "
            f"{outcome} · {model.endpoint.model if model else 'model unavailable'} · "
            f"{PROMPT} {version} · {usage}"
        ),
        details_path="/test-management?tab=pull-requests",
        event_source_id=str(row.id),
        stage_name="pr_test_drafts",
        tokens=model.tokens if model else 0,
        cost_usd=model.cost_usd if model else 0.0,
        duration_ms=min(2_147_483_647, max(0, int(elapsed * 1000))),
        prompt_registry_digest=registry_digest(),
    )
    if outcome == "interrupted" or (model and model.uncertain_usage):
        entry.usage_status = "unknown"
    elif model and model.calls:
        entry.usage_status = "estimated" if model.estimated else "reported"
    else:
        entry.usage_status = "no_calls"


def observe(outcome: str, seconds: float) -> None:
    status = outcome if outcome in {"drafted", "no_tests", "stale"} else "failed"
    metrics.pr_draft_jobs_total.labels(status, outcome).inc()
    metrics.pr_draft_duration_seconds.observe(max(0, seconds))


async def recover(sessions: Sessions) -> int:
    """Never auto-replay a request that might have reached the provider."""
    now = datetime.now(timezone.utc)
    durations = []
    async with sessions.begin() as db:
        rows = await db.execute(
            select(Snapshot, Request.project_id, Request.number)
            .join_from(Snapshot, Request)
            .where(
                or_(
                    Snapshot.generation_deadline <= now,
                    (
                        Snapshot.generation_deadline.is_(None)
                        & Snapshot.state.in_(("fetching", "generating"))
                        & (Snapshot.updated_at <= now - LEASE)
                    ),
                )
            )
            .order_by(Snapshot.updated_at, Snapshot.id)
            .limit(25)
            .with_for_update(of=Snapshot, skip_locked=True)
        )
        for row, project, number in rows:
            start = (
                row.generation_deadline - LEASE
                if row.generation_deadline
                else row.updated_at
            )
            snapshots.fail_job(row, INTERRUPTED)
            await record(db, row, project, number, "interrupted")
            durations.append((now - start).total_seconds())
    for duration in durations:
        observe("interrupted", duration)
    return len(durations)
