"""Large imports of test cases, the list of imports, and undoing one (TM-1 I3, I7).

``POST /cases/import`` imports a file of at most 5 MB and 2,000 rows inside the
request. A larger one (up to 50 MB and 50,000 rows) is imported here by a
worker, in two steps like the direct import: a check that writes no case, then
an import of the file as it was checked. Every import that changed a case is
listed, the direct ones too, and can be undone.

Protected (under ``/api/v1/test-management``):

* ``POST /case-imports?project_id=`` (``TESTER``; multipart ``file``): stores the file and starts its check.
  One import, check or undo runs in a project at a time (409 ``import_running``).
* ``GET /case-imports?project_id=`` (any member): the project's imports, newest first, and the caller's own check.
* ``GET /case-imports/{import_id}``, ``/rows`` and ``/report`` (CSV): one import and what became of each row.
  A check is only its requester's; any other account's is 404.
* ``POST /case-imports/{import_id}/apply`` (the requester): import the checked file.
* ``POST /case-imports/{import_id}/cancel`` (the requester or a QA lead): stop it. What it imported stays.
* ``POST /case-imports/{import_id}/undo`` (``QA_LEAD`` or higher): deprecate the cases it created and put the
  ones it changed back.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

import structlog
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agent_principals import is_agent
from app.core.deps import (
    TESTCASE_WRITE_SCOPE,
    get_current_active_user,
    require_role,
    resolve_project_scope,
    takes_narrow_scope,
)
from app.core.test_library_vocab import IMPORT_MODE_INVALID, IMPORT_MODES, IMPORT_NOT_A_FILE, IMPORT_STATUS_ADMIN, XML
from app.db.postgres import get_db
from app.models.postgres import TestCaseImport, User, UserRole
from app.models.schemas import ImportHeaderReport, ImportMappingReport, ImportRowResult, ImportSummary
from app.services import download_audit
from app.services import test_case_import_job_service as jobs
from app.services import test_case_import_job_vocab as vocab
from app.services import test_case_import_record as record
from app.services.agent_case_visibility import require_safe_access
from app.services.csv_safe import filename_segment
from app.services.test_case_import_file import (
    XLSX_MAGIC,
    format_of,
    is_archive,
    mapping_of,
    safe_file_name,
    starts_as_zip,
)
from app.services.test_case_import_tools import HEAD_BYTES as XML_HEAD_BYTES, refuse_unknown
from app.services.test_case_lifecycle_service import LEAD_ROLES, load_acting_role
from app.services.test_management_metrics_service import emit_staged_test_management_metrics
from app.worker import test_case_import_runner as runner

_slog = structlog.get_logger(__name__)

router = APIRouter()


class CaseImportSummary(ImportSummary):
    skipped: int = 0                           # rows an import that stopped did not come to


class CaseImportUndo(BaseModel):
    """The latest undo of an import. The three counts are over every undo it had."""

    id: uuid.UUID
    status: str                                # queued | running | succeeded | cancelled | failed
    requested_by: Optional[str] = None
    requested_at: datetime
    finished_at: Optional[datetime] = None
    total_rows: Optional[int] = None           # the cases it was to take back
    done_rows: int = 0
    cancelling: bool = False
    deprecated: int = 0                        # cases the import had created
    restored: int = 0                          # cases the import had changed
    skipped: int = 0                           # cases left as they are: the report says why
    error: Optional[str] = None


class CaseImportRead(BaseModel):
    """One import, or its check. The stored file's key is never part of it."""

    id: uuid.UUID
    project_id: uuid.UUID
    kind: str                                  # check | import
    background: bool
    status: str                                # queued | running | checked | succeeded | cancelled | failed
    file_name: str
    format: str
    mode: str
    apply_status: bool
    requested_by_id: Optional[uuid.UUID] = None
    requested_by: Optional[str] = None
    requested_at: datetime
    finished_at: Optional[datetime] = None
    total_rows: Optional[int] = None           # None while a check still counts them
    done_rows: int = 0
    cancelling: bool = False
    headers: ImportHeaderReport
    mapping_report: Optional[ImportMappingReport] = None    # None: an import from before mappings
    new_folders: List[str] = Field(default_factory=list)
    new_folders_count: int = 0
    error_code: Optional[str] = None
    error: Optional[str] = None
    summary: CaseImportSummary
    undo: Optional[CaseImportUndo] = None
    can_undo: bool = False                     # by what the import is; the role is the undo route's to judge


class CaseImportList(BaseModel):
    items: List[CaseImportRead]
    total: int
    check: Optional[CaseImportRead] = None     # the caller's own check: in progress, or waiting to be applied


class CaseImportRow(ImportRowResult):
    undo_outcome: Optional[str] = None         # deprecated | restored | skipped
    undo_note: Optional[str] = None


class CaseImportRows(BaseModel):
    rows: List[CaseImportRow]
    next_after: Optional[int] = None           # pass as ``after`` for the next page; None on the last


async def _readable(db: AsyncSession, project_id: uuid.UUID, user: User) -> None:
    await resolve_project_scope(db, user, str(project_id))
    if is_agent(user):                         # a report names cases that a draft agent may not read
        await require_safe_access(db, project_id)


async def require_case_import(
    import_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> TestCaseImport:
    """The import of a project the caller can read, or their own check; 404 for anything else, an undo included."""
    job = await db.get(TestCaseImport, import_id)
    if job is None or job.kind == vocab.KIND_UNDO or (
        job.kind == vocab.KIND_CHECK and job.requested_by_id != current_user.id
    ):
        raise jobs.refusal("import_not_found", status.HTTP_404_NOT_FOUND)
    try:
        await _readable(db, job.project_id, current_user)
    except HTTPException:
        raise jobs.refusal("import_not_found", status.HTTP_404_NOT_FOUND) from None
    return job


async def _instance_admin(user: User) -> None:
    try:
        await require_role(UserRole.ADMIN)(user)
    except HTTPException:
        raise HTTPException(status_code=403, detail=IMPORT_STATUS_ADMIN) from None


async def _read(db: AsyncSession, job_id: uuid.UUID) -> Dict[str, Any]:
    job = await db.get(TestCaseImport, job_id, populate_existing=True)
    assert job is not None
    return (await record.to_read(db, [job]))[0]


# activity: none - a check writes no test case; the import it becomes has its own row in the feed
@router.post("/case-imports", response_model=CaseImportRead, status_code=status.HTTP_202_ACCEPTED)
@takes_narrow_scope(TESTCASE_WRITE_SCOPE)
async def start_case_import(
    project_id: uuid.UUID = Query(...),
    mode: str = Query("create"),
    apply_status: bool = Query(False),
    file: UploadFile = File(...),
    mapping: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
):
    """Check a file of up to 50 MB and 50,000 rows in the background; no test case is written.

    The columns, ``mode``, ``apply_status`` and ``mapping`` are those of ``POST /cases/import``;
    the import that follows the check uses the same mapping. A Gherkin file can be at most 5 MB, and
    the feature files of a ``.zip`` at most 20 MB together. An XML export of TestRail, Zephyr Scale or Xray and a
    qTest workbook are read as there; an ``.xml`` file that is something else is refused at once (422).
    The answer is the check. Read it until ``status`` is ``checked``, look at its
    rows, then apply it. A check that nobody applies is removed after 24 hours.
    """
    await _readable(db, project_id, current_user)
    mode = mode.strip().lower()
    if mode not in IMPORT_MODES:
        raise HTTPException(status_code=422, detail=IMPORT_MODE_INVALID)
    if apply_status:
        await _instance_admin(current_user)
    read_by = mapping_of(mapping)
    name = safe_file_name(file.filename)
    fmt = format_of(name)
    size = _size_of(file)
    if size > vocab.JOB_MAX_BYTES:
        raise jobs.refusal("file_too_large", status.HTTP_413_CONTENT_TOO_LARGE)
    if starts_as_zip(name):
        is_zip = (await file.read(len(XLSX_MAGIC))) == XLSX_MAGIC
        await file.seek(0)
        if not is_zip:
            raise HTTPException(status_code=400, detail=IMPORT_NOT_A_FILE)
    if fmt == XML:                                         # another tool's export: its start says whose
        head = await file.read(XML_HEAD_BYTES)
        await file.seek(0)
        refuse_unknown(head)
    job = await jobs.create_check(db, project_id, current_user, file_name=name, fmt=fmt, mode=mode,
                                  apply_status=apply_status, file_bytes=size, mapping=read_by)
    job_id, key = job.id, job.storage_key
    # Committed before the file is stored: the row names the file, so it is never left behind, and the
    # request holds no connection while it uploads.
    await db.commit()
    if not await _stored(key or "", file, size, vocab.ARCHIVE_MEDIA_TYPE if is_archive(name) else vocab.MEDIA_TYPES[fmt]):
        failed = await db.get(TestCaseImport, job_id, populate_existing=True)
        if failed is not None and failed.status in vocab.LIVE_STATUSES:
            await jobs.finish(db, failed, vocab.FAILED, code="file_store")
            await db.commit()
        raise jobs.refusal("file_store", status.HTTP_503_SERVICE_UNAVAILABLE)
    runner.dispatch(job_id)
    return await _read(db, job_id)


def _size_of(file: UploadFile) -> int:
    if file.size is not None:
        return file.size
    file.file.seek(0, 2)
    size = file.file.tell()
    file.file.seek(0)
    return size


async def _stored(key: str, file: UploadFile, size: int, media_type: str) -> bool:
    from app.db.storage import get_storage_provider
    from app.services.compliance_pack_service import COMPLIANCE_BUCKET

    try:
        await get_storage_provider().put_object_stream(
            key, file.file, size=size, content_type=media_type, bucket=COMPLIANCE_BUCKET)
    except Exception as exc:  # noqa: BLE001 -- said to the person; the job is ended
        _slog.warning("test_case_import_file_not_stored", error_type=type(exc).__name__)
        return False
    return True


@router.get("/case-imports", response_model=CaseImportList)
async def list_case_imports(
    project_id: uuid.UUID = Query(...),
    limit: int = Query(vocab.LIST_LIMIT_DEFAULT, ge=1, le=vocab.LIST_LIMIT_MAX),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """The imports that changed a test case of the project, newest first, each with its latest undo.

    ``check`` is the caller's own check that is in progress or waits to be applied, so a page that was closed
    can go on with it."""
    await _readable(db, project_id, current_user)
    items, total = await record.listed(db, project_id, limit=limit, offset=offset)
    check = await record.open_check(db, project_id, current_user.id)
    answers = await record.to_read(db, [*items, *([check] if check is not None else [])])
    return {"items": answers[: len(items)], "total": total, "check": answers[-1] if check is not None else None}


@router.get("/case-imports/{import_id}", response_model=CaseImportRead)
async def get_case_import(
    db: AsyncSession = Depends(get_db),
    job: TestCaseImport = Depends(require_case_import),
):
    """One import or the caller's own check: how far it is, and what came of it."""
    return (await record.to_read(db, [job]))[0]


@router.get("/case-imports/{import_id}/rows", response_model=CaseImportRows)
async def get_case_import_rows(
    outcome: Optional[str] = Query(None, max_length=20),
    after: int = Query(0, ge=0),
    limit: int = Query(vocab.ROWS_LIMIT_DEFAULT, ge=1, le=vocab.ROWS_LIMIT_MAX),
    db: AsyncSession = Depends(get_db),
    job: TestCaseImport = Depends(require_case_import),
):
    """What became of each row of the file, in its order; ``after`` is the last row number of the page before."""
    if outcome is not None and outcome not in vocab.ROW_OUTCOMES:
        raise jobs.refusal("outcome_invalid", status.HTTP_422_UNPROCESSABLE_CONTENT)
    rows = await record.rows_of(db, job.id, outcome=outcome, after=after, limit=limit)
    return {"rows": [record.to_row(row) for row in rows],
            "next_after": rows[-1].row_number if len(rows) == limit else None}


@router.get("/case-imports/{import_id}/report")
async def download_case_import_report(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    job: TestCaseImport = Depends(require_case_import),
):
    """The import's report as CSV: one line per row of the file, with why a row was left out."""
    text, rows = await record.report_csv(db, job.id)
    db.add(download_audit.test_data_download_row(
        action=download_audit.IMPORT_REPORT_DOWNLOADED, project_id=job.project_id, actor=current_user, fmt="csv",
        rows=rows, subject=f"import:{job.id}",
    ))
    await db.commit()
    stem = filename_segment(job.file_name.rsplit(".", 1)[0], fallback="import")
    return Response(
        content=text.encode("utf-8"), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="import-report-{stem}.csv"'},
    )


# activity: none - the worker writes the import's one row in the feed when it is over
@router.post("/case-imports/{import_id}/apply", response_model=CaseImportRead,
             status_code=status.HTTP_202_ACCEPTED)
@takes_narrow_scope(TESTCASE_WRITE_SCOPE)
async def apply_case_import(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
    job: TestCaseImport = Depends(require_case_import),
):
    """Import the checked file. Each row is judged again as its turn comes, against the library as it is then."""
    if job.apply_status:
        await _instance_admin(current_user)
    if job.requested_by_id != current_user.id or not await jobs.apply_check(db, job.id):
        raise jobs.refusal("import_not_checked")
    await db.commit()
    runner.dispatch(job.id)
    return await _read(db, job.id)


# activity: none - an import that changed a case has its row in the feed, cancelled or not
@router.post("/case-imports/{import_id}/cancel", response_model=CaseImportRead)
@takes_narrow_scope(TESTCASE_WRITE_SCOPE)
async def cancel_case_import(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
    job: TestCaseImport = Depends(require_case_import),
):
    """Stop a check, an import or the undo of one. A running one stops after the rows it is on; what it did stays."""
    undo = (await record.latest_undos(db, [job.id])).get(job.id)
    target = undo if undo is not None and undo.status in vocab.LIVE_STATUSES else job
    if target.requested_by_id != current_user.id and (
        await load_acting_role(db, current_user, job.project_id) not in LEAD_ROLES
    ):
        raise jobs.refusal("cancel_not_yours", status.HTTP_403_FORBIDDEN)
    await jobs.request_cancel(db, target.id)
    await db.commit()
    await emit_staged_test_management_metrics(db)
    return await _read(db, job.id)


# activity: none - the worker writes the undo's one row in the feed when it is over
@router.post("/case-imports/{import_id}/undo", response_model=CaseImportRead, status_code=status.HTTP_202_ACCEPTED)
async def undo_case_import(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
    job: TestCaseImport = Depends(require_case_import),
):
    """Take an import back: the cases it created are deprecated and the cases it changed get their earlier version.

    A case that was changed after the import stays as it is; the report says which. An undo that was
    cancelled can be started again and goes on with the cases that are left."""
    if job.apply_status:
        try:
            await _instance_admin(current_user)
        except HTTPException:
            raise jobs.refusal("undo_admin", status.HTTP_403_FORBIDDEN) from None
    undo = await jobs.create_undo(db, job, current_user)
    undo_id = undo.id
    await db.commit()
    runner.dispatch(undo_id)
    return await _read(db, job.id)
