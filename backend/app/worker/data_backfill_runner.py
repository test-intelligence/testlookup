"""TM-9 M2, M4: the runners the upgrade's backfills and comparisons share. They own the commits.

* :func:`run_in_batches` runs a backfill that finds what is left by itself:
  batch after batch, each committed with its line in ``data_backfills``, until
  a batch has nothing to do. Safe to stop: the next run adds to the same line.
* :func:`run_comparisons` compares old and new for every kind of data, each
  kind in a session of its own, and keeps the answers.

One session at a time, never two: the production worker pool (size 1 +
overflow 1) keeps one spare.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Mapping

import structlog

from app.services import data_backfill_service as backfills
from app.services import data_upgrade_service as upgrades
from app.services import data_upgrade_vocab as vocab

logger = structlog.get_logger(__name__)

#: One batch: ``(session, size)`` → what it did. Every value is a count; ``written`` says whether to go on.
Batch = Callable[[Any, int], Awaitable[Mapping[str, int]]]


async def run_in_batches(
    session_factory: Any, name: str, batch: Batch, *, limit: int, batch_size: int, committed: Callable[[int], None],
) -> dict[str, int]:
    """Run ``batch`` until it writes nothing or ``limit`` records were written.

    ``committed`` is told what each batch wrote after its commit. The answer:
    what this call did, and what is ``waiting`` now.
    """
    async with session_factory() as db:
        before = (await upgrades.waiting(db, name))["waiting"]
        run_id = (await backfills.begin(db, name, {"written": 0, "batches": 0})).id
        await db.commit()
    done = {"waiting_before": before, "written": 0, "batches": 0}
    try:
        while done["written"] < limit:
            async with session_factory() as db:
                counts = await batch(db, min(batch_size, limit - done["written"]))
                if counts["written"]:
                    await backfills.advance(db, run_id, add={**counts, "batches": 1})
                await db.commit()
            if not counts["written"]:
                break
            committed(counts["written"])
            done = backfills.added_up(done, {**counts, "batches": 1})
        async with session_factory() as db:
            left = await upgrades.waiting(db, name)
            await backfills.finish(db, run_id, add={"waiting": left["waiting"]})
            await db.commit()
    except Exception as exc:
        async with session_factory() as db:
            await backfills.fail(db, run_id, f"Stopped by an error ({type(exc).__name__}). Run it again to go on.")
            await db.commit()
        raise
    return {**done, **left}


async def run_comparisons(session_factory: Any) -> dict[str, dict[str, Any]]:
    """Compare every kind and keep each answer (nightly). Changes nothing else.

    One that fails does not keep the others from running; the error is raised
    when all have had their turn.
    """
    from app.core.metrics import data_parity_checks_total  # noqa: PLC0415

    reports: dict[str, dict[str, Any]] = {}
    errors: list[Exception] = []
    for name in vocab.NAMES:
        kept_as = vocab.CHECKS[name]
        try:
            async with session_factory() as db:
                report = await upgrades.compare(db, name)
                await backfills.store(db, kept_as, report)
                await backfills.prune(db, kept_as)
                await db.commit()
        except Exception as exc:  # noqa: BLE001 - the other kinds still have to be compared
            data_parity_checks_total.labels(data=name, status="failed").inc()
            logger.error("data_parity_check_failed", data=name, error=str(exc), exc_info=exc)
            errors.append(exc)
            continue
        data_parity_checks_total.labels(data=name, status="drift" if report["drift"] else "clean").inc()
        if report["drift"]:
            logger.warning("data_parity_drift", data=name, drift=report["drift"], sample=report["sample"][:5])
        reports[name] = report
    if errors:
        raise errors[0]
    return reports
