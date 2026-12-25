"""TM-3 V1 / TM-9 B2: the runner of the test-plan baseline backfill. It owns the commits.

``services/test_plan_history_service`` only stages: ``backfill_plan_baselines``
writes the first history version of one batch of plans that have none, and
``plans_without_history`` counts them. This module is what the Celery task runs
(never a request path): it calls the batch until one writes nothing, and
commits each batch before the next begins.

* **Resumable without a cursor.** A plan that has a version is never selected
  again, so a run that was stopped keeps what it committed and the next run
  goes on from there. Running it twice writes nothing the second time.
* **One session at a time**, never two: one connection at the deepest point,
  so the production worker pool (size 1 + overflow 1) keeps one spare.
* **Never in the way of a request.** The batch locks the plans it reads and
  skips a plan a request is changing at that moment; that request writes the
  plan's baseline itself. Such a plan is picked up by the next run.
* **Counted.** ``testlookup_test_plan_baselines_backfilled_total`` is
  incremented after each committed batch by what that batch wrote.
"""
from __future__ import annotations

from typing import Any

from app.services import test_plan_history_service as history
from app.services import test_plan_history_vocab as vocab


async def run_baseline_backfill(
    session_factory: Any, *, max_plans: int = 50_000, batch_size: int = vocab.BACKFILL_BATCH,
) -> dict[str, int]:
    """Run the backfill to the end, or until ``max_plans`` plans were written."""
    from app.core.metrics import test_plan_baselines_backfilled_total  # noqa: PLC0415

    async with session_factory() as db:
        before = await history.plans_without_history(db)
    written = batches = 0
    while written < max_plans:
        async with session_factory() as db:
            count = await history.backfill_plan_baselines(db, batch_size=min(batch_size, max_plans - written))
            await db.commit()
        if count == 0:
            break
        test_plan_baselines_backfilled_total.inc(count)
        written += count
        batches += 1
    async with session_factory() as db:
        after = await history.plans_without_history(db)
    return {
        "plans": after["plans"],
        "without_history_before": before["without_history"],
        "written": written,
        "batches": batches,
        "without_history": after["without_history"],
    }
