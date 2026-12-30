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

The JSON file also has a ``signature``: the deployment's compliance signing key
over the manifest's digest, so ``testlookup audit verify-export`` can tell,
without a server, that the entries, the filters and the project are the ones
this deployment wrote. ``null`` until the deployment has a key (the hourly
checkpoint makes it; an export never does).

One project per file, and at most ``AUDIT_EXPORT_MAX_ROWS`` rows in a direct
export: a larger selection is refused with the count, never cut short, because
a truncated audit file reads as a complete one. The background export
(``test_case_export_jobs``, kind ``audit``) writes the same file and holds more.

Read-only here. The route records the download (a ``settings_audit_log`` row,
not a row in the trail being exported) and commits before the first byte.
"""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import TestCaseAuditLog
from app.services import test_case_export_job_vocab as job_vocab
from app.services.canonical_json import canonical_json_bytes
from app.services.csv_safe import CSV_BOM, csv_line

AUDIT_EXPORT_FORMATS: tuple[str, ...] = job_vocab.AUDIT_FORMATS
AUDIT_EXPORT_FORMAT_INVALID = "format must be csv or json."
AUDIT_EXPORT_MAX_ROWS = job_vocab.DIRECT_MAX_ROWS[job_vocab.KIND_AUDIT]
AUDIT_EXPORT_NEEDS_PROJECT = "Choose a project: the audit trail is exported one project at a time."
AUDIT_RANGE_INVALID = "'from' must be earlier than 'to'."
AUDIT_EXPORT_SCHEMA_VERSION = 1

#: What the signature covers (UTF-8). The CLI's offline check restates it (tests/test_audit_export_cli_parity.py).
SIGNATURE_LABEL = "testlookup-test-management-audit-v1"
SIGNED_STATEMENT = SIGNATURE_LABEL + "\n{project_id}\n{manifest_sha256}\n{key_id}\n"
#: The filters of a selection, as the manifest and a background export's row name them.
FILTER_NAMES: tuple[str, ...] = ("entity_type", "action", "actor_id", "entity_id", "from", "to")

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


def clean_filters(given: Mapping[str, Any]) -> dict:
    """The selection as the manifest and a job row keep it: known names, JSON-safe values, nothing empty."""
    kept: dict[str, Any] = {}
    for name in FILTER_NAMES:
        value = given.get(name)
        if value in (None, "", []):
            continue
        if isinstance(value, datetime):
            value = value.isoformat()
        kept[name] = [str(item) for item in value] if isinstance(value, (list, tuple)) else str(value)
    return kept


def selection(project_id: uuid.UUID, filters: Mapping[str, Any]) -> Any:
    """The trail's one filtered statement for :func:`clean_filters`' values."""
    from app.services.test_management_query_service import audit_log_query  # noqa: PLC0415

    def read(name: str, parse: Any) -> Any:
        return parse(filters[name]) if filters.get(name) else None

    return audit_log_query(
        project_id, entity_type=filters.get("entity_type"), actions=filters.get("action"),
        actor_id=read("actor_id", uuid.UUID), entity_id=read("entity_id", uuid.UUID),
        created_from=read("from", datetime.fromisoformat), created_to=read("to", datetime.fromisoformat),
    )


async def refuse_too_many(db: AsyncSession, statement: Any) -> None:
    """422 ``export_too_large`` with the count when a direct export could not hold the selection whole."""
    total = (await db.execute(select(func.count()).select_from(statement.order_by(None).subquery()))).scalar() or 0
    if total > AUDIT_EXPORT_MAX_ROWS:
        raise HTTPException(
            status_code=422,
            detail=job_vocab.too_large("export_too_large", job_vocab.KIND_AUDIT, int(total), AUDIT_EXPORT_MAX_ROWS),
        )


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


def manifest_digest(manifest_doc: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json_bytes(dict(manifest_doc))).hexdigest()


async def signature(db: AsyncSession, manifest_doc: Mapping[str, Any]) -> Optional[dict]:
    """The deployment's signature over the manifest, or None while the deployment has no usable key."""
    from app.services import compliance_signing  # noqa: PLC0415

    key = await compliance_signing.active_signing_key(db, actor=None, create=False)
    if key is None:
        return None
    digest = manifest_digest(manifest_doc)
    statement = SIGNED_STATEMENT.format(
        project_id=manifest_doc["project_id"], manifest_sha256=digest, key_id=key.key_id,
    )
    return {
        "algorithm": compliance_signing.SIGNING_ALGORITHM,
        "statement": SIGNATURE_LABEL,
        "manifest_sha256": digest,
        "key_id": key.key_id,
        "signature": base64.b64encode(key.private_key.sign(statement.encode("utf-8"))).decode("ascii"),
    }


@dataclass(frozen=True)
class AuditFile:
    """One export, read and signed: what is left is to write it down."""

    entries: list[dict]
    manifest: dict
    signature: Optional[dict]

    def __len__(self) -> int:
        return len(self.entries)

    def render(self, fmt: str) -> bytes:
        return to_json(self.entries, self.manifest, self.signature) if fmt == "json" else to_csv(self.entries)


async def read_file(db: AsyncSession, *, project_id: uuid.UUID, filters: Mapping[str, Any], limit: int) -> AuditFile:
    """The selection's rows with their manifest. The caller has refused a selection of more than ``limit``."""
    rows = (await db.execute(selection(project_id, filters).limit(limit))).scalars().all()
    entries = [entry(row) for row in rows]
    manifest_doc = manifest(entries, project_id=project_id, filters=dict(filters), seal=await seal_head(db))
    return AuditFile(entries=entries, manifest=manifest_doc, signature=await signature(db, manifest_doc))


def headers(manifest_doc: Mapping[str, Any]) -> dict[str, str]:
    """The manifest's facts as response headers: a CSV file has nowhere else to say them."""
    seal = manifest_doc.get("seal") or {}
    return {
        "X-Audit-Export-Rows": str(manifest_doc["row_count"]),
        "X-Audit-Export-SHA256": manifest_doc["sha256"],
        "X-Audit-Export-Seal-Seq": str(seal.get("seq", "")),
        "X-Audit-Export-Seal-Hash": str(seal.get("hash", "")),
    }


def to_json(entries: Sequence[dict], manifest_doc: dict, signature_doc: Optional[dict] = None) -> bytes:
    document = {"manifest": manifest_doc, "signature": signature_doc, "entries": list(entries)}
    return json.dumps(document, ensure_ascii=False, indent=2).encode()


def _csv_value(column: str, value: Any) -> Any:
    if column in _JSON_COLUMNS:
        return "" if value is None else json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return value


def to_csv(entries: Sequence[dict]) -> bytes:
    """Spreadsheet-safe CSV (``csv_safe``): the manifest travels in the response headers."""
    parts = [CSV_BOM + csv_line(COLUMNS)]
    parts.extend(csv_line([_csv_value(column, item[column]) for column in COLUMNS]) for item in entries)
    return "".join(parts).encode("utf-8")


def download_row(*, project_id: uuid.UUID, actor: Any, manifest_doc: dict, fmt: str) -> Any:
    """The ``settings_audit_log`` row for one download (built by ``download_audit``, with the other bulk downloads)."""
    from app.services.download_audit import audit_trail_download_row  # noqa: PLC0415

    return audit_trail_download_row(
        project_id=project_id, actor=actor, fmt=fmt,
        rows=manifest_doc["row_count"], sha256=manifest_doc["sha256"],
    )
