"""Background test-case export jobs (TM-2 E4): create, claim, finish, fail, read, sweep.

Stage-only (``STAGE_ONLY_SERVICES``): every function flushes at most. The router
(``routers/test_case_export_jobs.py``) and the runner
(``worker/test_case_export_runner.py``) own the commits: the route commits, THEN
enqueues, so a worker is never handed a job id it cannot see.

The read rule lives in :func:`load_job_for`: a job is readable by the account
that asked for it, while that account can still read the job's project. Every
other answer (an unknown id, another person's job, a project the account has
left) is the SAME 404 ``job_not_found``. A read never writes.

Log lines carry job / project ids, kinds, formats, statuses, codes and counts;
never a filter value, a storage key or a file name.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional, Sequence

import structlog
from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import ManagedTestCase, TestCaseExportJob, User
from app.services import test_case_export_job_vocab as vocab
from app.services.test_case_export_job_vocab import (
    EXPIRED,
    FAILED,
    KIND_AUDIT,
    KIND_CASES,
    KIND_HISTORY,
    LIVE_STATUSES,
    QUEUED,
    RUNNING,
    SUCCEEDED,
)

_slog = structlog.get_logger(__name__)

#: The list filters a job keeps, as the list route names them: these repeat, the rest are single values.
LIST_FILTERS: tuple[str, ...] = ("status", "test_type", "priority", "custom_field")
TEXT_FILTERS: tuple[str, ...] = ("search", "owner", "automation", "requirement", "folder", "suite_name")


class ExportRunning(Exception):
    """``uq_tcej_one_live`` tripped: this person already has a queued / running export of this project."""

    def __init__(self, job_id: Optional[uuid.UUID]) -> None:
        super().__init__("export_running")
        self.job_id = job_id


def _now() -> datetime:
    return datetime.now(timezone.utc)


def job_not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=vocab.error_detail("job_not_found"))


def clean_filters(given: Mapping[str, Any], *, kind: str = KIND_CASES) -> dict:
    """The filters of the case list (or of the audit trail) as a job row keeps them: only the known names, no
    empty value."""
    if kind == KIND_AUDIT:
        from app.services import test_management_audit_export as audit_export  # noqa: PLC0415

        return audit_export.clean_filters(given)
    kept: dict[str, Any] = {}
    for name in LIST_FILTERS:
        values = [str(value) for value in (given.get(name) or []) if str(value).strip()]
        if values:
            kept[name] = values
    for name in TEXT_FILTERS:
        value = given.get(name)
        if isinstance(value, str) and value.strip():
            kept[name] = value
    if "folder" in kept and given.get("subfolders") is False:
        kept["subfolders"] = False
    if isinstance(given.get("ai_generated"), bool):     # False is a filter too: the cases a person wrote
        kept["ai_generated"] = given["ai_generated"]
    return kept


async def filtered_statement(
    db: AsyncSession, user: User, *, kind: str, project_id: uuid.UUID, filters: Mapping[str, Any],
) -> Any:
    """The rows a job of ``kind`` writes: the direct exports' own statements under the given filters.

    ``user`` decides what ``owner=me`` means; an unknown filter value is the
    list route's own 422. Used by the route (to count before it queues) and by
    the worker (to read), so the two cannot disagree about what was asked.
    """
    from app.services import test_case_export_service as cases_export  # noqa: PLC0415
    from app.services import test_management_data_export as data_export  # noqa: PLC0415
    from app.services.test_management_service import (  # noqa: PLC0415
        apply_case_list_filters,
        managed_case_search_clause,
        parse_case_list_filters,
    )

    if kind == KIND_AUDIT:
        from app.core.agent_principals import is_agent
        from app.services import test_management_audit_export as audit_export  # noqa: PLC0415
        if is_agent(user):
            from app.services.agent_case_visibility import require_safe_access
            await require_safe_access(db, project_id)
        return audit_export.selection(project_id, filters)
    parsed, _single = await parse_case_list_filters(
        db, user, project_id=project_id, status=filters.get("status"), test_type=filters.get("test_type"),
        priority=filters.get("priority"), owner=filters.get("owner"), automation=filters.get("automation"),
        requirement=filters.get("requirement"), folder=filters.get("folder"),
        subfolders=filters.get("subfolders", True), custom_field=filters.get("custom_field"),
        suite_name=filters.get("suite_name"), ai_generated=filters.get("ai_generated"),
    )
    statement = cases_export.case_export_statement() if kind == KIND_CASES else data_export.history_statement()
    # A queued worker has its own session, independent of the authenticated request.
    from app.core.agent_principals import is_agent
    if is_agent(user):
        from app.services.agent_case_visibility import require_safe_access
        await require_safe_access(db, project_id)
        statement = statement.where(
            ManagedTestCase.pr_draft_decision.is_(None) | (ManagedTestCase.pr_draft_decision == "accepted"),
            ManagedTestCase.hidden_from_agents.is_(False),
        )
    statement = apply_case_list_filters(statement.where(ManagedTestCase.project_id == project_id), parsed)
    search = filters.get("search")
    if isinstance(search, str) and search:
        statement = statement.where(managed_case_search_clause(search, requirements=True))
    return statement


async def count_rows(db: AsyncSession, statement: Any) -> int:
    total = (await db.execute(select(func.count()).select_from(statement.order_by(None).subquery()))).scalar()
    return int(total or 0)


async def _live_id(db: AsyncSession, requester_id: uuid.UUID, project_id: uuid.UUID) -> Optional[uuid.UUID]:
    result = await db.execute(
        select(TestCaseExportJob.id)
        .where(
            TestCaseExportJob.requested_by_id == requester_id,
            TestCaseExportJob.project_id == project_id,
            TestCaseExportJob.status.in_(LIVE_STATUSES),
        )
        .limit(1)
    )
    return result.scalar_one_or_none()


async def create_job(
    db: AsyncSession, *, project_id: uuid.UUID, actor: User, kind: str, fmt: str, filters: Mapping[str, Any],
) -> TestCaseExportJob:
    """Stage a ``queued`` export. Raises :class:`ExportRunning` (with the live job's id) when this person already
    has one of this project queued / running: checked first, and again by ``uq_tcej_one_live`` for a request
    that raced this one."""
    if kind not in vocab.JOB_KINDS or fmt not in vocab.JOB_FORMATS[kind]:
        raise ValueError(f"unknown export {kind!r} / {fmt!r}")
    running = await _live_id(db, actor.id, project_id)
    if running is not None:
        raise ExportRunning(running)
    job = TestCaseExportJob(
        project_id=project_id, requested_by_id=actor.id, kind=kind, format=fmt, filters=clean_filters(filters, kind=kind),
        status=QUEUED, attempts=0, requested_at=_now(),
    )
    try:
        async with db.begin_nested():
            db.add(job)
            await db.flush()
    except IntegrityError:
        raise ExportRunning(await _live_id(db, actor.id, project_id)) from None
    _slog.info("test_case_export_job_created", job_id=str(job.id), kind=kind, format=fmt, project_id=str(project_id))
    return job


# ── the worker's transitions (the runner commits each) ───────────────────────


async def claim(db: AsyncSession, job_id: uuid.UUID) -> Optional[TestCaseExportJob]:
    """``queued`` → ``running``. ``None`` when there is nothing to do (already running, finished or gone), so a
    message delivered twice is a no-op. The runner commits the claim before any work."""
    now = _now()
    result = await db.execute(
        update(TestCaseExportJob)
        .where(TestCaseExportJob.id == job_id, TestCaseExportJob.status == QUEUED)
        .values(status=RUNNING, started_at=func.coalesce(TestCaseExportJob.started_at, now))
        .returning(TestCaseExportJob.id)
        .execution_options(synchronize_session=False)
    )
    claimed = result.scalar_one_or_none()
    if claimed is None:
        return None
    return await db.get(TestCaseExportJob, claimed, populate_existing=True)


async def finish(
    db: AsyncSession, job_id: uuid.UUID, *, key: str, size: int, rows: int, now: datetime,
    manifest: Optional[dict] = None,
) -> None:
    """``succeeded`` with the stored file's facts; downloadable until ``now + EXPORT_TTL_HOURS``."""
    await db.execute(
        update(TestCaseExportJob)
        .where(TestCaseExportJob.id == job_id, TestCaseExportJob.status == RUNNING)
        .values(
            status=SUCCEEDED, storage_key=key, bytes=size, row_count=rows, manifest=manifest, finished_at=now,
            expires_at=now + timedelta(hours=vocab.EXPORT_TTL_HOURS), error_code=None, error=None,
        )
        .execution_options(synchronize_session=False)
    )


async def mark_failed(db: AsyncSession, job_id: uuid.UUID, *, code: str, now: datetime, **fmt: Any) -> None:
    """A live job → ``failed`` with the sentence of ``code`` (a finished job is left as it is)."""
    await db.execute(
        update(TestCaseExportJob)
        .where(TestCaseExportJob.id == job_id, TestCaseExportJob.status.in_(LIVE_STATUSES))
        .values(status=FAILED, error_code=code, error=vocab.sentence(code, **fmt), finished_at=now)
        .execution_options(synchronize_session=False)
    )


# ── reads ────────────────────────────────────────────────────────────────────


async def load_job_for(db: AsyncSession, job_id: uuid.UUID, user: User) -> TestCaseExportJob:
    """The job, for the account that asked for it while it can still read the project; else 404 ``job_not_found``."""
    from app.core.deps import resolve_project_scope  # noqa: PLC0415

    job = await db.get(TestCaseExportJob, job_id)
    if job is None or job.requested_by_id is None or job.requested_by_id != user.id:
        raise job_not_found()
    try:
        # Recheck at redemption. A ticket can predate the first private case.
        from app.core.agent_principals import is_agent
        if is_agent(user):
            from app.services.agent_case_visibility import require_safe_access
            await require_safe_access(db, job.project_id)
        await resolve_project_scope(db, user, str(job.project_id))
    except HTTPException:
        raise job_not_found() from None
    return job


async def list_mine(db: AsyncSession, user: User, project_id: uuid.UUID) -> list[TestCaseExportJob]:
    """This account's newest exports of ``project_id`` (``JOBS_LIST_LIMIT``)."""
    result = await db.execute(
        select(TestCaseExportJob)
        .where(TestCaseExportJob.requested_by_id == user.id, TestCaseExportJob.project_id == project_id)
        .order_by(TestCaseExportJob.requested_at.desc(), TestCaseExportJob.id.desc())
        .limit(vocab.JOBS_LIST_LIMIT)
    )
    return list(result.scalars().all())


def file_name(job: TestCaseExportJob) -> str:
    """What the download is called: the kind, the day it finished, the format's extension."""
    day = (job.finished_at or job.requested_at or _now()).astimezone(timezone.utc).strftime("%Y%m%d")
    return f"{vocab.FILE_STEMS[job.kind]}-{day}.{vocab.EXTENSIONS[job.format]}"


def download_refusal(job: TestCaseExportJob, now: datetime) -> Optional[HTTPException]:
    """Why ``job`` cannot be downloaded right now, or None: 409 not ready / failed, 410 expired, 502 no file."""
    def refusal(code: str, http_status: int) -> HTTPException:
        return HTTPException(status_code=http_status, detail=vocab.error_detail(code))

    if job.status in LIVE_STATUSES:
        return refusal("export_not_ready", status.HTTP_409_CONFLICT)
    if job.status == FAILED:
        return refusal("export_failed", status.HTTP_409_CONFLICT)
    if job.status == EXPIRED or job.expires_at is None or job.expires_at <= now:
        return refusal("export_expired", status.HTTP_410_GONE)
    if not job.storage_key:
        return refusal("file_unreadable", status.HTTP_502_BAD_GATEWAY)
    return None


def to_read(job: TestCaseExportJob, *, now: Optional[datetime] = None) -> dict:
    """The job as the API answers it. Never the storage key."""
    at = now or _now()
    expired = job.status == EXPIRED or (
        job.status == SUCCEEDED and (job.expires_at is None or job.expires_at <= at)
    )
    return {
        "id": str(job.id),
        "project_id": str(job.project_id),
        "kind": job.kind,
        "format": job.format,
        "filters": dict(job.filters or {}),
        # A succeeded export past its expiry reads "expired" before the janitor has run.
        "status": EXPIRED if expired else job.status,
        "row_count": job.row_count,
        "bytes": job.bytes,
        "file_name": file_name(job) if job.status == SUCCEEDED and not expired else None,
        "manifest": job.manifest,
        "error_code": job.error_code,
        "error": job.error,
        "requested_at": job.requested_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "expires_at": job.expires_at,
    }


# ── the janitor ──────────────────────────────────────────────────────────────


async def _remove(storage: Any, key: str) -> bool:
    from app.services.retention_export_service import remove_archive  # noqa: PLC0415

    return await remove_archive(storage, key=key)


async def sweep(db: AsyncSession, storage: Any, *, now: datetime, limit: int = 200) -> dict[str, int]:
    """Expire, clean up and report (the only expiry path; no read expires anything). The caller commits.

    * a ``succeeded`` export past ``expires_at`` → ``expired``, its file removed (the key is kept when the
      removal failed, so the next run tries again);
    * a ``failed`` / ``expired`` export that still names a file → the file removed;
    * a ``running`` export older than ``JOB_STALE_MINUTES`` (its worker died) → ``failed`` ``interrupted``.
    """
    out = {"expired": 0, "files_removed": 0, "interrupted": 0}
    Job = TestCaseExportJob

    async def leftovers(where: Sequence[Any]) -> list[tuple[uuid.UUID, Optional[str]]]:
        rows = await db.execute(select(Job.id, Job.storage_key).where(*where).order_by(Job.requested_at).limit(limit))
        return [(row[0], row[1]) for row in rows.all()]

    for job_id, key in await leftovers([Job.status == SUCCEEDED, Job.expires_at <= now]):
        removed = key is None or await _remove(storage, key)
        values: dict[str, Any] = {"status": EXPIRED}
        if removed:
            values["storage_key"] = None
            out["files_removed"] += int(key is not None)
        result = await db.execute(
            update(Job).where(Job.id == job_id, Job.status == SUCCEEDED).values(**values)
            .returning(Job.id).execution_options(synchronize_session=False)
        )
        out["expired"] += len(result.all())
    for job_id, key in await leftovers([Job.status.in_((FAILED, EXPIRED)), Job.storage_key.is_not(None)]):
        if key is not None and await _remove(storage, key):
            await db.execute(update(Job).where(Job.id == job_id).values(storage_key=None)
                             .execution_options(synchronize_session=False))
            out["files_removed"] += 1
    stale = now - timedelta(minutes=vocab.JOB_STALE_MINUTES)
    result = await db.execute(
        update(Job).where(Job.status == RUNNING, Job.started_at <= stale)
        .values(status=FAILED, error_code="interrupted", error=vocab.sentence("interrupted"), finished_at=now)
        .returning(Job.id).execution_options(synchronize_session=False)
    )
    out["interrupted"] = len(result.all())
    return out


__all__ = [
    "EXPIRED", "FAILED", "KIND_AUDIT", "KIND_CASES", "KIND_HISTORY", "LIVE_STATUSES", "QUEUED", "RUNNING", "SUCCEEDED",
    "ExportRunning", "claim", "clean_filters", "count_rows", "create_job", "download_refusal", "file_name",
    "filtered_statement", "finish", "job_not_found", "list_mine", "load_job_for", "mark_failed", "sweep", "to_read",
]
