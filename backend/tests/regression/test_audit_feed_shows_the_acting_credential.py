"""The audit feed and its export say which credential acted.

Audit rows record whether a session or an API key made the request, and
which key. The feed and the CSV did not show it, so the one question the
columns answer ("was this the person or their key?") needed a database read.

Real ``query_unified_audit`` over the SQLite world of
``test_subject_erasure_service.py``.
"""
from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.models.postgres import Base
from app.services import audit_dashboard_service as service
from tests.test_subject_erasure_service import maker as _sqlite_maker
from tests.test_subject_erasure_service import world as _sqlite_world

maker = pytest.fixture(name="maker")(_sqlite_maker.__wrapped__)  # type: ignore[attr-defined]
world = pytest.fixture(name="world")(_sqlite_world.__wrapped__)  # type: ignore[attr-defined]


async def _insert(maker: Any, table: str, **values: Any) -> None:
    async with maker.session() as db:
        await db.execute(Base.metadata.tables[table].insert().values(id=uuid.uuid4(), **values))
        await db.commit()


async def test_a_row_names_the_session_or_the_key_that_wrote_it(maker, world):
    admin, now, project, key = world.admin, datetime.now(timezone.utc), uuid.uuid4(), uuid.uuid4()
    await _insert(maker, "access_audit_logs", action="by_key", project_id=project, actor_user_id=admin.id,
                  actor_name=admin.username, created_at=now - timedelta(minutes=3),
                  actor_credential_kind="api_key", actor_credential_id=key)
    await _insert(maker, "access_audit_logs", action="by_session", project_id=project, actor_user_id=admin.id,
                  actor_name=admin.username, created_at=now - timedelta(minutes=2),
                  actor_credential_kind="session")
    await _insert(maker, "access_audit_logs", action="before_the_columns", project_id=project,
                  actor_user_id=admin.id, actor_name=admin.username, created_at=now - timedelta(minutes=1))

    async with maker.session() as db:
        feed = await service.query_unified_audit(db, allowed_project_ids=None, days=14, page_size=50)
        content, _written, _matched = await service.export_audit(db, days=14)

    shown = {item["action"]: (item["credential_kind"], item["credential_id"]) for item in feed["items"]
             if item["action"] in {"by_key", "by_session", "before_the_columns"}}
    assert shown == {
        "by_key": ("api_key", str(key)),
        "by_session": ("session", None),
        "before_the_columns": (None, None),
    }

    rows = list(csv.reader(io.StringIO(content, newline="")))
    assert rows[0][-2:] == ["credential_kind", "credential_id"]
    exported = {row[1]: row[-2:] for row in rows[1:]}
    assert exported["by_key"] == ["api_key", str(key)]
    assert exported["by_session"] == ["session", ""]
    assert exported["before_the_columns"] == ["", ""]


def test_the_new_columns_come_last_so_positions_of_the_old_ones_hold():
    assert service.EXPORT_COLUMNS[:8] == (
        "source", "action", "actor_name", "project_id", "created_at", "actor_id", "success", "detail",
    )
    assert service.EXPORT_COLUMNS[8:] == ("credential_kind", "credential_id")
