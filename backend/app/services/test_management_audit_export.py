"""The test-management audit trail as a file an auditor can take away (TM-4 A2).

``GET /api/v1/test-management/audit/export`` writes the rows the Audit tab's
filters select, as CSV or JSON, with a manifest that lets the reader check the
file against itself and against the deployment's signed checkpoints:

* ``row_count`` and ``sha256``: the digest of the entries' canonical JSON
  (``canonical_json_bytes``), one entry per line, in file order. Re-serialising the
  JSON export's ``entries`` the same way gives the same digest.
* ``seal``: the newest signed checkpoint of ``test_case_audit_logs``
  (``audit_seal.heads``) at export time, or ``null`` when none was written
  yet. A row newer than ``sealed_through`` is not covered by a checkpoint.

One project per file, and at most ``AUDIT_EXPORT_MAX_ROWS`` rows: a larger
selection is refused with the count, never cut short, because a truncated
audit file reads as a complete one.

Read-only here. The route records the download (a ``settings_audit_log`` row,
not a row in the trail being exported) and commits before the first byte.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import TestCaseAuditLog
from app.services.canonical_json import canonical_json_bytes
from app.services.csv_safe import CSV_BOM, csv_line

AUDIT_EXPORT_FORMATS: tuple[str, ...] = ("csv", "json")
AUDIT_EXPORT_FORMAT_INVALID = "format must be csv or json."
AUDIT_EXPORT_MAX_ROWS = 50_000
AUDIT_EXPORT_TOO_MANY = (
    "{count} audit entries match: an export holds at most 50,000. Narrow the dates or the filters "
    "and export each part."
)
AUDIT_EXPORT_NEEDS_PROJECT = "Choose a project: the audit trail is exported one project at a time."
AUDIT_RANGE_INVALID = "'from' must be earlier than 'to'."
AUDIT_EXPORT_SCHEMA_VERSION = 1
AUDIT_EXPORT_DOWNLOADED = "test_audit_export_downloaded"

#: CSV columns, in order. JSON values (old / new values, the policy) are one compact JSON cell each.
COLUMNS: tuple[str, ...] = (
    "created_at", "id", "entity_type", "entity_id", "action", "actor_id", "actor_name",
    "actor_credential_kind", "transition_from", "transition_to", "reason", "details",
    "old_values", "new_values", "policy_snapshot",
)
_JSON_COLUMNS = frozenset({"old_values", "new_values", "policy_snapshot"})

MEDIA_TYPES = {"csv": "text/csv; charset=utf-8", "json": "application/json"}


def _stamp(value: Any) -> Optional[str]:
    if not isinstance(value, datetime):
        return None
    moment: datetime = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat()


def _id(value: Any) -> Optional[str]:
    return str(value) if value is not None else None


def entry(row: Any) -> dict:
    """One audit row as the export writes it. Every key is always present."""
    return {
        "created_at": _stamp(row.created_at),
        "id": _id(row.id),
        "entity_type": row.entity_type,
        "entity_id": _id(row.entity_id),
        "action": row.action,
        "actor_id": _id(row.actor_id),
        "actor_name": row.actor_name,
        "actor_credential_kind": getattr(row, "actor_credential_kind", None),
        "transition_from": row.transition_from,
        "transition_to": row.transition_to,
        "reason": row.reason,
        "details": row.details,
        "old_values": row.old_values,
        "new_values": row.new_values,
        "policy_snapshot": row.policy_snapshot,
    }


def entries_digest(entries: Sequence[dict]) -> str:
    """SHA-256 over each entry's canonical JSON followed by a newline, in order."""
    digest = hashlib.sha256()
    for item in entries:
        digest.update(canonical_json_bytes(item))
        digest.update(b"\n")
    return digest.hexdigest()


async def load_entries(db: AsyncSession, statement: Any) -> list[dict]:
    """The selected rows, newest first; 422 with the count when there are more than the cap."""
    total = (await db.execute(select(func.count()).select_from(statement.order_by(None).subquery()))).scalar() or 0
    if total > AUDIT_EXPORT_MAX_ROWS:
        raise HTTPException(status_code=422, detail=AUDIT_EXPORT_TOO_MANY.format(count=f"{total:,}"))
    rows = (await db.execute(statement.limit(AUDIT_EXPORT_MAX_ROWS))).scalars().all()
    return [entry(row) for row in rows]


async def seal_head(db: AsyncSession) -> Optional[dict]:
    from app.services import audit_seal  # noqa: PLC0415

    return (await audit_seal.heads(db)).get(TestCaseAuditLog.__tablename__)


def manifest(entries: Sequence[dict], *, project_id: uuid.UUID, filters: dict, seal: Optional[dict],
             exported_at: Optional[datetime] = None) -> dict:
    return {
        "kind": "testlookup.test_management_audit",
        "schema_version": AUDIT_EXPORT_SCHEMA_VERSION,
        "exported_at": _stamp(exported_at or datetime.now(timezone.utc)),
        "project_id": str(project_id),
        "filters": {key: value for key, value in filters.items() if value not in (None, [], "")},
        "row_count": len(entries),
        "sha256": entries_digest(entries),
        "digest_method": "sha256 over canonical JSON of each entry plus a newline, in file order",
        "seal": seal,
    }


def to_json(entries: Sequence[dict], manifest_doc: dict) -> bytes:
    return json.dumps({"manifest": manifest_doc, "entries": list(entries)}, ensure_ascii=False, indent=2).encode()


def _csv_value(column: str, value: Any) -> Any:
    if column in _JSON_COLUMNS:
        return "" if value is None else json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return value


def to_csv(entries: Sequence[dict]) -> bytes:
    """Spreadsheet-safe CSV (``csv_safe``): the manifest travels in the response headers."""
    parts = [CSV_BOM + csv_line(COLUMNS)]
    parts.extend(csv_line([_csv_value(column, item[column]) for column in COLUMNS]) for item in entries)
    return "".join(parts).encode("utf-8")


def download_row(*, project_id: uuid.UUID, actor: Any, manifest_doc: dict, fmt: str):
    """The ``settings_audit_log`` row for one download: who took which selection, and its digest."""
    from app.models.postgres import SettingsAuditLog  # noqa: PLC0415

    return SettingsAuditLog(
        setting_key=f"test_audit_export:{project_id}",
        action=AUDIT_EXPORT_DOWNLOADED,
        actor_id=getattr(actor, "id", None),
        actor_name=getattr(actor, "username", None) or getattr(actor, "email", None),
        changed_fields=[
            f"project_id={project_id}",
            f"format={fmt}",
            f"rows={manifest_doc['row_count']}",
            f"sha256={manifest_doc['sha256']}",
        ],
    )
