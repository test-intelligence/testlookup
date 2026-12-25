"""A JSON results batch that cannot be stored fails once, visibly, and is not kept in the queue.

The run, its results and the project's activity feed are real rows, written by the real ingestion code.
Replaced: the object store, the upload status store, and in single tests the call that is meant to fail.
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.exc import DataError

from app.models.postgres import ProjectActivityEvent
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.worker import tasks
from tests.worker_session_fakes import WholeWorkerDb
from tests.worker_task_fakes import LockRedis

TASK, KEY = "upload-7", "queued/batch.json"


@pytest.fixture
def batch(monkeypatch):
    db = WholeWorkerDb(monkeypatch)
    box = SimpleNamespace(db=db, project=db.project("shop"), run=str(uuid.uuid4()), objects={}, status={},
                          delete_error=None, status_error=None, redis=LockRedis())
    box.status[TASK] = {"state": "pending", "project_id": str(box.project)}   # what the upload route wrote

    class Storage:
        async def get_object_content(self, key: str) -> bytes:
            return box.objects[key]

        async def delete_object(self, key: str) -> None:
            if box.delete_error:
                raise box.delete_error
            del box.objects[key]

    async def set_status(task_id: str, **fields: Any) -> bool:
        if box.status_error and fields["state"] == "failed":
            raise box.status_error
        box.status[task_id] = fields
        return True

    async def get_status(task_id: str) -> dict[str, Any] | None:
        return box.status.get(task_id)

    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: box.redis)
    monkeypatch.setattr("app.db.storage.get_storage_provider", Storage)
    monkeypatch.setattr("app.services.upload_status.set_status", set_status)
    monkeypatch.setattr("app.services.upload_status.get_status", get_status)
    monkeypatch.setattr(tasks.reindex_search, "apply_async", lambda **_options: None)
    yield box
    db.close()


def _good(batch: SimpleNamespace, **extra: Any) -> dict[str, Any]:
    return {"project_id": str(batch.project), "build_number": "b-1", "run_ai": False, **extra, "results": [
        {"test_name": "checkout", "status": "PASSED"}, {"test_name": "refund", "status": "FAILED"}]}


def _ingest(batch: SimpleNamespace, content: Any) -> Any:
    batch.objects[KEY] = content if isinstance(content, bytes) else json.dumps(content).encode()
    return tasks.ingest_uploaded_results.apply(
        task_id=TASK, kwargs={"run_id": batch.run, "payload_storage_key": KEY})


def _feed(batch: SimpleNamespace) -> list[tuple[uuid.UUID, str, str]]:
    return [(row.project_id, row.event_type, row.context["error"]) for row in batch.db.all(ProjectActivityEvent)
            if row.event_type == "run.ingest_failed"]


# ── refused for good ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(("content", "reason"), [
    (b"null", "payload is missing"),
    (b"{}", "payload is missing"),
    (b'[{"test_name": "checkout"}]', "not a JSON object"),
    (b'{"project_id": "%s"}', "build_number"),
], ids=["null", "empty", "a list", "no build number"])
def test_a_batch_without_usable_content_is_refused_once_with_its_reason(batch, content, reason):
    outcome = _ingest(batch, content.replace(b"%s", str(batch.project).encode()))
    assert outcome.successful(), "a retry could not change it"
    status = batch.status[TASK]
    assert (status["state"], status["error"]["code"]) == ("failed", "invalid_batch")
    assert reason in status["error"]["message"]
    assert _feed(batch) == [(batch.project, "run.ingest_failed", "invalid_batch")]
    assert batch.objects == {} and batch.db.all(RunRow) == []


def test_a_batch_whose_every_result_is_refused_is_not_a_success_with_zero_tests(batch, monkeypatch):
    async def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise DataError("INSERT", {}, Exception("value out of range"))

    monkeypatch.setattr("app.services.ingestion_pipeline._upsert_test_case", refuse)
    assert _ingest(batch, _good(batch)).successful()
    status = batch.status[TASK]
    assert (status["state"], status["error"]["code"]) == ("failed", "ingest_error")
    assert "result" not in status and batch.db.all(CaseRow) == []
    assert _feed(batch) == [(batch.project, "run.ingest_failed", "ingest_error")]
    assert batch.objects == {}


def test_a_refusal_outside_the_queue_still_reaches_the_project(batch):
    """A direct call has no task id, so there is no status to poll: the activity feed is the only trace."""
    before = dict(batch.status)
    tasks.ingest_uploaded_results.run(batch.run, payload={"project_id": str(batch.project), "results": []})
    assert _feed(batch) == [(batch.project, "run.ingest_failed", "invalid_batch")]
    assert batch.status == before


# ── trouble around a batch that was stored ───────────────────────────────────


def test_a_stored_batch_stays_stored_when_the_clean_up_after_it_fails(batch, monkeypatch):
    def no_broker(**_options: Any) -> None:
        raise ConnectionError("broker went away")

    monkeypatch.setattr(tasks.reindex_search, "apply_async", no_broker)
    batch.delete_error = ConnectionError("object store went away")
    assert _ingest(batch, _good(batch)).successful()
    status = batch.status[TASK]
    assert status["state"] == "succeeded"
    assert (status["result"]["total"], status["result"]["passed"], status["result"]["failed"]) == (2, 1, 1)
    assert sorted(case.test_name for case in batch.db.all(CaseRow)) == ["checkout", "refund"]
    assert _feed(batch) == []


@pytest.mark.parametrize("trouble", ["refused", "outage"])
def test_a_status_store_that_is_down_changes_neither_kind_of_failure(batch, monkeypatch, trouble):
    """A refusal is still not retried, and an outage still ends as the outage it was."""
    attempts = []

    async def outage(*_args: Any, **_kwargs: Any) -> None:
        attempts.append(1)
        raise TimeoutError("postgres is starting")

    batch.status_error = ConnectionError("redis went away")
    if trouble == "outage":
        monkeypatch.setattr("app.services.ingestion_pipeline.create_run_from_payload", outage)
    outcome = _ingest(batch, _good(batch) if trouble == "outage" else b"null")
    if trouble == "refused":
        assert outcome.successful()
    else:
        assert isinstance(outcome.result, TimeoutError) and len(attempts) == 4
