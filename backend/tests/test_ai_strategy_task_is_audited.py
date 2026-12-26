"""TM-4 A3: the queued strategy generation records the strategy in the sealed audit trail.

``POST /strategies/ai-generate`` (the request path) always wrote a ``test_strategy / ai_generated`` row;
``POST /strategies/ai-generate/async`` queued a task that saved the strategy with no row at all.
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace


class _Session:
    def __init__(self, sessions: list):
        self.added: list = []
        self.committed = False
        sessions.append(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()

    async def commit(self):
        self.committed = True

    async def get(self, model, ident):
        if model.__name__ == "User":
            return SimpleNamespace(id=ident, full_name=None, username="strategist")
        return None


def test_the_queued_strategy_is_recorded_with_the_strategy(monkeypatch):
    import app.db.postgres as postgres
    from app.models.postgres import TestCaseAuditLog, TestStrategy
    from app.services import test_case_ai_agent as ai
    from app.services import test_management_audit_service as audit
    from app.worker import tasks

    sessions: list = []
    monkeypatch.setattr(postgres, "AsyncSessionLocal", lambda: _Session(sessions))

    async def run_tool_for_project(tool, args, project_id):
        return json.dumps({"objective": "Ship checkout safely", "scope": "Web checkout"})

    async def _no_mirror(*args, **kwargs):   # the activity mirror needs a real session
        return None

    monkeypatch.setattr(ai, "run_tool_for_project", run_tool_for_project)
    monkeypatch.setattr(audit, "_mirror_to_activity", _no_mirror)
    project_id, author_id = uuid.uuid4(), uuid.uuid4()

    result = tasks.generate_ai_strategy_task.run(str(project_id), str(author_id), "A web shop", "Checkout strategy")

    (write,) = sessions
    (strategy,) = [o for o in write.added if isinstance(o, TestStrategy)]
    (row,) = [o for o in write.added if isinstance(o, TestCaseAuditLog)]
    assert write.committed and result == {"strategy_id": str(strategy.id)}
    assert (row.entity_type, row.entity_id, row.action) == ("test_strategy", strategy.id, "ai_generated")
    assert (row.project_id, row.actor_id, row.actor_name) == (project_id, author_id, "strategist")
    assert row.new_values == {"name": "Checkout strategy"}
    # staged before the commit, so the strategy and its row land together or not at all
    assert write.added.index(strategy) < write.added.index(row)
