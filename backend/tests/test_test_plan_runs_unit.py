"""TM-5 X1 to X3, TM-9 B1: the parts of test plan runs that need no database.

The behaviour of the runs themselves is tested on real PostgreSQL
(``integration/test_test_plan_runs_postgres.py`` and
``integration/test_test_plan_run_import_postgres.py``).
"""
from __future__ import annotations

import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.models import schemas
from app.services import test_plan_run_vocab as vocab
from app.services.data_backfill_service import added_up


# ── the result that follows from the steps ───────────────────────────────────


@pytest.mark.parametrize("steps, result", [
    ([], None),
    (["passed", "passed"], "passed"),
    (["passed", "failed", "blocked"], "failed"),
    (["blocked", "passed", "skipped"], "blocked"),
    (["skipped", "passed"], "passed"),
    (["skipped"], "skipped"),
])
def test_the_result_follows_from_the_steps(steps, result):
    assert vocab.status_from_steps(steps) == result


# ── what a request may say ───────────────────────────────────────────────────


def test_text_is_trimmed_and_blank_text_is_none():
    run = schemas.TestPlanRunCreate(name="  Regression  ", build="   ")
    assert (run.name, run.build) == ("Regression", None)
    result = schemas.TestPlanRunResultCreate(
        notes=" \n ", steps=[{"step_number": 1, "status": "failed", "note": "  No receipt "}])
    assert (result.status, result.notes, result.steps[0].note) == (None, None, "No receipt")


@pytest.mark.parametrize("model, body", [
    (schemas.TestPlanRunCreate, {"name": "x" * 201}),
    (schemas.TestPlanRunCreate, {"build": "x" * 201}),
    (schemas.TestPlanRunUpdate, {"name": "  "}),
    (schemas.TestPlanRunUpdate, {"name": None}),
    (schemas.TestPlanRunReopen, {"reason": " a "}),
    (schemas.TestPlanRunResultCreate, {"status": "not_run"}),
    (schemas.TestPlanRunResultCreate, {"status": "PASSED"}),
    (schemas.TestPlanRunResultCreate, {"status": "passed", "duration_minutes": -1}),
    (schemas.TestPlanRunResultCreate, {"steps": [{"step_number": 0, "status": "passed"}]}),
    (schemas.TestPlanRunResultCreate, {"steps": [{"step_number": 1, "status": "not_run"}]}),
])
def test_what_a_request_may_not_say(model, body):
    with pytest.raises(ValidationError):
        model(**body)


def test_an_update_tells_a_cleared_field_from_one_left_out():
    assert schemas.TestPlanRunUpdate(build=None).model_fields_set == {"build"}
    assert schemas.TestPlanRunUpdate().model_fields_set == set()


# ── the backfill's report ────────────────────────────────────────────────────


def test_a_report_adds_up_counts_and_keeps_a_sample_of_each_list():
    report = {"plans": 2, "failed_plans": [{"plan_id": "a"}]}
    total = added_up(report, {"plans": 1, "results": 4, "failed_plans": [{"plan_id": "b"}]})
    assert total == {"plans": 3, "results": 4, "failed_plans": [{"plan_id": "a"}, {"plan_id": "b"}]}
    assert report == {"plans": 2, "failed_plans": [{"plan_id": "a"}]}, "the stored report is replaced, not edited"
    many = added_up({"names": []}, {"names": list(range(500))})
    assert len(many["names"]) == 200


# ── the tasks ────────────────────────────────────────────────────────────────


@pytest.fixture
def sent(monkeypatch):
    """What reaches the broker: ``apply_async`` itself is real, so a call the task cannot take raises here."""
    from app.worker.celery_app import celery_app

    calls: list[SimpleNamespace] = []

    def _send(name, args=None, kwargs=None, **options):
        calls.append(SimpleNamespace(name=name, args=args, kwargs=kwargs, queue=options.get("queue")))
        return SimpleNamespace(id="task-1")

    monkeypatch.setattr(celery_app, "send_task", _send)
    return calls


@pytest.mark.parametrize("finished, queued", [(True, 0), (False, 1)])
def test_the_import_queues_itself_again_until_it_is_done(monkeypatch, sent, finished, queued):
    from app.worker import tasks, test_plan_run_runner as runner

    run = AsyncMock(return_value={"finished": finished})
    monkeypatch.setattr(runner, "run_import_backfill", run)
    assert tasks.backfill_test_plan_runs.run(seconds=30) == {"finished": finished}
    assert run.await_args.kwargs == {"seconds": 30}
    assert [(c.name, c.kwargs) for c in sent] == [(tasks.backfill_test_plan_runs.name, {"seconds": 30})] * queued


def test_the_task_stops_before_the_worker_would_kill_it():
    from app.worker.tasks import backfill_test_plan_runs as task

    seconds = inspect.signature(task.run).parameters["seconds"].default
    assert seconds + 120 <= task.time_limit


def test_the_nightly_check_is_on_the_schedule_and_can_be_sent(sent):
    from app.worker.celery_app import celery_app
    from app.worker.tasks import check_test_management_data

    entry = celery_app.conf.beat_schedule["nightly-test-management-data-check"]
    assert entry["task"] == check_test_management_data.name
    check_test_management_data.apply_async(kwargs=entry.get("kwargs") or {})
    assert [c.name for c in sent] == [entry["task"]]


# ── the administrator's button ───────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("dry_run", [True, False])
async def test_the_admin_route_counts_first_and_queues_only_when_told_to(monkeypatch, sent, dry_run):
    from app.routers import admin_maintenance as admin
    from app.services import test_plan_run_import_service as imports

    counts = {"plans_to_import": 3, "audited_results": 41}
    monkeypatch.setattr(imports, "pending_import", AsyncMock(return_value=counts))
    record = AsyncMock()
    monkeypatch.setattr(admin, "_record_trigger", record)
    answer = await admin.trigger_test_plan_run_backfill(
        dry_run=dry_run, db=AsyncMock(), current_user=SimpleNamespace(id="admin"))
    assert {k: answer[k] for k in counts} == counts
    assert (answer["dry_run"], answer["queued"]) == (dry_run, not dry_run)
    assert len(sent) == record.await_count == (0 if dry_run else 1)


@pytest.mark.asyncio
async def test_a_queue_that_is_down_is_a_503_in_words_and_leaves_no_audit_row(monkeypatch):
    from app.routers import admin_maintenance as admin
    from app.services import test_plan_run_import_service as imports
    from app.worker.celery_app import celery_app

    def _down(*_args, **_kwargs):
        raise ConnectionError("redis://secret-host refused")

    monkeypatch.setattr(celery_app, "send_task", _down)
    monkeypatch.setattr(imports, "pending_import", AsyncMock(return_value={"plans_to_import": 1, "audited_results": 1}))
    record = AsyncMock()
    monkeypatch.setattr(admin, "_record_trigger", record)
    with pytest.raises(HTTPException) as refused:
        await admin.trigger_test_plan_run_backfill(dry_run=False, db=AsyncMock(), current_user=SimpleNamespace(id="admin"))
    assert refused.value.status_code == 503 and "secret-host" not in refused.value.detail
    record.assert_not_awaited()


def test_the_button_counts_unless_told_otherwise():
    from app.routers.admin_maintenance import trigger_test_plan_run_backfill as handler

    assert inspect.signature(handler).parameters["dry_run"].default is True


# ── the words of the timeline ────────────────────────────────────────────────


def test_a_result_of_a_run_names_the_run_in_the_timeline():
    from app.core.test_library_vocab import timeline_title

    facts = {"plan_name": "Checkout", "status": "FAILED", "version": 3}
    assert timeline_title("plan_execution", **facts) == "Executed in plan Checkout · FAILED (v3)"
    assert timeline_title("plan_execution", **facts, run_name="Run 2") == "Executed in plan Checkout, Run 2 · FAILED (v3)"
