"""Files on test cases (TM-6 L4).

Behind the project's ``test_case_files`` flag: off, every route answers 404
with one sentence, after the project-access check. A file is sent first and
put on a test case when the case is saved with its id in ``file_ids``, so a
new file is a new version of the case like any other change.

Whoever can edit a test case (TESTER) sends files; every member opens them. A
download answers the file as an attachment, never as a page, and adds a row to
the settings audit log before the first byte is sent.
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    TESTCASE_WRITE_SCOPE,
    get_current_active_user,
    require_role,
    resolve_project_scope,
    takes_narrow_scope,
)
from app.db.postgres import get_db, release_read_connection
from app.models.postgres import TestCaseFile, User, UserRole
from app.models.schemas import TestCaseFileResponse, TestCaseFileRules
from app.routers.test_management_shared import require_case_file_access
from app.services import download_audit
from app.services import test_case_file_service as service
from app.services import test_case_file_vocab as vocab
from app.services import test_evidence_service as evidence
from app.services import test_evidence_vocab as words
from app.services.test_plan_run_assignee_service import shown_name

router = APIRouter()


async def _project(db: AsyncSession, project_id: Optional[uuid.UUID], user: User) -> uuid.UUID:
    if project_id is None:
        raise HTTPException(status_code=422, detail=vocab.NEEDS_PROJECT)
    await resolve_project_scope(db, user, str(project_id))
    await service.require_files(db, project_id, user)
    return project_id


@router.get("/case-files/rules", response_model=TestCaseFileRules)
async def get_case_file_rules(
    project_id: Optional[uuid.UUID] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """The types and the size a file may have, and how many a test case takes."""
    await _project(db, project_id, current_user)
    return service.rules()


# activity: none - the file is on no test case yet; the edit that puts it on one is recorded.
@router.post("/case-files", response_model=TestCaseFileResponse, status_code=status.HTTP_201_CREATED)
@takes_narrow_scope(TESTCASE_WRITE_SCOPE)
async def upload_case_file(
    project_id: uuid.UUID = Form(...),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
):
    """Send one file for a test case: an image, a video, a PDF, a ZIP or a text file.

    Save the test case with its id in ``file_ids``; a file that no test case names is removed after a day.
    413 over the size limit, 422 for another type or when the malware scanner found something, 502 / 503 when
    the storage or the scanner does not answer.
    """
    await _project(db, project_id, current_user)
    # Reading, scanning and storing the file can take a while: hold no database connection for it.
    await release_read_connection(db)
    name, content = await evidence.read_file(file)
    stored = await evidence.check_and_store(project_id, name, content, prefix=vocab.project_prefix(project_id))
    try:
        row = await service.keep(db, project_id, stored, current_user)
    except Exception:
        await evidence.discard(stored.key)
        raise
    await db.commit()
    return service.facts(row, shown_name(current_user))


@router.get("/case-files/{file_id}", response_class=StreamingResponse)
async def download_case_file(
    row: TestCaseFile = Depends(require_case_file_access),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> Response:
    """One file of a test case. 502 when the stored file cannot be read."""
    await release_read_connection(db)
    body = await evidence.open_file(row)
    db.add(download_audit.test_data_download_row(
        action=download_audit.TEST_CASE_FILE_DOWNLOADED, project_id=row.project_id, actor=current_user,
        fmt=words.extension_of(row.file_name), rows=1, subject=f"file:{row.id}", via=download_audit.VIA_SESSION,
    ))
    await db.commit()
    return StreamingResponse(body, media_type=row.media_type, headers={
        "Content-Disposition": words.attachment_header(row.file_name),
        "Content-Length": str(int(row.size_bytes)),
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })
