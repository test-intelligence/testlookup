"""TM-4 A4: the worker's side of the audit integrity check. It owns the commits.

The check reads one ``REPEATABLE READ`` snapshot, so a retention purge that
runs meanwhile never looks like missing entries. The answer is stored on a
session of its own, after the snapshot has ended.
"""
from __future__ import annotations

import uuid
from typing import Any

import structlog
from sqlalchemy import text

from app.services import audit_integrity_service as integrity
from app.services import data_backfill_service as backfills
from app.worker.test_case_export_runner import SNAPSHOT_SQL, _dialect

logger = structlog.get_logger(__name__)


async def run_check(session_factory: Any, run_id: Any) -> dict[str, Any]:
    """Check the audit tables and keep the answer; what went wrong is kept too, and raised."""
    run_id = uuid.UUID(str(run_id))
    try:
        async with session_factory() as db:
            if _dialect(db) == "postgresql":
                await db.execute(text(SNAPSHOT_SQL))
            report = await integrity.check(db)
            await db.rollback()
    except Exception as exc:
        async with session_factory() as db:
            await backfills.fail(db, run_id, integrity.FAILED_SENTENCE.format(error_type=type(exc).__name__))
            await db.commit()
        raise
    async with session_factory() as db:
        await backfills.finish(db, run_id, report=report)
        await backfills.prune(db, integrity.NAME, keep=integrity.KEEP)
        await db.commit()
    problems = {table["table"]: table["problem_count"] for table in report["tables"] if table["problem_count"]}
    if problems:
        logger.error("audit_integrity_problems", problems=problems)
    return {"intact": report["intact"], "problems": problems}
