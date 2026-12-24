"""How many open defects the release-risk stage counts, from memory or from the defect table."""
from __future__ import annotations

import uuid

import pytest

from app.agents import release_risk_agent as mod
from app.models.postgres import Defect
from tests.agents.agent_sqlite import accept_str_uuids, sqlite_sessions

P, Q = uuid.UUID(int=1 << 99), uuid.UUID(int=2 << 99)
MEMORY = "app.services.agent_memory_service.load_release_risk_memory_context"


@pytest.fixture
async def defects(monkeypatch):
    accept_str_uuids(monkeypatch)
    async with sqlite_sessions(Defect) as sessions:
        monkeypatch.setattr(mod, "AsyncSessionLocal", sessions)
        async with sessions() as db:
            db.add_all([Defect(project_id=project, title="d", resolution_status=status) for project, status in (
                (P, "OPEN"), (P, "IN_PROGRESS"), (P, "RESOLVED"), (Q, "OPEN"))])
            await db.commit()
        yield


def memory(monkeypatch, result):
    async def load(_db, _project_id):
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(MEMORY, load)


@pytest.mark.parametrize("result", [{"memory_entry_count": 0, "open_defects": 0}, ConnectionError("down")])
async def test_without_memory_this_projects_live_defects_are_counted(defects, monkeypatch, result):
    memory(monkeypatch, result)
    context = await mod.ReleaseRiskAgent._load_release_memory_context(str(P))
    assert (context["open_defects"], context["source"]) == (2, "defect_table_fallback")
    assert await mod.ReleaseRiskAgent._count_open_defects(str(P)) == 2


async def test_memory_that_says_no_open_defects_is_believed(defects, monkeypatch):
    memory(monkeypatch, {"memory_entry_count": 4, "open_defects": 0})
    assert await mod.ReleaseRiskAgent._count_open_defects(str(P)) == 0
