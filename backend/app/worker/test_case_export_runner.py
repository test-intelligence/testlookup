"""TM-2 E4: the background test-case export worker and its janitor. They own every commit.

The ``subject_rights_runner`` shape over ``test_case_export_jobs``; the service
(``services/test_case_export_job_service.py``) only stages.

* **claim first**, committed before any work: a message delivered twice sees the row ``running`` (or finished)
  and does nothing (``skipped``);
* **read** on ONE read-only ``REPEATABLE READ`` snapshot session, as the requester (their access to the project
  and what ``owner=me`` means are decided again here, not trusted from the request). The snapshot is ended as
  soon as the rows are read: nothing after it holds a connection while it renders or stores, so the job fits
  a worker pool of 1 + 1;
* **store**: the object's key is committed on a short session BEFORE the upload, so a crash at any later point
  leaves a row that names the object for the janitor;
* **outcome** (``succeeded``, ``expires_at`` = +24 h) in one commit on a fresh session;
* **failure** recorded AFTER the work's session is gone, on a FRESH session: ``failed`` with its sentence;
* **janitor**: ``sweep`` committed (expiry, files of failed / expired exports, a stale ``running`` export →
  ``interrupted``); then a QUEUED export older than ``QUEUED_REDISPATCH_MINUTES`` (its message was lost) is
  sent again at most ``REDISPATCH_MAX`` times, then failed ``interrupted``.

The job catches its own failures, so Celery reports success for a failed job; the log lines (job id, code) tell
them apart. Log lines carry ids, kinds, formats, codes and counts: never a filter value, a key or a name.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import structlog

from app.services import test_case_export_job_service as jobs
from app.services import test_case_export_job_vocab as vocab

logger = structlog.get_logger(__name__)

#: ``SET TRANSACTION`` for the export's snapshot: one consistent view, and Postgres refuses any write on it.
SNAPSHOT_SQL = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
#: The janitor reads at most this many rows per step and run (the rest wait for the next hour).
REDISPATCH_LIMIT = 200


class ExportFailed(Exception):
    """The export cannot be finished: ``code`` is a ``vocab.ERROR_SENTENCES`` key, ``params`` fill its sentence."""

    def __init__(self, code: str, **params: Any) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


def _factory(session_factory: Optional[Callable[[], Any]]) -> Callable[[], Any]:
    if session_factory is not None:
        return session_factory
    from app.db.postgres import get_session_factory

    return get_session_factory()


def _storage(storage: Any) -> Any:
    if storage is not None:
        return storage
    from app.db.storage import get_storage_provider

    return get_storage_provider()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dialect(session: Any) -> str:
    """The session's dialect name (the snapshot's ``SET TRANSACTION`` is Postgres syntax)."""
    try:
        return str(session.get_bind().dialect.name)
    except Exception:  # noqa: BLE001 - a session double has no bind
        return ""


def storage_key(project_id: Any, job_id: Any, fmt: str) -> str:
    """Where a job's file is kept: one object per job, under its project."""
    return f"{vocab.STORAGE_PREFIX}/{project_id}/{job_id}.{vocab.EXTENSIONS[fmt]}"


def render(kind: str, fmt: str, found: Any, *, project_id: Any) -> bytes:
    """The file of a job: the direct exports' own serializers over what :func:`_read` found."""
    from app.services import test_case_export_service as cases_export
    from app.services import test_management_data_export as data_export

    if kind == vocab.KIND_AUDIT:
        content: bytes = found.render(fmt)
        return content
    if kind == vocab.KIND_CASES:
        return cases_export.render(fmt, found, project_id=project_id)
    return data_export.render(data_export.history_table_of(found, project_id=project_id), fmt)


async def _record_failure(session_factory: Callable[[], Any], job_id: uuid.UUID, code: str, **fmt: Any) -> None:
    """``failed`` with its sentence, on a FRESH session (the work's session is gone)."""
    async with session_factory() as db:
        await jobs.mark_failed(db, job_id, code=code, now=_now(), **fmt)
        await db.commit()


async def _set_storage_key(session_factory: Callable[[], Any], job_id: uuid.UUID, key: str) -> None:
    """Name the object on the row, committed before the upload (never returned, never logged)."""
    from sqlalchemy import update

    from app.models.postgres import TestCaseExportJob

    async with session_factory() as db:
        await db.execute(
            update(TestCaseExportJob).where(TestCaseExportJob.id == job_id).values(storage_key=key)
            .execution_options(synchronize_session=False)
        )
        await db.commit()


async def _read(
    factory: Callable[[], Any], *, project_id: uuid.UUID, requester_id: Optional[uuid.UUID], kind: str,
    filters: dict,
) -> Any:
    """The job's cases (as records), history rows or audit file, read as the requester on one read-only
    snapshot that ends before this returns."""
    from fastapi import HTTPException
    from sqlalchemy import text

    from app.core.deps import resolve_project_scope
    from app.models.postgres import User
    from app.services import test_management_audit_export as audit_export
    from app.services.test_case_export_service import case_records
    from app.services.requirement_traceability_service import traceability_enabled
    from app.services.test_case_field_service import active_fields
    from app.services.test_case_folder_service import folders_enabled

    async with factory() as snapshot:
        try:
            if _dialect(snapshot) == "postgresql":
                await snapshot.execute(text(SNAPSHOT_SQL))
            requester = await snapshot.get(User, requester_id) if requester_id is not None else None
            if requester is None or not requester.is_active:
                raise ExportFailed("requester_gone")
            try:
                await resolve_project_scope(snapshot, requester, str(project_id))
            except HTTPException:
                raise ExportFailed("requester_gone") from None
            try:
                statement = await jobs.filtered_statement(
                    snapshot, requester, kind=kind, project_id=project_id, filters=filters,
                )
            except HTTPException:
                raise ExportFailed("export_build", error_type="FiltersRefused") from None
            total = await jobs.count_rows(snapshot, statement)
            if total > vocab.JOB_MAX_ROWS:
                raise ExportFailed(
                    "job_too_large", count=f"{total:,}", noun=vocab.ROW_NOUNS[kind], limit=f"{vocab.JOB_MAX_ROWS:,}",
                )
            if kind == vocab.KIND_AUDIT:
                return await audit_export.read_file(
                    snapshot, project_id=project_id, filters=filters, limit=vocab.JOB_MAX_ROWS,
                )
            found = (await snapshot.execute(statement)).all()
            if kind != vocab.KIND_CASES:
                return list(found)
            return await case_records(
                snapshot, found, folders=await folders_enabled(snapshot, project_id=project_id, user=requester),
                fields=await active_fields(snapshot, project_id, requester),
                requirements=await traceability_enabled(snapshot, project_id=project_id, user=requester),
            )
        finally:
            # End the snapshot here: rendering and storing must not hold its connection.
            await snapshot.rollback()


async def run_export_job(
    job_id: Any, *, storage: Any = None, session_factory: Optional[Callable[[], Any]] = None,
) -> str:
    """The export worker's whole job; returns ``succeeded`` / ``failed`` / ``skipped`` (nothing to claim)."""
    from app.services.compliance_pack_service import COMPLIANCE_BUCKET

    factory = _factory(session_factory)
    job_id = uuid.UUID(str(job_id))
    async with factory() as db:
        claimed = await jobs.claim(db, job_id)
        if claimed is None:
            await db.commit()
            logger.info("test_case_export_nothing_to_claim", job_id=str(job_id))
            return "skipped"
        # Read before the commit: nothing below loads from this session again.
        project_id, requester_id = claimed.project_id, claimed.requested_by_id
        kind, fmt, filters = claimed.kind, claimed.format, dict(claimed.filters or {})
        await db.commit()

    try:
        found = await _read(factory, project_id=project_id, requester_id=requester_id, kind=kind, filters=filters)
        try:
            body = await asyncio.to_thread(render, kind, fmt, found, project_id=project_id)
        except Exception as exc:  # noqa: BLE001 - only the type name reaches the job row
            raise ExportFailed("export_build", error_type=type(exc).__name__) from exc
        key = storage_key(project_id, job_id, fmt)
        try:
            await _set_storage_key(factory, job_id, key)
            await _storage(storage).put_object(key, body, vocab.MEDIA_TYPES[fmt], bucket=COMPLIANCE_BUCKET)
        except Exception as exc:  # noqa: BLE001 - only the type name reaches the job row
            raise ExportFailed("export_write", error_type=type(exc).__name__) from exc
    except ExportFailed as failed:
        await _record_failure(factory, job_id, failed.code, **failed.params)
        logger.warning("test_case_export_job_failed", job_id=str(job_id), code=failed.code,
                       error_type=failed.params.get("error_type"))
        return "failed"
    except Exception as exc:  # noqa: BLE001 - only the type name reaches the job row
        await _record_failure(factory, job_id, "export_build", error_type=type(exc).__name__)
        logger.warning("test_case_export_job_failed", job_id=str(job_id), code="export_build",
                       error_type=type(exc).__name__)
        return "failed"

    async with factory() as db:
        await jobs.finish(
            db, job_id, key=key, size=len(body), rows=len(found), now=_now(),
            manifest=found.manifest if kind == vocab.KIND_AUDIT else None,
        )
        await db.commit()
    logger.info("test_case_export_job_succeeded", job_id=str(job_id), project_id=str(project_id), kind=kind,
                format=fmt, rows=len(found), bytes=len(body))
    return "succeeded"


# ── dispatch and the janitor ─────────────────────────────────────────────────


def task_payload(job_id: Any) -> dict[str, Any]:
    """What the Celery task is sent (``test_test_case_export_jobs.py`` binds it to the task's real signature)."""
    return {"job_id": str(job_id)}


def _task() -> Any:
    from app.worker.tasks import export_test_cases_job

    return export_test_cases_job


def dispatch(job_id: Any, *, task: Any = None) -> bool:
    """Send the job to a worker, after the route's commit. False when the broker refused: the job stays
    ``queued`` and the janitor sends it again."""
    try:
        (task or _task()).apply_async(kwargs=task_payload(job_id))
        return True
    except Exception as exc:  # noqa: BLE001 - still queued: the janitor re-sends it
        logger.warning("test_case_export_dispatch_failed", job_id=str(job_id), error_type=type(exc).__name__)
        return False


async def _redispatch(session_factory: Callable[[], Any], *, now: datetime, task: Any) -> dict[str, int]:
    """Stage + commit the re-dispatch decisions, THEN send (a worker must never be handed a row it cannot see):
    a queued export past ``QUEUED_REDISPATCH_MINUTES`` gets ``attempts + 1`` (guarded on the value read) and is
    sent again, at most ``REDISPATCH_MAX`` times, then ``failed`` ``interrupted``."""
    from sqlalchemy import select, update

    from app.models.postgres import TestCaseExportJob as Job

    out = {"redispatched": 0, "interrupted_queued": 0, "redispatch_failed": 0}
    resend: list[uuid.UUID] = []
    queued_before = now - timedelta(minutes=vocab.QUEUED_REDISPATCH_MINUTES)
    async with session_factory() as db:
        waiting = (await db.execute(
            select(Job.id, Job.attempts)
            .where(Job.status == jobs.QUEUED, Job.requested_at <= queued_before)
            .order_by(Job.requested_at).limit(REDISPATCH_LIMIT)
        )).all()
        for job_id, attempts in waiting:
            guard = (Job.id == job_id, Job.status == jobs.QUEUED, Job.attempts == attempts)
            if int(attempts or 0) >= vocab.REDISPATCH_MAX:
                result = await db.execute(update(Job).where(*guard).values(
                    status=jobs.FAILED, error_code="interrupted", error=vocab.sentence("interrupted"),
                    finished_at=now,
                ).returning(Job.id).execution_options(synchronize_session=False))
                out["interrupted_queued"] += len(result.all())
                continue
            result = await db.execute(update(Job).where(*guard).values(attempts=Job.attempts + 1)
                                      .returning(Job.id).execution_options(synchronize_session=False))
            if result.first() is not None:
                resend.append(job_id)
        await db.commit()
    for job_id in resend:
        if dispatch(job_id, task=task):
            out["redispatched"] += 1
        else:
            out["redispatch_failed"] += 1
    return out


async def run_sweep(
    *, now: Optional[datetime] = None, storage: Any = None, session_factory: Optional[Callable[[], Any]] = None,
    task: Any = None,
) -> dict[str, int]:
    """The hourly janitor (beat ``sweep-test-case-export-jobs``). Never raises out: a fault leaves its rows for
    the next hour. The ONLY expiry path: no GET expires anything."""
    factory = _factory(session_factory)
    at = now or _now()
    summary: dict[str, int] = {}
    try:
        async with factory() as db:
            summary.update(await jobs.sweep(db, _storage(storage), now=at))
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("test_case_export_sweep_failed", step="sweep", error_type=type(exc).__name__)
    try:
        summary.update(await _redispatch(factory, now=at, task=task))
    except Exception as exc:  # noqa: BLE001
        logger.warning("test_case_export_sweep_failed", step="redispatch", error_type=type(exc).__name__)
    logger.info("test_case_export_jobs_swept", **summary)
    return summary
