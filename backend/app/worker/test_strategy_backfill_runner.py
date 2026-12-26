"""TM-3 V2 / TM-9 B3: the runner of the test-strategy baseline backfill. It owns the commits.

The same shape as ``worker/test_plan_backfill_runner``: one session at a time,
a commit after each batch, resumable without a cursor (a strategy with a
version is never selected again), and a strategy that a request is changing at
that moment is skipped, because that request writes its baseline itself.
``testlookup_test_strategy_baselines_backfilled_total`` counts what each
committed batch wrote.
"""
from __future__ import annotations

from typing import Any

from app.services import test_strategy_history_service as history
from app.services import test_strategy_history_vocab as vocab


async def run_baseline_backfill(
    session_factory: Any, *, max_strategies: int = 50_000, batch_size: int = vocab.BACKFILL_BATCH,
) -> dict[str, int]:
    """Run the backfill to the end, or until ``max_strategies`` strategies were written."""
    from app.core.metrics import test_strategy_baselines_backfilled_total  # noqa: PLC0415

    async with session_factory() as db:
        before = await history.strategies_without_history(db)
    written = batches = 0
    while written < max_strategies:
        async with session_factory() as db:
            count = await history.backfill_strategy_baselines(
                db, batch_size=min(batch_size, max_strategies - written),
            )
            await db.commit()
        if count == 0:
            break
        test_strategy_baselines_backfilled_total.inc(count)
        written += count
        batches += 1
    async with session_factory() as db:
        after = await history.strategies_without_history(db)
    return {
        "strategies": after["strategies"],
        "without_history_before": before["without_history"],
        "written": written,
        "batches": batches,
        "without_history": after["without_history"],
    }
