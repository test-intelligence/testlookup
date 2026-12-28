"""A change to a stored audit row shows when the checkpoints are verified.

The audit tables are append-only in the application; this is about someone
with database access. Runs the real sealing, signing and verification over an
in-memory SQLite database.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, event, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.postgres import (
    AccessAuditLog,
    AuditCheckpoint,
    AuditPruning,
    ComplianceSigningKey,
    IdentityEvent,
    SecretRef,
    SettingsAuditLog,
    TestCaseAuditLog,
    TestSignature,
    User,
)
from app.services import audit_seal, compliance_signing

_TABLES = [
    User.__table__, ComplianceSigningKey.__table__, SecretRef.__table__, SettingsAuditLog.__table__,
    AccessAuditLog.__table__, TestCaseAuditLog.__table__, IdentityEvent.__table__,
    AuditCheckpoint.__table__, AuditPruning.__table__, TestSignature.__table__,
]
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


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


def _access(minutes_ago: int, action: str = "role_changed", name: str = "Ada") -> AccessAuditLog:
    return AccessAuditLog(
        id=uuid.uuid4(), actor_name=name, action=action, before_value={"role": "viewer"},
        after_value={"role": "admin"}, created_at=NOW - timedelta(minutes=minutes_ago),
    )


def _signature(minutes_ago: int) -> TestSignature:
    return TestSignature(
        id=uuid.uuid4(), entity_type="test_case", entity_id=uuid.uuid4(), entity_label="Pay by card", entity_version=4,
        action="approve", meaning="reviewed", method="password", content_digest="0" * 64, signer_name="Ada",
        created_at=NOW - timedelta(minutes=minutes_ago),
    )


async def _problems(db, table: str = "access_audit_logs") -> list[str]:
    report = await audit_seal.verify(db)
    return [item["problem"] for item in report["tables"][table]["problems"]]


async def test_sealed_rows_verify_and_the_chain_links(db):
    db.add_all([_access(120), _access(90)])
    await db.flush()
    assert await audit_seal.seal(db, now=NOW) == {"access_audit_logs": 1}
    db.add(_access(5))  # written after the first stretch was closed
    await db.flush()
    assert await audit_seal.seal(db, now=NOW + timedelta(minutes=30)) == {"access_audit_logs": 1}

    first, second = (await db.execute(select(AuditCheckpoint).order_by(AuditCheckpoint.seq))).scalars().all()
    assert (first.seq, first.row_count, first.prev_hash) == (1, 2, None)
    assert (second.seq, second.row_count, second.prev_hash) == (2, 1, first.hash)
    report = await audit_seal.verify(db)
    assert report["intact"] is True
    assert report["tables"]["access_audit_logs"]["rows_sealed"] == 3
    assert (await audit_seal.heads(db))["access_audit_logs"]["hash"] == second.hash


async def test_a_row_too_recent_to_be_settled_waits_for_the_next_run(db):
    db.add_all([_access(60), _access(2)])
    await db.flush()
    await audit_seal.seal(db, now=NOW)

    report = await audit_seal.verify(db)
    assert report["tables"]["access_audit_logs"]["rows_sealed"] == 1
    assert report["rows_not_yet_sealed"]["access_audit_logs"] == 1
    assert await audit_seal.seal(db, now=NOW) == {}  # nothing new: no empty checkpoint


async def test_a_changed_row_is_reported(db):
    row = _access(60)
    db.add_all([row, _access(50)])
    await db.flush()
    await audit_seal.seal(db, now=NOW)

    await db.execute(update(AccessAuditLog).where(AccessAuditLog.id == row.id).values(actor_name="Mallory"))
    db.expire_all()

    assert await _problems(db) == ["rows_altered"]


@pytest.mark.parametrize("values", [
    {"signer_name": "Mallory"}, {"meaning": "approved"}, {"content_digest": "1" * 64}, {"entity_version": 5},
    {"created_at": NOW - timedelta(minutes=61)}, {"entity_id": uuid.uuid4()}, {"action": "reject"},
], ids=lambda values: next(iter(values)))
async def test_a_changed_electronic_signature_is_reported(db, values):
    row = _signature(60)
    db.add_all([row, _signature(62)])
    await db.flush()
    await audit_seal.seal(db, now=NOW)
    assert await _problems(db, "test_signatures") == []

    await db.execute(update(TestSignature).where(TestSignature.id == row.id).values(**values))
    db.expire_all()

    assert await _problems(db, "test_signatures") == ["rows_altered"]


async def test_a_removed_row_and_an_added_row_are_reported(db):
    row = _access(60)
    db.add_all([row, _access(50)])
    await db.flush()
    await audit_seal.seal(db, now=NOW)

    await db.execute(delete(AccessAuditLog).where(AccessAuditLog.id == row.id))
    assert await _problems(db) == ["rows_missing"]

    db.add_all([_access(55), _access(56)])  # backdated into the sealed stretch
    await db.flush()
    assert await _problems(db) == ["rows_added"]


async def test_one_row_swapped_for_another_is_reported(db):
    row = _access(60)
    db.add(row)
    await db.flush()
    await audit_seal.seal(db, now=NOW)

    await db.execute(delete(AccessAuditLog).where(AccessAuditLog.id == row.id))
    db.add(_access(60, action="member_removed"))  # the count is the same; the sum is not
    await db.flush()
    assert await _problems(db) == ["rows_altered"]


async def test_the_retention_purge_does_not_read_as_tampering(db):
    old, kept = _access(600), _access(60)
    db.add_all([old, kept])
    await db.flush()
    await audit_seal.seal(db, now=NOW)

    where = (AccessAuditLog.created_at < NOW - timedelta(minutes=300),)
    assert await audit_seal.record_pruning(db, AccessAuditLog, *where) == 1
    await db.execute(delete(AccessAuditLog).where(*where))

    assert await _problems(db) == []
    pruning = (await db.execute(select(AuditPruning))).scalar_one()
    assert (pruning.checkpoint_seq, pruning.removed_count) == (1, 1) and pruning.signature


async def test_a_purge_of_rows_never_sealed_records_nothing(db):
    db.add(_access(600))
    await db.flush()
    assert await audit_seal.record_pruning(db, AccessAuditLog, AccessAuditLog.action == "role_changed") == 0
    assert (await db.execute(select(AuditPruning))).first() is None


async def test_a_pruning_record_nobody_signed_does_not_excuse_a_removal(db):
    row = _access(60)
    db.add(row)
    await db.flush()
    await audit_seal.seal(db, now=NOW)

    # What someone without the signing key could write to cover a removal.
    await audit_seal.record_pruning(db, AccessAuditLog, AccessAuditLog.id == row.id)
    await db.execute(delete(AccessAuditLog).where(AccessAuditLog.id == row.id))
    forged = (await db.execute(select(AuditPruning))).scalar_one()
    forged.signature = "AAAA"
    await db.flush()
    assert await _problems(db) == ["pruning_signature_invalid", "rows_missing"]

    forged.signature = None
    forged.key_id = None
    await db.flush()
    assert await _problems(db) == ["pruning_unsigned"]


async def test_an_edited_or_removed_checkpoint_is_reported(db):
    for minutes in (180, 120, 60):
        db.add(_access(minutes))
        await db.flush()
        await audit_seal.seal(db, now=NOW - timedelta(minutes=minutes - 20))
    checkpoints = (await db.execute(select(AuditCheckpoint).order_by(AuditCheckpoint.seq))).scalars().all()
    assert [c.seq for c in checkpoints] == [1, 2, 3]

    checkpoints[0].row_count = 0  # its hash no longer matches its fields
    await db.flush()
    assert "checkpoint_altered" in await _problems(db)

    await db.delete(checkpoints[1])
    await db.flush()
    problems = await _problems(db)
    assert "checkpoint_missing" in problems and "chain_broken" in problems


async def test_a_checkpoint_resigned_with_another_key_is_reported(db):
    db.add(_access(60))
    await db.flush()
    await audit_seal.seal(db, now=NOW)
    checkpoint = (await db.execute(select(AuditCheckpoint))).scalar_one()

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import base64

    stranger = Ed25519PrivateKey.generate()
    checkpoint.signature = base64.b64encode(
        stranger.sign(audit_seal._checkpoint_message(checkpoint.hash, checkpoint.key_id))
    ).decode("ascii")
    await db.flush()
    assert await _problems(db) == ["signature_invalid"]


async def test_a_long_history_is_sealed_in_bounded_checkpoints(db, monkeypatch):
    monkeypatch.setattr(audit_seal, "MAX_ROWS_PER_CHECKPOINT", 3)
    monkeypatch.setattr(audit_seal, "MAX_CHECKPOINTS_PER_RUN", 2)
    db.add_all([_access(100 + index) for index in range(8)])
    await db.flush()

    assert await audit_seal.seal(db, now=NOW) == {"access_audit_logs": 2}
    assert await audit_seal.seal(db, now=NOW) == {"access_audit_logs": 1}
    counts = (await db.execute(select(AuditCheckpoint.row_count).order_by(AuditCheckpoint.seq))).scalars().all()
    assert counts == [3, 3, 2]
    assert (await audit_seal.verify(db))["intact"] is True


async def test_every_sealed_table_is_covered_and_ids_the_database_rewrites_are_not_digested(db):
    when = NOW - timedelta(minutes=60)
    db.add_all([
        _access(60),
        SettingsAuditLog(id=uuid.uuid4(), setting_key="sso", action="updated", actor_name="Ada",
                         changed_fields=["issuer"], created_at=when),
        TestCaseAuditLog(id=uuid.uuid4(), entity_type="test_case", entity_id=uuid.uuid4(), action="created",
                         actor_name="Ada", created_at=when),
        IdentityEvent(id=uuid.uuid4(), event_type="login_success", actor_name="Ada", ip_address="192.0.2.1",
                      success=True, created_at=when),
        _signature(60),
    ])
    await db.flush()
    sealed = await audit_seal.seal(db, now=NOW)
    assert sealed == {name: 1 for name in (
        "settings_audit_log", "access_audit_logs", "test_case_audit_logs", "identity_events", "test_signatures",
    )}

    for table in audit_seal.SEALED_TABLES:
        nullable_ids = {
            column.name for column in table.model.__table__.columns
            if column.foreign_keys and any(fk.ondelete == "SET NULL" for fk in column.foreign_keys)
        }
        assert not nullable_ids & set(table.columns), table.name
        assert {"id", "created_at"} <= set(table.columns)
    assert (await audit_seal.verify(db))["intact"] is True


async def test_without_a_usable_signing_key_nothing_is_sealed(db, monkeypatch):
    db.add(_access(60))
    await db.flush()

    async def _none(*_args, **_kwargs):
        return None

    monkeypatch.setattr(compliance_signing, "active_signing_key", _none)
    assert await audit_seal.seal(db, now=NOW) == {}
    assert (await db.execute(select(AuditCheckpoint))).first() is None


async def test_with_a_trust_list_a_checkpoint_signed_by_an_unlisted_key_is_reported(db, monkeypatch):
    from app.core.config import settings

    db.add(_access(60))
    await db.flush()
    await audit_seal.seal(db, now=NOW)
    assert await _problems(db) == []

    monkeypatch.setattr(settings, "COMPLIANCE_TRUSTED_KEY_IDS", "k-ffffffffffffffff")
    assert await _problems(db) == ["signature_invalid"]
