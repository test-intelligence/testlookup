"""TM-3 V2 / TM-9 B3: the runner of the test-strategy baseline backfill. It owns the commits.

As ``worker/test_plan_backfill_runner``: resumable without a cursor (a
strategy with a version is never selected again), and a strategy that a
request is changing at that moment is skipped, because that request writes its
baseline itself. ``testlookup_test_strategy_baselines_backfilled_total``
counts what each committed batch wrote.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.services import data_upgrade_vocab, test_strategy_history_service
from app.services import test_strategy_history_vocab as vocab
from app.worker.data_backfill_runner import run_in_batches


async def _batch(db: AsyncSession, size: int) -> dict[str, int]:
    return {"written": await test_strategy_history_service.backfill_strategy_baselines(db, batch_size=size)}


async def run_baseline_backfill(
    session_factory: Any, *, max_strategies: int = 50_000, batch_size: int = vocab.BACKFILL_BATCH,
) -> dict[str, int]:
    """Run the backfill to the end, or until ``max_strategies`` strategies were written."""
    from app.core.metrics import test_strategy_baselines_backfilled_total  # noqa: PLC0415

    return await run_in_batches(
        session_factory, data_upgrade_vocab.STRATEGY_HISTORY, _batch, limit=max_strategies, batch_size=batch_size,
        committed=test_strategy_baselines_backfilled_total.inc,
    )
