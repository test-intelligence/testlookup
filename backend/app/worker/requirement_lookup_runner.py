"""TM-7 R3: the runner of the requirement look-up. It owns the sessions and the commits.

One session at a time and never one while a request to the tracker is on its
way: the target and the keys are read, the session closes, the issues are asked
for one after another with a pause between them, and the answers are saved in
batches. A run stops at the first sign that the tracker wants no more requests;
the project says so, and the next run goes on with the keys that were not asked.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

import structlog

from app.services import requirement_lookup_service as lookup
from app.services import requirement_vocab as vocab

logger = structlog.get_logger(__name__)
_SAVE_EVERY = 20


async def _asking(
    session_factory: Any, project_id: uuid.UUID, target: lookup.Target, due: list[tuple[uuid.UUID, str]],
    *, until: float,
) -> tuple[int, int, Optional[str]]:
    """Ask for each issue: how many answered, how many were not found, and what stopped it."""
    asked = missing = 0
    waiting: list[tuple[uuid.UUID, lookup.Answer]] = []

    async def save() -> None:
        if waiting:
            async with session_factory() as db:
                await lookup.keep(db, project_id, target.tracker, waiting, now=datetime.now(timezone.utc))
                await db.commit()
            waiting.clear()

    stopped: Optional[str] = None
    async with lookup.client_for(target) as client:
        for number, (row_id, issue) in enumerate(due):
            if time.monotonic() >= until:
                break
            if number:
                await asyncio.sleep(vocab.LOOKUP_PAUSE_SECONDS)
            try:
                answer = await lookup.ask(client, target, issue)
            except lookup.LookupStopped as exc:
                stopped = str(exc)
                break
            asked += 1
            missing += answer.error is not None
            waiting.append((row_id, answer))
            if len(waiting) >= _SAVE_EVERY:
                await save()
    await save()
    return asked, missing, stopped


async def run_project_lookup(
    session_factory: Any, project_id: uuid.UUID, *, everything: bool = False, max_seconds: float = vocab.LOOKUP_MAX_SECONDS,
) -> dict[str, Any]:
    """Look up the project's keys that are due, or with ``everything`` also those that were asked today."""
    from app.services.requirement_traceability_service import traceability_enabled  # noqa: PLC0415

    until = time.monotonic() + max_seconds
    async with session_factory() as db:
        tracker = await lookup.tracker_of(db, project_id)
        if tracker is None or not await traceability_enabled(db, project_id=project_id, user=None):
            return {"skipped": "off"}
    target: Optional[lookup.Target] = None
    due: list[tuple[uuid.UUID, str]] = []
    asked = missing = 0
    error: Optional[str] = None
    try:
        async with session_factory() as db:
            target = await lookup.resolve_target(db, project_id, tracker)
        await lookup.check_address(target)
        async with session_factory() as db:
            due = await lookup.due_keys(
                db, project_id, target, now=datetime.now(timezone.utc), everything=everything,
            )
    except lookup.LookupUnavailable as exc:
        error = str(exc)
    if target is not None and due:
        asked, missing, error = await _asking(session_factory, project_id, target, due, until=until)
    async with session_factory() as db:
        await lookup.finish(db, project_id, tracker, now=datetime.now(timezone.utc), error=error)
        await db.commit()
    return {"tracker": tracker, "due": len(due), "looked_up": asked, "not_found": missing, "stopped": error}
