"""Outbound webhook deliveries saved with the change they report.

``webhook_service.emit_event`` opens its own session after the caller's
commit: a process that dies between the two loses the event. The functions
here are for an event raised inside a transaction. :func:`stage_event` writes
one ``PENDING`` delivery per matching subscription in that transaction, so the
delivery exists exactly when the change does.

Sending
-------
Once the outermost transaction commits, the staged deliveries are handed to
the queue on a worker thread, so neither the request nor the event loop waits
for the broker. A hand-over that is lost (broker down, process gone) is picked
up by the ``relay-pending-webhook-deliveries`` beat task, which runs every
minute over the same rows.

The flag and the project's subscriptions are read once per transaction: a bulk
change raises hundreds of events, and each must not ask again.

A webhook must never fail the change it reports: the rows are written inside a
SAVEPOINT, and an error there is logged and leaves the caller's transaction
usable. Offline (the default install) nothing is read or written.
"""
from __future__ import annotations

import asyncio
import hashlib
import uuid
from typing import Any, Optional

import structlog
from sqlalchemy import event, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.postgres import WebhookDelivery, WebhookSubscription

logger = structlog.get_logger("services.webhook_outbox")

_PENDING_KEY = "webhook.outbox.pending"
_TARGETS_KEY = "webhook.outbox.targets"
_LISTENING_KEY = "webhook.outbox.listening"

#: One project's enabled subscriptions, as ``(id, events)``.
Targets = list[tuple[uuid.UUID, list[str]]]


async def _targets(db: AsyncSession, project_id: uuid.UUID) -> Targets:
    """The subscriptions that may receive something now; none while the flag is off for the project."""
    known: dict[uuid.UUID, Targets] = _info(db).setdefault(_TARGETS_KEY, {})
    if project_id not in known:
        from app.services.feature_flags import is_enabled  # noqa: PLC0415

        rows: Targets = []
        if await is_enabled("outbound_webhooks", db=db, project_id=project_id):
            rows = [
                (subscription_id, list(events or []))
                for subscription_id, events in (
                    await db.execute(
                        select(WebhookSubscription.id, WebhookSubscription.events).where(
                            WebhookSubscription.project_id == project_id,
                            WebhookSubscription.enabled.is_(True),
                        )
                    )
                ).all()
            ]
        known[project_id] = rows
    return known[project_id]


async def stage_event(
    event_type: str,
    db: AsyncSession,
    *,
    project_id: uuid.UUID,
    payload: dict[str, Any],
    scope: str,
) -> int:
    """Write the deliveries of ``event_type`` in the caller's transaction; the number written.

    ``scope`` names the occurrence. The same scope never gives a subscription a
    second delivery, however often the change is retried.
    """
    from app.services.webhook_service import SUPPORTED_EVENTS  # noqa: PLC0415

    if settings.AI_OFFLINE_MODE:
        return 0
    if event_type not in SUPPORTED_EVENTS:
        raise ValueError(f"unknown webhook event {event_type!r}")
    read: dict[uuid.UUID, Targets] = _info(db).get(_TARGETS_KEY, {})
    if project_id in read and not any(event_type in events for _, events in read[project_id]):
        return 0
    # The caller's own rows first, outside the ``try``: an error in them is the caller's.
    await db.flush()
    try:
        async with db.begin_nested():
            wanted = [
                subscription_id for subscription_id, events in await _targets(db, project_id)
                if event_type in events
            ]
            if not wanted:
                return 0
            staged = list(
                (
                    await db.execute(
                        pg_insert(WebhookDelivery)
                        .values([
                            {
                                "id": uuid.uuid4(),
                                "subscription_id": subscription_id,
                                "event_type": event_type,
                                "event_payload": payload,
                                "delivery_key": hashlib.sha256(
                                    f"{scope}:{subscription_id}:{event_type}".encode("utf-8")
                                ).hexdigest(),
                                "status": "PENDING",
                                "attempt_count": 0,
                                "dispatch_attempts": 0,
                                "dispatch_failures": 0,
                            }
                            for subscription_id in wanted
                        ])
                        .on_conflict_do_nothing(index_elements=[WebhookDelivery.delivery_key])
                        .returning(WebhookDelivery.id)
                    )
                ).scalars().all()
            )
    except Exception as exc:  # noqa: BLE001 — the change stands without its webhook
        _info(db).pop(_TARGETS_KEY, None)  # a subscription deleted meanwhile: the next event reads again
        logger.warning(
            "webhook_stage_failed", event_type=event_type, project_id=str(project_id),
            error_type=type(exc).__name__,
        )
        return 0
    if staged:
        _info(db).setdefault(_PENDING_KEY, []).extend(staged)
    return len(staged)


# ── sending, once the change is committed ────────────────────────────────────


def _info(db: AsyncSession) -> dict[Any, Any]:
    """The session's own notes, cleared when its transaction ends."""
    sync = db.sync_session
    if not sync.info.get(_LISTENING_KEY):
        event.listen(sync, "after_commit", _on_commit)
        event.listen(sync, "after_soft_rollback", _on_rollback)
        sync.info[_LISTENING_KEY] = True
    return sync.info


def _on_commit(session: Session) -> None:
    """The outermost commit only: a released SAVEPOINT can still be rolled back around it."""
    if session.in_nested_transaction():
        return
    session.info.pop(_TARGETS_KEY, None)
    delivery_ids = session.info.pop(_PENDING_KEY, None)
    if not delivery_ids:
        return
    try:
        loop: Optional[asyncio.AbstractEventLoop] = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is None:
        return  # no loop to leave the request on: the relay sends them
    loop.run_in_executor(None, _queue, list(delivery_ids))


def _on_rollback(session: Session, previous_transaction: Any) -> None:
    if getattr(previous_transaction, "parent", None) is None:
        session.info.pop(_TARGETS_KEY, None)
        session.info.pop(_PENDING_KEY, None)


def _queue(delivery_ids: list[uuid.UUID]) -> None:
    """Hand committed deliveries to the queue. The first failure stops: the relay sends the rest."""
    try:
        from app.worker.tasks import deliver_webhook  # noqa: PLC0415

        for delivery_id in delivery_ids:
            deliver_webhook.delay(delivery_id=str(delivery_id))
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "webhook_queue_failed", waiting=len(delivery_ids), error_type=type(exc).__name__,
        )
