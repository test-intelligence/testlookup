"""Whether the audit records still match their signed checkpoints, as an administrator asks for it (TM-4 A4).

``audit_seal.verify`` reads every sealed row again, which takes as long as the
tables are large, so it runs in the worker (``worker/audit_integrity_runner``)
and the answer is kept in ``data_backfills`` under :data:`NAME`. The page and
``testlookup audit verify`` read :func:`state`.

``scripts/verify_audit_seal.py`` is the same check for someone at the server.
Stages only: the callers commit.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.postgres import AuditCheckpoint, DataBackfill
from app.services import audit_seal
from app.services import data_backfill_service as backfills

NAME = "audit_integrity"
#: A check older than this lost its worker (the task's own limit is 30 minutes); the next one replaces it.
STALE_AFTER = timedelta(minutes=35)
#: How many problems of one table the answer lists; ``problem_count`` is always the whole number.
PROBLEMS_SHOWN = 100
#: How many answers are kept.
KEEP = 30

FAILED_SENTENCE = "The check stopped with an error ({error_type}). Start it again."
NOT_STARTED_SENTENCE = "The check could not be sent to the worker."
STALE_SENTENCE = "The check was interrupted before it finished. Start it again."

#: What each problem of ``audit_seal.verify`` means to the person who reads it.
PROBLEM_SENTENCES: dict[str, str] = {
    "rows_missing": "{difference} of {sealed} entries are missing.",
    "rows_added": "{difference} more than the {sealed} entries that were there at the time.",
    "rows_altered": "At least one entry was changed.",
    "checkpoint_missing": "A checkpoint before this one is missing.",
    "chain_broken": "The checkpoint does not follow the one before it.",
    "checkpoint_altered": "The checkpoint itself was changed.",
    "signature_invalid": "The signature of the checkpoint is not valid.",
    "pruning_without_checkpoint": "A removal after the retention period names a checkpoint that does not exist.",
    "pruning_signature_invalid": "The record of a removal after the retention period has no valid signature.",
    "pruning_unsigned": "Entries were removed after the retention period, and the record of it has no signature.",
}


def problem_sentence(problem: dict[str, Any]) -> str:
    sealed, found = int(problem.get("sealed", 0)), int(problem.get("found", 0))
    return PROBLEM_SENTENCES[problem["problem"]].format(sealed=f"{sealed:,}", difference=f"{abs(sealed - found):,}")


async def _periods(db: AsyncSession, wanted: list[tuple[str, int]]) -> dict[tuple[str, int], tuple[Any, Any]]:
    """The stretch of time each checkpoint covers."""
    if not wanted:
        return {}
    rows = await db.execute(
        select(
            AuditCheckpoint.table_name, AuditCheckpoint.seq, AuditCheckpoint.window_start, AuditCheckpoint.window_end,
        ).where(tuple_(AuditCheckpoint.table_name, AuditCheckpoint.seq).in_(wanted))
    )
    return {(name, seq): (start, end) for name, seq, start, end in rows.all()}


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value is not None else None


async def check(db: AsyncSession) -> dict[str, Any]:
    """Every audit table against its checkpoints. Read-only."""
    found = await audit_seal.verify(db)
    listed = {name: entry["problems"][:PROBLEMS_SHOWN] for name, entry in found["tables"].items()}
    periods = await _periods(db, [(name, item["seq"]) for name, items in listed.items() for item in items])
    tables = []
    for name, entry in found["tables"].items():
        problems = []
        for item in listed[name]:
            start, end = periods.get((name, item["seq"]), (None, None))
            problems.append({
                "seq": item["seq"], "problem": item["problem"], "message": problem_sentence(item),
                "from": _iso(start), "to": _iso(end),
            })
        tables.append({
            "table": name,
            "checkpoints": entry["checkpoints"],
            "entries_covered": entry["rows_sealed"],
            "entries_not_yet_covered": found["rows_not_yet_sealed"][name],
            "covered_through": (entry["head"] or {}).get("sealed_through"),
            "problem_count": len(entry["problems"]),
            "problems": problems,
        })
    return {"intact": found["intact"], "tables": tables}


def _is_running(run: Optional[DataBackfill], now: datetime) -> bool:
    return run is not None and run.state == backfills.RUNNING and run.started_at > now - STALE_AFTER


async def begin(db: AsyncSession, *, now: Optional[datetime] = None) -> tuple[DataBackfill, bool]:
    """The check at work, or a new one and True. One that lost its worker is closed first."""
    at = now or datetime.now(timezone.utc)
    newest = next(iter(await backfills.recent(db, NAME, limit=1)), None)
    if newest is not None and _is_running(newest, at):
        return newest, False
    if newest is not None and newest.state == backfills.RUNNING:
        await backfills.fail(db, newest.id, STALE_SENTENCE)
        await db.flush()
    return await backfills.begin(db, NAME), True


async def state(db: AsyncSession, *, now: Optional[datetime] = None) -> dict[str, Any]:
    """Whether a check is at work, and what the last finished one found."""
    at = now or datetime.now(timezone.utc)
    runs = await backfills.recent(db, NAME, limit=KEEP)
    newest = runs[0] if runs else None
    running = _is_running(newest, at)
    last = next((run for run in runs if run.state == backfills.FINISHED), None)
    error = None
    if newest is not None and not running and newest.state != backfills.FINISHED:
        error = newest.error or STALE_SENTENCE
    return {
        "sealing": settings.AUDIT_SEAL_ENABLED,
        "running": running,
        "started_at": newest.started_at if newest is not None and running else None,
        "error": error,
        "last": {"checked_at": last.finished_at, **last.report} if last is not None else None,
    }
