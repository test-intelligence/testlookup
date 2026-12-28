"""TM-7: the parts of requirement records, the matrix and the tracker look-up that need no database.

The routes and their statements run in ``test_requirement_{records,matrix,lookup}_unit.py`` (in memory) and in
``tests/integration/test_requirements_postgres.py`` and ``test_requirement_lookup_postgres.py``. This file pins which
keys name an issue of the project's tracker, what a result state means, the order of the keys, the backfill's runner,
the tasks, the administrator route, and that the messages the look-up queues are ones its task takes.
"""
from __future__ import annotations

import inspect
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.services import requirement_lookup_service as lookup
from app.services import requirement_matrix_service as matrices
from app.services import requirement_service as requirements
from app.services import requirement_vocab as vocab
from app.services.url_safety import IntegrationScope


# ── which key names an issue ─────────────────────────────────────────────────


def _target(tracker: str, place: str) -> lookup.Target:
    return lookup.Target(tracker=tracker, scope=IntegrationScope(tracker), api="https://x.invalid/", params={}, place=place)


@pytest.mark.parametrize("tracker, place, key, issue", [
    ("jira", "PAY", "PAY-12", "PAY-12"),
    ("jira", "PAY", "SHOP-12", None),            # another Jira project: not this project's to read
    ("jira", "PAY", "PAYMENT-12", None),
    ("jira", "PAY", "REQ-PAY-07", None),
    ("jira", "PAY", "#12", None),
    ("github", "acme/shop", "#12", "12"),
    ("github", "acme/shop", "GH-12", "12"),
    ("github", "acme/shop", "ACME/SHOP#12", "12"),
    ("github", "acme/shop", "ACME/OTHER#12", None),
    ("github", "acme/shop", "PAY-12", None),
    ("github", "acme/shop", "#0", None),
    ("github", "acme/shop", "#12/../../user", None),
    ("gitlab", "acme/web/shop", "GL-7", "7"),
    ("gitlab", "acme/web/shop", "ACME/WEB/SHOP#7", "7"),
    ("gitlab", "acme/web/shop", "ACME/SHOP#7", None),
])
def test_only_a_key_of_the_projects_own_tracker_is_looked_up(tracker, place, key, issue):
    assert lookup.issue_of(_target(tracker, place), key) == issue


def test_the_credential_is_not_in_the_targets_text():
    target = lookup.Target(
        tracker="github", scope=IntegrationScope.GITHUB, api="https://api.github.com/", params={}, place="a/b",
        headers={"Authorization": "Bearer s3cr3t"}, jira={"api_token": "s3cr3t"},
    )
    assert "s3cr3t" not in repr(target)


# ── what the results mean ────────────────────────────────────────────────────


def _row(**numbers):
    return SimpleNamespace(**{
        "covering": 1, "failed": 0, "blocked": 0, "passed": 0, "verified_by_result": False, **numbers})


@pytest.mark.parametrize("row, state", [
    (None, "not_covered"),
    (_row(covering=0), "not_covered"),
    (_row(), "not_run"),
    (_row(passed=1), "partly_verified"),
    (_row(passed=1, verified_by_result=True), "verified"),
    (_row(passed=1, verified_by_result=True, blocked=1), "blocked"),
    (_row(passed=1, verified_by_result=True, blocked=1, failed=1), "failed"),
])
def test_one_failed_case_speaks_louder_than_a_passed_one(row, state):
    assert matrices.result_state(row) == state and state in vocab.RESULT_STATES


def test_keys_are_listed_the_way_people_count():
    keys = ["REQ-10", "REQ-2", "#3", "REQ-2A", "7", "REQ"]
    assert sorted(keys, key=matrices._natural) == ["7", "#3", "REQ", "REQ-2", "REQ-2A", "REQ-10"]


# ── the backfill runner ──────────────────────────────────────────────────────


class _Factory:
    """Stands in for ``AsyncSessionLocal``: counts commits and how many sessions were open at once."""

    def __init__(self):
        self.commits = self.open_now = self.most_open = 0

    def __call__(self):
        factory = self

        class _Session:
            async def __aenter__(self):
                factory.open_now += 1
                factory.most_open = max(factory.most_open, factory.open_now)
                return self

            async def __aexit__(self, *_exc):
                factory.open_now -= 1

            async def commit(self):
                factory.commits += 1

        return _Session()


def _counter() -> float:
    from app.core.metrics import requirement_links_backfilled_total

    return requirement_links_backfilled_total._value.get()


async def _run(monkeypatch, waiting: int, **arguments):
    from app.worker.requirement_backfill_runner import run_requirement_backfill

    asked: list[int] = []
    left = [waiting]

    async def links_without_record(_db):
        return {"links": 2000, "without_record": left[0]}

    async def backfill_batch(_db, *, batch_size):
        asked.append(batch_size)
        done = min(left[0], batch_size)
        left[0] -= done
        return {"links": done, "requirements": done // 2}

    monkeypatch.setattr(requirements, "links_without_record", links_without_record)
    monkeypatch.setattr(requirements, "backfill_batch", backfill_batch)
    factory, before = _Factory(), _counter()
    result = await run_requirement_backfill(factory, **arguments)
    return result, asked, factory, _counter() - before


@pytest.mark.asyncio
async def test_the_backfill_runs_batch_by_batch_and_counts_what_it_linked(monkeypatch):
    result, asked, factory, counted = await _run(monkeypatch, 1137)
    assert result == {"links": 2000, "without_record_before": 1137, "linked": 1137, "requirements_created": 568,
                      "batches": 3, "without_record": 0}
    assert asked == [500, 500, 500, 500], "a batch of 500 until one links nothing"
    assert counted == 1137 and factory.most_open == 1, "one connection at a time: the worker pool is 1 + 1"


@pytest.mark.asyncio
async def test_the_backfill_stops_at_max_links(monkeypatch):
    result, asked, _factory, counted = await _run(monkeypatch, 1500, max_links=700)
    assert asked == [500, 200] and (result["linked"], result["without_record"], counted) == (700, 800, 700)


# ── the tasks ────────────────────────────────────────────────────────────────


def test_the_tasks_are_registered_and_take_the_messages_that_are_queued(monkeypatch):
    from app.worker import tasks
    from app.worker.celery_app import celery_app

    for task in (tasks.backfill_requirements, tasks.look_up_requirements):
        assert task.name in celery_app.tasks and task.queue == "default" and task.max_retries == 0
        inspect.signature(task.run).bind()                  # the schedule and the administrator send no argument
    sent = {}
    project = uuid.uuid4()
    monkeypatch.setattr(tasks.look_up_requirements, "apply_async", lambda **message: sent.update(message) or SimpleNamespace(id="t-1"))
    assert lookup.queue_lookup(project) is True
    inspect.signature(tasks.look_up_requirements.run).bind(**sent["kwargs"])
    assert sent["kwargs"] == {"project_id": str(project)}


def test_a_queue_that_is_down_is_told_and_not_raised(monkeypatch):
    from app.worker import tasks

    monkeypatch.setattr(tasks.look_up_requirements, "apply_async", MagicMock(side_effect=ConnectionError("redis")))
    assert lookup.queue_lookup(uuid.uuid4()) is False


def test_the_look_up_is_scheduled_hourly_and_ends_well_before_its_lock_does():
    from app.worker.celery_app import celery_app
    from app.worker.tasks import look_up_requirements

    (entry,) = [one for one in celery_app.conf.beat_schedule.values() if one["task"] == look_up_requirements.name]
    assert entry["schedule"].minute == {25} and len(entry["schedule"].hour) == 24
    assert vocab.LOOKUP_MAX_SECONDS < look_up_requirements.time_limit <= vocab.LOOKUP_LOCK_TTL_SECONDS


def test_a_look_up_that_is_running_or_a_missing_redis_asks_nothing(monkeypatch):
    import asyncio

    from app.worker import requirement_lookup_runner, tasks

    async def must_not_run(*_args, **_kwargs):
        raise AssertionError("asked the tracker without the lock")

    monkeypatch.setattr(requirement_lookup_runner, "run_project_lookup", must_not_run)
    for state, reason in (("held", "already_running"), ("unavailable", "lock_unavailable")):
        async def claim(_key, *, _state=state, **_kwargs):
            return _state

        monkeypatch.setattr(tasks, "_claim_sweep_lock", claim)
        found = asyncio.run(tasks._look_up_project(uuid.uuid4(), owner="me", everything=True, max_seconds=1))
        assert found == {"skipped": reason}


def test_the_task_looks_up_the_project_it_is_given_or_all_of_them(monkeypatch):
    from app.worker import tasks

    done = []

    async def one(project_id, **how):
        done.append((project_id, how["everything"]))
        return {"looked_up": 3}

    async def every(*, owner):
        done.append(owner)
        return {"projects": 2}

    monkeypatch.setattr(tasks, "_look_up_project", one)
    monkeypatch.setattr(tasks, "_look_up_all_projects", every)
    project = uuid.uuid4()
    # A lead who asks wants the keys that were asked today too; the hourly one does not.
    assert tasks.look_up_requirements.apply(kwargs={"project_id": str(project)}, throw=True).get() == {"looked_up": 3}
    assert tasks.look_up_requirements.apply(task_id="beat-1", throw=True).get() == {"projects": 2}
    assert done == [(project, True), "beat-1"]                 # its lock is held in the task's own name


def test_the_backfill_task_passes_its_limit_on(monkeypatch):
    from app.db import postgres as app_postgres
    from app.worker import requirement_backfill_runner, tasks

    asked = []

    async def backfill(session_factory, *, max_links):
        asked.append((session_factory, max_links))
        return {"linked": 7}

    monkeypatch.setattr(requirement_backfill_runner, "run_requirement_backfill", backfill)
    assert tasks.backfill_requirements.apply(kwargs={"max_links": 700}, throw=True).get() == {"linked": 7}
    tasks.backfill_requirements.apply(throw=True).get()
    assert asked == [(app_postgres.AsyncSessionLocal, 700), (app_postgres.AsyncSessionLocal, 200_000)]


# ── the administrator's trigger ──────────────────────────────────────────────


class _RequestSession:
    def __init__(self):
        self.added = []

    def add(self, row):
        self.added.append(row)


async def _counts(_db):
    return {"links": 12, "without_record": 9}


@pytest.mark.asyncio
async def test_the_trigger_counts_first_and_queues_only_when_asked(monkeypatch):
    from app.routers import admin_maintenance as routes

    handler = routes.trigger_requirement_backfill
    assert inspect.signature(handler).parameters["dry_run"].default is True
    monkeypatch.setattr(requirements, "links_without_record", _counts)
    admin, session = SimpleNamespace(id=uuid.uuid4(), role="ADMIN", username="root"), _RequestSession()
    with patch("app.worker.tasks.backfill_requirements") as task:
        assert await handler(dry_run=True, db=session, current_user=admin) == {
            "queued": False, "dry_run": True, "links": 12, "without_record": 9}
        task.apply_async.assert_not_called()
        assert session.added == [], "nothing was started: no audit row"

        task.apply_async = MagicMock(return_value=SimpleNamespace(id="celery-task-7"))
        answer = await handler(dry_run=False, db=session, current_user=admin)
        task.apply_async.assert_called_once_with()
        assert (answer["queued"], answer["task_id"], answer["without_record"]) == (True, "celery-task-7", 9)
        (row,) = session.added
        assert row.after_value["task_name"] == "backfill_requirements" and row.actor_user_id == admin.id

        task.apply_async = MagicMock(side_effect=ConnectionError("redis is down"))
        with pytest.raises(HTTPException) as refused:
            await handler(dry_run=False, db=session, current_user=admin)
    assert refused.value.status_code == 503 and "task queue is unavailable" in refused.value.detail
    assert len(session.added) == 1
