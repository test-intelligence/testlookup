"""The folder tree of a project's test cases (TM-6 L1).

Behind the project's ``test_case_folders`` flag: off, every route answers 404
with one sentence, after the project-access check. Every member reads; TESTER
adds, renames and moves folders, as it edits cases. Deleting one, and making the
first ones from the suites the library has, move many cases at once: QA_ENGINEER.

Putting cases in a folder is the older routes: ``POST /cases/bulk`` with
``move_to_folder``, and ``folder_id`` when a case is created or edited.
"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_active_user, human_case_decision, require_role, resolve_project_scope
from app.db.postgres import get_db
from app.models.postgres import TestCaseFolder, User, UserRole
from app.models.schemas import (
    TestCaseFolderCreate,
    TestCaseFolderDeleteResponse,
    TestCaseFolderListResponse,
    TestCaseFolderResponse,
    TestCaseFolderSetUpRequest,
    TestCaseFolderSetUpResponse,
    TestCaseFolderUpdate,
)
from app.routers.test_management_shared import require_folder_access
from app.services import test_case_folder_service as folders
from app.services import test_case_folder_vocab as vocab

router = APIRouter()


async def _project(db: AsyncSession, project_id: uuid.UUID, user: User) -> None:
    await resolve_project_scope(db, user, str(project_id))
    await folders.require_folders(db, project_id, user)


@router.get("/folders", response_model=TestCaseFolderListResponse)
async def list_folders(
    project_id: Optional[uuid.UUID] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Every folder of the project, a parent before what is in it, with its number of test cases.

    The numbers are those of the case list: without deprecated and archived cases.
    """
    if project_id is None:
        raise HTTPException(status_code=422, detail=vocab.NEEDS_PROJECT)
    await _project(db, project_id, current_user)
    return await folders.listed(db, project_id)


# activity: none - the tree, not a case; the audit log has who added the folder.
@router.post("/folders", response_model=TestCaseFolderResponse, status_code=status.HTTP_201_CREATED)
@human_case_decision("folder_edit")
async def create_folder(
    payload: TestCaseFolderCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
):
    """Add a folder at the top, or in another one: at most six levels deep. 409 when the name is taken there."""
    await _project(db, payload.project_id, current_user)
    folder = await folders.create(db, payload.project_id, current_user, name=payload.name, parent_id=payload.parent_id)
    await db.commit()
    return folders.folder_facts(folder)


@router.post("/folders/set-up", response_model=TestCaseFolderSetUpResponse)
@human_case_decision("folder_edit")
async def set_up_folders(
    payload: TestCaseFolderSetUpRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
):
    """Make folders from the suites (``source: suite``) or feature areas (``feature_area``) the cases have.

    Only cases that are in no folder are moved, and their suite and feature
    area stay as they are. ``dry_run`` (the default) writes nothing and says
    what would be done.
    """
    await _project(db, payload.project_id, current_user)
    if payload.source not in vocab.SETUP_SOURCES:
        raise HTTPException(status_code=422, detail=vocab.SETUP_SOURCE_INVALID)
    report = await folders.set_up(
        db, payload.project_id, current_user, source=payload.source, dry_run=payload.dry_run,
    )
    await db.commit()
    return report


# activity: none - the tree, not a case; the audit log has the old path and the new one.
@router.patch("/folders/{folder_id}", response_model=TestCaseFolderResponse)
@human_case_decision("folder_edit")
async def update_folder(
    payload: TestCaseFolderUpdate,
    folder: TestCaseFolder = Depends(require_folder_access),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
):
    """Rename a folder, or move it with everything in it (``parent_id`` null: to the top)."""
    changed = await folders.change(db, folder, payload.model_dump(exclude_unset=True), current_user)
    await db.commit()
    return folders.folder_facts(changed)


@router.delete("/folders/{folder_id}", response_model=TestCaseFolderDeleteResponse)
@human_case_decision("folder_edit")
async def delete_folder(
    folder: TestCaseFolder = Depends(require_folder_access),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
):
    """Delete a folder and those below it. Their test cases go to the folder above, or to no folder."""
    answer = await folders.remove(db, folder, current_user)
    await db.commit()
    return answer
