"""TM-3 V2 and TM-9 B3: the parts of strategy history that need no database.

The request paths are driven on PostgreSQL in ``tests/integration/test_test_strategy_history_postgres.py``.
This file pins which fields a version holds, a restore brings back and an approval is of; the 409; the two
lines of the Word and PDF exports; a generated strategy whose author has gone; and the backfill's runner,
task and administrator route.
"""
from __future__ import annotations

import inspect
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.models.postgres import TestStrategy as StrategyRow
from app.models.postgres import TestStrategyVersion as VersionRow
from app.models.schemas import TestStrategyUpdate as StrategyChange
from app.services import test_strategy_history_service as history
from app.services import test_strategy_history_vocab as vocab


# ── which fields ─────────────────────────────────────────────────────────────


def test_a_version_holds_everything_an_edit_can_change():
    """A field added to the edit and not to the versions would change with no version at all."""
    editable = set(StrategyChange.model_fields) - {"expected_version", "change_summary", "signature"}
    assert editable == set(vocab.VERSIONED_FIELDS)
    for model in (StrategyRow, VersionRow):
        assert set(vocab.VERSIONED_FIELDS) <= {column.key for column in model.__table__.columns}


def test_a_restore_and_an_approval_are_about_the_document():
    assert set(vocab.VERSIONED_FIELDS) - set(vocab.CONTENT_FIELDS) == {"status", "version_label"}
    assert vocab.RESTORABLE_FIELDS == vocab.CONTENT_FIELDS


def test_the_words_of_a_version_are_the_ones_the_database_accepts():
    checks = {c.name: str(c.sqltext) for c in VersionRow.__table__.constraints if getattr(c, "sqltext", None) is not None}
    for name, words in (("ck_tsv_change_type", vocab.CHANGE_TYPES), ("ck_tsv_source", vocab.SOURCES)):
        assert checks[name].count("'") == 2 * len(words) and all(f"'{word}'" in checks[name] for word in words)


def test_no_list_and_an_empty_one_are_the_same_and_order_matters():
    assert history._same("environments", None, [])
    assert not history._same("entry_criteria", ["a", "b"], ["b", "a"])
    assert not history._same("objective", None, "x")


@pytest.mark.parametrize("expected", [3, 5])
def test_any_other_expected_version_is_409_with_both_numbers(expected):
    history.refuse_stale(SimpleNamespace(version=4), None)
    history.refuse_stale(SimpleNamespace(version=4), 4)
    with pytest.raises(HTTPException) as refused:
        history.refuse_stale(SimpleNamespace(version=4), expected)
    assert refused.value.status_code == 409
    assert refused.value.detail == {
        "current_version": 4, "expected_version": expected,
        "message": "Test strategy changed; refresh before saving edits",
    }


# ── the exports' two lines ───────────────────────────────────────────────────


def _strategy(**values):
    return SimpleNamespace(**{
        "version": 4, "version_label": "v2.1", "status": "active", "approved_version": None, "approved_at": None, **values,
    })


@pytest.mark.parametrize("values, facts, line", [
    ({}, {}, "Approval: not approved"),
    ({"status": "approved"}, {}, "Approval: approved; who approved it and when was not recorded"),
    ({"status": "approved", "approved_version": 4, "approved_at": datetime(2026, 12, 26, 9, tzinfo=timezone.utc)},
     {"approved_by_name": "Lena Lead"}, "Approval: version 4 approved by Lena Lead on 2026-12-26"),
    ({"approved_version": 3, "approved_at": datetime(2026, 12, 26, 9, tzinfo=timezone.utc)},
     {"approved_by_name": "Lena Lead", "changed_since_approval": True},
     "Approval: version 3 approved by Lena Lead on 2026-12-26; the text has changed since, and version 4 is not approved"),
    ({"approved_version": 3}, {"approved_by_name": None}, "Approval: version 3 approved by a removed user"),
    ({"approved_at": datetime(2026, 12, 26, 9, tzinfo=timezone.utc)}, {"approved_by_name": "Lena Lead"},
     "Approval: approved by Lena Lead on 2026-12-26; which version was not recorded"),
])
def test_the_approval_line_says_who_which_version_and_what_is_not_known(values, facts, line):
    assert history.approval_sentence(_strategy(**values), facts) == line


def test_the_version_line_has_the_number_and_the_label():
    assert history.version_sentence(_strategy()) == "Version: 4 (v2.1) | Status: active"
    assert history.version_sentence(_strategy(version_label=" ", status=None)) == "Version: 4 | Status: "


# ── a generated strategy whose author has gone ───────────────────────────────


@pytest.mark.asyncio
async def test_a_strategy_with_no_author_left_still_gets_its_version_and_no_feed_row(monkeypatch):
    feed = AsyncMock()
    monkeypatch.setattr("app.services.activity.service.record", feed)
    strategy = StrategyRow(id=uuid.uuid4(), project_id=uuid.uuid4(), name="Checkout", status="draft")
    db = SimpleNamespace(added=[], flush=AsyncMock())
    db.add = db.added.append
    row = await history.record_strategy_version(db, strategy, None, vocab.CREATED, source="ai")
    assert db.added == [row] and (row.version, row.source, row.changed_by_id) == (1, "ai", None)
    feed.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_unknown_change_type_is_refused_before_anything_is_written():
    with pytest.raises(ValueError):
        await history.record_strategy_version(None, _strategy(), None, "signed")


# ── the backfill runner ──────────────────────────────────────────────────────


class _Factory:
    """Stands in for ``AsyncSessionLocal``: counts sessions, commits and how many were open at once."""

    def __init__(self):
        self.opened = self.commits = self.open_now = self.most_open = 0

    def __call__(self):
        factory = self

        class _Session:
            async def __aenter__(self):
                factory.opened += 1
                factory.open_now += 1
                factory.most_open = max(factory.most_open, factory.open_now)
                return self

            async def __aexit__(self, *_exc):
                factory.open_now -= 1

            async def commit(self):
                factory.commits += 1

        return _Session()


def _counter() -> float:
    from app.core.metrics import test_strategy_baselines_backfilled_total

    return test_strategy_baselines_backfilled_total._value.get()


async def _run(monkeypatch, batches: list[int], **arguments):
    """Run the backfill over strategies that the batches write ``batches`` of, then nothing."""
    asked: list[int] = []
    left = [sum(batches)]

    async def without_history(_db):
        return {"strategies": 1200, "without_history": left[0]}

    async def one_batch(_db, *, batch_size):
        asked.append(batch_size)
        wrote = batches.pop(0) if batches else 0
        wrote = min(wrote, batch_size)
        left[0] -= wrote
        return wrote

    monkeypatch.setattr(history, "strategies_without_history", without_history)
    monkeypatch.setattr(history, "backfill_strategy_baselines", one_batch)
    factory = _Factory()
    before = _counter()
    from app.worker.test_strategy_backfill_runner import run_baseline_backfill

    result = await run_baseline_backfill(factory, **arguments)
    return result, asked, factory, _counter() - before


@pytest.mark.asyncio
async def test_the_backfill_runs_batch_by_batch_and_counts_what_it_wrote(monkeypatch):
    result, asked, factory, counted = await _run(monkeypatch, [500, 500, 137])
    assert result == {"strategies": 1200, "without_history_before": 1137, "written": 1137, "batches": 3, "without_history": 0}
    assert asked == [500, 500, 500, 500], "a batch of 500 until one writes nothing"
    assert counted == 1137, "the counter is incremented by every batch, not just declared"
    assert factory.commits == 4, "each batch is committed before the next begins"
    assert factory.most_open == 1, "one connection at a time: the worker pool is 1 + 1"


@pytest.mark.asyncio
async def test_the_backfill_stops_at_max_strategies_and_asks_for_no_more_than_are_left(monkeypatch):
    result, asked, _factory, counted = await _run(monkeypatch, [500, 500, 500], max_strategies=700)
    assert asked == [500, 200]
    assert result["written"] == 700 and result["batches"] == 2 and result["without_history"] == 800
    assert counted == 700


@pytest.mark.asyncio
async def test_a_backfill_with_nothing_to_do_writes_and_counts_nothing(monkeypatch):
    result, asked, factory, counted = await _run(monkeypatch, [])
    assert result == {"strategies": 1200, "without_history_before": 0, "written": 0, "batches": 0, "without_history": 0}
    assert asked == [500] and counted == 0 and factory.most_open == 1


# ── the Celery task ──────────────────────────────────────────────────────────


def test_the_task_is_registered_on_the_default_queue_and_takes_no_required_argument():
    from app.worker.celery_app import celery_app
    from app.worker.tasks import backfill_test_strategy_baselines as task

    assert task.name == "app.worker.tasks.backfill_test_strategy_baselines"
    assert task.name in celery_app.tasks, "a worker that never registered the task drops the message"
    assert task.queue == "default" and task.max_retries == 0
    signature = inspect.signature(task.run)
    signature.bind()  # the route queues it with no arguments
    assert signature.parameters["max_strategies"].default == 50_000


def test_the_task_runs_the_backfill_with_its_limit_and_answers_the_report(monkeypatch):
    from app.worker import tasks

    seen = {}

    async def runner(factory, *, max_strategies):
        seen["factory"], seen["max_strategies"] = factory, max_strategies
        return {"written": 3, "batches": 1}

    from app.worker import test_strategy_backfill_runner

    monkeypatch.setattr(test_strategy_backfill_runner, "run_baseline_backfill", runner)
    assert tasks.backfill_test_strategy_baselines.run(max_strategies=40) == {"written": 3, "batches": 1}
    from app.db.postgres import AsyncSessionLocal

    assert seen == {"factory": AsyncSessionLocal, "max_strategies": 40}


# ── the administrator's trigger ──────────────────────────────────────────────


def _admin():
    return SimpleNamespace(id=uuid.uuid4(), role="ADMIN", username="root")


class _RequestSession:
    def __init__(self):
        self.added = []

    def add(self, row):
        self.added.append(row)


async def _counts(_db):
    return {"strategies": 12, "without_history": 9}


def test_the_trigger_is_a_dry_run_unless_asked_otherwise():
    from app.routers.admin_maintenance import trigger_test_strategy_baseline_backfill as handler

    assert inspect.signature(handler).parameters["dry_run"].default is True


@pytest.mark.asyncio
async def test_a_dry_run_counts_and_queues_nothing(monkeypatch):
    from app.routers.admin_maintenance import trigger_test_strategy_baseline_backfill as handler

    monkeypatch.setattr(history, "strategies_without_history", _counts)
    session = _RequestSession()
    with patch("app.worker.tasks.backfill_test_strategy_baselines") as task:
        answer = await handler(dry_run=True, db=session, current_user=_admin())
    assert answer == {"queued": False, "dry_run": True, "strategies": 12, "without_history": 9}
    task.apply_async.assert_not_called()
    assert session.added == [], "nothing was started: no audit row"


@pytest.mark.asyncio
async def test_the_real_run_queues_the_task_and_records_who_started_it(monkeypatch):
    from app.routers import admin_maintenance as routes

    monkeypatch.setattr(history, "strategies_without_history", _counts)
    admin, session = _admin(), _RequestSession()
    with patch("app.worker.tasks.backfill_test_strategy_baselines") as task:
        task.apply_async = MagicMock(return_value=SimpleNamespace(id="celery-task-7"))
        answer = await routes.trigger_test_strategy_baseline_backfill(dry_run=False, db=session, current_user=admin)
    task.apply_async.assert_called_once_with()
    assert answer == {
        "queued": True, "dry_run": False, "task_id": "celery-task-7", "task_name": "backfill_test_strategy_baselines",
        "actor_user_id": str(admin.id), "strategies": 12, "without_history": 9,
    }
    (row,) = session.added
    assert row.action == routes.MAINTENANCE_TRIGGER_AUDIT_KEY
    assert row.actor_user_id == admin.id
    assert row.after_value == {
        "task_name": "backfill_test_strategy_baselines", "task_id": "celery-task-7", "without_history": 9,
    }


@pytest.mark.asyncio
async def test_a_queue_that_is_down_is_503_in_words_and_leaves_no_audit_row(monkeypatch):
    from app.routers.admin_maintenance import trigger_test_strategy_baseline_backfill as handler

    monkeypatch.setattr(history, "strategies_without_history", _counts)
    session = _RequestSession()
    with patch("app.worker.tasks.backfill_test_strategy_baselines") as task:
        task.apply_async = MagicMock(side_effect=Exception("broker down"))
        with pytest.raises(HTTPException) as refused:
            await handler(dry_run=False, db=session, current_user=_admin())
    assert refused.value.status_code == 503
    assert "broker down" not in refused.value.detail and "task queue is unavailable" in refused.value.detail
    assert session.added == []
