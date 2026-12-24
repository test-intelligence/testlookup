"""What an investigation may still spend, and the one sentence a model may write about it.

Real: the ledger in the investigation's own row (SQLite) and the synthesis step. Scripted: the model, priced as
``gpt-4o-mini`` so that calls cost money. ``test_investigator_budget.py`` covers the ledger's arithmetic for calls and
tokens, ``test_investigator_run.py`` whole investigations.
"""
from __future__ import annotations

import time
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.agents.investigator import persistence
from app.agents.investigator.synthesis import SynthesisAgent
from app.core.config import settings
from app.models.postgres import AgentInvestigation
from tests.agents.agent_sqlite import sqlite_sessions

PROJECT, RUN = uuid.UUID(int=0xA1), uuid.UUID(int=0xB1)
BUDGET = {"max_llm_calls": 5, "max_tokens": 1000, "max_cost_usd": 1.0}


class Desk:
    """One investigation: its row, and the calls its steps make on the budget."""

    def __init__(self, sessions: Any) -> None:
        self.sessions, self.id = sessions, str(uuid.uuid4())

    async def row(self) -> AgentInvestigation:
        async with self.sessions() as db:
            return await db.get(AgentInvestigation, uuid.UUID(self.id))

    async def change(self, **fields: Any) -> None:
        async with self.sessions() as db:
            row = await db.get(AgentInvestigation, uuid.UUID(self.id))
            for name, value in fields.items():
                setattr(row, name, value)
            await db.commit()

    async def reserve(self, step: str, *, tokens: int = 100, cost: float = 0.0) -> persistence.BudgetReservation:
        return await persistence.reserve_investigation_budget(
            self.id, reservation_id=step, llm_calls=1, tokens=tokens, reserved_cost_usd=cost, cost_source="reserved_priced",
            project_id=str(PROJECT), run_id=str(RUN), pipeline_run_id="pipeline-1", stage_name=step)

    async def settle(self, reservation: persistence.BudgetReservation, *, tokens: int = 100, cost: float = 0.0) -> bool:
        return await persistence.settle_investigation_budget(
            self.id, reservation, actual_llm_calls=1, actual_tokens=tokens, actual_cost_usd=cost, cost_source="priced")

    async def booked(self) -> tuple[int, int, float]:
        spend = (await self.row()).spend
        return spend.get("llm_calls", 0), spend.get("tokens", 0), round(spend.get("cost_usd", 0.0), 8)

    async def lose(self, step: str) -> None:
        """The worker that holds this reservation dies, and its lease runs out."""
        spend = (await self.row()).spend
        receipt = {**spend["reservations"][step], "expires_at": "2026-05-01T12:00:00+00:00"}
        await self.change(spend={**spend, "reservations": {**spend["reservations"], step: receipt}})


@pytest.fixture
async def desk(monkeypatch):
    async with sqlite_sessions(AgentInvestigation) as sessions:
        monkeypatch.setattr(persistence, "AsyncSessionLocal", sessions)
        box = Desk(sessions)
        async with sessions() as db:
            db.add(AgentInvestigation(id=uuid.UUID(box.id), project_id=PROJECT, run_id=RUN, status="running", budget=BUDGET,
                                      mode="suggest", spend={}, hypotheses=[], cluster_member_test_ids=[]))
            await db.commit()
        yield box


# ── a call whose worker died ─────────────────────────────────────────────────


async def test_a_lost_call_is_charged_in_full_and_its_late_answer_not_at_all(desk):
    lost = await desk.reserve("infra", tokens=400, cost=0.2)
    await desk.lose("infra")
    assert (await desk.reserve("commit", tokens=600, cost=0.1)).allowed
    assert await desk.booked() == (1, 400, 0.2)
    assert await desk.settle(lost, tokens=50, cost=0.01) is False
    assert await desk.booked() == (1, 400, 0.2)
    assert list((await desk.row()).spend["reservations"]) == ["commit"]


@pytest.mark.xfail(strict=True, reason=(
    "BUG: _reserve_budget_ledger charges a reservation whose lease ran out, but on a refusal it returns before it moves the "
    "receipt to the settled ones; the receipt stays open and is charged again by every later request (and at the end), so "
    "the investigation reports tokens and cost nobody used and refuses calls it can still afford"))
async def test_a_refusal_after_a_lost_call_does_not_charge_it_again(desk):
    await desk.reserve("infra", tokens=400, cost=0.2)
    await desk.lose("infra")
    for _ in range(2):
        assert (await desk.reserve("commit", tokens=700)).stop_reason == "token_budget_exhausted"
    assert await desk.booked() == (1, 400, 0.2)
    assert (await desk.reserve("regression", tokens=600)).allowed


# ── money, damaged records, rows that are gone ───────────────────────────────


async def test_money_that_was_reserved_but_not_spent_is_there_for_the_next_call(desk):
    first = await desk.reserve("infra", cost=0.6)
    refused = await desk.reserve("commit", cost=0.5)
    assert (refused.allowed, refused.stop_reason) == (False, "cost_budget_exhausted")
    assert await desk.booked() == (0, 0, 0.0)
    assert await desk.settle(first, tokens=80, cost=0.1) is True
    assert await desk.booked() == (1, 80, 0.1)
    assert (await desk.reserve("commit", cost=0.9)).allowed, "exactly the ceiling is still allowed"
    assert (await desk.reserve("regression", cost=0.01)).stop_reason == "cost_budget_exhausted"


@pytest.mark.parametrize("cost", [float("inf"), float("nan"), -0.1, True, 1_000_001])
async def test_a_price_that_is_no_amount_of_money_is_refused(cost, desk):
    assert (await desk.reserve("infra", cost=cost)).stop_reason == "budget_ledger_invalid"
    assert await desk.booked() == (0, 0, 0.0)


@pytest.mark.parametrize("damage", [
    "a string", {"binding": {"stage_name": "infra"}}, {"binding": None}, {"tokens": "100"}, {"llm_calls": -1},
    {"reserved_cost_usd": "free"}, {"cost_source": ""}, {"cost_source": "x" * 41}, {"status": "active"},
    {"reserved_at": "2026-05-01T12:00:00"}, {"settled_at": "yesterday"}, {"actual_llm_calls": None},
    {"actual_tokens": 1.5}, {"actual_cost_usd": -1}, {"actual_cost_source": ""}, {"actual_cost_source": None}, {"note": "x"},
], ids=str)
async def test_a_damaged_receipt_stops_all_spending_and_changes_no_number(damage, desk):
    settled, still_open = await desk.reserve("infra", tokens=40), await desk.reserve("commit", tokens=50)
    await desk.settle(settled, tokens=40)
    spend = (await desk.row()).spend
    receipt = {**spend["completed_reservations"]["infra"], **damage} if isinstance(damage, dict) else damage
    await desk.change(spend={**spend, "completed_reservations": {"infra": receipt}})
    assert (await desk.reserve("regression", tokens=1)).stop_reason == "budget_ledger_invalid"
    assert await desk.settle(still_open, tokens=50) is False
    spend = (await desk.row()).spend
    assert (spend["llm_calls"], spend["tokens"], list(spend["reservations"])) == (1, 40, ["commit"])
    assert spend["last_stop_reason"] == "budget_ledger_invalid"


@pytest.mark.parametrize("field", ["binding too long", "binding no text"])
async def test_a_receipt_is_bound_to_short_names(field, desk):
    spend = {**(await desk.row()).spend}
    await desk.reserve("infra")
    spend = (await desk.row()).spend
    receipt = spend["reservations"]["infra"]
    value = "x" * 201 if field == "binding too long" else 7
    receipt = {**receipt, "binding": {**receipt["binding"], "stage_name": value}}
    await desk.change(spend={**spend, "reservations": {"infra": receipt}})
    assert (await desk.reserve("commit")).stop_reason == "budget_ledger_invalid"


async def test_an_older_ledger_or_another_identity_cannot_settle_a_call(desk):
    first = await desk.reserve("infra", tokens=100)
    other = persistence.BudgetReservation(**{**first.__dict__, "reserved_tokens": 900})
    assert await desk.settle(other, tokens=900) is False
    assert (await desk.row()).spend["last_stop_reason"] == "budget_reservation_identity_mismatch"
    await desk.change(spend={**(await desk.row()).spend, "ledger_version": 1})
    assert await desk.settle(first) is False
    assert (await desk.row()).spend["last_stop_reason"] == "budget_ledger_invalid"
    assert await desk.booked() == (0, 0, 0.0)


async def test_only_the_last_hundred_receipts_are_kept_and_the_sums_stay(desk):
    await desk.settle(await desk.reserve("infra", tokens=10), tokens=10)
    spend = (await desk.row()).spend
    receipt = spend["completed_reservations"]["infra"]
    await desk.change(spend={**spend, "completed_reservations": {f"call-{n:03}": receipt for n in range(100)}})
    assert await desk.settle(await desk.reserve("commit", tokens=20), tokens=20) is True
    spend = (await desk.row()).spend
    assert len(spend["completed_reservations"]) == 100 and "call-000" not in spend["completed_reservations"]
    assert "commit" in spend["completed_reservations"] and spend["tokens"] == 30
    assert (await desk.reserve("regression")).allowed, "the ledger can still be read"


async def test_an_investigation_deleted_meanwhile_stays_deleted(desk):
    held = await desk.reserve("infra")
    async with desk.sessions() as db:
        await db.delete(await db.get(AgentInvestigation, uuid.UUID(desk.id)))
        await db.commit()
    assert await desk.settle(held) is False
    assert (await desk.reserve("commit")).stop_reason == "investigation_not_found"
    await persistence.persist_hypothesis(desk.id, {"id": "infra", "status": "validated"})
    await persistence.set_investigation_status(desk.id, "synthesizing")
    assert await desk.row() is None


# ── the narrative ────────────────────────────────────────────────────────────


TEMPLATE = "Primary cause: infra — The connection pool is full."


@pytest.fixture
def narrator(desk, monkeypatch):
    """The synthesis step; ``tell(answer)`` runs it with a model that gives that answer."""
    async def quiet(*_a: Any, **_kw: Any) -> None:
        return None

    async def saved_settings() -> dict[str, str]:
        return {"provider": "openai", "model": "gpt-4o-mini"}

    monkeypatch.setattr("app.services.ai_config_resolver.get_effective_ai_config", saved_settings)
    for name, value in (("AI_OFFLINE_MODE", False), ("LLM_PROVIDER", "openai"), ("LLM_MODEL", "gpt-4o-mini"), ("LLM_MAX_TOKENS", 200)):
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr("app.services.prompt_registry.get_prompt_text", lambda _key: "{primary_cause} {hypotheses_json} {run_context}")
    agent, box = SynthesisAgent(), SimpleNamespace(asked=[])
    for name in ("mark_stage_running", "mark_stage_done", "log_decision", "broadcast_progress"):
        monkeypatch.setattr(agent, name, quiet)

    async def tell(answer: Any, *, seconds: float = 300, on_start: Any = quiet, on_call: Any = quiet) -> dict[str, Any]:
        async def ainvoke(prompt: str) -> Any:
            box.asked.append(prompt)
            await on_call()
            return SimpleNamespace(content=answer, usage_metadata={"input_tokens": 120, "output_tokens": 30})

        async def get_llm(**_kw: Any) -> Any:
            await on_start()
            return SimpleNamespace(ainvoke=ainvoke)

        monkeypatch.setattr("app.services.llm_factory.get_llm", get_llm)
        box.update = await agent.run({
            "investigation_id": desk.id, "pipeline_run_id": "pipeline-1", "project_id": str(PROJECT), "run_id": str(RUN),
            "deadline_ts": time.monotonic() + seconds, "bundle": {"run": {"build_number": "b-1"}},
            "hypotheses": [{"id": "infra", "status": "validated", "confidence": 90, "summary": "The connection pool is full."}]})
        return box.update["verdict"]

    box.tell = tell
    return box


@pytest.mark.parametrize("answer", [
    '{"narrative": "The pool is full."}', '```json\n{"narrative": "The pool is full."}\n```',
    'Here you are: {"narrative": " The pool is full. "} Regards.',
], ids=["json", "fenced", "with words around it"])
async def test_the_models_sentence_is_used_and_paid_for(answer, desk, narrator):
    verdict = await narrator.tell(answer)
    assert verdict["narrative"] == "The pool is full." and verdict["degradation"]["degraded"] is False
    assert await desk.booked() == (1, 150, 0.000036)
    assert (narrator.update["spend_llm_calls"], narrator.update["spend_tokens"]) == (1, 150)
    assert round(narrator.update["spend_cost_usd"], 8) == 0.000036, "the step and the ledger name one price"
    assert (await desk.row()).spend["reservations"] == {}


@pytest.mark.parametrize("answer", ["The pool is full.", '{"narrative": ""}', '{"narrative": "cut off', '{"story": "x"}', "{oops}", None])
async def test_an_answer_that_cannot_be_read_costs_its_tokens_and_leaves_the_template(answer, desk, narrator):
    verdict = await narrator.tell(answer)
    assert verdict["narrative"] == TEMPLATE and verdict["primary_cause"] == "infra"
    assert await desk.booked() == (1, 150, 0.000036)


@pytest.mark.parametrize(("seconds", "calls_left", "reason"), [
    (4.5, 5, "wall_clock_budget_exhausted"), (300, 0, "llm_call_budget_exhausted"),
])
async def test_without_time_or_budget_the_model_is_not_asked_and_the_reader_is_told(seconds, calls_left, reason, desk, narrator):
    await desk.change(budget={**BUDGET, "max_llm_calls": calls_left})
    verdict = await narrator.tell('{"narrative": "The pool is full."}', seconds=seconds)
    assert narrator.asked == [] and await desk.booked() == (0, 0, 0.0)
    assert verdict["narrative"].startswith(TEMPLATE) and f"({reason})" in verdict["narrative"]
    assert verdict["degradation"] == {"degraded": True, "budget_exhausted": True, "hypotheses_with_stops": [],
                                      "synthesis_stop_reason": reason}


async def test_a_cancel_just_before_the_call_gives_the_reservation_back(desk, narrator):
    async def cancel() -> None:
        await desk.change(cancel_requested=True)

    verdict = await narrator.tell('{"narrative": "The pool is full."}', on_start=cancel)
    assert narrator.asked == [] and await desk.booked() == (0, 0, 0.0)
    assert (await desk.row()).spend["reservations"] == {}
    assert verdict["degradation"]["synthesis_stop_reason"] == "cancelled"


@pytest.mark.parametrize("trouble", ["the row is gone", "no database"])
async def test_a_call_that_cannot_be_booked_still_delivers_its_sentence_and_says_so(trouble, desk, narrator, monkeypatch):
    async def break_it() -> None:
        if trouble == "no database":
            def unreachable() -> Any:
                raise ConnectionError("connection refused")

            monkeypatch.setattr(persistence, "AsyncSessionLocal", unreachable)
        else:
            async with desk.sessions() as db:
                await db.delete(await db.get(AgentInvestigation, uuid.UUID(desk.id)))
                await db.commit()

    verdict = await narrator.tell('{"narrative": "The pool is full."}', on_call=break_it)
    assert verdict["narrative"].startswith("The pool is full.")
    assert verdict["degradation"]["synthesis_stop_reason"] == "budget_settlement_failed"
    assert verdict["degradation"]["degraded"] is True and verdict["degradation"]["budget_exhausted"] is False
