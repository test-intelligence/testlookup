"""TM-7 / TM-9 B4: the runner of the requirement backfill. It owns the commits.

The same shape as ``worker/test_strategy_backfill_runner``: one session at a
time, a commit after each batch, resumable without a cursor (a link with a
record is never selected again). A link that a request is changing at that
moment is skipped. ``testlookup_requirement_links_backfilled_total`` counts the
links each committed batch pointed to a record.
"""
from __future__ import annotations

from typing import Any

from app.services import requirement_service as requirements


async def run_requirement_backfill(
    session_factory: Any, *, max_links: int = 200_000, batch_size: int = requirements.BACKFILL_BATCH,
) -> dict[str, int]:
    """Run the backfill to the end, or until ``max_links`` links were given their record."""
    from app.core.metrics import requirement_links_backfilled_total  # noqa: PLC0415

    async with session_factory() as db:
        before = await requirements.links_without_record(db)
    linked = made = batches = 0
    while linked < max_links:
        async with session_factory() as db:
            done = await requirements.backfill_batch(db, batch_size=min(batch_size, max_links - linked))
            await db.commit()
        if done["links"] == 0:
            break
        requirement_links_backfilled_total.inc(done["links"])
        linked += done["links"]
        made += done["requirements"]
        batches += 1
    async with session_factory() as db:
        after = await requirements.links_without_record(db)
    return {
        "links": after["links"], "without_record_before": before["without_record"], "linked": linked,
        "requirements_created": made, "batches": batches, "without_record": after["without_record"],
    }
