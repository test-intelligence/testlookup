from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional, Sequence

from sqlalchemy import select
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
