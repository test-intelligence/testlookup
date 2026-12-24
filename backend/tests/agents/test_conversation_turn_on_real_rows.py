"""A chat turn on real tables: what the model is shown, what is stored, and what a failed turn tells the reader.

The scripted model and the provider gates come from ``tests/test_chat_agent_stream.py``. There the agent's storage
helpers are replaced; here they run for real on SQLite, beside a second project that holds look-alike rows.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from sqlalchemy import select, text

from app.agents import conversation as conv
from app.db.mongo import Collections
from app.models import postgres as m
from app.services import llm_circuit_breaker, llm_cost_reservation
from app.services.llm_factory import PipelineBudgetExceeded
from app.tools import chat_read_tools as crt
from tests.agents.agent_sqlite import accept_str_uuids, aware_datetimes, one_at_a_time, sqlite_sessions
from tests.test_chat_agent_stream import PROJECT, SESSION, Harness, call, data, gates, kinds  # noqa: F401

pytestmark = pytest.mark.usefixtures("gates")
T0 = datetime(2026, 3, 2, 9, tzinfo=timezone.utc)
OTHER_PROJECT = str(uuid.UUID(int=0xB0B))
STORAGE = ("_save_message", "_load_history", "_fetch_run_context", "_fetch_project_name", "_touch_session",
           "_fetch_bound_report_context", "_named_tests", "_existing_tests")


@pytest.fixture
async def chat(monkeypatch):
    accept_str_uuids(monkeypatch)
    aware_datetimes(monkeypatch)
    conv._RUN_CONTEXT_CACHE.clear()
    async with sqlite_sessions(m.Project, m.ChatSession, m.ChatMessage, m.TestRun, m.TestCase, m.AIAnalysis) as sessions:
        monkeypatch.setattr(conv, "AsyncSessionLocal", one_at_a_time(sessions))

        async def add(*rows: Any) -> None:
            async with sessions() as db:
                db.add_all(rows)
                await db.commit()

        async def run(build: str, project: str = PROJECT, *, hours: int = 0, failing: tuple[str, ...] = (), **values):
            """One run of ten tests, ``hours`` after T0, with a stored result for each failing test."""
            row = m.TestRun(id=uuid.uuid4(), project_id=uuid.UUID(project), build_number=build, trigger_source="api",
                            branch="main", start_time=T0 + timedelta(hours=hours), total_tests=10, skipped_tests=1,
                            **{"status": "FAILED", "passed_tests": 9 - len(failing), "failed_tests": len(failing),
                               "broken_tests": 0, "pass_rate": (9 - len(failing)) / 9 * 100, **values})
            await add(row)
            for name in failing:
                await add(m.TestCase(id=uuid.uuid4(), test_run_id=row.id, test_name=name, suite_name="payments",
                                     status="FAILED", error_message=f"{name} saw 502", test_fingerprint=f"fp-{name}"))
            return row

        async def messages() -> list[Any]:
            async with sessions() as db:
                rows = await db.execute(select(m.ChatMessage).order_by(m.ChatMessage.created_at, text("rowid")))
                return list(rows.scalars())

        def harness(*script: Any) -> Harness:
            h = Harness(monkeypatch, script)
            for name in STORAGE:
                monkeypatch.delattr(h.agent, name)
            return h

        await add(m.Project(id=uuid.UUID(PROJECT), name="Checkout", slug="checkout", is_active=True),
                  m.ChatSession(id=uuid.UUID(SESSION), user_id=uuid.uuid4(), project_id=uuid.UUID(PROJECT),
                                created_at=T0, updated_at=T0))
        yield SimpleNamespace(add=add, run=run, messages=messages, harness=harness, sessions=sessions)
    conv._RUN_CONTEXT_CACHE.clear()


def _prompt(h: Harness, call_no: int = 0) -> tuple[str, str]:
    """What the model was sent: the system prompt and the question."""
    sent = h.model.calls[call_no]["messages"]
    return sent[0].content, sent[-1].content


# ── the facts the model is given ─────────────────────────────────────────────


async def test_the_model_sees_the_latest_runs_of_this_project_and_the_failing_tests_by_name(chat):
    await chat.run("104", failing=("test_old_failure",))
    latest = await chat.run("105", hours=1, failing=("test_refund_flow",))
    await chat.run("900", OTHER_PROJECT, hours=2, failing=("test_of_someone_else",))
    h = chat.harness(AIMessage(content="Build 105 failed: test_refund_flow."))
    events = await h.turn("What failed in the latest run and why?")

    system, _ = _prompt(h)
    assert system.index("| 105 | main | FAILED | 10 | 9 | 8 | 1 | 1 | 0 | **88.9%**") < system.index("| 104 |")
    assert "Failing tests in the most recent run (105)" in system
    assert "test_refund_flow [suite: payments]" in system and "test_refund_flow saw 502" in system
    assert "test_old_failure" not in system, "only the newest run is quoted test by test"
    assert "900" not in system and "test_of_someone_else" not in system
    assert "Checkout" in system

    sources = data(events, "done")[0]["sources"]
    assert [(s["type"], s.get("build") or s.get("name")) for s in sources] == [
        ("test_run", "105"), ("test_case", "test_refund_flow")]
    assert sources[0]["id"] == sources[1]["run_id"] == str(latest.id), "the chips link to that run and that result"


async def test_a_run_in_progress_and_a_clean_run_are_said_as_they_are(chat):
    await chat.run("106", status="IN_PROGRESS", pass_rate=None)
    h = chat.harness(AIMessage(content="ok"))
    await h.turn()
    system, _ = _prompt(h)
    assert "| 106 | main | IN_PROGRESS |" in system and "| n/a |" in system
    assert "The most recent run (106) recorded no failed or broken tests." in system


async def test_a_project_without_runs_is_not_given_the_runs_of_another(chat):
    await chat.run("900", OTHER_PROJECT, failing=("test_of_someone_else",))
    h = chat.harness(AIMessage(content="Nothing has run yet."))
    await h.turn()
    system, _ = _prompt(h)
    assert "No test runs are recorded for this project yet." in system and "900" not in system


async def test_the_runs_are_read_again_after_a_minute_and_kept_apart_by_project(chat):
    agent = conv.ConversationAgent()
    await chat.run("105")
    await chat.run("900", OTHER_PROJECT)
    first, _ = await agent._fetch_run_context(PROJECT)
    await chat.run("106", hours=1)
    assert await agent._fetch_run_context(PROJECT) == (first, _), "a conversation asks several questions a minute"
    assert "| 900 |" in (await agent._fetch_run_context(OTHER_PROJECT))[0]

    aged = {key: (read_at - 61, *rest) for key, (read_at, *rest) in conv._RUN_CONTEXT_CACHE.items()}
    conv._RUN_CONTEXT_CACHE.update(aged)
    assert "| 106 |" in (await agent._fetch_run_context(PROJECT))[0]


async def test_a_database_fault_leaves_the_runs_out_for_that_question_only(chat, monkeypatch):
    await chat.run("105")
    agent, healthy = conv.ConversationAgent(), conv.AsyncSessionLocal

    def broken() -> Any:
        raise ConnectionError("database down")

    monkeypatch.setattr(conv, "AsyncSessionLocal", broken)
    assert await agent._fetch_run_context(PROJECT) == ("", [])
    assert await agent._fetch_project_name(PROJECT) is None
    monkeypatch.setattr(conv, "AsyncSessionLocal", healthy)
    assert "| 105 |" in (await agent._fetch_run_context(PROJECT))[0], "the empty answer must not be kept for a minute"


@pytest.mark.xfail(strict=True, reason=(
    "BUG: failure_detail() answers a failed read with an empty list, and conversation.py _fetch_run_context turns that "
    "into 'recorded no failed or broken tests', below a table that says 1 failed. The chat then denies the failure"))
async def test_failing_tests_that_could_not_be_read_are_not_reported_as_none(chat):
    await chat.run("105", failing=("test_refund_flow",))
    async with chat.sessions() as db:
        await db.execute(text("DROP TABLE ai_analysis"))
        await db.commit()
    snapshot, _ = await conv.ConversationAgent()._fetch_run_context(PROJECT)
    assert "recorded no failed or broken tests" not in snapshot


async def test_only_tests_of_this_project_are_looked_up_in_the_order_of_the_question(chat, monkeypatch):
    await chat.run("105", failing=("test_refund_flow", "test_tax_rounding"))
    await chat.run("900", OTHER_PROJECT, failing=("test_of_someone_else",))
    asked = []

    async def history(_state: Any, name: str) -> tuple[str, str]:
        asked.append(name)
        return f"{name} failed twice", "looked it up"

    monkeypatch.setattr(crt, "_fetch_test_history", history)
    h = chat.harness(AIMessage(content="Both failed."))
    await h.turn("Compare test_tax_rounding, test_of_someone_else and test_refund_flow please")
    assert asked == ["test_tax_rounding", "test_refund_flow"]
    _, question = _prompt(h)
    assert "test_tax_rounding failed twice" in question and "test_of_someone_else failed twice" not in question


async def test_what_was_said_and_known_before_reaches_the_model(chat, monkeypatch):
    at = {"session_id": uuid.UUID(SESSION)}
    await chat.add(m.ChatMessage(**at, role="summary", content="They track the refund failure.", created_at=T0),
                   m.ChatMessage(**at, role="user", content="Which build broke?", created_at=T0 + timedelta(minutes=1)),
                   m.ChatMessage(**at, role="assistant", content="Build 104.", created_at=T0 + timedelta(minutes=2)))
    h = chat.harness(AIMessage(content="ok"))

    async def recall(_question: str, _project: str) -> str:
        return "2026-02-01: human corrected to PRODUCT_BUG"

    monkeypatch.setattr(h.agent, "_fetch_fingerprint_recall", recall)
    await h.turn("And who fixed it back then?")
    system, question = _prompt(h)
    assert "## Earlier in this conversation (summary)\nThey track the refund failure." in system
    assert "human corrected to PRODUCT_BUG" in system
    replayed = [message.content for message in h.model.calls[0]["messages"][1:-1]]
    assert replayed == ["Which build broke?", "Build 104."] and question.startswith("And who fixed it")


async def test_the_history_of_a_test_is_looked_up_only_when_the_question_names_one_of_this_project(chat, monkeypatch):
    await chat.run("104", failing=("test_refund_twice",))
    await chat.run("900", OTHER_PROJECT, failing=("test_of_someone_else",))
    asked: list[tuple[str, str]] = []

    async def recall(_db: Any, project: uuid.UUID, *, test_fingerprint: str, test_name: str, **_kw: Any) -> dict[str, Any]:
        asked.append((str(project), test_fingerprint))
        return {"test_name": test_name, "has_history": False}

    monkeypatch.setattr("app.services.memory_recall.recall_failure_history", recall)
    look_up = conv.ConversationAgent()._fetch_fingerprint_recall
    assert [await look_up(question, PROJECT) for question in ("Which build broke?", "Why did test_of_someone_else fail?")] == ["", ""]
    assert asked == []
    assert await look_up("Why did TEST_REFUND_TWICE fail again?", PROJECT) == "", "a first failure has no history to tell"
    assert asked == [(PROJECT, "fp-test_refund_twice")]


# ── a conversation bound to one decision report ──────────────────────────────


REPORT = {"report_id": "rep-1", "project_id": PROJECT, "test_run_id": str(uuid.UUID(int=7)), "report_version": 2,
          "status": "published", "verification": {"status": "passed"}, "decision_intelligence": {"gate": "NO_GO"}}
BOUND = {"test_run_id": REPORT["test_run_id"], "report_id": "rep-1", "report_version": 2}


def _reports(monkeypatch, answer: Any) -> None:
    async def find_one(_query: dict[str, Any], _projection: Any = None) -> Any:
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(conv, "get_mongo_db", lambda: {Collections.DECISION_REPORTS: SimpleNamespace(find_one=find_one)})


async def test_a_bound_conversation_answers_from_its_report_and_not_from_newer_runs(chat, monkeypatch):
    await chat.run("105", failing=("test_refund_flow",))
    _reports(monkeypatch, REPORT)
    h = chat.harness(AIMessage(content="It was a NO_GO, unlike build 105."))
    events = await h.turn("Is test_refund_flow why we could not release?", **BOUND)
    system, question = _prompt(h)
    assert "### Bound Decision Report (immutable v2)" in system and '"gate": "NO_GO"' in system
    assert "| 105 |" not in system and question == "Is test_refund_flow why we could not release?"
    assert data(events, "done")[0]["sources"] == [{"type": "decision_report", "id": "rep-1", "report_version": 2,
                                                   "test_run_id": REPORT["test_run_id"], "status": "published"}]


async def test_a_report_that_cannot_be_loaded_is_said_and_not_replaced(chat, monkeypatch):
    await chat.run("105")
    _reports(monkeypatch, ConnectionError("mongo down"))
    h = chat.harness(AIMessage(content="I cannot read that report."))
    events = await h.turn("Why was it a no-go?", **BOUND)
    system, _ = _prompt(h)
    assert "could not be loaded. Do not substitute" in system and "| 105 |" not in system
    assert [s["status"] for s in data(events, "done")[0]["sources"]] == ["unavailable"]


@pytest.mark.xfail(strict=True, reason=(
    "BUG: deleting a run clears chat_sessions.active_test_run_id (ON DELETE SET NULL) but keeps active_report_id. "
    "conversation.py _fetch_bound_report_context then answers with nothing, so the model is told to answer from 'the "
    "decision report below', gets no report, and the reader is not told that it is gone"))
async def test_a_bound_conversation_whose_run_was_deleted_says_that_its_report_is_gone(chat, monkeypatch):
    _reports(monkeypatch, None)
    h = chat.harness(AIMessage(content="Because of the refunds."))
    await h.turn("Why was it a no-go?", **{**BOUND, "test_run_id": None})
    assert "unavailable" in _prompt(h)[0]


# ── what is stored ───────────────────────────────────────────────────────────


async def test_an_answer_moves_its_conversation_to_the_top_and_leaves_the_others(chat):
    other = uuid.uuid4()
    await chat.add(m.ChatSession(id=other, user_id=uuid.uuid4(), created_at=T0, updated_at=T0 + timedelta(hours=5)))
    await chat.harness(AIMessage(content="ok")).turn()
    async with chat.sessions() as db:
        moved = dict((await db.execute(select(m.ChatSession.id, m.ChatSession.updated_at))).tuples().all())
    assert moved[other] == T0 + timedelta(hours=5) < moved[uuid.UUID(SESSION)]


async def test_the_offered_actions_are_stored_with_the_answer(chat, monkeypatch):
    async def flaky(state: Any, _query: str) -> tuple[str, str]:
        state.quarantine_candidates["fp-1"] = {"test_name": "test_refund_flow", "test_fingerprint": "fp-1"}
        return "1 flaky test: test_refund_flow", "listed 1 flaky test"

    monkeypatch.setattr(crt, "_fetch_flaky_tests", flaky)
    events = await chat.harness(AIMessage(content="test_refund_flow is flaky.")).turn("Which tests are flaky?")
    [offered] = data(events, "done")[0]["suggested_actions"]
    assert (offered["type"], offered["prefill"]["test_fingerprint"]) == ("propose_quarantine", "fp-1")
    stored = (await chat.messages())[-1].sources
    assert [s["actions"] for s in stored if s["type"] == "suggested_actions"] == [[offered]], "for a reopened chat"


async def test_text_before_and_after_a_lookup_is_kept_apart(chat, monkeypatch):
    async def runs(_state: Any, _query: str) -> tuple[str, str]:
        return "one run", "listed runs"

    monkeypatch.setattr(crt, "_fetch_recent_runs", runs)
    h = chat.harness(AIMessage(content="Let me check.", tool_calls=[call("list_recent_runs")]),
                     AIMessage(content="It passed."))
    events = await h.turn()
    shown = "".join(d["text"] for d in data(events, "delta"))
    assert shown == "Let me check.\n\nIt passed." == (await chat.messages())[-1].content


async def test_a_bad_tool_call_is_explained_to_the_model_which_still_answers(chat):
    calls = [call("drop_all_tables"), call("get_test_history"), {"name": "list_run_failures", "args": "105,", "id": "c3"}]
    h = chat.harness(SimpleNamespace(content="", tool_calls=calls), AIMessage(content="I could not look that up."))
    events = await h.turn()
    told = [message.content for message in h.model.calls[1]["messages"] if isinstance(message, ToolMessage)]
    unknown = next(line for line in told if "drop_all_tables" in line)
    assert unknown.startswith("There is no tool named 'drop_all_tables'") and "list_run_failures" in unknown
    assert any("get_test_history could not run with those arguments" in line and "test_name" in line for line in told)
    assert any("list_run_failures was not run: its arguments were not valid JSON" in line for line in told)
    assert data(events, "done")[0]["message"]["content"] == "I could not look that up."


# ── a turn that gives no answer ──────────────────────────────────────────────


async def test_an_empty_question_is_refused_and_not_stored(chat):
    h = chat.harness(AIMessage(content="never asked"))
    events = await h.turn("   ")
    assert kinds(events) == ["error"] and (events[0][1]["code"], events[0][1]["retryable"]) == ("empty_question", False)
    assert await chat.messages() == [] and h.model.calls == []


async def test_an_empty_answer_can_be_asked_again_and_is_not_stored(chat):
    events = await chat.harness(AIMessage(content="")).turn("What failed today?")
    assert (events[-1][1]["code"], events[-1][1]["retryable"]) == ("empty_answer", True)
    assert [(row.role, row.content) for row in await chat.messages()] == [("user", "What failed today?")]


@pytest.mark.parametrize(("fault", "code", "retryable", "advice"), [
    (llm_circuit_breaker.CircuitBreakerOpen(SimpleNamespace(provider="openrouter", scope_id="s"), 30),
     "provider_unavailable", True, "Try again in a minute"),
    (llm_cost_reservation.CostCapExceeded("cap"), "budget_exceeded", False, "An admin can raise the cap"),
    (PipelineBudgetExceeded("cap"), "budget_exceeded", False, "An admin can raise the cap"),
], ids=["paused provider", "monthly cap", "run budget"])
async def test_a_refused_model_call_says_whether_trying_again_helps(fault, code, retryable, advice, chat, monkeypatch):
    async def refuse(*_a: Any, **_kw: Any) -> None:
        raise fault

    monkeypatch.setattr(llm_circuit_breaker, "require_available", refuse)
    error = (await chat.harness(AIMessage(content="never")).turn())[-1][1]
    assert (error["code"], error["retryable"]) == (code, retryable) and advice in error["message"]


async def test_stopping_before_any_text_stores_no_empty_answer(chat):
    h = chat.harness(("sleep", 30, AIMessage(content="too late")))
    turn = h.agent.start_turn(session_id=SESSION, user_id="u", project_id=PROJECT, user_message="What failed today?")
    while not h.model.calls:
        await asyncio.sleep(0)
    turn.cancel_nowait()
    await turn.wait_closed()
    assert [row.role for row in await chat.messages()] == ["user"]


async def test_a_quiet_turn_reports_nothing_new_and_loses_nothing():
    release = asyncio.Event()

    async def runner(emit: Any) -> None:
        await release.wait()
        emit("delta", {"text": "late"})

    turn = conv.ChatTurn(runner)
    assert await turn.next_event(timeout=0.01) is None
    release.set()
    assert await turn.next_event(timeout=5) == ("delta", {"text": "late"})
    with pytest.raises(StopAsyncIteration):
        await turn.next_event(timeout=5)


@pytest.mark.parametrize(("said", "kept"), [("\n  \n model not found \n trace", "model not found"), (" \n ", None)])
def test_the_logged_provider_detail_is_the_first_line_with_text(said, kept):
    assert conv._provider_detail(RuntimeError(said)) == kept
