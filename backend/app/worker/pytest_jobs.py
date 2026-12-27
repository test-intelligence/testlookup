"""Dedicated worker. Never mount the container runtime into the web service.

Run with python -m app.worker.pytest_jobs. SIGTERM leaves the job to expire.
No automatic retry after a process loss or an ambiguous provider response.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from app.db.postgres import get_session_factory
from app.models.postgres import GeneratedTestJob as Job, ManagedTestCase as Case, User
from app.services import (
    change_snapshots,
    github_change_source,
    gitlab_change_source,
    pr_draft_model,
    pytest_author as author,
    pytest_author_jobs,
    pytest_check_jobs,
    pytest_dispatch as jobs,
    pytest_kubernetes,
    pytest_sandbox,
    pytest_workspace,
)


async def _guard(sessions: jobs.Sessions, job_id: UUID) -> tuple[jobs.Plan, User, Job]:
    async with sessions.begin() as db:
        row = await db.get(Job, job_id)
        if (
            not row
            or row.state != "running"
            or row.updated_at + jobs.RUN <= datetime.now(UTC)
        ):
            raise change_snapshots.StaleSnapshot
        user = await db.get(User, row.user_id)
        case = await db.get(Case, row.case_id)
        if not user or not case or case.project_id != row.project_id:
            raise change_snapshots.StaleSnapshot
        plan = await jobs.authorize(db, case, user)
        if plan.snapshot != row.snapshot_id or plan.digest() != row.binding:
            raise change_snapshots.StaleSnapshot
        return plan, user, row


@dataclass
class _Writer:
    """One metered client per request. Revalidate even before the one optional correction."""

    sessions: jobs.Sessions
    job_id: UUID
    model: pr_draft_model.DraftModel | None = None

    async def write(self, request: author.AuthorInput) -> author.Proposal:
        plan, _, row = await _guard(self.sessions, self.job_id)
        if (
            row.file_id
            or request.project != plan.project
            or request.snapshot != plan.snapshot
            or (
                tuple((case.id, case.version) for case in request.cases)
                != ((plan.case, plan.version),)
            )
        ):
            raise change_snapshots.StaleSnapshot
        if self.model is None:
            self.model = await pr_draft_model.DraftModel.for_project(plan.project)
        if self.model.calls >= 2:
            raise change_snapshots.StaleSnapshot
        return await author.PytestAuthor(self.model).write(request)


def runner(plan: jobs.Plan) -> pytest_sandbox.Runner:
    if plan.runtime == "docker":
        return pytest_sandbox.DockerRunner(plan.image)
    if plan.runtime == "kubernetes":
        return pytest_kubernetes.KubernetesRunner(plan.image)
    raise pytest_sandbox.UnsafeWorkspace("Unknown runtime.")


async def _execute(writer: _Writer) -> str:
    sessions = writer.sessions
    plan, user, row = await _guard(sessions, writer.job_id)
    runtime = runner(plan)
    if row.file_id and row.revision:
        attempt = pytest_workspace.Attempt(
            plan.project, plan.case, row.file_id, row.revision
        )
    else:
        reader = (
            gitlab_change_source if plan.provider == "gitlab" else github_change_source
        )
        async with asyncio.timeout(120):
            source = await reader.for_project(
                sessions,
                plan.project,
                plan.repository,
                excluded_paths=plan.paths,
                excluded_bots=plan.bots,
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
        answer = await pytest_author_jobs.write_for_cases(
            sessions, plan.project, plan.snapshot, (plan.case,), fetched, writer
        )
        if not answer.ids:
            return "filtered"
        attempt = pytest_workspace.Attempt(plan.project, plan.case, answer.ids[0], 1)
        await _guard(sessions, writer.job_id)
    evidence = await pytest_check_jobs.evaluate_file(
        sessions,
        attempt,
        runtime,
        started_by=user,
        retry_author=None if row.file_id else writer,
    )
    if evidence.checks.bug:
        return "possible_bug"
    return "ready" if evidence.checks.passed() else "filtered"


async def _finish(writer: _Writer, outcome: str) -> None:
    async with writer.sessions.begin() as db:
        row = await db.get(Job, writer.job_id, with_for_update=True)
        if not row or row.state != "running":
            return
        await jobs.finish(db, row, outcome, writer.model)


async def run_one(sessions: jobs.Sessions) -> str:
    if not jobs.configured():
        return "disabled"
    job_id = await jobs.claim(sessions)
    if not job_id:
        return "idle"
    writer = _Writer(sessions, job_id)
    try:
        async with asyncio.timeout(jobs.RUN.total_seconds() - 60):
            outcome = await _execute(writer)
    except Exception:
        # Provider and host exceptions may contain source, URLs or credentials.
        outcome = "failed"
    await _finish(writer, outcome)
    return outcome


async def main() -> None:
    if not jobs.configured():
        raise SystemExit("Configure an isolated runtime and pinned pytest image first.")
    while True:
        if await run_one(get_session_factory()) == "idle":
            await asyncio.sleep(5)


if __name__ == "__main__":
    from app.worker.loop_runner import run_async

    run_async(main(), close_on_exit=True)
