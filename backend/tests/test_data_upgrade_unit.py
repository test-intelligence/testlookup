"""TM-9 M2–M4: the runners behind the upgrade's copies and nightly comparisons, and the administrator's routes.

The queries themselves run on a real database in ``tests/integration/test_data_upgrade_postgres.py``.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.services import data_backfill_service as backfills
from app.services import data_upgrade_service as upgrades
from app.services import data_upgrade_vocab as vocab
from app.worker import data_backfill_runner as runner
from tests.data_backfill_fakes import Factory, keep_the_run_in_memory

NOW = datetime(2026, 12, 29, 5, 0, tzinfo=timezone.utc)


# ── a copy that an error ends ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_copy_that_an_error_ends_keeps_what_it_did_and_says_so(monkeypatch):
    kept, factory, told = keep_the_run_in_memory(monkeypatch), Factory(), []
    monkeypatch.setattr(upgrades, "waiting", AsyncMock(return_value={"total": 9, "waiting": 9}))
    batches = iter([{"written": 4}, RuntimeError("password=hunter2 refused")])

    async def batch(_db, _size):
        step = next(batches)
        if isinstance(step, Exception):
            raise step
        return step

    with pytest.raises(RuntimeError):
        await runner.run_in_batches(factory, vocab.PLAN_HISTORY, batch, limit=100, batch_size=4, committed=told.append)
    assert (kept.name, kept.state, kept.report) == (vocab.PLAN_HISTORY, "failed", {"written": 4, "batches": 1})
    assert kept.error == "Stopped by an error (RuntimeError). Run it again to go on.", "never the error's own text"
    assert told == [4] and factory.open_now == 0 and factory.most_open == 1


# ── the nightly comparisons ──────────────────────────────────────────────────


def _checks(name, status):
    from app.core.metrics import data_parity_checks_total

    return data_parity_checks_total.labels(data=name, status=status)._value.get()


@pytest.mark.asyncio
async def test_a_comparison_that_fails_does_not_keep_the_others_from_running(monkeypatch):
    kept, pruned = [], []

    async def compare(_db, name):
        if name == vocab.PLAN_HISTORY:
            raise RuntimeError("statement timeout")
        return {"drift": 2 if name == vocab.REQUIREMENTS else 0, "sample": [], "checked": 5, "waiting": 0}

    async def store(_db, name, report):
        kept.append((name, report["drift"]))

    async def prune(_db, name):
        pruned.append(name)

    monkeypatch.setattr(upgrades, "compare", compare)
    monkeypatch.setattr(backfills, "store", store)
    monkeypatch.setattr(backfills, "prune", prune)
    asked = [(vocab.PLAN_RUNS, "clean"), (vocab.PLAN_HISTORY, "failed"), (vocab.STRATEGY_HISTORY, "clean"),
             (vocab.REQUIREMENTS, "drift")]
    before = [_checks(*one) for one in asked]
    factory = Factory()
    with pytest.raises(RuntimeError, match="statement timeout"):
        await runner.run_comparisons(factory)
    assert kept == [("test_plan_run_parity", 0), ("test_strategy_history_parity", 0), ("requirement_parity", 2)]
    assert pruned == [name for name, _drift in kept]
    assert [_checks(*one) - was for one, was in zip(asked, before)] == [1, 1, 1, 1]
    assert factory.most_open == 1 and factory.commits == 3, "one connection at a time: the worker pool is 1 + 1"


def test_only_the_kinds_with_a_difference_are_named():
    assert upgrades.drift_of({"a": {"drift": 0}, "b": {"drift": 3}, "c": {}}) == {"b": 3}


def test_the_nightly_task_answers_what_differs(monkeypatch):
    from app.db import postgres as app_postgres
    from app.worker import tasks

    compared = AsyncMock(return_value={vocab.PLAN_RUNS: {"drift": 0}, vocab.REQUIREMENTS: {"drift": 4}})
    monkeypatch.setattr(runner, "run_comparisons", compared)
    assert tasks.check_test_management_data.apply(throw=True).get() == {"drift": {vocab.REQUIREMENTS: 4}}
    compared.assert_awaited_once_with(app_postgres.AsyncSessionLocal)


# ── what the settings page shows ─────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("state, minutes, running, stopped", [
    ("running", 19, True, False),        # at work: it moved less than 20 minutes ago
    ("running", 21, False, True),        # its worker is gone: a task's own limit is 15 minutes
    ("finished", 300, False, False),
    ("failed", 1, False, False),
])
async def test_a_copy_that_has_not_moved_for_twenty_minutes_was_stopped(monkeypatch, state, minutes, running, stopped):
    copy = SimpleNamespace(state=state, updated_at=NOW - timedelta(minutes=minutes))

    async def recent(_db, name, *, limit):
        return [copy] if name == vocab.PLAN_RUNS else []

    monkeypatch.setattr(backfills, "recent", recent)
    monkeypatch.setattr(upgrades, "waiting", AsyncMock(return_value={"total": 7, "waiting": 3}))
    kinds = await upgrades.overview(object(), now=NOW)
    assert [kind["name"] for kind in kinds] == [
        "test_plan_runs", "test_plan_history", "test_strategy_history", "requirements"]
    assert kinds[0] == {"name": "test_plan_runs", "total": 7, "waiting": 3, "running": running, "stopped": stopped,
                        "last_copy": copy, "last_check": None}
    assert not any(kind["running"] or kind["stopped"] or kind["last_copy"] for kind in kinds[1:])


@pytest.mark.asyncio
@pytest.mark.parametrize("ask", [upgrades.waiting, upgrades.compare])
async def test_a_name_that_is_no_upgrade_data_is_an_error(ask):
    with pytest.raises(ValueError, match="test_runs"):
        await ask(object(), "test_runs")


# ── the administrator's "Compare now" ────────────────────────────────────────


@pytest.mark.asyncio
async def test_compare_now_queues_the_nightly_task_and_leaves_an_audit_row(monkeypatch):
    from app.routers import admin_maintenance as admin
    from app.worker.celery_app import celery_app

    sent = []

    def _send(name, args=None, kwargs=None, **_options):
        sent.append((name, kwargs))
        return SimpleNamespace(id="celery-task-9")

    monkeypatch.setattr(celery_app, "send_task", _send)
    monkeypatch.setattr("celery.app.task.Task.apply_async", lambda self, args=None, kwargs=None, **_o: _send(self.name, args, kwargs))
    record = AsyncMock()
    monkeypatch.setattr(admin, "_record_trigger", record)
    db, person = object(), SimpleNamespace(id="admin")
    assert await admin.trigger_data_upgrade_check(db=db, current_user=person) == {
        "queued": True, "task_id": "celery-task-9", "task_name": "check_test_management_data"}
    assert sent == [("app.worker.tasks.check_test_management_data", None)]
    record.assert_awaited_once_with(db, person, "check_test_management_data", "celery-task-9")


@pytest.mark.asyncio
async def test_compare_now_with_the_queue_down_is_a_503_in_words(monkeypatch):
    from app.routers import admin_maintenance as admin

    def _down(self, *_args, **_kwargs):
        raise ConnectionError("redis://secret-host refused")

    monkeypatch.setattr("celery.app.task.Task.apply_async", _down)
    record = AsyncMock()
    monkeypatch.setattr(admin, "_record_trigger", record)
    with pytest.raises(HTTPException) as refused:
        await admin.trigger_data_upgrade_check(db=object(), current_user=SimpleNamespace(id="admin"))
    assert refused.value.status_code == 503 and "secret-host" not in refused.value.detail
    record.assert_not_awaited()
