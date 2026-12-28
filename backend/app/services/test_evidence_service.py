"""Files on a test plan run's result: attach, open, remove (TM-5 X4).

The bytes go to the object store, the row says which file it is. A file is
attached in two parts so that no database connection is held while it is
checked and stored: :func:`check_and_store` first, then :func:`attach`, which
takes the plan's lock and looks again at everything that may have changed. A
stored file that gets no row is removed at once by :func:`discard`, and by the
nightly task when that fails too.

Files stay as long as the result does. They change only while the run is open,
and the audit trail names each one that was attached or removed.

Stages only; the route commits.
"""
from __future__ import annotations

import asyncio
import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Iterable, Optional

import structlog
from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.storage import get_storage_provider
from app.models.postgres import (
    TestCaseFile,
    TestPlan,
    TestPlanRun,
    TestPlanRunEvidence,
    TestPlanRunItem,
    TestPlanRunResult,
    User,
)
from app.services import malware_scan
from app.services import test_evidence_vocab as words
from app.services import test_plan_run_vocab as vocab
from app.services.test_management_audit_service import audit_event
from app.services.test_plan_run_assignee_service import name_column, records_for_others, require_may_record
from app.services.test_plan_run_service import lock_run

logger = structlog.get_logger(__name__)

_FILE = TestPlanRunEvidence
_READ = 1024 * 1024


@dataclass(frozen=True)
class StoredFile:
    """A file that is in the object store and has no row yet."""
    id: uuid.UUID
    name: str
    media_type: str
    size: int
    sha256: str
    key: str
    scan_status: str


def _refuse(status: int, sentence: str) -> HTTPException:
    return HTTPException(status_code=status, detail=sentence)


async def result_of_run(
    db: AsyncSession, run: TestPlanRun, result_id: uuid.UUID,
) -> tuple[TestPlanRunResult, TestPlanRunItem]:
    """A result and the case it is for; 404 unless it is in ``run``."""
    row = (
        await db.execute(
            select(TestPlanRunResult, TestPlanRunItem)
            .join(TestPlanRunItem, TestPlanRunItem.id == TestPlanRunResult.run_item_id)
            .where(TestPlanRunResult.id == result_id, TestPlanRunItem.run_id == run.id)
        )
    ).first()
    if row is None:
        raise _refuse(404, words.RESULT_NOT_FOUND)
    return row[0], row[1]


async def require_may_attach(db: AsyncSession, run: TestPlanRun, result_id: uuid.UUID, actor: User) -> TestPlanRunItem:
    """What recording a result needs: an open run, and a case that is not somebody else's. And room for one more."""
    if run.state == vocab.CLOSED:
        raise _refuse(409, words.CLOSED_NO_FILES.format(name=run.name))
    _result, item = await result_of_run(db, run, result_id)
    await require_may_record(db, item, run.project_id, actor)
    held = await db.scalar(select(func.count()).select_from(_FILE).where(_FILE.result_id == result_id))
    if int(held or 0) >= words.FILES_MAX:
        raise _refuse(409, words.TOO_MANY.format(limit=words.FILES_MAX))
    return item


async def read_file(upload: UploadFile) -> tuple[str, bytes]:
    """The upload's name and bytes, when its size and type are allowed."""
    name = words.clean_name(upload.filename)
    known = words.TYPES.get(words.extension_of(name))
    if known is None:
        raise _refuse(422, words.TYPE_NOT_ALLOWED.format(file=name, types=words.allowed_types()))
    content = bytearray()
    while chunk := await upload.read(_READ):
        content += chunk
        if len(content) > settings.EVIDENCE_MAX_FILE_BYTES:
            limit = words.size_text(settings.EVIDENCE_MAX_FILE_BYTES)
            raise _refuse(413, words.TOO_LARGE.format(file=name, limit=limit))
    if not content:
        raise _refuse(422, words.EMPTY.format(file=name))
    whole = bytes(content)
    if not known[1](whole):
        raise _refuse(422, words.NOT_WHAT_IT_SAYS.format(file=name, extension=words.extension_of(name).upper()))
    return name, whole


async def check_and_store(
    project_id: uuid.UUID, name: str, content: bytes, *, prefix: Optional[str] = None,
) -> StoredFile:
    """Scan the file and put it in the object store, under ``prefix`` when it is no result's.

    Call it without an open transaction.
    """
    try:
        scan_status = await malware_scan.scan(content)
    except malware_scan.MalwareFound as found:
        raise _refuse(422, words.MALWARE.format(file=name, signature=found.signature)) from None
    except malware_scan.ScannerUnavailable:
        raise _refuse(503, words.SCANNER_DOWN.format(file=name)) from None
    file_id = uuid.uuid4()
    digest = await asyncio.to_thread(lambda: hashlib.sha256(content).hexdigest())
    stored = StoredFile(
        id=file_id, name=name, media_type=words.TYPES[words.extension_of(name)][0], size=len(content),
        sha256=digest, key=f"{prefix or words.project_prefix(project_id)}{file_id}", scan_status=scan_status,
    )
    try:
        await get_storage_provider().put_object(stored.key, content, stored.media_type)
    except Exception as exc:  # noqa: BLE001 - any storage failure
        logger.warning("test_evidence_store_failed", project_id=str(project_id), error_type=type(exc).__name__)
        raise _refuse(502, words.NOT_STORED.format(file=name)) from exc
    return stored


async def discard(key: str) -> None:
    """Remove a stored file, best effort: what stays is removed by the nightly task."""
    try:
        await get_storage_provider().delete_object(key)
    except Exception as exc:  # noqa: BLE001 - the nightly task tries again
        logger.warning("test_evidence_discard_failed", error_type=type(exc).__name__)


async def attach(
    db: AsyncSession, run: TestPlanRun, result_id: uuid.UUID, actor: User, stored: StoredFile,
) -> TestPlanRunEvidence:
    """Put the stored file on the result."""
    plan, run = await lock_run(db, run)
    item = await require_may_attach(db, run, result_id, actor)
    row = _FILE(
        id=stored.id, project_id=run.project_id, result_id=result_id, file_name=stored.name,
        media_type=stored.media_type, size_bytes=stored.size, sha256=stored.sha256, storage_key=stored.key,
        scan_status=stored.scan_status, uploaded_by_id=actor.id, uploaded_at=datetime.now(timezone.utc),
    )
    db.add(row)
    await db.flush()
    await _audit(db, plan, run, item, actor, row, removed=False)
    return row


async def _audit(
    db: AsyncSession, plan: TestPlan, run: TestPlanRun, item: TestPlanRunItem, actor: User,
    row: TestPlanRunEvidence, *, removed: bool,
) -> None:
    """Filed under the case in the plan, beside the results recorded for it."""
    values = {
        "file_id": str(row.id), "file_name": row.file_name, "size_bytes": row.size_bytes, "sha256": row.sha256,
        "result_id": str(row.result_id),
    }
    await audit_event(
        db, "test_plan_item" if item.plan_item_id is not None else "test_plan_run_item",
        item.plan_item_id or item.id, plan.project_id, "file_removed" if removed else "file_attached", actor,
        old_values=values if removed else None, new_values=None if removed else values,
        details=f"\"{row.file_name}\" {'removed from' if removed else 'attached to'} a result of "
                f"\"{item.case_title[:200]}\" in \"{run.name}\" of plan \"{plan.name[:200]}\"",
    )


async def file_of_run(db: AsyncSession, run: TestPlanRun, file_id: uuid.UUID) -> TestPlanRunEvidence:
    row = (
        await db.execute(
            select(_FILE)
            .join(TestPlanRunResult, TestPlanRunResult.id == _FILE.result_id)
            .join(TestPlanRunItem, TestPlanRunItem.id == TestPlanRunResult.run_item_id)
            .where(_FILE.id == file_id, TestPlanRunItem.run_id == run.id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise _refuse(404, words.FILE_NOT_FOUND)
    return row


async def open_file(row: TestPlanRunEvidence | TestCaseFile) -> AsyncIterator[bytes]:
    """The file's bytes. The first part is read here, so a file that is not there is a 502 and not half a download."""
    chunks = get_storage_provider().stream_object(row.storage_key)
    try:
        first = await anext(chunks)
    except Exception as exc:  # noqa: BLE001 - any storage failure before the first byte, an empty object too
        logger.warning("test_evidence_unreadable", file_id=str(row.id), error_type=type(exc).__name__)
        raise _refuse(502, words.FILE_UNREADABLE) from exc

    async def _body() -> AsyncIterator[bytes]:
        yield first
        async for chunk in chunks:
            yield chunk

    return _body()


async def remove(db: AsyncSession, run: TestPlanRun, file_id: uuid.UUID, actor: User) -> str:
    """Take a file off its result. Answers its key: the route removes the bytes once this is committed."""
    plan, run = await lock_run(db, run)
    row = await file_of_run(db, run, file_id)
    if run.state == vocab.CLOSED:
        raise _refuse(409, words.CLOSED_NO_FILES.format(name=run.name))
    if row.uploaded_by_id != actor.id and not await records_for_others(db, run.project_id, actor):
        raise _refuse(403, words.NOT_YOURS)
    _result, item = await result_of_run(db, run, row.result_id)
    await _audit(db, plan, run, item, actor, row, removed=True)
    await db.delete(row)
    return row.storage_key


def file_rules() -> dict[str, Any]:
    """What a result takes."""
    return {
        "extensions": sorted(words.TYPES), "max_bytes": settings.EVIDENCE_MAX_FILE_BYTES, "per_result": words.FILES_MAX,
    }


async def files_of_results(
    db: AsyncSession, result_ids: Iterable[uuid.UUID],
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """The files of each result, in the order they were attached."""
    wanted = list(result_ids)
    if not wanted:
        return {}
    rows = (
        await db.execute(
            select(_FILE, name_column(User).label("uploaded_by"))
            .outerjoin(User, User.id == _FILE.uploaded_by_id)
            .where(_FILE.result_id.in_(wanted)).order_by(_FILE.uploaded_at, _FILE.id)
        )
    ).all()
    found: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for row, uploaded_by in rows:
        found.setdefault(row.result_id, []).append(file_facts(row, uploaded_by))
    return found


def file_facts(row: TestPlanRunEvidence, uploaded_by: Optional[str]) -> dict[str, Any]:
    return {
        "id": row.id, "result_id": row.result_id, "file_name": row.file_name, "media_type": row.media_type,
        "size_bytes": row.size_bytes, "scan_status": row.scan_status, "uploaded_by_id": row.uploaded_by_id,
        "uploaded_by_name": uploaded_by, "uploaded_at": row.uploaded_at,
    }
