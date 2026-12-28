"""What hangs on a result of a test plan run: files (TM-5 X4) and defects (TM-5 X7).

Behind the project flag ``test_plan_runs``, like the runs themselves. Every
member reads and downloads. Attaching a file and raising a defect need
``testplan.execute``, the permission that records the result: the case must
not be assigned to somebody else for a file, and the run must be open for one.
A defect can be raised after the run is closed.

A download answers the file as an attachment, never as a page, and adds a
row to the settings audit log before the first byte is sent.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Query, UploadFile, status
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import TESTPLAN_EXECUTE_SCOPE, get_current_active_user, require_permission, takes_narrow_scope
from app.core.permissions import Permission
from app.db.postgres import get_db, release_read_connection
from app.models.postgres import TestPlanRun, User
from app.models.schemas import (
    TestPlanRunDefectCreate,
    TestPlanRunDefectDraft,
    TestPlanRunDefectLink,
    TestPlanRunDefectResponse,
    TestPlanRunFileResponse,
    TestPlanRunLinkableDefects,
)
from app.routers.test_management_shared import require_plan_run_access
from app.services import download_audit
from app.services import test_evidence_service as evidence
from app.services import test_evidence_vocab as words
from app.services import test_run_defect_service as defects
from app.services.cache_service import bump_analytics_epoch
from app.services.test_plan_run_assignee_service import shown_name

router = APIRouter()


# ── files ────────────────────────────────────────────────────────────────────


# activity: none - one file on a result: the audit log names it, and the test case's timeline lists it with the result.
@router.post(
    "/plan-runs/{plan_run_id}/results/{result_id}/files",
    response_model=TestPlanRunFileResponse, status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permission(Permission.TESTPLAN_EXECUTE))],
)
@takes_narrow_scope(TESTPLAN_EXECUTE_SCOPE)
async def attach_test_plan_run_file(
    plan_run_id: uuid.UUID,
    result_id: uuid.UUID,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """Attach one file to a result: an image, a video, a PDF, a ZIP or a text file.

    409 for a closed run or a full result, 413 over the size limit, 422 for another type or when the malware
    scanner found something, 502 / 503 when the storage or the scanner does not answer.
    """
    await evidence.require_may_attach(db, run, result_id, current_user)
    # Reading, scanning and storing the file can take a while: hold no database connection for it.
    await release_read_connection(db)
    name, content = await evidence.read_file(file)
    stored = await evidence.check_and_store(run.project_id, name, content)
    try:
        row = await evidence.attach(db, run, result_id, current_user, stored)
    except Exception:
        await evidence.discard(stored.key)
        raise
    await db.commit()
    return {**evidence.file_facts(row, shown_name(current_user)), "can_remove": True}


@router.get("/plan-runs/{plan_run_id}/files/{file_id}", response_class=StreamingResponse)
async def download_test_plan_run_file(
    plan_run_id: uuid.UUID,
    file_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
) -> Response:
    """One attached file. 502 when the stored file cannot be read."""
    row = await evidence.file_of_run(db, run, file_id)
    await release_read_connection(db)
    body = await evidence.open_file(row)
    db.add(download_audit.test_data_download_row(
        action=download_audit.TEST_EVIDENCE_DOWNLOADED, project_id=run.project_id, actor=current_user,
        fmt=words.extension_of(row.file_name), rows=1, subject=f"file:{row.id}", via=download_audit.VIA_SESSION,
    ))
    await db.commit()
    return StreamingResponse(body, media_type=row.media_type, headers={
        "Content-Disposition": words.attachment_header(row.file_name),
        "Content-Length": str(int(row.size_bytes)),
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


# activity: none - one file off a result: the audit log names it and who removed it.
@router.delete(
    "/plan-runs/{plan_run_id}/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_permission(Permission.TESTPLAN_EXECUTE))],
)
async def remove_test_plan_run_file(
    plan_run_id: uuid.UUID,
    file_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
) -> None:
    """Remove a file from an open run: whoever attached it, or a QA engineer or above."""
    key = await evidence.remove(db, run, file_id, current_user)
    await db.commit()
    await evidence.discard(key)


# ── defects ──────────────────────────────────────────────────────────────────


@router.get(
    "/plan-runs/{plan_run_id}/results/{result_id}/defect-draft", response_model=TestPlanRunDefectDraft,
    dependencies=[Depends(require_permission(Permission.TESTPLAN_EXECUTE))],
)
async def draft_test_plan_run_defect(
    plan_run_id: uuid.UUID,
    result_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """What the defect form starts with: the case, its steps with their outcomes, the notes and the files."""
    return await defects.draft(db, run, result_id, current_user)


@router.get(
    "/plan-runs/{plan_run_id}/results/{result_id}/linkable-defects", response_model=TestPlanRunLinkableDefects,
)
async def list_linkable_test_plan_run_defects(
    plan_run_id: uuid.UUID,
    result_id: uuid.UUID,
    search: Optional[str] = Query(None, max_length=200),
    db: AsyncSession = Depends(get_db),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """Open defects that can be linked to the result, by title or Jira key: this test case's first."""
    return {"items": await defects.linkable(db, run, result_id, search)}


async def _defect_on_result(db: AsyncSession, result_id: uuid.UUID, defect_id: uuid.UUID) -> dict[str, Any]:
    """The defect the reader has just put on the result."""
    on_result = (await defects.defects_of_results(db, [result_id])).get(result_id, [])
    return {**next(defect for defect in on_result if defect["id"] == defect_id), "can_remove": True}


@router.post(
    "/plan-runs/{plan_run_id}/results/{result_id}/defects",
    response_model=TestPlanRunDefectResponse, status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permission(Permission.TESTPLAN_EXECUTE))],
)
async def create_test_plan_run_defect(
    plan_run_id: uuid.UUID,
    result_id: uuid.UUID,
    payload: TestPlanRunDefectCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """Raise a defect from a failed result.

    A P0 or P1 defect, one for Jira, and every defect of a person without ``defect.create`` waits for a QA lead
    (Inbox, Approvals). The Jira issue is filed on approval.
    """
    defect = await defects.create(db, run, result_id, current_user, **payload.model_dump())
    await db.commit()
    await bump_analytics_epoch(run.project_id)
    return await _defect_on_result(db, result_id, defect.id)


@router.post(
    "/plan-runs/{plan_run_id}/results/{result_id}/defects/link",
    response_model=TestPlanRunDefectResponse, status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permission(Permission.TESTPLAN_EXECUTE))],
)
async def link_test_plan_run_defect(
    plan_run_id: uuid.UUID,
    result_id: uuid.UUID,
    payload: TestPlanRunDefectLink,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """Link an open defect of the project to a failed result."""
    defect = await defects.link(db, run, result_id, payload.defect_id, current_user)
    await db.commit()
    return await _defect_on_result(db, result_id, defect.id)


@router.delete(
    "/plan-runs/{plan_run_id}/results/{result_id}/defects/{defect_id}", status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_permission(Permission.TESTPLAN_EXECUTE))],
)
async def unlink_test_plan_run_defect(
    plan_run_id: uuid.UUID,
    result_id: uuid.UUID,
    defect_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
) -> None:
    """Take a defect off the result: whoever linked it, or a QA engineer or above. The defect stays."""
    await defects.unlink(db, run, result_id, defect_id, current_user)
    await db.commit()
