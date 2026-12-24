"""``TaskDb`` with every table of the schema."""
from __future__ import annotations

from typing import Any

from tests.integration_world_fakes import schema
from tests.worker_task_fakes import TaskDb


class WholeWorkerDb(TaskDb):
    """Every table of the schema, for a task that touches too many to list.

    Built by ``integration_world_fakes.schema``: NOT NULL and UNIQUE are kept, CHECKs and partial indexes are not.
    """

    def __init__(self, monkeypatch: Any) -> None:
        super().__init__([], monkeypatch)

        async def _create() -> None:
            async with self.engine.begin() as connection:
                await connection.run_sync(schema().create_all)

        self.run(_create())
