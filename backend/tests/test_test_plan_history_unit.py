"""TM-3 V1 / V4 and TM-9 B2: the parts of plan history that need no database.

The request paths (one version per change, pinning, the stale 409, restore, the row lock, the backfill on a
real pool) are driven on PostgreSQL in ``tests/integration/test_test_plan_history_postgres.py``. This file
pins what that file cannot see cheaply:

  * ``diff_items``: what a version says changed between two item lists, and that it says nothing when
    nothing did (a version is written only when something differs);
  * the comparison of two field values (an empty tag list is no tags; an instant is an instant);
  * ``refuse_stale``: the 409 and its detail;
  * the backfill runner (``worker/test_plan_backfill_runner``): one committed batch at a time, the counter incremented by what each batch wrote
    (a declared metric that is never incremented publishes 0 forever), the stop at ``max_plans``;
  * the Celery task: its registered name and queue, and that it can be queued with no arguments;
  * the administrator's trigger: a dry run by default (nothing queued, no audit row), the queued answer with
    its audit row, and 503 in words when the queue is down.
"""
from __future__ import annotations

import inspect
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.services import test_plan_history_service as history
from app.services import test_plan_history_vocab as vocab

A, B, C, D = (str(uuid.UUID(int=n)) for n in range(1, 5))


def _item(case_id: str, *, pinned=1, place=0, priority=None) -> dict:
    return {"test_case_id": case_id, "pinned_case_version": pinned, "order_index": place, "priority_override": priority}


# ── diff_items ───────────────────────────────────────────────────────────────


def test_two_equal_item_lists_differ_in_nothing():
    items = [_item(A), _item(B, pinned=None, place=1)]
    assert history.diff_items(items, [dict(entry) for entry in items]) is None
    assert history.diff_items([], []) is None
    assert history.diff_items(None, None) is None  # type: ignore[arg-type]


def test_added_and_removed_cases_carry_the_pin_they_had():
    before = [_item(A, pinned=2), _item(B, pinned=None, place=1)]
    after = [_item(A, pinned=2), _item(C, pinned=5, place=1)]
    assert history.diff_items(before, after) == {
        "added": {"count": 1, "items": [{"test_case_id": C, "pinned_case_version": 5}]},
        "removed": {"count": 1, "items": [{"test_case_id": B, "pinned_case_version": None}]},
    }


def test_a_moved_pin_names_the_version_before_and_after():
    before = [_item(A, pinned=1), _item(B, pinned=None, place=1), _item(C, pinned=3, place=2)]
    after = [_item(A, pinned=4), _item(B, pinned=2, place=1), _item(C, pinned=3, place=2)]
    assert history.diff_items(before, after) == {
        "repinned": {"count": 2, "items": [
            {"test_case_id": A, "from_version": 1, "to_version": 4},
            {"test_case_id": B, "from_version": None, "to_version": 2},
        ]},
    }


def test_a_new_place_or_priority_is_counted_and_a_new_case_is_not():
    before = [_item(A, place=0), _item(B, place=1), _item(C, place=2)]
    after = [_item(A, place=1), _item(B, place=0), _item(C, place=2, priority="high"), _item(D, place=3)]
    changes = history.diff_items(before, after)
    assert changes is not None
    assert changes["reordered"] == 3, "A and B changed place, C its priority; D is new, not reordered"
    assert changes["added"]["count"] == 1 and "removed" not in changes and "repinned" not in changes


def test_a_long_list_keeps_the_exact_count_and_names_the_first_two_hundred():
    after = [_item(str(uuid.UUID(int=1000 + n)), place=n) for n in range(vocab.ITEM_CHANGE_LIST_MAX + 37)]
    changes = history.diff_items([], after)
    assert changes is not None
    assert changes["added"]["count"] == vocab.ITEM_CHANGE_LIST_MAX + 37
    assert len(changes["added"]["items"]) == vocab.ITEM_CHANGE_LIST_MAX == 200
    assert changes["added"]["items"][0]["test_case_id"] == after[0]["test_case_id"], "in the plan's order"


# ── comparing two values of a field ──────────────────────────────────────────


def test_no_tags_and_an_empty_list_are_the_same_and_order_matters():
    assert history._same("tags", None, [])
    assert history._same("tags", ["a", "b"], ["a", "b"])
    assert not history._same("tags", ["a", "b"], ["b", "a"])
    assert not history._same("tags", ["a"], None)


def test_a_date_is_compared_as_an_instant_whatever_its_offset():
    noon = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    same_instant = noon.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert history._same("planned_start_date", noon, same_instant)
    assert not history._same("planned_start_date", noon, noon + timedelta(seconds=1))
    assert not history._same("planned_start_date", noon, None)
    # A value with no offset is read as UTC, the zone the column answers in. Python calls a naive and an
    # aware datetime unequal, so comparing them as they are would report an unchanged date as changed.
    assert history._same("planned_start_date", noon, noon.replace(tzinfo=None))
    assert history._same("planned_start_date", noon.replace(tzinfo=None), noon)
    assert not history._same("planned_start_date", same_instant.replace(tzinfo=None), noon), "17:30 UTC is not noon"


def test_an_owner_is_the_same_as_a_uuid_or_as_its_text():
    owner = uuid.uuid4()
    assert history._same("assigned_to_id", owner, str(owner))
    assert not history._same("assigned_to_id", owner, uuid.uuid4())
    assert not history._same("assigned_to_id", owner, None)


def test_the_fields_of_a_version_are_the_versioned_ones_and_restore_leaves_progress_alone():
    plan = SimpleNamespace(**{field: f"value of {field}" for field in vocab.VERSIONED_FIELDS}, total_cases=9)
    assert history.plan_fields(plan) == {field: f"value of {field}" for field in vocab.VERSIONED_FIELDS}
    assert set(vocab.RESTORABLE_FIELDS) < set(vocab.VERSIONED_FIELDS)
    assert set(vocab.VERSIONED_FIELDS) - set(vocab.RESTORABLE_FIELDS) == {"status", "actual_start_date", "actual_end_date"}


# ── refuse_stale ─────────────────────────────────────────────────────────────


def test_no_expected_version_and_the_current_one_pass():
    plan = SimpleNamespace(version=4)
    history.refuse_stale(plan, None)
    history.refuse_stale(plan, 4)


@pytest.mark.parametrize("expected", [3, 5])
def test_any_other_expected_version_is_409_with_both_numbers(expected):
    with pytest.raises(HTTPException) as refused:
        history.refuse_stale(SimpleNamespace(version=4), expected)
    assert refused.value.status_code == 409
    assert refused.value.detail == {
        "current_version": 4, "expected_version": expected,
        "message": "Test plan changed; refresh before saving edits",
    }


@pytest.mark.parametrize("stored", [None, 0, True, "3"])
def test_a_plan_with_no_usable_version_reads_as_version_one(stored):
    history.refuse_stale(SimpleNamespace(version=stored), 1)
    with pytest.raises(HTTPException):
        history.refuse_stale(SimpleNamespace(version=stored), 2)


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
    from app.core.metrics import test_plan_baselines_backfilled_total

    return test_plan_baselines_backfilled_total._value.get()


async def _run(monkeypatch, batches: list[int], **arguments):
    """Run the backfill over plans that the batches write ``batches`` of, then nothing."""
    asked: list[int] = []
    left = [sum(batches)]

    async def without_history(_db):
        return {"plans": 1200, "without_history": left[0]}

    async def one_batch(_db, *, batch_size):
        asked.append(batch_size)
        wrote = batches.pop(0) if batches else 0
        wrote = min(wrote, batch_size)
        left[0] -= wrote
        return wrote

    monkeypatch.setattr(history, "plans_without_history", without_history)
    monkeypatch.setattr(history, "backfill_plan_baselines", one_batch)
    factory = _Factory()
    before = _counter()
    from app.worker.test_plan_backfill_runner import run_baseline_backfill

    result = await run_baseline_backfill(factory, **arguments)
    return result, asked, factory, _counter() - before


@pytest.mark.asyncio
async def test_the_backfill_runs_batch_by_batch_and_counts_what_it_wrote(monkeypatch):
    result, asked, factory, counted = await _run(monkeypatch, [500, 500, 137])
    assert result == {"plans": 1200, "without_history_before": 1137, "written": 1137, "batches": 3, "without_history": 0}
    assert asked == [500, 500, 500, 500], "a batch of 500 until one writes nothing"
    assert counted == 1137, "the counter is incremented by every batch, not just declared"
    assert factory.commits == 4, "each batch is committed before the next begins"
    assert factory.most_open == 1, "one connection at a time: the worker pool is 1 + 1"


@pytest.mark.asyncio
async def test_the_backfill_stops_at_max_plans_and_asks_for_no_more_than_are_left(monkeypatch):
    result, asked, _factory, counted = await _run(monkeypatch, [500, 500, 500], max_plans=700)
    assert asked == [500, 200]
    assert result["written"] == 700 and result["batches"] == 2 and result["without_history"] == 800
    assert counted == 700


@pytest.mark.asyncio
async def test_a_backfill_with_nothing_to_do_writes_and_counts_nothing(monkeypatch):
    result, asked, factory, counted = await _run(monkeypatch, [])
    assert result == {"plans": 1200, "without_history_before": 0, "written": 0, "batches": 0, "without_history": 0}
    assert asked == [500] and counted == 0 and factory.most_open == 1


# ── the Celery task ──────────────────────────────────────────────────────────


def test_the_task_is_registered_on_the_default_queue_and_takes_no_required_argument():
    from app.worker.celery_app import celery_app
    from app.worker.tasks import backfill_test_plan_baselines as task

    assert task.name == "app.worker.tasks.backfill_test_plan_baselines"
    assert task.name in celery_app.tasks, "a worker that never registered the task drops the message"
    assert task.queue == "default" and task.max_retries == 0
    signature = inspect.signature(task.run)
    signature.bind()  # the route queues it with no arguments
    assert signature.parameters["max_plans"].default == 50_000


def test_the_task_runs_the_backfill_with_its_limit_and_answers_the_report(monkeypatch):
    from app.worker import tasks

    seen = {}

    async def runner(factory, *, max_plans):
        seen["factory"], seen["max_plans"] = factory, max_plans
        return {"written": 3, "batches": 1}

    from app.worker import test_plan_backfill_runner

    monkeypatch.setattr(test_plan_backfill_runner, "run_baseline_backfill", runner)
    assert tasks.backfill_test_plan_baselines.run(max_plans=40) == {"written": 3, "batches": 1}
    from app.db.postgres import AsyncSessionLocal

    assert seen == {"factory": AsyncSessionLocal, "max_plans": 40}


# ── the administrator's trigger ──────────────────────────────────────────────


def _admin():
    return SimpleNamespace(id=uuid.uuid4(), role="ADMIN", username="root")


class _RequestSession:
    def __init__(self):
        self.added = []

    def add(self, row):
        self.added.append(row)


async def _counts(_db):
    return {"plans": 12, "without_history": 9}


def test_the_trigger_is_a_dry_run_unless_asked_otherwise():
    from app.routers.admin_maintenance import trigger_test_plan_baseline_backfill as handler

    assert inspect.signature(handler).parameters["dry_run"].default is True


@pytest.mark.asyncio
async def test_a_dry_run_counts_and_queues_nothing(monkeypatch):
    from app.routers.admin_maintenance import trigger_test_plan_baseline_backfill as handler

    monkeypatch.setattr(history, "plans_without_history", _counts)
    session = _RequestSession()
    with patch("app.worker.tasks.backfill_test_plan_baselines") as task:
        answer = await handler(dry_run=True, db=session, current_user=_admin())
    assert answer == {"queued": False, "dry_run": True, "plans": 12, "without_history": 9}
    task.apply_async.assert_not_called()
    assert session.added == [], "nothing was started: no audit row"


@pytest.mark.asyncio
async def test_the_real_run_queues_the_task_and_records_who_started_it(monkeypatch):
    from app.routers import admin_maintenance as routes

    monkeypatch.setattr(history, "plans_without_history", _counts)
    admin, session = _admin(), _RequestSession()
    with patch("app.worker.tasks.backfill_test_plan_baselines") as task:
        task.apply_async = MagicMock(return_value=SimpleNamespace(id="celery-task-7"))
        answer = await routes.trigger_test_plan_baseline_backfill(dry_run=False, db=session, current_user=admin)
    task.apply_async.assert_called_once_with()
    assert answer == {
        "queued": True, "dry_run": False, "task_id": "celery-task-7", "task_name": "backfill_test_plan_baselines",
        "actor_user_id": str(admin.id), "plans": 12, "without_history": 9,
    }
    (row,) = session.added
    assert row.action == routes.MAINTENANCE_TRIGGER_AUDIT_KEY
    assert row.actor_user_id == admin.id
    assert row.after_value == {
        "task_name": "backfill_test_plan_baselines", "task_id": "celery-task-7", "without_history": 9,
    }


@pytest.mark.asyncio
async def test_a_queue_that_is_down_is_503_in_words_and_leaves_no_audit_row(monkeypatch):
    from app.routers.admin_maintenance import trigger_test_plan_baseline_backfill as handler

    monkeypatch.setattr(history, "plans_without_history", _counts)
    session = _RequestSession()
    with patch("app.worker.tasks.backfill_test_plan_baselines") as task:
        task.apply_async = MagicMock(side_effect=Exception("broker down"))
        with pytest.raises(HTTPException) as refused:
            await handler(dry_run=False, db=session, current_user=_admin())
    assert refused.value.status_code == 503
    assert "broker down" not in refused.value.detail and "task queue is unavailable" in refused.value.detail
    assert session.added == []
