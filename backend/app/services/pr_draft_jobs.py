"""Execute an isolated pull request drafting attempt on the AI queue."""

from __future__ import annotations

import asyncio
import time

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.postgres import ChangeRequestSettings, ChangeSnapshot
from app.services import (
    change_snapshots as snapshots,
    github_change_source,
    gitlab_change_source,
    draft_hosts,
    pr_draft_author,
    pr_draft_generation as generation,
    pr_draft_material,
    pr_draft_model,
    pr_draft_persistence,
    pr_draft_replacement,
    pr_draft_queue as queue,
)
from app.services.case_generation import UNAVAILABLE, UNPRICED
from app.services.change_source import ChangeUnavailable, FetchedChange, delivery_branch
from app.services.llm_cost_reservation import CostCapExceeded
from app.services.llm_factory import PipelineBudgetExceeded
from app.services.pr_draft_queue import Sessions, Work
from app.services.url_safety import offline_git_origins

BUDGET = "Budget reached"
STALE = "The pull request or its settings changed. Refresh before retrying."


async def _guard(db: AsyncSession, work: Work) -> ChangeSnapshot:
    await pr_draft_author.resolve_author(db, work.project)
    policy = await db.get(ChangeRequestSettings, work.project)
    if not policy or not work.matches(policy):
        raise snapshots.StaleSnapshot
    request, row = await snapshots.lock_current(
        db, work.project, work.snapshot, work.revision
    )
    integration = await draft_hosts.get(db, work.project, work.provider)
    if not integration or not draft_hosts.matches(
        integration, request.provider, request.repository, request.number, request.url
    ):
        raise snapshots.StaleSnapshot
    if row.generation_deadline != work.deadline:
        raise snapshots.StaleSnapshot
    return row


async def _read(sessions: Sessions, work: Work) -> tuple[FetchedChange, int]:
    async with asyncio.timeout(120):
        from app.services import bitbucket_integration as bitbucket

        if work.provider in bitbucket.EDITIONS:
            source = await bitbucket.for_project(
                sessions,
                work.project,
                work.repository,
                provider=work.provider,
                expected=work.target,
                excluded_paths=work.paths,
                excluded_bots=work.bots,
            )
        else:
            reader = (
                gitlab_change_source
                if work.provider == "gitlab"
                else github_change_source
            )
            source = await reader.for_project(
                sessions,
                work.project,
                work.repository,
                excluded_paths=work.paths,
                excluded_bots=work.bots,
            )
        fetched = await source.read(work.repository, work.number)
    if work.provider == "github" and delivery_branch(fetched.head_branch):
        raise snapshots.StaleSnapshot
    info = fetched.change
    if (info.provider, info.repository, info.number) != (
        work.provider,
        work.repository,
        work.number,
    ):
        raise ChangeUnavailable("The host returned a different change.")
    async with sessions.begin() as db:
        row = await _guard(db, work)
        current = await snapshots.observe(db, work.project, info)
        changed = current.id != work.snapshot or current.revision != work.revision
        if not changed and row.state == "fetching":
            await snapshots.advance(
                db, work.project, work.snapshot, work.revision, "ready", fetched=fetched
            )
        revision = row.revision
    # Commit an authoritative closure or new head before cancelling old work.
    if changed:
        raise snapshots.StaleSnapshot
    return fetched, revision


async def _generate(
    sessions: Sessions, work: Work, model: pr_draft_model.DraftModel
) -> str:
    fetched, revision = await _read(sessions, work)
    context = await pr_draft_material.collect_context(
        sessions,
        work.project,
        work.snapshot,
        revision,
        fetched,
        byte_budget=model.context_budget(),
    )
    async with sessions.begin() as db:
        author = await pr_draft_author.resolve_author(db, work.project)
        row = await snapshots.advance(
            db, work.project, work.snapshot, revision, "generating"
        )
        await pr_draft_replacement.reconcile(
            db, row, author, context, fetched, replacing=False
        )
        args = work.project, work.snapshot, row.revision, context

    async def invoke(system: str, user: str) -> str:
        if await pr_draft_model.configured_endpoint() != model.endpoint:
            raise pr_draft_model.ModelRefused(UNAVAILABLE)
        async with sessions.begin() as db:
            await generation.require_generation(db, *args)
        return await model(system, user)

    async def finish(db: AsyncSession, saved: ChangeSnapshot) -> None:
        if saved.generation_deadline != work.deadline:
            raise snapshots.StaleSnapshot
        await queue.record(
            db, saved, work.project, work.number, saved.state, model=model
        )

    answer = await generation.generate_for_snapshot(sessions, *args, invoke)
    result = await pr_draft_persistence.save_drafts(
        sessions,
        *args,
        answer,
        model=model.endpoint.model,
        call=invoke,
        fetched=fetched,
        on_saved=finish,
    )
    return "drafted" if result.case_ids else "no_tests"


def _failure(exc: Exception, provider: str = "github") -> tuple[str, str]:
    # Neither GitHub errors nor provider exceptions may reach the broker,
    # snapshot, ledger or metrics. Only fixed diagnostics from our guards.
    if isinstance(exc, (CostCapExceeded, PipelineBudgetExceeded)):
        return "budget", BUDGET
    if isinstance(exc, pr_draft_model.ModelRefused):
        return ("unpriced" if str(exc) == UNPRICED else "unavailable"), str(exc)
    if isinstance(exc, pr_draft_author.DraftAuthorBlocked):
        return "inactive", str(exc)
    if isinstance(exc, snapshots.StaleSnapshot):
        return "stale", STALE
    if isinstance(exc, generation.InvalidDraftOutput):
        return "invalid", generation.INVALID
    if isinstance(exc, ChangeUnavailable):
        if provider in {"bitbucket_dc", "bitbucket_cloud"}:
            return (
                "bitbucket",
                "Could not refresh the pull request. Check Bitbucket access.",
            )
        if provider == "gitlab":
            return "gitlab", "Could not refresh the merge request. Check GitLab access."
        return "github", "Could not refresh the pull request. Check GitHub access."
    if isinstance(exc, TimeoutError):
        return "timeout", "Generation timed out. Check usage before retrying."
    return "error", "Generation failed. Check project settings before retrying."


async def run_one(sessions: Sessions) -> str:
    await queue.recover(sessions)
    if settings.AI_OFFLINE_MODE and not (
        offline_git_origins("github")
        or offline_git_origins("gitlab")
        or offline_git_origins("bitbucket")
    ):
        return "offline"
    work = await queue.claim(sessions)
    if not work:
        return "idle"
    started = time.monotonic()
    model = None
    try:
        async with asyncio.timeout(780):
            async with sessions.begin() as db:
                await _guard(db, work)
            model = await pr_draft_model.DraftModel.for_project(work.project)
            outcome = await _generate(sessions, work, model)
    except Exception as exc:
        outcome, reason = _failure(exc, work.provider)
        async with sessions.begin() as db:
            row = await db.get(ChangeSnapshot, work.snapshot, with_for_update=True)
            if row is None or row.generation_deadline != work.deadline:
                return "stale"
            if row.attempt == work.attempt:
                snapshots.fail_job(row, reason)
            await queue.record(
                db,
                row,
                work.project,
                work.number,
                outcome,
                model=model,
                attempt=work.attempt,
            )
    queue.observe(outcome, time.monotonic() - started)
    return outcome
