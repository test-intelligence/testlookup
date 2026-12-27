"""TM-5 X4: remove the stored files no test plan result has any more. A nightly Celery task, never a request path.

A result's files go with it: deleting a plan deletes its runs, results and
``test_plan_run_evidence`` rows, and leaves the bytes. An upload that was
stored and then not saved leaves them too. This looks at what is stored and
removes what no row names.

Only keys of the exact form ``test-evidence/<project id>/<file id>`` are
looked at: the bucket is shared, and a project whose slug is ``test-evidence``
drops its builds in the folder of that name. Files younger than a day are left
alone, because an upload that is still going on has no row yet.

The one session is closed before the first file is removed.
"""
from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any, Iterator, Sequence

import structlog
from sqlalchemy import select

from app.core.metrics import test_evidence_orphans_removed_total
from app.db.storage import get_storage_provider
from app.models.postgres import TestPlanRunEvidence
from app.services.test_evidence_vocab import ORPHAN_HOURS, PREFIX

logger = structlog.get_logger(__name__)

_BATCH = 1_000
#: The most files one night removes. The rest wait for the next one.
REMOVE_MAX = 1_000
_ID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_KEY = re.compile(rf"{re.escape(PREFIX)}{_ID}/{_ID}")


def _stored_at(value: Any) -> float:
    """When an object was written: the S3 listing has a datetime, the local one a number."""
    return value.timestamp() if isinstance(value, datetime) else float(value)


def _batches(keys: Sequence[str]) -> Iterator[Sequence[str]]:
    for start in range(0, len(keys), _BATCH):
        yield keys[start:start + _BATCH]


async def run_sweep(session_factory: Any) -> dict[str, Any]:
    """Remove the files without a row. Answers how many were stored, without a row, removed and not removable."""
    storage = get_storage_provider()
    oldest_kept = time.time() - ORPHAN_HOURS * 3600
    stored = [
        str(found["Key"]) for found in await storage.list_objects(PREFIX)
        if _KEY.fullmatch(str(found.get("Key") or "")) and _stored_at(found["LastModified"]) < oldest_kept
    ]
    orphans: list[str] = []
    async with session_factory() as db:
        for keys in _batches(stored):
            named = set((await db.scalars(
                select(TestPlanRunEvidence.storage_key).where(TestPlanRunEvidence.storage_key.in_(keys))
            )).all())
            orphans += [key for key in keys if key not in named]
    removed = failed = 0
    for key in orphans[:REMOVE_MAX]:
        try:
            await storage.delete_object(key)
            removed += 1
            test_evidence_orphans_removed_total.inc()
        except Exception as exc:  # noqa: BLE001 - one file must not stop the rest; the next night tries again
            failed += 1
            logger.warning("test_evidence_sweep_failed", error_type=type(exc).__name__)
    report = {"looked_at": len(stored), "without_a_result": len(orphans), "removed": removed, "failed": failed}
    logger.info("test_evidence_sweep", **report)
    return report
