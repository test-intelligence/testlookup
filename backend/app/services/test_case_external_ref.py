"""What a test case is called in another system (TM-2 E1): ``<system>:<id>``, for example ``testrail:C1234``.

One case of a project has a given reference. The system is written in lower
case, so ``TestRail:C1`` and ``testrail:C1`` are the same reference; the id
stays as it was written (``core.test_library_vocab.normalize_external_ref``).
It is saved with each version of the case, and a clone or a restored version
does not take it over: it says which case this is, not what the case tests.
"""
from __future__ import annotations

import uuid
from typing import Any, Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.test_library_vocab import EXTERNAL_REF_TAKEN, EXTERNAL_REF_TAKEN_RACE
from app.models.postgres import ManagedTestCase


async def cases_with(db: AsyncSession, project_id: Any, refs: Iterable[str]) -> dict[str, tuple[uuid.UUID, str]]:
    """Reference -> (id, title) of the project's case that has it. Reads nothing for no reference."""
    wanted = set(refs)
    if not wanted:
        return {}
    rows = await db.execute(
        select(ManagedTestCase.external_ref, ManagedTestCase.id, ManagedTestCase.title).where(
            ManagedTestCase.project_id == project_id, ManagedTestCase.external_ref.in_(wanted),
        )
    )
    return {row.external_ref: (row.id, row.title) for row in rows.all()}


async def require_free(db: AsyncSession, project_id: Any, ref: Optional[str], *, case_id: Any = None) -> None:
    """409 when another case of the project has this reference."""
    if ref is None:
        return
    other = (await cases_with(db, project_id, [ref])).get(ref)
    if other is not None and other[0] != case_id:
        raise HTTPException(status_code=409, detail=EXTERNAL_REF_TAKEN.format(ref=ref, title=other[1]))


async def save(db: AsyncSession, ref: Optional[str]) -> None:
    """Write what is pending. Two cases that take one reference at the same moment: the second is a 409, not a 500."""
    try:
        await db.flush()
    except IntegrityError as exc:
        if ref is None or "uq_mtc_external_ref" not in str(exc.orig):
            raise
        raise HTTPException(status_code=409, detail=EXTERNAL_REF_TAKEN_RACE.format(ref=ref)) from None
