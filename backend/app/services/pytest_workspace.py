"""Authorize execution separately from generation. Forks always need a human start."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from uuid import UUID
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.deps import holds_role_for_project_write
from app.models.postgres import (
    ChangeRequest,
    ChangeRequestSettings,
    ChangeSnapshot,
    User,
    UserRole,
)
from app.services import (
    change_snapshots,
    draft_hosts,
    generated_test_files as files,
    github_change_source,
    gitlab_change_source,
    pr_draft_author,
    pytest_sandbox,
)
from app.services.pr_draft_context import changed_pieces
from app.services.change_source import FetchedChange, PythonChangeSource, excluded_path


@dataclass(frozen=True, slots=True)
class Attempt:
    project: UUID
    case: UUID
    file: UUID
    revision: int


@dataclass(frozen=True, slots=True)
class _Plan:
    repository: str
    provider: str
    number: int
    snapshot: UUID
    fork: bool
    head: str
    base: str
    target: str
    content: str = field(repr=False)
    digest: str
    exclusions: tuple[str, ...]
    sponsor: UUID
    integration: str


async def _plan(db: AsyncSession, attempt: Attempt, started_by: User | None) -> _Plan:
    sponsor, author = await pr_draft_author.check_authority(db, attempt.project)
    policy = await db.get(ChangeRequestSettings, attempt.project)
    case, row = await files.locked_file(
        db, attempt.project, attempt.case, attempt.file, attempt.revision, visible=False
    )
    if not (
        author
        and author.id == case.author_id
        and policy
        and policy.target_hash
        and row.snapshot_id
        and row.content
        and row.path
        and row.digest
        and row.state == "pending"
    ):
        raise change_snapshots.StaleSnapshot
    snapshot = await db.get(ChangeSnapshot, row.snapshot_id)
    if not snapshot:
        raise change_snapshots.StaleSnapshot
    request = await db.get(ChangeRequest, snapshot.change_request_id)
    integration = await draft_hosts.selected(db, attempt.project)
    if (
        not request
        or not integration
        or request.project_id != attempt.project
        or not draft_hosts.matches(
            integration,
            request.provider,
            request.repository,
            request.number,
            request.url,
        )
        or (request.author_login or "").lower() in policy.excluded_bots
        or excluded_path(row.path, tuple(policy.excluded_paths))
    ):
        raise change_snapshots.StaleSnapshot
    if snapshot.is_fork or started_by is not None:
        if started_by is None:
            raise HTTPException(
                403, "A project maintainer must start checks for a fork."
            )
        files.require_reader(started_by)
        current = await db.get(User, started_by.id, populate_existing=True)
        if not current:
            raise HTTPException(403, "A current reviewer is required.")
        files.require_reader(current)
        role = UserRole.QA_LEAD if snapshot.is_fork else UserRole.QA_ENGINEER
        if not await holds_role_for_project_write(db, current, attempt.project, role):
            raise HTTPException(403, "Insufficient project access to start checks.")
    return _Plan(
        request.repository,
        request.provider,
        request.number,
        snapshot.id,
        snapshot.is_fork,
        row.head_sha,
        row.base_sha,
        row.path,
        row.content,
        row.digest,
        tuple(policy.excluded_paths),
        sponsor.id,
        policy.target_hash,
    )


async def _source(
    sessions: async_sessionmaker[AsyncSession], attempt: Attempt, plan: _Plan
) -> PythonChangeSource:
    if plan.provider == "gitlab":
        return await gitlab_change_source.for_project(
            sessions, attempt.project, plan.repository, excluded_paths=plan.exclusions
        )
    if plan.provider != "github":
        raise change_snapshots.StaleSnapshot
    return await github_change_source.for_project(
        sessions, attempt.project, plan.repository, excluded_paths=plan.exclusions
    )


async def acquire(
    sessions: async_sessionmaker[AsyncSession],
    attempt: Attempt,
    *,
    started_by: User | None = None,
    base: bool = False,
) -> tuple[pytest_sandbox.SandboxInput, FetchedChange, _Plan]:
    """Only an authenticated action may supply started_by. Never read it from the model."""
    async with sessions.begin() as db:
        plan = await _plan(db, attempt, started_by)
    async with asyncio.timeout(120):
        source = await _source(sessions, attempt, plan)
        tree = await source.python_tree(
            plan.repository, plan.base if base else plan.head
        )
        fetched = await source.read(plan.repository, plan.number)
        latest = fetched.change
    if (
        latest.provider,
        latest.repository,
        latest.number,
        latest.head_sha,
        latest.base_sha,
        latest.is_fork,
    ) != (
        plan.provider,
        plan.repository,
        plan.number,
        plan.head,
        plan.base,
        plan.fork,
    ) or latest.state not in {"open", "merged"}:
        raise change_snapshots.StaleSnapshot
    async with sessions.begin() as db:
        if await _plan(db, attempt, started_by) != plan:
            raise change_snapshots.StaleSnapshot
    changed = tuple(
        (item.path, start, value)
        for item in fetched.files
        if not base and not item.omitted and item.path in tree
        for piece in changed_pieces(item)
        if piece.kind == "added"
        for start, value in enumerate(piece.text.split("\n"), piece.first)
    )
    job = pytest_sandbox.SandboxInput(tree, plan.target, plan.content, changed=changed)
    job.packet()
    return job, fetched, plan


async def prepare(
    sessions: async_sessionmaker[AsyncSession],
    attempt: Attempt,
    *,
    started_by: User | None = None,
    base: bool = False,
) -> pytest_sandbox.SandboxInput:
    job, _, _ = await acquire(sessions, attempt, started_by=started_by, base=base)
    return job


async def revalidate(
    db: AsyncSession, attempt: Attempt, started_by: User | None, expected: _Plan
) -> None:
    if await _plan(db, attempt, started_by) != expected:
        raise change_snapshots.StaleSnapshot
