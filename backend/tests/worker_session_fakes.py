"""``TaskDb`` for code that imports ``AsyncSessionLocal`` at module level.

About forty app modules do. ``TaskDb`` replaces the name itself, so a module that was imported earlier keeps
the real factory, and one that is first imported DURING a test keeps that test's database for the rest of the
process. ``app.db.postgres`` hands out a proxy that asks ``get_session_factory`` on every call; replacing the
factory behind it reaches both kinds of module and leaves nothing bound afterwards.
"""
from __future__ import annotations

from typing import Any, Iterable

from app.db import postgres
from tests.integration_world_fakes import schema
from tests.worker_task_fakes import TaskDb


class WorkerDb(TaskDb):
    def __init__(self, tables: Iterable[str], monkeypatch: Any) -> None:
        super().__init__(tables, monkeypatch)
        monkeypatch.setattr(postgres, "get_session_factory", lambda: self.session)
        monkeypatch.setattr(postgres, "AsyncSessionLocal", postgres._session_factory_proxy)


class WholeWorkerDb(WorkerDb):
    """Every table of the schema, for a task that touches too many to list.

    Built by ``integration_world_fakes.schema``: NOT NULL and UNIQUE are kept, CHECKs and partial indexes are not.
    """

    def __init__(self, monkeypatch: Any) -> None:
        super().__init__([], monkeypatch)

        async def _create() -> None:
            async with self.engine.begin() as connection:
                await connection.run_sync(schema().create_all)

        self.run(_create())
