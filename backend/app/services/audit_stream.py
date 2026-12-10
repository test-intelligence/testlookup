"""Send audit rows to a collector the operator runs (a SIEM, a log pipeline).

Off unless ``AUDIT_STREAM_URL`` and ``AUDIT_STREAM_SECRET`` are both set. The
hourly maintenance task then posts, per audit table, the rows written since
its last run, oldest first, and the signed checkpoints over them
(``app/services/audit_seal.py``). A copy outside the database is what an
administrator of the database cannot rewrite, and the checkpoint hashes in it
are what shows a chain that was cut back.

Delivery:

* One JSON document per batch: ``{"source", "stream", "sent_at", "events"}``.
  ``X-TestLookup-Signature`` is the hex HMAC-SHA256 of the body under
  ``AUDIT_STREAM_SECRET``, as for outbound webhooks.
* At least once. A table's position moves only after the collector answers
  2xx; a failed batch is sent again next hour, so a collector must tolerate
  an event id it has seen before.
* Rows younger than ``audit_seal.SEAL_LAG`` wait for the next run, for the
  reason given there.
* It starts from the moment it is first turned on. Earlier rows are not sent.

The events are the audit rows as stored: names, addresses and before/after
values included. That is the point of the copy, and it is why the target is
the operator's to choose: https only, public addresses only unless the exact
origin is listed in ``INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_AUDIT_STREAM``.
With ``AI_OFFLINE_MODE`` on, only such a listed origin is used.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlsplit

import structlog
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.http_client import get_integration_http_client
from app.models.postgres import AuditCheckpoint, AuditStreamCursor
from app.services import audit_seal
from app.services.url_safety import (
    IntegrationScope,
    _private_origin_is_allowlisted,
    egress_block_reason,
)
from app.services.webhook_service import compute_signature

logger = structlog.get_logger()

BATCH_ROWS = 200
MAX_BATCHES_PER_STREAM = 25
SIGNATURE_HEADER = "X-TestLookup-Signature"
MIN_SECRET_LENGTH = 32
_TIMEOUT_SECONDS = 15.0


@dataclass(frozen=True, slots=True)
class Stream:
    model: Any
    clock: str  # the column a row is ordered and resumed by

    @property
    def name(self) -> str:
        return str(self.model.__tablename__)


STREAMS: tuple[Stream, ...] = (
    *(Stream(table.model, "created_at") for table in audit_seal.SEALED_TABLES),
    Stream(AuditCheckpoint, "sealed_at"),
)


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return audit_seal._stamp(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if hasattr(value, "value") and not isinstance(value, (str, int, float, bool)):
        return value.value
    return value


def event_document(row: Any) -> dict[str, Any]:
    """Every stored column of the row, ids included."""
    return {column.name: _plain(getattr(row, column.name)) for column in row.__table__.columns}


async def refusal(url: str, secret: str) -> Optional[str]:
    """Why nothing may be sent, or ``None``. Never echoes the URL or the secret."""
    if not url or not secret:
        return "not_configured"
    if len(secret) < MIN_SECRET_LENGTH:
        return "secret_too_short"
    try:
        parts = urlsplit(url)
    except ValueError:
        return "invalid_url"
    if parts.scheme.lower() != "https" or not parts.hostname or parts.username or parts.password:
        return "invalid_url"
    if settings.AI_OFFLINE_MODE and not _private_origin_is_allowlisted(url, IntegrationScope.AUDIT_STREAM):
        return "offline_mode"
    block = await egress_block_reason(url, scope=IntegrationScope.AUDIT_STREAM)
    return "target_not_allowed" if block else None


async def _cursor(db: AsyncSession, stream: Stream, *, start: datetime) -> AuditStreamCursor:
    cursor = await db.get(AuditStreamCursor, stream.name)
    if cursor is None:
        # First run for this table: begin here; earlier rows are not sent.
        cursor = AuditStreamCursor(table_name=stream.name, last_at=start, last_id=None)
        db.add(cursor)
        await db.flush()
    return cursor


async def _next_rows(db: AsyncSession, stream: Stream, cursor: AuditStreamCursor, *, upto: datetime) -> list[Any]:
    model, clock = stream.model, getattr(stream.model, stream.clock)
    after = clock > cursor.last_at
    if cursor.last_id is not None:
        after = or_(after, and_(clock == cursor.last_at, model.id > cursor.last_id))
    return list((await db.execute(
        select(model).where(after, clock <= upto).order_by(clock, model.id).limit(BATCH_ROWS)
    )).scalars().all())


async def _post(url: str, secret: str, stream: Stream, rows: list[Any], *, now: datetime) -> Optional[str]:
    """Send one batch. ``None`` on a 2xx answer, otherwise a short reason."""
    body = json.dumps({
        "source": "testlookup",
        "stream": stream.name,
        "sent_at": audit_seal._stamp(now),
        "events": [event_document(row) for row in rows],
    }, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    try:
        response = await get_integration_http_client(IntegrationScope.AUDIT_STREAM).post(
            url, content=body, timeout=_TIMEOUT_SECONDS, follow_redirects=False,
            headers={"Content-Type": "application/json", SIGNATURE_HEADER: compute_signature(secret, body)},
        )
    except Exception as exc:  # noqa: BLE001 - the reason is kept to the error's type: a message may quote the URL
        return type(exc).__name__
    return None if 200 <= response.status_code < 300 else f"http_{response.status_code}"


async def forward(db: AsyncSession, *, now: Optional[datetime] = None) -> dict[str, Any]:
    """Send what is due. Stages each table's new position; the caller commits."""
    url, secret = settings.AUDIT_STREAM_URL.strip(), settings.AUDIT_STREAM_SECRET
    if not url and not secret:
        return {"status": "off"}
    reason = await refusal(url, secret)
    if reason is not None:
        logger.warning("audit_stream_refused", reason=reason)
        return {"status": "refused", "reason": reason}
    observed = audit_seal._utc(now or datetime.now(timezone.utc))
    upto = observed - audit_seal.SEAL_LAG
    sent: dict[str, int] = {}
    failed: dict[str, str] = {}
    for stream in STREAMS:
        cursor = await _cursor(db, stream, start=upto)
        for _ in range(MAX_BATCHES_PER_STREAM):
            rows = await _next_rows(db, stream, cursor, upto=upto)
            if not rows:
                break
            failure = await _post(url, secret, stream, rows, now=observed)
            if failure is not None:
                failed[stream.name] = failure
                logger.warning("audit_stream_delivery_failed", stream=stream.name, reason=failure)
                break
            cursor.last_at = getattr(rows[-1], stream.clock)
            cursor.last_id = rows[-1].id
            sent[stream.name] = sent.get(stream.name, 0) + len(rows)
            await db.flush()
            if len(rows) < BATCH_ROWS:
                break
    return {"status": "failed" if failed else "sent", "sent": sent, "failed": failed}
