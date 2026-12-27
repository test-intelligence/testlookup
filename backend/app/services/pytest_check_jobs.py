"""Persist worker outcomes atomically. At most one author revision before review."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.postgres import User
from app.services import (
    change_snapshots,
    generated_test_files as files,
    pytest_author as writer,
    pytest_author_jobs as author_jobs,
    pytest_quality as quality,
    pytest_workspace as workspace,
)
from app.services import pytest_bug_reports as bugs
from app.services.change_source import ChangeUnavailable
from app.services.pytest_sandbox import Runner, UnsafeWorkspace, Outcome


def _reason(evidence: quality.Evidence) -> writer.Failure | None:
    """Never send tool output to the model or rewrite a possible product failure."""
    if evidence.repeated_failure:
        return None
    checks = evidence.checks
    if checks.discovery == "failed":
        return "discovery"
    if checks.stability == "failed":
        return "stability"
    if checks.mutation == "failed":
        return "mutation"
    if checks.added_value == "failed":
        return "added_value"
    return None


async def _compare_base(
    sessions: async_sessionmaker[AsyncSession],
    attempt: workspace.Attempt,
    started_by: User | None,
    runner: Runner,
    name: str,
) -> Outcome:
    """Compare the same file and assertion on the pinned base. Missing code is unknown."""
    try:
        async with asyncio.timeout(300):
            base = await workspace.prepare(
                sessions, attempt, started_by=started_by, base=True
            )
            base = replace(base, expected_name=name)
            if await runner.run(base, collect=True) != "passed":
                return "not_checked"
            repeats = [await runner.run(base, seed=i) for i in range(quality.REPEATS)]
            return repeats[0] if len(set(repeats)) == 1 else "not_checked"
    except ChangeUnavailable, TimeoutError, UnsafeWorkspace, OSError:
        return "not_checked"


async def evaluate_file(
    sessions: async_sessionmaker[AsyncSession],
    attempt: workspace.Attempt,
    runner: Runner,
    *,
    started_by: User | None = None,
    retry_author: writer.TestAuthor | None = None,
) -> quality.Evidence:
    """The dispatcher owns the author and runtime. Neither comes from an API payload."""
    job, fetched, plan = await workspace.acquire(
        sessions, attempt, started_by=started_by
    )
    evidence = await quality.measure(job, runner)
    citation = None
    base: Outcome = "not_checked"
    if evidence.repeated_failure:
        async with sessions.begin() as db:
            await workspace.revalidate(db, attempt, started_by, plan)
            source = await bugs.intent(db, attempt.case, plan.head)
            if source:
                citation = source.id
        if citation:
            base = await _compare_base(
                sessions, attempt, started_by, runner, evidence.test_name
            )
    reason = _reason(evidence)
    request = None
    args = attempt.project, plan.snapshot, (attempt.case,), fetched
    async with sessions.begin() as db:
        await workspace.revalidate(db, attempt, started_by, plan)
        if citation and await bugs.intent(
            db, attempt.case, plan.head, citation, lock=True
        ):
            evidence.checks.bug = bugs.Report(citation=citation, base_result=base)
        if reason and retry_author and attempt.revision == 1:
            request, policy = await author_jobs.prepare(db, *args)
        await files.record_checks(
            db,
            attempt.project,
            attempt.case,
            attempt.file,
            revision=attempt.revision,
            digest=plan.digest,
            results=evidence.checks,
            test_name=evidence.test_name,
            class_name=evidence.class_name,
        )
    if not request or not retry_author:
        return evidence

    # The failed revision above is committed before the model call. A duplicate
    # worker cannot repeat the call and a timeout leaves a hidden failed file.
    correction = writer.sanitized(
        replace(
            request, reason=reason, previous=job.content, correction_target=job.target
        )
    )
    async with asyncio.timeout(writer.TIME_LIMIT):
        answer = await retry_author.write(correction)
    parsed = writer.parse(answer.model_dump_json(), correction)
    if not parsed.files or parsed.files[0].path != job.target:
        return evidence
    replacement = parsed.files[0].content
    digest = files.validate_source(job.target, replacement)
    if digest == plan.digest:
        return evidence
    async with sessions.begin() as db:
        if await author_jobs.prepare(db, *args) != (request, policy):
            raise change_snapshots.StaleSnapshot
        _, row = await files.locked_file(
            db,
            attempt.project,
            attempt.case,
            attempt.file,
            attempt.revision + 1,
            visible=False,
        )
        if row.review_visible or row.state != "failed" or row.digest != plan.digest:
            raise change_snapshots.StaleSnapshot
        row.content = replacement
        row.digest = digest
        row.checked_digest = row.test_fingerprint = None
        row.checks = {}
        row.revision += 1
        row.state = "pending"
        retry = replace(attempt, revision=row.revision)
    return await evaluate_file(sessions, retry, runner, started_by=started_by)
