"""Audit rows can be copied to a collector outside the database.

Runs the real forwarder over an in-memory SQLite database; the collector is a
recording double in place of the HTTP client, so nothing leaves the process.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.postgres import (
    AccessAuditLog,
    AuditCheckpoint,
    AuditPruning,
    AuditStreamCursor,
    ComplianceSigningKey,
    IdentityEvent,
    SecretRef,
    SettingsAuditLog,
    TestCaseAuditLog,
    TestSignature,
    User,
)
from app.services import audit_seal, audit_stream

_TABLES = [
    User.__table__, ComplianceSigningKey.__table__, SecretRef.__table__, SettingsAuditLog.__table__,
    AccessAuditLog.__table__, TestCaseAuditLog.__table__, IdentityEvent.__table__,
    TestSignature.__table__,
    AuditCheckpoint.__table__, AuditPruning.__table__, AuditStreamCursor.__table__,
]
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
URL = "https://collector.example.test/ingest"
SECRET = "s" * 40


@pytest.fixture(autouse=True)
def _signing_logger_is_not_bound_here(monkeypatch):
    """Keep the signing module's own logger unused by these tests.

    The application caches a logger on its first use, and a cached logger no
    longer reaches ``structlog.testing.capture_logs``. The signing tests
    capture that module's events, so the first use must not happen here.
    """
    import structlog

    from app.services import compliance_signing as signing

    monkeypatch.setattr(signing, "logger", structlog.get_logger("audit-seal-tests"))


@pytest.fixture
async def db():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _connect(dbapi_connection, _record):
        dbapi_connection.isolation_level = None

    @event.listens_for(engine.sync_engine, "begin")
    def _begin(conn):
        conn.exec_driver_sql("BEGIN")

    async with engine.begin() as conn:
        await conn.run_sync(User.metadata.create_all, tables=_TABLES)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


class Collector:
    def __init__(self):
        self.posts: list[dict] = []
        self.status = 200

    async def post(self, url, *, content, headers, timeout, follow_redirects):
        self.posts.append({"url": url, "body": content, "headers": headers, "follow_redirects": follow_redirects})
        return SimpleNamespace(status_code=self.status)

    def events(self, stream: str) -> list[dict]:
        return [
            item for post in self.posts for item in json.loads(post["body"])["events"]
            if json.loads(post["body"])["stream"] == stream
        ]


@pytest.fixture
def collector(monkeypatch):
    double = Collector()
    monkeypatch.setattr(audit_stream, "get_integration_http_client", lambda _scope=None: double)

    async def _allowed(_url, *, scope=None):
        return None

    monkeypatch.setattr(audit_stream, "egress_block_reason", _allowed)
    monkeypatch.setattr(audit_stream.settings, "AUDIT_STREAM_URL", URL)
    monkeypatch.setattr(audit_stream.settings, "AUDIT_STREAM_SECRET", SECRET)
    monkeypatch.setattr(audit_stream.settings, "AI_OFFLINE_MODE", False)
    return double


def _access(at: datetime, name: str = "Ada") -> AccessAuditLog:
    return AccessAuditLog(
        id=uuid.uuid4(), actor_name=name, action="role_changed", after_value={"role": "admin"}, created_at=at,
    )


async def _started(db) -> None:
    """The first run only marks where the stream begins."""
    assert (await audit_stream.forward(db, now=NOW))["sent"] == {}


async def test_it_starts_where_it_was_turned_on_and_sends_only_what_follows(db, collector):
    db.add(_access(NOW - timedelta(days=3), "Before"))
    await db.flush()
    await _started(db)
    assert collector.posts == []

    row = _access(NOW + timedelta(minutes=5))
    db.add(row)
    await db.flush()
    out = await audit_stream.forward(db, now=NOW + timedelta(hours=1))

    assert out == {"status": "sent", "sent": {"access_audit_logs": 1}, "failed": {}}
    (sent,) = collector.events("access_audit_logs")
    assert sent["id"] == str(row.id) and sent["actor_name"] == "Ada" and sent["after_value"] == {"role": "admin"}


async def test_the_body_is_signed_and_redirects_are_not_followed(db, collector):
    await _started(db)
    db.add(_access(NOW + timedelta(minutes=5)))
    await db.flush()
    await audit_stream.forward(db, now=NOW + timedelta(hours=1))

    (post,) = collector.posts
    expected = hmac.new(SECRET.encode(), post["body"], hashlib.sha256).hexdigest()
    assert post["headers"][audit_stream.SIGNATURE_HEADER] == expected
    assert post["url"] == URL and post["follow_redirects"] is False
    assert SECRET.encode() not in post["body"]


async def test_a_refused_batch_is_sent_again_and_an_accepted_one_is_not(db, collector):
    await _started(db)
    db.add(_access(NOW + timedelta(minutes=5)))
    await db.flush()

    collector.status = 503
    out = await audit_stream.forward(db, now=NOW + timedelta(hours=1))
    assert out["status"] == "failed" and out["failed"] == {"access_audit_logs": "http_503"}

    collector.status = 200
    assert (await audit_stream.forward(db, now=NOW + timedelta(hours=2)))["sent"] == {"access_audit_logs": 1}
    assert (await audit_stream.forward(db, now=NOW + timedelta(hours=3)))["sent"] == {}
    assert len(collector.posts) == 2  # refused, then accepted; nothing after that


async def test_a_long_backlog_goes_in_batches_in_order(db, collector, monkeypatch):
    monkeypatch.setattr(audit_stream, "BATCH_ROWS", 2)
    await _started(db)
    rows = [_access(NOW + timedelta(minutes=index)) for index in range(1, 6)]
    db.add_all(rows)
    await db.flush()

    out = await audit_stream.forward(db, now=NOW + timedelta(hours=1))
    assert out["sent"] == {"access_audit_logs": 5}
    assert [item["id"] for item in collector.events("access_audit_logs")] == [str(row.id) for row in rows]
    assert [len(json.loads(post["body"])["events"]) for post in collector.posts] == [2, 2, 1]


async def test_a_row_too_recent_to_be_settled_waits(db, collector):
    await _started(db)
    db.add(_access(NOW + timedelta(minutes=58)))
    await db.flush()
    assert (await audit_stream.forward(db, now=NOW + timedelta(hours=1)))["sent"] == {}
    assert (await audit_stream.forward(db, now=NOW + timedelta(hours=2)))["sent"] == {"access_audit_logs": 1}


async def test_new_checkpoints_are_sent_with_the_rows(db, collector):
    await _started(db)
    db.add(_access(NOW + timedelta(minutes=5)))
    await db.flush()
    await audit_seal.seal(db, now=NOW + timedelta(minutes=30))
    checkpoint = (await db.execute(select(AuditCheckpoint))).scalar_one()
    checkpoint.sealed_at = NOW + timedelta(minutes=30)
    await db.flush()

    out = await audit_stream.forward(db, now=NOW + timedelta(hours=1))
    assert out["sent"]["audit_checkpoints"] == 1
    (sent,) = collector.events("audit_checkpoints")
    assert sent["hash"] == checkpoint.hash and sent["signature"] == checkpoint.signature


@pytest.mark.parametrize("url,secret,reason", [
    (URL, "", "not_configured"),
    ("", SECRET, "not_configured"),
    (URL, "short", "secret_too_short"),
    ("http://collector.example.test/ingest", SECRET, "invalid_url"),
    ("https://user:pw@collector.example.test/ingest", SECRET, "invalid_url"),
])
async def test_a_half_or_badly_configured_stream_sends_nothing(db, collector, monkeypatch, url, secret, reason):
    monkeypatch.setattr(audit_stream.settings, "AUDIT_STREAM_URL", url)
    monkeypatch.setattr(audit_stream.settings, "AUDIT_STREAM_SECRET", secret)
    assert await audit_stream.forward(db, now=NOW) == {"status": "refused", "reason": reason}
    assert collector.posts == []


async def test_a_target_the_egress_rules_refuse_gets_nothing(db, collector, monkeypatch):
    async def _blocked(_url, *, scope=None):
        return "blocked_target:10.0.0.1"

    monkeypatch.setattr(audit_stream, "egress_block_reason", _blocked)
    assert await audit_stream.forward(db, now=NOW) == {"status": "refused", "reason": "target_not_allowed"}
    assert collector.posts == []


async def test_offline_mode_sends_only_to_an_origin_the_operator_listed(db, collector, monkeypatch):
    monkeypatch.setattr(audit_stream.settings, "AI_OFFLINE_MODE", True)
    assert await audit_stream.forward(db, now=NOW) == {"status": "refused", "reason": "offline_mode"}

    monkeypatch.setattr(
        audit_stream.settings, "INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_AUDIT_STREAM", "https://collector.example.test",
    )
    assert (await audit_stream.forward(db, now=NOW))["status"] == "sent"


async def test_with_nothing_configured_it_is_off(db, monkeypatch):
    monkeypatch.setattr(audit_stream.settings, "AUDIT_STREAM_URL", "")
    monkeypatch.setattr(audit_stream.settings, "AUDIT_STREAM_SECRET", "")
    assert await audit_stream.forward(db, now=NOW) == {"status": "off"}
    assert (await db.execute(select(AuditStreamCursor))).first() is None
