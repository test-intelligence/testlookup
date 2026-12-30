"""Signed checkpoints over the audit tables, and the check that they still add up.

The audit tables are append-only in the application: no route or service
updates a row, and only the retention purge deletes one. The database can
refuse changes too (``audit_protection``, off by default), but its owner can
switch that off. This module makes a change made there show:

* ``seal`` (the worker, hourly) takes the audit rows written since the last
  checkpoint of a table and stores a checkpoint for them: how many rows, the
  sum of their digests, the previous checkpoint's hash, this one's hash and
  the deployment's signature over it.
* ``record_pruning`` (the retention purge, before its DELETE) stores what the
  purge is about to remove from each sealed stretch, signed the same way, so
  a purge that was meant to happen still adds up.
* ``verify`` reads every audit row again and reports each stretch whose rows
  no longer match its checkpoint, and each break in the chain.

What it does not cover, on purpose:

* Rows newer than the last checkpoint. A row removed within ``SEAL_LAG`` plus
  one worker interval of being written was never sealed.
* The columns that the database itself rewrites: the user, project and SSO
  configuration ids are ``ON DELETE SET NULL``, so they are left out of a
  row's digest. The names and values beside them are in it.
* Someone who can also read ``APP_SECRET_KEY`` can read the signing key and
  sign a chain of their own. So can someone who removes the newest
  checkpoints together with the rows they covered: the chain that is left is
  shorter but consistent. Keeping the head hash somewhere else (``heads``,
  or the audit stream) is what shows that.
* ``project_activity_events``: it is a feed built from the other tables and
  leaves with its project.

A row's digest is 2048 bits (SHAKE-256 of its canonical JSON) and a stretch
stores the digests' sum modulo 2**2048. A sum, unlike a hash over the rows in
order, lets the purge take rows out again: checkpoint sum = rows still there
+ rows recorded as pruned.
"""
from __future__ import annotations

import base64
import bisect
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Optional, Sequence

import structlog
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    AccessAuditLog,
    AuditCheckpoint,
    AuditPruning,
    IdentityEvent,
    SettingsAuditLog,
    TestCaseAuditLog,
    TestSignature,
)
from app.services import compliance_signing

logger = structlog.get_logger()

#: Bits in a row digest and in a stretch's sum.
SUM_BITS = 2048
_MODULUS = 1 << SUM_BITS
#: Rows younger than this are left for the next run: ``created_at`` is the
#: writing transaction's start, so a row can appear a little after its own
#: timestamp, and a stretch must not be sealed while one can still arrive.
SEAL_LAG = timedelta(minutes=10)
#: The most rows one checkpoint covers; a first run over a long history seals
#: it in several checkpoints, a few per worker run.
MAX_ROWS_PER_CHECKPOINT = 20_000
MAX_CHECKPOINTS_PER_RUN = 5
_PAGE = 1_000

CHECKPOINT_STATEMENT = "testlookup-audit-checkpoint-v1"
PRUNING_STATEMENT = "testlookup-audit-pruning-v1"


@dataclass(frozen=True, slots=True)
class SealedTable:
    """An audit table and the columns a row's digest covers."""

    model: Any
    columns: tuple[str, ...]

    @property
    def name(self) -> str:
        return str(self.model.__tablename__)


# The id columns that are ON DELETE SET NULL are left out (see the module text).
SEALED_TABLES: tuple[SealedTable, ...] = (
    SealedTable(SettingsAuditLog, (
        "id", "setting_key", "action", "actor_name", "changed_fields", "reason", "created_at",
    )),
    SealedTable(AccessAuditLog, (
        "id", "actor_name", "action", "before_value", "after_value", "created_at",
    )),
    SealedTable(TestCaseAuditLog, (
        "id", "entity_type", "entity_id", "action", "actor_name", "old_values", "new_values", "details",
        "reason", "policy_snapshot", "transition_from", "transition_to", "created_at",
    )),
    SealedTable(IdentityEvent, (
        "id", "event_type", "actor_name", "detail", "ip_address", "success", "error_message", "created_at",
    )),
    SealedTable(TestSignature, (
        "id", "entity_type", "entity_id", "entity_label", "entity_version", "action", "meaning", "method",
        "content_digest", "signer_name", "created_at",
    )),
)
_BY_MODEL = {table.model: table for table in SEALED_TABLES}


# ── Pure helpers ─────────────────────────────────────────────────────────────


def _utc(value: datetime) -> datetime:
    """Timezone-aware UTC; a naive value (SQLite) is already UTC."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _stamp(value: Optional[datetime]) -> str:
    return "" if value is None else _utc(value).isoformat(timespec="microseconds")


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return _stamp(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if hasattr(value, "value") and not isinstance(value, (str, int, float, bool)):
        return value.value  # an enum member read back from a String column
    return value


def row_digest(table: SealedTable, row: Any) -> int:
    """The row's 2048-bit digest over ``table.columns``."""
    document = {column: _plain(getattr(row, column)) for column in table.columns}
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    material = f"{table.name}\n{canonical}".encode("utf-8")
    return int.from_bytes(hashlib.shake_256(material).digest(SUM_BITS // 8), "big")


def _hex(total: int) -> str:
    return format(total % _MODULUS, f"0{SUM_BITS // 4}x")


def checkpoint_hash(
    *, table_name: str, seq: int, window_start: Optional[datetime], window_end: datetime,
    row_count: int, rows_sum: str, prev_hash: Optional[str],
) -> str:
    statement = "\n".join((
        CHECKPOINT_STATEMENT, table_name, str(seq), _stamp(window_start), _stamp(window_end),
        str(row_count), rows_sum, prev_hash or "", "",
    ))
    return hashlib.sha256(statement.encode("utf-8")).hexdigest()


def _checkpoint_message(digest: str, key_id: str) -> bytes:
    return f"{CHECKPOINT_STATEMENT}\n{digest}\n{key_id}\n".encode("utf-8")


def _pruning_message(
    *, pruning_id: uuid.UUID, table_name: str, seq: int, removed_count: int, removed_sum: str, key_id: str,
) -> bytes:
    return "\n".join((
        PRUNING_STATEMENT, str(pruning_id), table_name, str(seq), str(removed_count), removed_sum, key_id, "",
    )).encode("utf-8")


def _sign(key: compliance_signing.SigningKey, message: bytes) -> str:
    return base64.b64encode(key.private_key.sign(message)).decode("ascii")


def _signature_holds(public_pem: Optional[str], signature: Optional[str], message: bytes) -> bool:
    if not public_pem or not signature:
        return False
    try:
        public = serialization.load_pem_public_key(public_pem.encode("ascii"))
        if not isinstance(public, Ed25519PublicKey):
            return False
        public.verify(base64.b64decode(signature), message)
    except (InvalidSignature, ValueError):
        return False
    return True


# ── Reading rows ─────────────────────────────────────────────────────────────


async def _digests(
    db: AsyncSession, table: SealedTable, *conditions: Any,
) -> AsyncIterator[tuple[datetime, int]]:
    """``(created_at, digest)`` of every matching row, read in keyset pages."""
    model = table.model
    after: Optional[tuple[datetime, uuid.UUID]] = None
    while True:
        query = select(model).where(*conditions)
        if after is not None:
            query = query.where(or_(
                model.created_at > after[0],
                and_(model.created_at == after[0], model.id > after[1]),
            ))
        rows = (await db.execute(
            query.order_by(model.created_at, model.id).limit(_PAGE)
        )).scalars().all()
        for row in rows:
            yield _utc(row.created_at), row_digest(table, row)
        if len(rows) < _PAGE:
            return
        after = (rows[-1].created_at, rows[-1].id)
        # The digests are used; the rows themselves need not stay in the session.
        db.expunge_all()


async def _sum_rows(
    db: AsyncSession, table: SealedTable, *conditions: Any,
) -> list[tuple[datetime, int]]:
    return [found async for found in _digests(db, table, *conditions)]


async def _checkpoints(db: AsyncSession, table_name: str) -> list[AuditCheckpoint]:
    return list((await db.execute(
        select(AuditCheckpoint).where(AuditCheckpoint.table_name == table_name).order_by(AuditCheckpoint.seq)
    )).scalars().all())


async def _last_checkpoint(db: AsyncSession, table_name: str) -> Optional[AuditCheckpoint]:
    return (await db.execute(
        select(AuditCheckpoint).where(AuditCheckpoint.table_name == table_name)
        .order_by(AuditCheckpoint.seq.desc()).limit(1)
    )).scalar_one_or_none()


# ── Sealing ──────────────────────────────────────────────────────────────────


async def _seal_next(
    db: AsyncSession, table: SealedTable, *, key: compliance_signing.SigningKey, upto: datetime,
) -> Optional[AuditCheckpoint]:
    """Seal the next stretch of ``table``; ``None`` when there is nothing to seal."""
    model = table.model
    last = await _last_checkpoint(db, table.name)
    start = _utc(last.window_end) if last is not None else None
    conditions = [model.created_at <= upto]
    if start is not None:
        conditions.append(model.created_at > start)
    # A long stretch ends at the timestamp of its MAX_ROWS-th row; rows sharing
    # that timestamp all stay on this side of the boundary.
    boundary = (await db.execute(
        select(model.created_at).where(*conditions).order_by(model.created_at, model.id)
        .offset(MAX_ROWS_PER_CHECKPOINT - 1).limit(1)
    )).scalar_one_or_none()
    end = _utc(boundary) if boundary is not None else upto
    if boundary is not None:
        conditions[0] = model.created_at <= boundary
    digests = await _sum_rows(db, table, *conditions)
    if not digests:
        return None
    seq = (last.seq + 1) if last is not None else 1
    rows_sum = _hex(sum(digest for _, digest in digests))
    prev_hash = last.hash if last is not None else None
    digest = checkpoint_hash(
        table_name=table.name, seq=seq, window_start=start, window_end=end,
        row_count=len(digests), rows_sum=rows_sum, prev_hash=prev_hash,
    )
    checkpoint = AuditCheckpoint(
        table_name=table.name, seq=seq, window_start=start, window_end=end, row_count=len(digests),
        rows_sum=rows_sum, prev_hash=prev_hash, hash=digest, key_id=key.key_id,
        signature=_sign(key, _checkpoint_message(digest, key.key_id)),
    )
    db.add(checkpoint)
    await db.flush()
    return checkpoint


async def seal(db: AsyncSession, *, now: Optional[datetime] = None) -> dict[str, int]:
    """Seal what has been written since the last run. Stages; the caller commits.

    Returns the number of checkpoints added per table. With no usable signing
    key nothing is sealed (an unsigned checkpoint would prove nothing).
    """
    key = await compliance_signing.active_signing_key(db, actor=None, create=True)
    if key is None:
        logger.warning("audit_seal_skipped", reason="no_signing_key")
        return {}
    upto = _utc(now or datetime.now(timezone.utc)) - SEAL_LAG
    added: dict[str, int] = {}
    for table in SEALED_TABLES:
        for _ in range(MAX_CHECKPOINTS_PER_RUN):
            checkpoint = await _seal_next(db, table, key=key, upto=upto)
            if checkpoint is None:
                break
            added[table.name] = added.get(table.name, 0) + 1
            logger.info(
                "audit_checkpoint_sealed", table=table.name, seq=checkpoint.seq,
                rows=checkpoint.row_count, hash=checkpoint.hash,
            )
            if _utc(checkpoint.window_end) >= upto:
                break
    return added


# ── The purge's side ─────────────────────────────────────────────────────────


async def record_pruning(db: AsyncSession, model: Any, *conditions: Any) -> int:
    """Record the sealed rows a DELETE with ``conditions`` is about to remove.

    Called in the purge's transaction, before the DELETE. Rows newer than the
    table's last checkpoint were never sealed and need no record. Returns the
    number of sealed rows recorded. Never refuses the purge: with no readable
    signing key the record is stored unsigned and the verifier says so.
    """
    table = _BY_MODEL[model]
    checkpoints = (await db.execute(
        select(AuditCheckpoint.seq, AuditCheckpoint.window_end)
        .where(AuditCheckpoint.table_name == table.name).order_by(AuditCheckpoint.seq)
    )).all()
    if not checkpoints:
        return 0
    ends = [_utc(end) for _, end in checkpoints]
    digests = await _sum_rows(db, table, *conditions, model.created_at <= ends[-1])
    if not digests:
        return 0
    per_checkpoint: dict[int, list[int]] = {}
    for created_at, digest in digests:
        seq = checkpoints[bisect.bisect_left(ends, created_at)][0]
        entry = per_checkpoint.setdefault(seq, [0, 0])
        entry[0] += 1
        entry[1] = (entry[1] + digest) % _MODULUS
    key = await compliance_signing.active_signing_key(db, actor=None, create=False)
    for seq, (count, total) in sorted(per_checkpoint.items()):
        pruning_id = uuid.uuid4()
        removed_sum = _hex(total)
        db.add(AuditPruning(
            id=pruning_id, table_name=table.name, checkpoint_seq=seq, removed_count=count,
            removed_sum=removed_sum, key_id=key.key_id if key else None,
            signature=_sign(key, _pruning_message(
                pruning_id=pruning_id, table_name=table.name, seq=seq, removed_count=count,
                removed_sum=removed_sum, key_id=key.key_id,
            )) if key else None,
        ))
    await db.flush()
    if key is None:
        logger.warning("audit_pruning_unsigned", table=table.name, rows=len(digests))
    return len(digests)


# ── Verification ─────────────────────────────────────────────────────────────


async def heads(db: AsyncSession) -> dict[str, dict[str, Any]]:
    """Each table's newest checkpoint: the values to keep somewhere else."""
    out: dict[str, dict[str, Any]] = {}
    for table in SEALED_TABLES:
        last = await _last_checkpoint(db, table.name)
        if last is not None:
            out[table.name] = {
                "seq": last.seq, "hash": last.hash, "sealed_through": _stamp(last.window_end),
                "key_id": last.key_id,
            }
    return out


async def _verify_table(
    db: AsyncSession, table: SealedTable, public_keys: dict[str, str],
) -> dict[str, Any]:
    checkpoints = await _checkpoints(db, table.name)
    problems: list[dict[str, Any]] = []

    def problem(seq: int, kind: str, **detail: Any) -> None:
        problems.append({"seq": seq, "problem": kind, **detail})

    if not checkpoints:
        return {"checkpoints": 0, "rows_sealed": 0, "problems": problems, "head": None}

    previous: Optional[AuditCheckpoint] = None
    for checkpoint in checkpoints:
        expected_seq = (previous.seq + 1) if previous is not None else 1
        if checkpoint.seq != expected_seq:
            problem(checkpoint.seq, "checkpoint_missing", expected=expected_seq)
        if checkpoint.prev_hash != (previous.hash if previous is not None else None):
            problem(checkpoint.seq, "chain_broken")
        if checkpoint.hash != checkpoint_hash(
            table_name=table.name, seq=checkpoint.seq, window_start=checkpoint.window_start,
            window_end=checkpoint.window_end, row_count=checkpoint.row_count,
            rows_sum=checkpoint.rows_sum, prev_hash=checkpoint.prev_hash,
        ):
            problem(checkpoint.seq, "checkpoint_altered")
        elif not _signature_holds(
            public_keys.get(checkpoint.key_id), checkpoint.signature,
            _checkpoint_message(checkpoint.hash, checkpoint.key_id),
        ):
            problem(checkpoint.seq, "signature_invalid", key_id=checkpoint.key_id)
        previous = checkpoint

    ends = [_utc(checkpoint.window_end) for checkpoint in checkpoints]
    found: dict[int, list[int]] = {checkpoint.seq: [0, 0] for checkpoint in checkpoints}
    # Added up as they are read: a whole table's digests are never held at once.
    async for created_at, digest in _digests(db, table, table.model.created_at <= ends[-1]):
        entry = found[checkpoints[bisect.bisect_left(ends, created_at)].seq]
        entry[0] += 1
        entry[1] = (entry[1] + digest) % _MODULUS

    unsigned_prunings: set[int] = set()
    prunings = (await db.execute(
        select(AuditPruning).where(AuditPruning.table_name == table.name)
    )).scalars().all()
    for pruning in prunings:
        covered = found.get(pruning.checkpoint_seq)
        if covered is None:
            problem(pruning.checkpoint_seq, "pruning_without_checkpoint")
            continue
        if not pruning.signature or not pruning.key_id:
            unsigned_prunings.add(pruning.checkpoint_seq)
        elif not _signature_holds(public_keys.get(pruning.key_id), pruning.signature, _pruning_message(
            pruning_id=pruning.id, table_name=table.name, seq=pruning.checkpoint_seq,
            removed_count=pruning.removed_count, removed_sum=pruning.removed_sum, key_id=pruning.key_id,
        )):
            # A record nobody signed for does not excuse the rows it names.
            problem(pruning.checkpoint_seq, "pruning_signature_invalid")
            continue
        covered[0] += pruning.removed_count
        covered[1] = (covered[1] + int(pruning.removed_sum, 16)) % _MODULUS

    for checkpoint in checkpoints:
        count, total = found[checkpoint.seq]
        if count < checkpoint.row_count:
            problem(checkpoint.seq, "rows_missing", sealed=checkpoint.row_count, found=count)
        elif count > checkpoint.row_count:
            problem(checkpoint.seq, "rows_added", sealed=checkpoint.row_count, found=count)
        elif _hex(total) != checkpoint.rows_sum:
            problem(checkpoint.seq, "rows_altered")
        elif checkpoint.seq in unsigned_prunings:
            problem(checkpoint.seq, "pruning_unsigned")

    head = checkpoints[-1]
    return {
        "checkpoints": len(checkpoints),
        "rows_sealed": sum(checkpoint.row_count for checkpoint in checkpoints),
        "problems": sorted(problems, key=lambda item: (item["seq"], item["problem"])),
        "head": {"seq": head.seq, "hash": head.hash, "sealed_through": _stamp(head.window_end)},
    }


async def verify(db: AsyncSession, tables: Sequence[SealedTable] = SEALED_TABLES) -> dict[str, Any]:
    """Check every checkpoint against the rows that are there now. Read-only."""
    public_keys = await compliance_signing.public_keys(db)
    report: dict[str, Any] = {"tables": {}}
    for table in tables:
        report["tables"][table.name] = await _verify_table(db, table, public_keys)
    unsealed = {}
    for table in tables:
        head = report["tables"][table.name]["head"]
        query = select(func.count()).select_from(table.model)
        if head is not None:
            last = await _last_checkpoint(db, table.name)
            assert last is not None
            query = query.where(table.model.created_at > last.window_end)
        unsealed[table.name] = int((await db.execute(query)).scalar_one())
    report["rows_not_yet_sealed"] = unsealed
    report["intact"] = all(not entry["problems"] for entry in report["tables"].values())
    return report
