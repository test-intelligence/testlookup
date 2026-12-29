"""Doubles for the backfill runners: a session factory that counts, and the stored run kept in memory (TM-9)."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.services import data_backfill_service as backfills


class Factory:
    """Stands in for ``AsyncSessionLocal``: counts commits and how many sessions were open at once."""

    def __init__(self) -> None:
        self.commits = self.open_now = self.most_open = 0

    def __call__(self) -> Any:
        factory = self

        class _Session:
            async def __aenter__(self) -> Any:
                factory.open_now += 1
                factory.most_open = max(factory.most_open, factory.open_now)
                return self

            async def __aexit__(self, *_exc: Any) -> None:
                factory.open_now -= 1

            async def commit(self) -> None:
                factory.commits += 1

        return _Session()


def keep_the_run_in_memory(monkeypatch: Any) -> SimpleNamespace:
    """``data_backfills`` without a database: the one run, as the service would store it."""
    run = SimpleNamespace(id="run-1", name=None, state=None, report={}, error=None)

    async def begin(_db: Any, name: str, report: dict[str, Any]) -> SimpleNamespace:
        run.name, run.state, run.report = name, backfills.RUNNING, dict(report)
        return run

    async def advance(_db: Any, _run_id: Any, *, add: dict[str, Any]) -> None:
        run.report = backfills.added_up(run.report, add)

    async def finish(_db: Any, _run_id: Any, *, add: dict[str, Any]) -> None:
        run.state, run.report = backfills.FINISHED, backfills.added_up(run.report, add)

    async def fail(_db: Any, _run_id: Any, error: str) -> None:
        run.state, run.error = backfills.FAILED, error

    for name, double in (("begin", begin), ("advance", advance), ("finish", finish), ("fail", fail)):
        monkeypatch.setattr(backfills, name, double)
    return run
