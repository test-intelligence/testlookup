from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import datetime
from typing import Any, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import func, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import TestCaseAuditLog
from app.routers.test_management_shared import paginate_scalars


def audit_log_query(
    project_id: Optional[uuid.UUID],
    *,
    entity_type: Optional[str] = None,
    actions: Optional[Sequence[str]] = None,
    actor_id: Optional[uuid.UUID] = None,
    entity_id: Optional[uuid.UUID] = None,
    created_from: Optional[datetime] = None,
    created_to: Optional[datetime] = None,
):
    """The audit trail's ONE filtered statement, newest first (the list and the export share it).

    ``created_from`` is inclusive and ``created_to`` exclusive, so two
    adjoining windows never count a row twice. ``id`` breaks a tie between
    rows written in the same instant, so a page boundary is stable.
    """
    query = select(TestCaseAuditLog)
    if project_id:
        query = query.where(TestCaseAuditLog.project_id == project_id)
    if entity_type:
        query = query.where(TestCaseAuditLog.entity_type == entity_type)
    if actions:
        query = query.where(TestCaseAuditLog.action.in_(list(actions)))
    if actor_id:
        query = query.where(TestCaseAuditLog.actor_id == actor_id)
    if entity_id:
        query = query.where(TestCaseAuditLog.entity_id == entity_id)
    if created_from:
        query = query.where(TestCaseAuditLog.created_at >= created_from)
    if created_to:
        query = query.where(TestCaseAuditLog.created_at < created_to)
    return query.order_by(TestCaseAuditLog.created_at.desc(), TestCaseAuditLog.id.desc())


async def list_audit_logs(
    db: AsyncSession,
    project_id: Optional[uuid.UUID],
    page: int,
    size: int,
    entity_type: Optional[str] = None,
    action: Optional[str] = None,
    *,
    actions: Optional[Sequence[str]] = None,
    actor_id: Optional[uuid.UUID] = None,
    entity_id: Optional[uuid.UUID] = None,
    created_from: Optional[datetime] = None,
    created_to: Optional[datetime] = None,
):
    wanted = list(actions or ()) or ([action] if action else [])
    query = audit_log_query(
        project_id, entity_type=entity_type, actions=wanted, actor_id=actor_id, entity_id=entity_id,
        created_from=created_from, created_to=created_to,
    )
    return await paginate_scalars(db, query, page, size)


AUDIT_CURSOR_INVALID = "This cursor is not valid. Read the audit trail again from the start."


def encode_audit_cursor(row: Any) -> str:
    """Where a page of the audit trail ended: urlsafe base64 of JSON ``{t, i}`` (no padding)."""
    raw = json.dumps({"t": row.created_at.isoformat(), "i": str(row.id)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def decode_audit_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    """``(created_at, id)`` of the last row read; anything else is 422 ``AUDIT_CURSOR_INVALID``."""
    try:
        data = json.loads(base64.urlsafe_b64decode((cursor + "=" * (-len(cursor) % 4)).encode("ascii")).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not a cursor")
        created_at, row_id = datetime.fromisoformat(data["t"]), uuid.UUID(data["i"])
        if created_at.tzinfo is None:
            raise ValueError("naive cursor time")
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeError, binascii.Error):
        raise HTTPException(status_code=422, detail=AUDIT_CURSOR_INVALID) from None
    return created_at, row_id


async def audit_logs_after(
    db: AsyncSession, query: Any, *, after: tuple[datetime, uuid.UUID], size: int,
) -> tuple[list[TestCaseAuditLog], int, bool]:
    """The ``size`` rows of ``query`` older than ``after``, how many ``query`` selects in all, and whether more follow.

    Read by position, not by page number: rows written while someone pages
    through the trail are never shown twice and never push one out of sight.
    """
    created_at, row_id = after
    older = query.where(
        tuple_(TestCaseAuditLog.created_at, TestCaseAuditLog.id)
        < tuple_(literal(created_at, TestCaseAuditLog.created_at.type), literal(row_id, TestCaseAuditLog.id.type))
    )
    rows = list((await db.execute(older.limit(size + 1))).scalars().all())
    total = (await db.execute(select(func.count()).select_from(query.order_by(None).subquery()))).scalar() or 0
    return rows[:size], int(total), len(rows) > size
