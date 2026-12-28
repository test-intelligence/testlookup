"""Files on a test case: upload, keep, open (TM-6 L4).

A file is uploaded first and belongs to no test case yet. Saving a case with
its id in ``file_ids`` puts it there, as an edit like any other: a new version,
an audit row, a line in the history. Each saved version names the files it had,
so a file taken off a case still opens from the version that has it.

Nothing removes a file at once. The nightly task removes the ones that no case
and no saved version names, a day after they were uploaded: an upload whose
form was never saved, and the files of a deleted case.

The checks, the scan and the object store are those of a result's files
(``test_evidence_service``). Stages only; the route commits.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.postgres import TestCaseFile, User
from app.services import test_case_file_vocab as vocab
from app.services import test_evidence_vocab as words
from app.services.test_evidence_service import StoredFile
from app.services.test_plan_run_assignee_service import name_column

_F = TestCaseFile


async def files_enabled(db: AsyncSession, *, project_id: Optional[uuid.UUID], user: Any) -> bool:
    """The ``test_case_files`` flag for this project (``None``: every project) and caller, read on ``db``."""
    from app.services import feature_flags  # noqa: PLC0415

    return bool(await feature_flags.is_enabled(vocab.FLAG, db=db, project_id=project_id, user=user))


async def require_files(db: AsyncSession, project_id: uuid.UUID, user: Any) -> None:
    if not await files_enabled(db, project_id=project_id, user=user):
        raise HTTPException(status_code=404, detail=vocab.OFF)


def rules() -> dict[str, Any]:
    """What a test case takes."""
    return {
        "extensions": sorted(words.TYPES), "max_bytes": settings.EVIDENCE_MAX_FILE_BYTES, "per_case": vocab.FILES_MAX,
    }


async def keep(db: AsyncSession, project_id: uuid.UUID, stored: StoredFile, actor: User) -> TestCaseFile:
    """The row of a file that is in the object store."""
    row = _F(
        id=stored.id, project_id=project_id, file_name=stored.name, media_type=stored.media_type,
        size_bytes=stored.size, sha256=stored.sha256, storage_key=stored.key, scan_status=stored.scan_status,
        uploaded_by_id=actor.id, uploaded_at=datetime.now(timezone.utc),
    )
    db.add(row)
    await db.flush()
    return row


async def checked_files(
    db: AsyncSession, project_id: uuid.UUID, sent: Iterable[Any], stored: Any, actor: User,
) -> Optional[list[str]]:
    """The files to save on a test case, at most ten; ``stored``: the ones it has.

    A new one is held until the case is saved, so the nightly task cannot take
    it in between.
    """
    ids = vocab.ids_of(list(sent))
    if len(ids) > vocab.FILES_MAX:
        raise HTTPException(status_code=422, detail=vocab.TOO_MANY.format(limit=vocab.FILES_MAX))
    added = [file_id for file_id in ids if file_id not in vocab.ids_of(stored)]
    if added:
        await require_files(db, project_id, actor)
        found = await db.execute(
            select(_F.id).where(_F.id.in_([uuid.UUID(file_id) for file_id in added]), _F.project_id == project_id)
            .order_by(_F.id).with_for_update(read=True)
        )
        if len(found.all()) != len(added):
            raise HTTPException(status_code=422, detail=vocab.UNKNOWN)
    return ids or None


async def edited_files(
    db: AsyncSession, test_case: Any, sent: Iterable[Any], change_type: str, actor: User,
) -> Optional[list[str]]:
    """A test case's files after an edit. A restore puts back the ones the older version names, as they were."""
    if change_type == "restored":
        return vocab.ids_of(list(sent)) or None
    return await checked_files(db, test_case.project_id, sent, test_case.file_ids, actor)


async def names_of(db: AsyncSession, file_ids: Any) -> list[str]:
    """The names of these files, in their order."""
    return [file["file_name"] for file in files_of(file_ids, await files_in(db, [file_ids]))]


async def files_in(db: AsyncSession, lists: Iterable[Any]) -> dict[str, dict[str, Any]]:
    """What to show for every file these cases or versions name, by id. Reads nothing when they name none."""
    ids = vocab.ids_in(lists)
    if not ids:
        return {}
    rows = await db.execute(
        select(_F, name_column(User).label("uploaded_by")).outerjoin(User, User.id == _F.uploaded_by_id)
        .where(_F.id.in_([uuid.UUID(file_id) for file_id in ids]))
    )
    return {str(row.id): facts(row, uploaded_by) for row, uploaded_by in rows.all()}


def files_of(value: Any, found: Mapping[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Those of them that one case or version names, in its order."""
    return [found[file_id] for file_id in vocab.ids_of(value) if file_id in found]


def facts(row: TestCaseFile, uploaded_by: Optional[str]) -> dict[str, Any]:
    return {
        "id": row.id, "file_name": row.file_name, "media_type": row.media_type, "size_bytes": row.size_bytes,
        "scan_status": row.scan_status, "uploaded_by_name": uploaded_by, "uploaded_at": row.uploaded_at,
    }
