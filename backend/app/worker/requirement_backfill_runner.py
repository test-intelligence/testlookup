"""TM-7 / TM-9 B4: the runner of the requirement backfill. It owns the commits.

As ``worker/test_plan_backfill_runner``: resumable without a cursor (a link
with a record is never selected again), and a link that a request is changing
at that moment is skipped. ``testlookup_requirement_links_backfilled_total``
counts the links each committed batch pointed to a record.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.services import data_upgrade_vocab
from app.services import requirement_service as requirements
from app.worker.data_backfill_runner import run_in_batches


async def _batch(db: AsyncSession, size: int) -> dict[str, int]:
    done = await requirements.backfill_batch(db, batch_size=size)
    return {"written": done["links"], "requirements": done["requirements"]}


async def run_requirement_backfill(
    session_factory: Any, *, max_links: int = 200_000, batch_size: int = requirements.BACKFILL_BATCH,
) -> dict[str, int]:
    """Run the backfill to the end, or until ``max_links`` links were given their record."""
    from app.core.metrics import requirement_links_backfilled_total  # noqa: PLC0415

    return await run_in_batches(
        session_factory, data_upgrade_vocab.REQUIREMENTS, _batch, limit=max_links, batch_size=batch_size,
        committed=requirement_links_backfilled_total.inc,
    )
