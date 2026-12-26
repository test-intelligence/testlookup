"""R-B45-R2-5: the AI test-plan Celery task holds no DB session across the LLM call.

It read the cases, called the model, and wrote the plan inside ONE session:
a pooled connection idle in transaction for up to the task's 300 s limit.
That was harmless while the task crashed before the call (a sync ``invoke``
on an async-only tool); it has run since the round-1 fix. The rule is the
one fixer/workflow.py states: the LLM call never rides inside a transaction.
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest


class _State:
    def __init__(self, cases):
        self.cases = cases
        self.open = 0
        self.sessions: list["_Session"] = []
        self.open_during_llm: list[int] = []


class _Session:
    def __init__(self, state: _State):
        self.state = state
        self.added: list = []
        self.executed = 0
        self.committed = False

    async def __aenter__(self):
        self.state.open += 1
        self.state.sessions.append(self)
        return self

    async def __aexit__(self, *exc):
        self.state.open -= 1
        return False

    async def execute(self, *args, **kwargs):
        self.executed += 1
        cases = self.state.cases
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: cases))

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()

    async def commit(self):
        self.committed = True

    async def get(self, model, ident):
        # The task loads the author for the audit row it stages with the plan (TM-4 A3).
        if model.__name__ == "User":
            return SimpleNamespace(id=ident, full_name="Plan Author", username="author")
        return None


def _case(title: str, version: int = 1):
    return SimpleNamespace(
        id=uuid.uuid4(), title=title, priority="high", test_type="functional", estimated_duration_minutes=None,
        version=version,   # TM-3 V4: the task pins each plan item to the version the model was shown
    )


def _run(monkeypatch, cases):
    import app.db.postgres as postgres
    from app.services import test_case_ai_agent as ai
    from app.worker import tasks

    state = _State(cases)
    monkeypatch.setattr(postgres, "AsyncSessionLocal", lambda: _Session(state))
    prompts: list[dict] = []

    async def run_tool_for_project(tool, args, project_id):
        state.open_during_llm.append(state.open)
        prompts.append(args)
        return json.dumps({
            "optimization_notes": "risk first",
            "optimized_order": [{"title": "checkout", "execution_order": 1}, {"title": "login", "execution_order": 2}],
        })

    monkeypatch.setattr(ai, "run_tool_for_project", run_tool_for_project)
    # The activity mirror needs a real session; the audit row itself is asserted below.
    from app.services import test_management_audit_service as audit

    async def _no_mirror(*args, **kwargs):
        return None

    monkeypatch.setattr(audit, "_mirror_to_activity", _no_mirror)
    # TM-3 V1: the task writes the plan's first version in the write session. The
    # writer reads the plan's items back, which this fake session cannot answer;
    # tests/integration/test_test_plan_history_postgres.py runs the real one.
    from app.services import test_plan_history_service as history

    async def _record_plan_version(db, plan, actor, change_type, **kwargs):
        state.versions.append((db, plan, actor, change_type, kwargs))

    state.versions = []
    monkeypatch.setattr(history, "record_plan_version", _record_plan_version)
    state.author_id = uuid.uuid4()
    result = tasks.create_ai_test_plan_task.run(str(uuid.uuid4()), str(state.author_id))
    return state, prompts, result


def test_the_llm_call_runs_with_no_session_open(monkeypatch):
    from app.models.postgres import TestPlan, TestPlanItem

    login, checkout = _case("login", version=3), _case("checkout", version=7)
    state, prompts, result = _run(monkeypatch, [login, checkout])

    assert state.open_during_llm == [0], "a DB session was open during the LLM call"
    read, write = state.sessions  # two short sessions, not one long one
    assert read.executed == 1 and read.added == [] and not read.committed
    assert write.executed == 0 and write.committed

    plans = [o for o in write.added if isinstance(o, TestPlan)]
    items = [o for o in write.added if isinstance(o, TestPlanItem)]
    assert len(plans) == 1 and plans[0].description == "risk first" and plans[0].total_cases == 2
    assert {(i.test_case_id, i.order_index) for i in items} == {(login.id, 2), (checkout.id, 1)}
    assert all(i.plan_id == plans[0].id for i in items)
    assert result == {"plan_id": str(plans[0].id), "total_cases": 2}
    # TM-3 V4: each item is pinned to the case version read before the model call
    assert {(i.test_case_id, i.pinned_case_version) for i in items} == {(login.id, 3), (checkout.id, 7)}
    # TM-3 V1: the plan's first version is written in the same transaction, by the AI
    assert len(state.versions) == 1
    db, plan, actor, change_type, kwargs = state.versions[0]
    assert db is write and plan is plans[0] and change_type == "created" and kwargs == {"source": "ai"}
    assert actor.id == state.author_id

    # TM-4 A3: the queued path records the plan in the sealed trail, in the same transaction as the plan.
    from app.models.postgres import TestCaseAuditLog

    audits = [o for o in write.added if isinstance(o, TestCaseAuditLog)]
    assert [(a.entity_type, a.entity_id, a.action, a.actor_id, a.actor_name) for a in audits] == [
        ("test_plan", plans[0].id, "ai_generated", state.author_id, "Plan Author"),
    ]
    assert audits[0].project_id == plans[0].project_id
    assert audits[0].new_values == {"name": plans[0].name, "total_cases": 2}

    # the model still sees the same case summary it always did (no ids)
    sent = json.loads(prompts[0]["test_cases_json"])
    assert sent[0] == {"title": "login", "priority": "high", "test_type": "functional",
                       "estimated_duration_minutes": 5}


def test_no_cases_means_no_llm_call_and_no_write(monkeypatch):
    # D-58: no case is a FAILED task (it used to return this error dict as a success).
    from app.worker import tasks

    with pytest.raises(tasks.AIPlanNotBuilt, match="No approved test cases found for this project"):
        _run(monkeypatch, [])


@pytest.mark.parametrize("unused", [None])
def test_the_rule_the_task_follows_is_stated_where_the_fixer_states_it(unused):
    from pathlib import Path

    workflow = Path(__file__).resolve().parents[1] / "app" / "agents" / "fixer" / "workflow.py"
    assert "must never ride inside a DB transaction" in workflow.read_text(encoding="utf-8")
