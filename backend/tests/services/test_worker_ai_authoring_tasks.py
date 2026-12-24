"""AI authoring in the background: what a generated case or plan leaves in the database, and what a bad answer does.

The real tasks, tools and prompts run; only the chat model is replaced, by a list of prepared answers.
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.postgres import (
    ManagedTestCase,
    TestCaseAuditLog as AuditRow,
    TestCaseVersion as VersionRow,
    TestPlan as PlanRow,
    TestPlanItem as PlanItemRow,
    User,
)
from app.worker import tasks
from tests.worker_session_fakes import WholeWorkerDb


@pytest.fixture
def world(monkeypatch):
    db = WholeWorkerDb(monkeypatch)
    box = SimpleNamespace(db=db, project=db.project("shop"), author=uuid.uuid4(), answers=[], asked=[])
    db.add(User(id=box.author, email="ann@example.test", username="ann", hashed_password="not-a-hash"))

    class Model:
        async def ainvoke(self, messages: list[Any]) -> Any:
            box.asked.append(messages[-1].content)
            answer = box.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return SimpleNamespace(content=answer)

    async def model(*_a: Any, **_kw: Any) -> Model:
        return Model()

    monkeypatch.setattr("app.services.test_case_ai_agent.get_llm", model)
    yield box
    db.close()


# ── test cases ───────────────────────────────────────────────────────────────


def _generate(world: SimpleNamespace, author: uuid.UUID | None = None) -> Any:
    return tasks.generate_ai_test_cases_task.apply(
        args=["A customer pays with a saved card", str(world.project), str(author or world.author)])


def test_generated_cases_are_drafts_with_a_first_version_and_an_audit_entry(world):
    cases = {"test_cases": [{"title": "Pay with a saved card", "priority": "high", "steps": [{"action": "pay"}]},
                            {"title": "Pay with an expired card"}]}
    world.answers = [f"Here are the cases:\n```json\n{json.dumps(cases)}\n```\nAnything else?"]
    assert _generate(world).get() == {"saved": 2}
    rows = {row.title: row for row in world.db.all(ManagedTestCase)}
    assert set(rows) == {"Pay with a saved card", "Pay with an expired card"}
    assert {(row.project_id, row.author_id, row.status, row.ai_generated) for row in rows.values()} == {
        (world.project, world.author, "draft", True)}
    assert (rows["Pay with a saved card"].priority, rows["Pay with an expired card"].priority) == ("high", "medium")
    ids = {row.id for row in rows.values()}
    assert {(v.test_case_id, v.version, v.status) for v in world.db.all(VersionRow)} == {(i, 1, "draft") for i in ids}
    assert {(a.entity_id, a.action, a.actor_id) for a in world.db.all(AuditRow)} == {
        (i, "ai_generated", world.author) for i in ids}


def test_an_answer_without_test_cases_in_it_saves_nothing_and_says_why(world):
    world.answers = ["I cannot help with that."]
    assert _generate(world).get() == {"saved": 0, "error": "Failed to parse AI response"}
    assert world.db.all(ManagedTestCase) == [] and len(world.asked) == 1


def test_no_case_is_written_in_the_name_of_a_deleted_author(world):
    world.answers = ['{"test_cases": [{"title": "Pay"}]}'] * 2
    outcome = _generate(world, author=uuid.uuid4())
    assert outcome.failed() and "author no longer exists" in str(outcome.result)
    assert world.db.all(ManagedTestCase) == [] and world.db.all(AuditRow) == []


@pytest.mark.xfail(strict=True, reason=(
    "BUG: generate_test_cases_tool answers {'error': ..., 'test_cases': []} when the model call fails and "
    "tasks.py generate_ai_test_cases_task ignores the error: the task succeeds with saved=0, is not retried, and the "
    "person who was told 'will be saved as drafts' never learns that nothing was generated"))
def test_a_model_that_did_not_answer_is_not_a_finished_generation(world):
    world.answers = [ConnectionError("model down")] * 2
    outcome = _generate(world)
    assert outcome.failed() or outcome.result.get("error")


# ── a test plan ──────────────────────────────────────────────────────────────


def _case(world: SimpleNamespace, title: str, status: str = "approved", project: uuid.UUID | None = None) -> uuid.UUID:
    case = uuid.uuid4()
    world.db.add(ManagedTestCase(id=case, project_id=project or world.project, title=title, status=status))
    return case


def _plan(world: SimpleNamespace) -> Any:
    return tasks.create_ai_test_plan_task.apply(args=[str(world.project), str(world.author), None, "ten minutes"])


def _order(**positions: int) -> str:
    return json.dumps({"optimization_notes": "Login first",
                       "optimized_order": [{"title": t, "execution_order": n} for t, n in positions.items()]})


def test_a_plan_orders_the_usable_cases_of_its_own_project(world):
    login, pay, forgotten = _case(world, "login"), _case(world, "pay", "active"), _case(world, "forgotten")
    _case(world, "half written", "draft")
    _case(world, "secret project X", project=world.db.project("bank"))
    world.answers = [_order(login=1, pay=2)]
    result = _plan(world).get()
    [plan] = world.db.all(PlanRow)
    assert result == {"plan_id": str(plan.id), "total_cases": 3}
    assert (plan.project_id, plan.created_by_id, plan.description) == (world.project, world.author, "Login first")
    items = {item.test_case_id: item.order_index for item in world.db.all(PlanItemRow)}
    assert items == {login: 1, pay: 2, forgotten: 999}, "a case the model left out goes last, not missing"
    [question] = world.asked
    assert "ten minutes" in question and "half written" not in question and "secret project X" not in question


@pytest.mark.parametrize("answer", ["I would run login first.", '["login", "pay"]'], ids=["prose", "a list"])
def test_an_answer_that_is_not_a_plan_settles_at_once_with_a_plain_sentence(answer, world):
    _case(world, "login")
    world.answers = [answer]
    outcome = _plan(world)
    assert isinstance(outcome.result, tasks.AIPlanNotBuilt) and str(outcome.result) == tasks.AI_PLAN_NO_ANSWER
    assert world.db.all(PlanRow) == [] and len(world.asked) == 1


def test_a_plan_that_could_not_be_saved_leaves_nothing_behind_and_is_built_again(world):
    login, pay = _case(world, "login"), _case(world, "pay")
    world.answers = ['{"optimized_order": ["login", "pay"]}', _order(pay=1, login=2)]
    assert _plan(world).get()["total_cases"] == 2
    [plan] = world.db.all(PlanRow)
    assert {(item.plan_id, item.test_case_id, item.order_index) for item in world.db.all(PlanItemRow)} == {
        (plan.id, pay, 1), (plan.id, login, 2)}
