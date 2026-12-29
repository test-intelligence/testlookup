"""TM-3 V1 / TM-9 B2: the runner of the test-plan baseline backfill. It owns the commits.

``services/test_plan_history_service.backfill_plan_baselines`` writes the
first history version of one batch of plans that have none; this module is what
the Celery task runs (never a request path).

* **Resumable without a cursor.** A plan that has a version is never selected
  again, so a run that was stopped keeps what it committed and the next run
  goes on from there. Running it twice writes nothing the second time.
* **Never in the way of a request.** The batch locks the plans it reads and
  skips a plan a request is changing at that moment; that request writes the
  plan's baseline itself. Such a plan is picked up by the next run.
* **Counted.** ``testlookup_test_plan_baselines_backfilled_total`` is
  incremented after each committed batch by what that batch wrote.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.services import data_upgrade_vocab, test_plan_history_service
from app.services import test_plan_history_vocab as vocab
from app.worker.data_backfill_runner import run_in_batches


async def _batch(db: AsyncSession, size: int) -> dict[str, int]:
    return {"written": await test_plan_history_service.backfill_plan_baselines(db, batch_size=size)}


async def run_baseline_backfill(
    session_factory: Any, *, max_plans: int = 50_000, batch_size: int = vocab.BACKFILL_BATCH,
) -> dict[str, int]:
    """Run the backfill to the end, or until ``max_plans`` plans were written."""
    from app.core.metrics import test_plan_baselines_backfilled_total  # noqa: PLC0415

    return await run_in_batches(
        session_factory, data_upgrade_vocab.PLAN_HISTORY, _batch, limit=max_plans, batch_size=batch_size,
        committed=test_plan_baselines_backfilled_total.inc,
    )
