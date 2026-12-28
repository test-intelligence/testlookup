"""TM-5 X4, TM-6 L4: remove the stored files nothing has any more. A nightly Celery task, never a request path.

A result's files go with it: deleting a plan deletes its runs, results and
``test_plan_run_evidence`` rows, and leaves the bytes. An upload that was
stored and then not saved leaves them too. This looks at what is stored and
removes what no row names.

A test case's files go in two steps. First the rows that no test case and no
saved version names: an upload whose form was never saved, a file of a case
that is gone. Then their bytes, like a result's.

Only keys of the exact form ``test-evidence/<project id>/<file id>`` or
``test-case-files/<project id>/<file id>`` are looked at: the bucket is shared,
and a project whose slug is ``test-evidence`` drops its builds in the folder of
that name. Files younger than a day are left alone, because an upload that is
still going on has no row yet, and a form that is still open has not saved it.

No session is open while files are removed from the store.
"""
from __future__ import annotations

import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator, Sequence

import structlog
from sqlalchemy import delete, select

from app.core.metrics import test_evidence_orphans_removed_total
from app.db.storage import get_storage_provider
from app.models.postgres import ManagedTestCase, TestCaseFile, TestCaseVersion, TestPlanRunEvidence
from app.services import test_case_file_vocab as case_files
from app.services.test_evidence_vocab import ORPHAN_HOURS, PREFIX

logger = structlog.get_logger(__name__)

_BATCH = 1_000
#: The most files one night removes. The rest wait for the next one.
REMOVE_MAX = 1_000
_ID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
#: Where files are stored, and the table whose rows name them.
_PLACES: tuple[tuple[str, Any], ...] = ((PREFIX, TestPlanRunEvidence), (case_files.PREFIX, TestCaseFile))


def _stored_at(value: Any) -> float:
    """When an object was written: the S3 listing has a datetime, the local one a number."""
    return value.timestamp() if isinstance(value, datetime) else float(value)


def _batches(keys: Sequence[str]) -> Iterator[Sequence[str]]:
    for start in range(0, len(keys), _BATCH):
        yield keys[start:start + _BATCH]


async def _named_by_cases(db: Any) -> set[str]:
    """Every file that a test case or a saved version of one names."""
    named: set[str] = set()
    for model in (ManagedTestCase, TestCaseVersion):
        named |= case_files.ids_in((await db.scalars(select(model.file_ids).where(model.file_ids.is_not(None)))).all())
    return named


async def forget_unused_case_files(session_factory: Any) -> int:
    """Delete the rows of the files that no test case and no saved version names. Answers how many.

    A row that a save holds at this moment is skipped, and the names are read
    again once the rows are held: a case saved with the file in between keeps it.
    """
    async with session_factory() as db:
        old = select(TestCaseFile.id).where(
            TestCaseFile.uploaded_at < datetime.now(timezone.utc) - timedelta(hours=ORPHAN_HOURS),
        )
        ids = {str(file_id) for file_id in (await db.scalars(old.order_by(TestCaseFile.id))).all()}
        unused = sorted(ids - await _named_by_cases(db))[:REMOVE_MAX]
        if not unused:
            return 0
        held = (
            await db.scalars(
                select(TestCaseFile.id).where(TestCaseFile.id.in_([uuid.UUID(file_id) for file_id in unused]))
                .order_by(TestCaseFile.id).with_for_update(skip_locked=True)
            )
        ).all()
        named = await _named_by_cases(db)
        gone = [file_id for file_id in held if str(file_id) not in named]
        await db.execute(delete(TestCaseFile).where(TestCaseFile.id.in_(gone)))
        await db.commit()
        return len(gone)


async def _without_a_row(session_factory: Any, prefix: str, model: Any) -> tuple[int, list[str]]:
    """How many files are stored under ``prefix`` for a day or more, and the keys of those no row names."""
    key = re.compile(rf"{re.escape(prefix)}{_ID}/{_ID}")
    oldest_kept = time.time() - ORPHAN_HOURS * 3600
    stored = [
        str(found["Key"]) for found in await get_storage_provider().list_objects(prefix)
        if key.fullmatch(str(found.get("Key") or "")) and _stored_at(found["LastModified"]) < oldest_kept
    ]
    orphans: list[str] = []
    async with session_factory() as db:
        for keys in _batches(stored):
            named = set((await db.scalars(select(model.storage_key).where(model.storage_key.in_(keys)))).all())
            orphans += [one for one in keys if one not in named]
    return len(stored), orphans


async def run_sweep(session_factory: Any) -> dict[str, Any]:
    """Remove the files without a row. Answers how many were stored, without a row, removed and not removable."""
    forgotten = await forget_unused_case_files(session_factory)
    looked_at = 0
    orphans: list[str] = []
    for prefix, model in _PLACES:
        stored, found = await _without_a_row(session_factory, prefix, model)
        looked_at += stored
        orphans += found
    removed = failed = 0
    storage = get_storage_provider()
    for key in orphans[:REMOVE_MAX]:
        try:
            await storage.delete_object(key)
            removed += 1
            test_evidence_orphans_removed_total.inc()
        except Exception as exc:  # noqa: BLE001 - one file must not stop the rest; the next night tries again
            failed += 1
            logger.warning("test_evidence_sweep_failed", error_type=type(exc).__name__)
    report = {
        "looked_at": looked_at, "without_a_result": len(orphans), "removed": removed, "failed": failed,
        "unused_case_files": forgotten,
    }
    logger.info("test_evidence_sweep", **report)
    return report
