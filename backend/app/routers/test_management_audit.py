from __future__ import annotations

import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_active_user, require_role
from app.db.postgres import get_db
from app.models.postgres import User, UserRole
from app.models.schemas import AuditLogListResponse, AuditLogResponse
from app.routers.test_management_shared import row
from app.services.test_management_query_service import audit_log_query, list_audit_logs

router = APIRouter()

_MAX_ACTIONS = 20


def _filters(action, actor_id, entity_id, created_from, created_to):
    """The filters as the service takes them. A direct Python call leaves ``Query`` defaults: no filter.

    422 for more than 20 actions, or a ``from`` that is not earlier than ``to``.
    """
    from app.services.test_management_audit_export import AUDIT_RANGE_INVALID  # noqa: PLC0415

    if isinstance(action, str):
        actions = [action] if action.strip() else []
    elif isinstance(action, list):
        actions = list(dict.fromkeys(a.strip() for a in action if isinstance(a, str) and a.strip()))
    else:
        actions = []
    if len(actions) > _MAX_ACTIONS:
        raise HTTPException(status_code=422, detail="At most 20 actions can be filtered at once.")
    actor_id = actor_id if isinstance(actor_id, uuid.UUID) else None
    entity_id = entity_id if isinstance(entity_id, uuid.UUID) else None
    created_from = created_from if isinstance(created_from, datetime) else None
    created_to = created_to if isinstance(created_to, datetime) else None
    if created_from and created_to and created_from >= created_to:
        raise HTTPException(status_code=422, detail=AUDIT_RANGE_INVALID)
    return actions, actor_id, entity_id, created_from, created_to


@router.get("/audit", response_model=AuditLogListResponse)
async def get_audit_log(
    project_id: Optional[uuid.UUID] = None,
    entity_type: str | None = None,
    # TM-4 A1: ``action`` may repeat; a single value keeps today's meaning.
    action: Optional[List[str]] = Query(None),
    actor_id: Optional[uuid.UUID] = None,
    entity_id: Optional[uuid.UUID] = None,
    created_from: Optional[datetime] = Query(None, alias="from"),
    created_to: Optional[datetime] = Query(None, alias="to"),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    # F-042: this check ran ONLY in the ``not project_id`` branch, so naming a
    # project skipped it entirely — the guard fired only where there was
    # nothing to guard. Third recurrence of the class (F-033 digests, F-040
    # chat). ``resolve_project_scope`` 403s a non-admin naming a project they
    # do not belong to; the empty return below preserves today's behaviour for
    # a non-admin who names no project at all.
    from app.core.deps import resolve_project_scope  # noqa: PLC0415

    scoped_project_id, allowed = await resolve_project_scope(
        db, current_user, str(project_id) if project_id else None
    )
    actions, actor_id, entity_id, created_from, created_to = _filters(
        action, actor_id, entity_id, created_from, created_to
    )
    if scoped_project_id is None and allowed is not None:
        return {"items": [], "total": 0, "page": page, "size": size, "pages": 0}
    items, total, pages = await list_audit_logs(
        db,
        project_id=project_id,
        page=page,
        size=size,
        entity_type=entity_type,
        actions=actions,
        actor_id=actor_id,
        entity_id=entity_id,
        created_from=created_from,
        created_to=created_to,
    )
    return {
        "items": [row(entry, AuditLogResponse) for entry in items],
        "total": total,
        "page": page,
        "size": size,
        "pages": pages,
    }


@router.get("/audit/export")
async def export_audit_log(
    project_id: Optional[uuid.UUID] = None,
    format: str = Query("csv"),
    entity_type: str | None = None,
    action: Optional[List[str]] = Query(None),
    actor_id: Optional[uuid.UUID] = None,
    entity_id: Optional[uuid.UUID] = None,
    created_from: Optional[datetime] = Query(None, alias="from"),
    created_to: Optional[datetime] = Query(None, alias="to"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
):
    """The filtered audit trail of ONE project as ``csv`` or ``json`` (``QA_LEAD`` or higher).

    The file's manifest (row count, SHA-256 of the entries, the newest signed
    checkpoint) is in the JSON document, and in ``X-Audit-Export-*`` headers
    for either format. More than 50,000 matching entries is a 422 with the
    count, never a shortened file. The download is recorded before it is sent.
    """
    from app.core.deps import resolve_project_scope  # noqa: PLC0415
    from app.services import test_management_audit_export as export  # noqa: PLC0415

    # Scope first (F-042): a non-member naming a project is refused before anything is read.
    await resolve_project_scope(db, current_user, str(project_id) if project_id else None)
    if project_id is None:
        raise HTTPException(status_code=422, detail=export.AUDIT_EXPORT_NEEDS_PROJECT)
    fmt = format.strip().lower() if isinstance(format, str) else "csv"
    if fmt not in export.AUDIT_EXPORT_FORMATS:
        raise HTTPException(status_code=422, detail=export.AUDIT_EXPORT_FORMAT_INVALID)
    actions, actor_id, entity_id, created_from, created_to = _filters(
        action, actor_id, entity_id, created_from, created_to
    )
    entity_type = entity_type if isinstance(entity_type, str) and entity_type else None
    statement = audit_log_query(
        project_id, entity_type=entity_type, actions=actions, actor_id=actor_id, entity_id=entity_id,
        created_from=created_from, created_to=created_to,
    )
    entries = await export.load_entries(db, statement)
    manifest = export.manifest(
        entries,
        project_id=project_id,
        filters={
            "entity_type": entity_type, "action": actions,
            "actor_id": str(actor_id) if actor_id else None,
            "entity_id": str(entity_id) if entity_id else None,
            "from": created_from.isoformat() if created_from else None,
            "to": created_to.isoformat() if created_to else None,
        },
        seal=await export.seal_head(db),
    )
    body = export.to_json(entries, manifest) if fmt == "json" else export.to_csv(entries)
    # Recorded and committed BEFORE the first byte: a download that cannot be recorded is not served.
    db.add(export.download_row(project_id=project_id, actor=current_user, manifest_doc=manifest, fmt=fmt))
    await db.commit()
    seal = manifest["seal"] or {}
    return Response(
        content=body,
        media_type=export.MEDIA_TYPES[fmt],
        headers={
            "Content-Disposition": f"attachment; filename=test-management-audit.{fmt}",
            "X-Audit-Export-Rows": str(manifest["row_count"]),
            "X-Audit-Export-SHA256": manifest["sha256"],
            "X-Audit-Export-Seal-Seq": str(seal.get("seq", "")),
            "X-Audit-Export-Seal-Hash": str(seal.get("hash", "")),
        },
    )
