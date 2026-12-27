"""Old operational records can be deleted on a schedule.

Notification logs, webhook deliveries, invitations and usage events grew for
the life of an install: nothing removed a row. Each now has an opt-in period.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateTable

from app.core.config import settings
from app.models.postgres import NotificationLog, ProductUsageEvent, UserInvitation, WebhookDelivery
from app.models.postgres import ChangeRequest, RetentionHold
from app.services import operational_retention

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
SETTINGS = (
    "NOTIFICATION_LOG_RETENTION_DAYS", "WEBHOOK_DELIVERY_RETENTION_DAYS",
    "INVITATION_RETENTION_DAYS", "USAGE_EVENT_RETENTION_DAYS",
)
MODELS = (NotificationLog, WebhookDelivery, UserInvitation, ProductUsageEvent)


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type, _compiler, **_kw):
    return "JSON"


@pytest.fixture
async def db():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        for model in (*MODELS, ChangeRequest, RetentionHold):
            await conn.execute(CreateTable(model.__table__))
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def _ago(days: int) -> datetime:
    return NOW - timedelta(days=days)


async def _seed(db) -> dict[str, uuid.UUID]:
    ids = {name: uuid.uuid4() for name in (
        "old_sent", "old_pending", "new_sent", "old_delivered", "old_sending", "new_failed",
        "long_expired", "just_expired", "old_usage", "new_usage",
    )}

    def notification(key: str, days: int, status: str) -> NotificationLog:
        return NotificationLog(id=ids[key], channel="email", event_type="run_failed", title="t", body="b",
                               status=status, created_at=_ago(days), updated_at=_ago(days), is_read=False,
                               delivery_attempts=0)

    def webhook(key: str, days: int, status: str) -> WebhookDelivery:
        return WebhookDelivery(id=ids[key], subscription_id=uuid.uuid4(), event_type="run.completed",
                               status=status, attempt_count=0, dispatch_attempts=0, dispatch_failures=0,
                               created_at=_ago(days))

    def invitation(key: str, expired_days: int) -> UserInvitation:
        return UserInvitation(id=ids[key], email=f"{key}@example.com", role="QA_ENGINEER", is_used=False,
                              expires_at=_ago(expired_days), created_at=_ago(expired_days + 7))

    db.add_all([
        notification("old_sent", 200, "sent"), notification("old_pending", 200, "pending"),
        notification("new_sent", 10, "sent"),
        webhook("old_delivered", 200, "DELIVERED"), webhook("old_sending", 200, "SENDING"),
        webhook("new_failed", 10, "FAILED"),
        invitation("long_expired", 200), invitation("just_expired", 10),
        ProductUsageEvent(id=ids["old_usage"], event_name="page_view", created_at=_ago(200)),
        ProductUsageEvent(id=ids["new_usage"], event_name="page_view", created_at=_ago(10)),
    ])
    await db.commit()
    return ids


async def _left(db) -> set[uuid.UUID]:
    left: set[uuid.UUID] = set()
    for model in MODELS:
        left |= set((await db.execute(select(model.id))).scalars().all())
    return left


def test_every_period_is_off_by_default():
    assert [type(settings).model_fields[name].default for name in SETTINGS] == [0, 0, 0, 0]


async def test_with_no_period_nothing_is_deleted(db, monkeypatch):
    for name in SETTINGS:
        monkeypatch.setattr(settings, name, 0)
    ids = await _seed(db)
    assert await operational_retention.purge(db, now=NOW) == {}
    assert await _left(db) == set(ids.values())


async def test_old_finished_rows_go_and_anything_still_owed_stays(db, monkeypatch):
    for name in SETTINGS:
        monkeypatch.setattr(settings, name, 90)
    ids = await _seed(db)

    counts = await operational_retention.purge(db, now=NOW)
    await db.commit()

    assert counts == {
        "notification_logs": 1, "webhook_deliveries": 1, "user_invitations": 1, "product_usage_events": 1,
    }
    gone = {"old_sent", "old_delivered", "long_expired", "old_usage"}
    assert await _left(db) == {value for key, value in ids.items() if key not in gone}
    # A second run finds nothing more: the waiting notification and the webhook being sent are kept.
    assert sum((await operational_retention.purge(db, now=NOW)).values()) == 0


async def test_each_table_has_its_own_period(db, monkeypatch):
    for name in SETTINGS:
        monkeypatch.setattr(settings, name, 0)
    monkeypatch.setattr(settings, "USAGE_EVENT_RETENTION_DAYS", 5)
    ids = await _seed(db)

    assert await operational_retention.purge(db, now=NOW) == {"product_usage_events": 2}
    await db.commit()
    assert await _left(db) == {v for k, v in ids.items() if k not in {"old_usage", "new_usage"}}


def test_the_hourly_task_runs_the_purge_and_owns_the_commit():
    from app.worker import tasks

    source = Path(tasks.__file__).read_text()
    step = source[source.index("operational = None"):source.index("sealed_audit = None")]
    assert "operational_retention.purge(operational_db)" in step and "await operational_db.commit()" in step
    assert "commit(" not in Path(operational_retention.__file__).read_text()
