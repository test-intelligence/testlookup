"""TM-1 I3, I7: the background import worker, the undo worker and their janitor. They own every commit.

The service (``services/test_case_import_job_service.py``) only stages.

* **claim first**, committed before any work: a message delivered twice does nothing (``skipped``);
* **one batch, one session, one transaction**: the cases, what the report says of their rows and the job's
  place in the file are committed together, so the job can stop anywhere and go on after its last batch. No
  session is held while the file is read or parsed, and a batch opens no second one: the job fits a worker
  pool of 1 + 1;
* **a check reads, an import writes**: the check judges every row and writes no case. Applying it judges each
  batch again, against the library as it is by then;
* **a turn is ten minutes**: after it the job goes to the end of the queue, so that other jobs get a worker;
* **cancel** is seen after each batch. The cases already imported stay, and the job says how many;
* **an error** puts the job back in the queue, where it goes on after its last batch. After three without
  getting further it is ``failed``;
* **janitor** (every five minutes): a job whose worker died, a queued job whose message was lost, files that no
  job needs, and checks that nobody applied.

Log lines carry ids, kinds, codes and counts: never a file name, a key or a cell.
"""
from __future__ import annotations

import time
import uuid
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from itertools import batched
from typing import Any, Callable, Optional

import structlog
from fastapi import HTTPException

from app.core.case_import_mapping import NO_TITLE_COLUMN_CODE
from app.core.credential_context import REQUEST_CREDENTIAL_CTX
from app.services import test_case_import_job_service as jobs
from app.services import test_case_import_job_vocab as vocab
from app.services import test_case_import_record as record
from app.services.test_case_import_file import Limits, NoTitleColumn, ParsedImport, is_archive, read_rows

logger = structlog.get_logger(__name__)

#: How long a job waits before it is taken up again after an error.
RETRY_SECONDS = 30
#: What a stage answers when the job's turn is over and there is more to do.
TURN_OVER = "turn_over"
#: A check that was cancelled while it read the last rows: it is over already.
DISCARDED = "discarded"

LIMITS = Limits(
    rows=vocab.JOB_MAX_ROWS, expanded=vocab.JOB_MAX_XLSX_UNCOMPRESSED,
    too_many_rows=vocab.sentence("too_many_rows"), workbook_too_large=vocab.sentence("workbook_too_large"),
    feature_bytes=vocab.JOB_MAX_FEATURE_BYTES, feature_text=vocab.JOB_MAX_BYTES,
    feature_too_large=vocab.sentence("feature_too_large"),
    feature_too_much_text=vocab.sentence("feature_too_much_text"),
    archive_bytes=vocab.JOB_MAX_ARCHIVE_BYTES, archive_too_large=vocab.sentence("archive_too_large"),
)


class ImportFailed(Exception):
    """The job cannot be finished: ``code`` is a ``vocab.SENTENCES`` key, ``params`` fill its sentence."""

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


# ── the stages ───────────────────────────────────────────────────────────────


class _Turn:
    """One worker's turn at one job."""

    def __init__(self, work: jobs.Work, factory: Callable[[], Any], storage: Any, clock: Callable[[], float]) -> None:
        self.work, self.factory, self.storage, self.clock = work, factory, storage, clock
        self.over_at = clock() + vocab.TURN_SECONDS

    async def run(self) -> str:
        stage = {vocab.KIND_CHECK: self.check, vocab.KIND_IMPORT: self.apply, vocab.KIND_UNDO: self.undo}
        return await stage[self.work.kind]()

    async def _file(self) -> bytes:
        from app.services.compliance_pack_service import COMPLIANCE_BUCKET

        try:
            content: bytes = await _storage(self.storage).get_object_content(
                self.work.storage_key or "", bucket=COMPLIANCE_BUCKET)
        except Exception as exc:  # noqa: BLE001 -- gone or unreachable: there is nothing to import
            logger.warning("test_case_import_file_unreadable", job_id=str(self.work.id), error_type=type(exc).__name__)
            raise ImportFailed("file_unreadable") from None
        return content

    async def _open(self, db: Any) -> Any:
        """The import's run as the project is now: what it has on, and the cases it has."""
        from app.services import test_case_import_service as imports
        from app.services.requirement_traceability_service import traceability_enabled
        from app.services.shared_step_service import shared_steps_enabled
        from app.services.test_case_field_service import active_fields
        from app.services.test_case_folder_service import folders_enabled

        work = self.work
        user = await jobs.acting_user(db, work)
        options = imports.Options(
            mode=work.mode, apply_status=work.apply_status, mapping=work.mapping,
            folders=await folders_enabled(db, project_id=work.project_id, user=user),
            custom=await active_fields(db, work.project_id, user),
            shared=await shared_steps_enabled(db, project_id=work.project_id, user=user),
            requirements=await traceability_enabled(db, project_id=work.project_id, user=user),
        )
        return await imports.start_run(db, project_id=work.project_id, file_name=work.file_name, options=options,
                                       changes_chars=vocab.JOB_CHANGES_CHARS)

    async def check(self) -> str:
        """Judge every row of the file and write what would happen; no case is touched."""
        from app.services import test_case_import_service as imports

        content = await self._file()
        async with self.factory() as db:
            await jobs.begin_check(db, self.work)
            run = await self._open(db)
            await db.commit()
        parsed, counts, total = ParsedImport(format=self.work.format, archive=is_archive(self.work.file_name)), Counter[str](), 0
        with closing(read_rows(parsed, content, limits=LIMITS, **run.options.reading())) as rows:
            for batch in batched(rows, vocab.CHECK_BATCH_ROWS):
                async with self.factory() as db:
                    judged = await imports.judge_rows(db, run, replace(parsed, rows=list(batch)))
                    counts.update(imports.outcome_counts(judged.results))
                    await record.save_rows(db, self.work.id, judged.results, {})
                    stop = await jobs.advance(
                        db, self.work, rows=len(batch), last_row=batch[-1][0], counts=counts,
                        report=record.header_report(parsed, run.new_folders),
                    )
                    await db.commit()
                total += len(batch)
                if stop:
                    return vocab.CANCELLED
        async with self.factory() as db:
            status = await jobs.checked(db, self.work, counts=counts, total=total,
                                        report=record.header_report(parsed, run.new_folders))
            await db.commit()
        return vocab.CHECKED if status == vocab.CHECKED else DISCARDED

    async def apply(self) -> str:
        """Import the rows after the last committed batch."""
        from app.services import test_case_import_service as imports
        from app.services.test_management_metrics_service import emit_staged_test_management_metrics

        content = await self._file()
        async with self.factory() as db:
            run = await self._open(db)
            if self.work.last_row:
                run.own, run.seen_ids = await record.written_rows(db, self.work.id, self.work.last_row)
        parsed, counts = ParsedImport(format=self.work.format, archive=is_archive(self.work.file_name)), Counter(self.work.counts)
        with closing(read_rows(parsed, content, limits=LIMITS, **run.options.reading())) as rows:
            left = (row for row in rows if row[0] > self.work.last_row)
            for batch in batched(left, vocab.APPLY_BATCH_ROWS):
                async with self.factory() as db:
                    actor = await jobs.acting_user(db, self.work)
                    judged = await imports.judge_rows(db, run, replace(parsed, rows=list(batch)))
                    written = await imports.apply_rows(db, run, judged, actor)
                    counts.update(imports.outcome_counts(judged.results))
                    await record.save_rows(db, self.work.id, judged.results, written)
                    stop = await jobs.advance(db, self.work, rows=len(batch), last_row=batch[-1][0], counts=counts)
                    await db.commit()
                    await emit_staged_test_management_metrics(db)
                if stop:
                    return vocab.CANCELLED
                if self.clock() > self.over_at:
                    return TURN_OVER
        return vocab.SUCCEEDED

    async def undo(self) -> str:
        """Take back what the import did to the cases that are left."""
        from app.services import test_case_import_undo_service as undoing
        from app.services.test_management_metrics_service import emit_staged_test_management_metrics

        work, import_id = self.work, self.work.undoes_id
        assert import_id is not None
        while True:
            async with self.factory() as db:
                actor = await jobs.acting_user(db, work)
                changes = await undoing.next_changes(db, import_id, vocab.UNDO_BATCH_ROWS)
                if not changes:
                    return vocab.SUCCEEDED
                await undoing.undo_changes(db, import_id=import_id, project_id=work.project_id,
                                           file_name=work.file_name, changes=changes, actor=actor)
                stop = await jobs.advance(db, work, rows=len(changes), last_row=changes[-1].row,
                                          counts=await record.undo_counts_of(db, import_id))
                await db.commit()
                await emit_staged_test_management_metrics(db)
            if stop:
                return vocab.CANCELLED
            if self.clock() > self.over_at:
                return TURN_OVER


# ── the job ──────────────────────────────────────────────────────────────────


async def run_import_job(
    job_id: uuid.UUID, *, session_factory: Optional[Callable[[], Any]] = None, storage: Any = None, task: Any = None,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    """One turn at the job; answers how it ended. Never raises for the job's own failures."""
    factory = _factory(session_factory)
    async with factory() as db:
        work = await jobs.claim(db, job_id)
        await db.commit()
    if work is None:
        return "skipped"
    asked_with = (work.credential_kind, work.credential_id) if work.credential_kind is not None else None
    bound = REQUEST_CREDENTIAL_CTX.set(asked_with)
    try:
        outcome = await _one_turn(work, factory, storage, clock)
    except jobs.Superseded:
        outcome = "superseded"                             # nothing of this turn's last batch was committed
    finally:
        REQUEST_CREDENTIAL_CTX.reset(bound)
    if outcome in (TURN_OVER, vocab.QUEUED):
        dispatch(work.id, task=task, countdown=RETRY_SECONDS if outcome == vocab.QUEUED else 0)
    elif outcome in (*vocab.FINAL_STATUSES, DISCARDED):
        await _remove_file(factory, storage, work.id, work.storage_key)
    logger.info("test_case_import_job_turn_ended", job_id=str(work.id), kind=work.kind, outcome=outcome)
    return outcome


async def _one_turn(work: jobs.Work, factory: Callable[[], Any], storage: Any, clock: Callable[[], float]) -> str:
    failure: Optional[tuple[str, dict[str, Any]]] = None
    try:
        outcome = await _Turn(work, factory, storage, clock).run()
    except jobs.Superseded:
        raise
    except jobs.NoAccess:
        outcome, failure = vocab.FAILED, ("requester_gone", {})
    except ImportFailed as exc:
        outcome, failure = vocab.FAILED, (exc.code, exc.params)
    except NoTitleColumn as exc:
        outcome, failure = vocab.FAILED, (NO_TITLE_COLUMN_CODE, {"report": {"mapping_report": exc.report}})
    except HTTPException as exc:                           # what the direct import answers for such a file
        outcome, failure = vocab.FAILED, ("file_refused", {"detail": exc.detail})
    except Exception as exc:  # noqa: BLE001 -- recorded on the job, which may go on
        logger.warning("test_case_import_job_error", job_id=str(work.id), kind=work.kind, error_type=type(exc).__name__)
        async with factory() as db:
            if await jobs.requeue(db, work, failed=True):
                await db.commit()
                return vocab.QUEUED
        outcome, failure = vocab.FAILED, ("job_error", {"error_type": type(exc).__name__})
    if outcome in (vocab.CHECKED, DISCARDED):
        return outcome
    async with factory() as db:
        if outcome == TURN_OVER:
            await jobs.requeue(db, work, failed=False)
        else:
            code, params = failure or (None, {})
            await jobs.end(db, work, outcome, code=code, **params)
        await db.commit()
    return outcome


async def _remove_file(factory: Callable[[], Any], storage: Any, job_id: uuid.UUID, key: Optional[str]) -> bool:
    """Delete a job's file and forget its key; the janitor tries again when the store refuses."""
    from app.services.retention_export_service import remove_archive

    if not key or not await remove_archive(_storage(storage), key=key):
        return False
    async with factory() as db:
        await jobs.file_removed(db, job_id)
        await db.commit()
    return True


def task_payload(job_id: Any) -> dict[str, str]:
    """The Celery kwargs, in one place: the message carries the job's id and nothing else."""
    return {"job_id": str(job_id)}


def _task() -> Any:
    from app.worker.tasks import import_test_cases_job

    return import_test_cases_job


def dispatch(job_id: Any, *, task: Any = None, countdown: int = 0) -> bool:
    """Send the job to a worker, after its row is committed. False when the broker refused: the job stays
    ``queued`` and the janitor sends it again."""
    try:
        options = {"countdown": countdown} if countdown else {}
        (task or _task()).apply_async(kwargs=task_payload(job_id), **options)
        return True
    except Exception as exc:  # noqa: BLE001 -- still queued: the janitor sends it
        logger.warning("test_case_import_dispatch_failed", job_id=str(job_id), error_type=type(exc).__name__)
        return False


# ── the janitor ──────────────────────────────────────────────────────────────


async def run_sweep(
    *, now: Optional[datetime] = None, storage: Any = None, session_factory: Optional[Callable[[], Any]] = None,
    task: Any = None,
) -> dict[str, int]:
    """The five-minute janitor (beat ``sweep-test-case-import-jobs``). Never raises out: a fault leaves its rows
    for the next run."""
    factory, at = _factory(session_factory), now or _now()
    summary: dict[str, int] = {}

    async def lost_workers() -> None:
        async with factory() as db:
            stale = await jobs.stale(db, at)
        for job_id in stale:
            async with factory() as db:
                status = await jobs.recover(db, job_id, at)
                await db.commit()
            if status is not None:
                summary[f"recovered_{status}"] = summary.get(f"recovered_{status}", 0) + 1
            if status == vocab.QUEUED:
                dispatch(job_id, task=task)

    async def lost_messages() -> None:
        async with factory() as db:
            waiting = await jobs.waiting(db, at)
            await db.commit()
        summary["sent_again"] = sum(1 for job_id in waiting if dispatch(job_id, task=task))

    async def leftovers() -> None:
        async with factory() as db:
            files = await jobs.with_leftover_files(db, at)
        summary["files_removed"] = 0
        for job_id, key in files:
            summary["files_removed"] += await _remove_file(factory, storage, job_id, key)
        async with factory() as db:
            summary["checks_removed"] = await jobs.remove_old_checks(db, at)
            await db.commit()

    for step in (lost_workers, lost_messages, leftovers):
        try:
            await step()
        except Exception as exc:  # noqa: BLE001 -- the other steps still run
            logger.warning("test_case_import_sweep_failed", step=step.__name__, error_type=type(exc).__name__)
    logger.info("test_case_import_jobs_swept", **summary)
    return summary
