"""TM-5 / TM-9 B1, M4: the runners behind test plan runs. They own the commits.

``services/test_plan_run_import_service`` only stages. This module is what the
two Celery tasks run, never a request path:

* :func:`run_import_backfill` puts the results recorded before test plan runs
  into a run per plan. One plan is one transaction, with the backfill's cursor
  in the same commit, so a stopped task goes on after the last plan it
  finished. A plan a request is changing at that moment is skipped and
  counted: that request brings the results in itself.
* :func:`run_parity_check` compares every plan with its current run once a
  night and keeps the answer in ``data_backfills``.

One session at a time, never two: the production worker pool (size 1 +
overflow 1) keeps one spare.
"""
from __future__ import annotations

import time
import uuid
from typing import Any, Optional

import structlog
from sqlalchemy import select

from app.models.postgres import TestPlan
from app.services import data_backfill_service as backfills
from app.services import test_plan_run_import_service as imports
from app.services import test_plan_run_vocab as vocab

logger = structlog.get_logger(__name__)

_BATCH = 100


def _empty_report() -> dict[str, Any]:
    return {
        "plans": 0, "results": 0, "latest_only": 0, "plans_latest_only": [], "busy": 0, "failed": 0, "failed_plans": [],
    }


async def _import_one(session_factory: Any, run_id: uuid.UUID, plan_id: uuid.UUID) -> int:
    """Import one plan and move the cursor past it, in one commit. Answers how many results went in."""
    async with session_factory() as db:
        plan = (
            await db.execute(select(TestPlan).where(TestPlan.id == plan_id).with_for_update(skip_locked=True))
        ).scalar_one_or_none()
        added: dict[str, Any] = {"busy": 1}
        if plan is not None:
            imported = await imports.import_plan_results(db, plan)
            added = {}
            if imported is not None:
                added = {"plans": 1, "results": imported.results, "latest_only": imported.latest_only}
                if imported.latest_only:
                    added["plans_latest_only"] = [
                        {"plan_id": str(plan_id), "plan": plan.name, "results": imported.latest_only},
                    ]
        await backfills.advance(db, run_id, cursor=str(plan_id), add=added)
        await db.commit()
        return int(added.get("results", 0))


async def _note_failure(session_factory: Any, run_id: uuid.UUID, plan_id: uuid.UUID, error: Exception) -> None:
    logger.error("test_plan_run_import_failed", plan_id=str(plan_id), error=str(error), exc_info=error)
    async with session_factory() as db:
        await backfills.advance(
            db, run_id, cursor=str(plan_id),
            add={"failed": 1, "failed_plans": [{"plan_id": str(plan_id), "error": type(error).__name__}]},
        )
        await db.commit()


async def run_import_backfill(session_factory: Any, *, seconds: float = 600.0) -> dict[str, Any]:
    """Import plans until none is left or ``seconds`` have passed. ``finished`` says which.

    Resumes the unfinished backfill if there is one. A plan that cannot be
    imported is noted and the rest go on; the next backfill tries it again.
    """
    from app.core.metrics import test_plan_run_results_imported_total  # noqa: PLC0415

    until = time.monotonic() + seconds
    async with session_factory() as db:
        run = await backfills.begin(db, vocab.BACKFILL, _empty_report())
        run_id, cursor = run.id, run.cursor
        await db.commit()
    after: Optional[uuid.UUID] = uuid.UUID(cursor) if cursor else None
    while True:
        async with session_factory() as db:
            plans = await imports.plans_to_import(db, after=after, limit=_BATCH)
        if not plans:
            break
        for plan_id in plans:
            if time.monotonic() >= until:
                return {"backfill_id": str(run_id), "finished": False}
            try:
                written = await _import_one(session_factory, run_id, plan_id)
            except Exception as exc:  # noqa: BLE001 - one plan must not stop the others; it is on the report
                await _note_failure(session_factory, run_id, plan_id, exc)
            else:
                if written:
                    test_plan_run_results_imported_total.inc(written)
            after = plan_id
    async with session_factory() as db:
        left = await imports.pending_import(db)
        report = await backfills.finish(db, run_id, add=left, failed_when="failed")
        await db.commit()
    return {"backfill_id": str(run_id), "finished": True, **report}


async def run_parity_check(session_factory: Any) -> dict[str, Any]:
    """Compare every plan with its current run and keep the answer (TM-9 M4). Changes nothing else."""
    from app.core.metrics import test_plan_run_parity_checks_total  # noqa: PLC0415

    try:
        async with session_factory() as db:
            report = await imports.parity_report(db)
            await backfills.store(db, vocab.PARITY, report)
            await backfills.prune(db, vocab.PARITY)
            await db.commit()
    except Exception:
        test_plan_run_parity_checks_total.labels(status="failed").inc()
        raise
    status = "drift" if report["drift"] else "clean"
    test_plan_run_parity_checks_total.labels(status=status).inc()
    if report["drift"]:
        logger.warning(
            "test_plan_run_parity_drift", items_that_differ=report["items_that_differ"],
            results_missing=report["results_missing"], sample=report["sample"][:5],
        )
    return report
