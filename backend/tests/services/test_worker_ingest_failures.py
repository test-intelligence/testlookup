"""Uploads, live sessions and tracked deliveries when their work fails.

Tasks run through ``.apply()``, so Celery's own retry machinery decides how
often the body runs and which exception ends it; nothing here fakes ``retry``.
"""
from __future__ import annotations

import base64
import io
import uuid
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.postgres import AppSetting, RunTombstone, TestRun
from app.worker import tasks
from tests.worker_task_fakes import TaskDb


@pytest.fixture
def db(monkeypatch):
    database = TaskDb(["projects", "app_settings", "test_runs", "test_cases", "run_tombstones"], monkeypatch)
    yield database
    database.close()


# ── the outbox fence around a tracked task ───────────────────────────────────


class Fence:
    """The durable outbox row's transitions, as ``DownstreamTrackedTask`` calls them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.claim, self.complete = True, True
        self.seen: list[tuple[str, str | None]] = []
        self.ids = {"downstream_outbox_id": str(uuid.uuid4()), "downstream_dispatch_token": str(uuid.uuid4())}
        for name in ("begin", "complete", "fail", "defer"):
            monkeypatch.setattr(f"app.services.run_downstream_outbox.{name}_downstream_execution", self._answer(name))

    def _answer(self, name: str) -> Any:
        async def answer(*, outbox_id: uuid.UUID, dispatch_token: uuid.UUID, **extra: Any) -> bool:
            assert (str(outbox_id), str(dispatch_token)) == tuple(self.ids.values())
            self.seen.append((name, extra.get("error_code") or extra.get("reason")))
            return {"begin": self.claim, "complete": self.complete}.get(name, True)

        return answer


NOTIFY = {"project_id": str(uuid.uuid4()), "run_id": str(uuid.uuid4()), "build_number": "b7", "pass_rate": 81.5,
          "total_tests": 10, "failed_tests": 2, "project_name": "Payments"}


@pytest.fixture
def notify(monkeypatch):
    box = SimpleNamespace(sent=[], error=None)

    async def dispatch(**kwargs: Any) -> None:
        box.sent.append(kwargs)
        if box.error:
            raise box.error

    monkeypatch.setattr("app.services.notification.manager.dispatch_run_notifications", dispatch)
    return box


def test_a_delivery_someone_else_already_claimed_does_no_work(notify, monkeypatch):
    fence = Fence(monkeypatch)
    fence.claim = False
    result = tasks.dispatch_run_notifications.apply(kwargs=NOTIFY, headers=fence.ids).get()
    assert result == {"duplicate": True, "downstream_outbox_id": fence.ids["downstream_outbox_id"]}
    assert notify.sent == [] and fence.seen == [("begin", None)]


def test_a_failed_tracked_delivery_is_handed_to_the_outbox_not_retried_by_celery(notify, monkeypatch):
    fence = Fence(monkeypatch)
    notify.error = ConnectionError("smtp down")
    result = tasks.dispatch_run_notifications.apply(kwargs=NOTIFY, headers=fence.ids).get()
    assert result == {"deferred": True, "downstream_outbox_id": fence.ids["downstream_outbox_id"]}
    assert len(notify.sent) == 1, "the relay owns the retry; Celery must not race it"
    assert fence.seen == [("begin", None), ("fail", "task_ConnectionError")]


def test_an_error_that_is_not_a_retry_is_recorded_on_the_outbox_row_too(monkeypatch):
    fence = Fence(monkeypatch)

    async def crash(*_a: Any, **_kw: Any) -> None:
        raise KeyError("run")

    monkeypatch.setattr("app.services.report_repost_service.execute_repost", crash)
    result = tasks.repost_pr_comment.apply(args=["run", "review"], headers=fence.ids).get()
    assert result["deferred"] is True
    assert fence.seen == [("begin", None), ("fail", "task_KeyError")]


def test_losing_the_fence_before_completion_is_an_error_not_a_success(notify, monkeypatch):
    fence = Fence(monkeypatch)
    fence.complete = False
    outcome = tasks.dispatch_run_notifications.apply(kwargs=NOTIFY, headers=fence.ids)
    assert outcome.failed() and "fence_lost" in str(outcome.result)


# ── run notifications and the run.completed webhook ──────────────────────────


@pytest.mark.parametrize("given", ["", "#"])
def test_a_missing_dashboard_link_becomes_an_absolute_link_to_the_run(given, notify, monkeypatch):
    from app.core.config import settings

    fence = Fence(monkeypatch)
    kwargs = {**NOTIFY, "dashboard_url": given, "broken_tests": 3}
    tasks.dispatch_run_notifications.apply(kwargs=kwargs, headers=fence.ids).get()
    [call] = notify.sent
    assert call["dashboard_url"] == f"{settings.public_base_url}/runs/{NOTIFY['run_id']}"
    assert call["dashboard_url"].startswith("http")
    assert call["delivery_scope"] == f"run-outbox:{fence.ids['downstream_outbox_id']}"
    assert (call["pass_rate"], call["failed_tests"], call["broken_tests"]) == (81.5, 2, 3)


def test_an_untracked_notification_is_retried_and_then_fails(notify):
    notify.error = ConnectionError("smtp down")
    outcome = tasks.dispatch_run_notifications.apply(kwargs={**NOTIFY, "dashboard_url": "https://x.test/r"})
    assert isinstance(outcome.result, ConnectionError)
    assert len(notify.sent) == 3 and {c["delivery_scope"] for c in notify.sent} == {None}
    assert {c["dashboard_url"] for c in notify.sent} == {"https://x.test/r"}


def test_the_completed_webhook_has_one_identity_per_run_and_needs_the_outbox(monkeypatch):
    calls: list[dict[str, Any]] = []

    async def emit(event: str, **kwargs: Any) -> dict[str, int]:
        calls.append({"event": event, **kwargs})
        return {"queued": 1}

    monkeypatch.setattr("app.services.webhook_service.emit_event", emit)
    args = {"project_id": "p1", "payload": {"run_id": "r1"}}
    fence = Fence(monkeypatch)
    assert tasks.dispatch_run_completed_webhook.apply(kwargs=args, headers=fence.ids).get() == {"queued": 1}
    assert calls[0]["event"] == "run.completed" and calls[0]["delivery_scope"] == "run-completed:p1:r1:v1"
    assert calls[0]["raise_on_persistence_error"] is True

    refused = tasks.dispatch_run_completed_webhook.apply(kwargs=args)
    assert "requires_outbox_identity" in str(refused.result) and len(calls) == 1


# ── uploaded files ───────────────────────────────────────────────────────────


@pytest.fixture
def upload(db, monkeypatch):
    """``ingest_uploaded_file`` with the real parsers; only the stores around it are replaced."""
    box = SimpleNamespace(states=[], activity=[], removed=[], create_error=None, attempts=0, stored=b"",
                          message="", delete_error=None)

    async def set_status(_task_id: str, *, state: str, error: dict | None = None, **_kw: Any) -> bool:
        box.states.append((state, (error or {}).get("code")))
        box.message = (error or {}).get("message")
        return True

    async def activity(event: str, **kwargs: Any) -> None:
        box.activity.append((event, kwargs["context"]["error"]))

    async def keep_no_copy(_project_id: str) -> bool:
        return True

    async def create(session: Any, **kwargs: Any) -> Any:
        box.attempts += 1
        session.add(AppSetting(key="half-written", value={}))
        await session.flush()
        if box.create_error:
            raise box.create_error
        box.run = SimpleNamespace(id=uuid.UUID(str(kwargs["run_id"])), ingestion_attempted_tests=None,
                                  ingestion_rejected_tests=0, ingestion_complete=None, ingestion_rejection_reasons=None)
        return box.run

    async def store(_session: Any, run: Any, results: list[dict]) -> int:
        box.results, run.ingestion_complete = results, True
        return len(results)

    async def nothing(*_a: Any, **_kw: Any) -> None:
        return None

    class Storage:
        async def get_object_content(self, _key: str) -> bytes:
            return box.stored

        async def delete_object(self, key: str) -> None:
            if box.delete_error:
                raise box.delete_error
            box.removed.append(key)

    monkeypatch.setattr("app.services.upload_status.set_status", set_status)
    monkeypatch.setattr(tasks, "_record_worker_activity", activity)
    monkeypatch.setattr(tasks, "_project_discards_raw_uploads", keep_no_copy)
    monkeypatch.setattr("app.services.ingestion_pipeline.create_run_from_payload", create)
    monkeypatch.setattr("app.services.ingestion_pipeline.ingest_test_results", store)
    monkeypatch.setattr("app.services.ingestion_pipeline.finalize_run", nothing)
    monkeypatch.setattr("app.services.cache_service.bump_analytics_epoch", nothing)
    monkeypatch.setattr("app.db.storage.get_storage_provider", Storage)
    monkeypatch.setattr(tasks.reindex_search, "apply_async", lambda **_kw: None)
    return box


def _upload(name: str = "report.xml", fmt: str = "junit", **extra: Any) -> Any:
    return tasks.ingest_uploaded_file.apply(kwargs={
        "run_id": str(uuid.uuid4()), "file_name": name, "file_format": fmt, "project_id": str(uuid.uuid4()),
        "build_number": "b1", **extra,
    })


def _zip(entries: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in entries.items():
            archive.writestr(name, text)
    return buffer.getvalue()


JUNIT = '<testsuite name="s"><testcase classname="c" name="{name}" time="0.1"/></testsuite>'


@pytest.mark.parametrize("name, fmt, content, code", [
    ("a-result.json", "allure", "{broken", "parse_error"),
    ("report.xml", "junit", '<testsuite name="empty"/>', "empty_report"),
    # A cut-off file has no results either, and "no tests found, check the format" sends the person the wrong way.
    ("report.xml", "junit", '<testsuite name="s"><testcase name="a"/><testcase', "parse_error"),
    ("results.trx", "trx", "<TestRun><Results>", "parse_error"),
    ("results.json", "playwright", '{"config": {}, "suites": [{"title": "s", "specs"', "parse_error"),
    ("results.json", "playwright", '{"config": {}, "suites": []}', "empty_report"),
    ("results.json", "allure", '["not a result"]', "empty_report"),
])
def test_a_report_the_person_must_fix_fails_once_with_its_reason(name, fmt, content, code, upload, db):
    assert _upload(name, fmt, file_content=content).successful(), "a bad file is not retried"
    assert upload.states == [("parsing", None), ("failed", code)]
    assert upload.activity == [("run.ingest_failed", code)]
    assert upload.attempts == 0 and db.all(AppSetting) == [], "no empty run is created"


def test_an_archive_that_escapes_its_folder_is_refused_with_the_safety_code(upload):
    upload.stored = _zip({"../../etc/report.xml": JUNIT.format(name="t")})
    assert _upload("results.zip", "archive", file_storage_key="queued/1").successful()
    assert upload.states[-1] == ("failed", "unsafe_path") and upload.attempts == 0
    assert upload.activity == [("run.ingest_failed", "unsafe_path")]


def test_one_unreadable_entry_does_not_cost_the_rest_of_an_archive(upload):
    upload.stored = _zip({"good.xml": JUNIT.format(name="kept"), "bad.xml": "<testsuite><testcase"})
    _upload("results.zip", "archive", file_storage_key="queued/1")
    assert [r["test_name"] for r in upload.results] == ["kept"]
    assert upload.states[-1][0] == "succeeded"
    assert upload.removed == ["queued/1"], "the queued copy goes once the run is stored"


def test_an_outage_is_retried_silently_and_reported_once_when_the_retries_are_spent(upload, db):
    upload.create_error = ConnectionError("database down")
    outcome = _upload(file_content=JUNIT.format(name="t"))
    assert isinstance(outcome.result, ConnectionError)
    assert upload.attempts == 4, "the first try and three retries"
    assert [s for s in upload.states if s[0] == "failed"] == [("failed", "infra_error")]
    assert upload.states[-1] == ("failed", "infra_error") and "database down" not in upload.message
    assert db.all(AppSetting) == [], "the half-written run is rolled back"


def test_a_file_that_never_arrived_is_an_error_not_an_empty_run(upload):
    outcome = _upload()
    assert isinstance(outcome.result, ValueError) and upload.attempts == 0


def test_a_failed_reindex_or_cleanup_does_not_undo_a_stored_upload(upload, monkeypatch):
    def refuse(**_kw: Any) -> None:
        raise ConnectionError("broker down")

    monkeypatch.setattr(tasks.reindex_search, "apply_async", refuse)
    upload.stored = JUNIT.format(name="t").encode()
    upload.delete_error = ConnectionError("object store down")
    assert _upload(file_storage_key="queued/2").successful()
    assert upload.states[-1][0] == "succeeded" and upload.attempts == 1


def test_a_timed_archive_keeps_the_archive_contents():
    content = base64.b64encode(_zip({"a.xml": JUNIT.format(name="one")})).decode()
    results, timings = tasks._parse_archive_to_results_with_timings(content, "r.zip", str(uuid.uuid4()))
    assert [r["test_name"] for r in results] == ["one"] and "suites" in timings


# ── a finished live session ──────────────────────────────────────────────────


@pytest.fixture
def live(db, monkeypatch):
    box = SimpleNamespace(drains=0, error=None, dead=[], finalized=[])

    async def drain(**_kw: Any) -> int:
        box.drains += 1
        if box.error:
            raise box.error
        return 0

    async def dead_letter(**kwargs: Any) -> None:
        box.dead.append(kwargs)

    async def finalize(**kwargs: Any) -> None:
        box.finalized.append(kwargs)

    monkeypatch.setattr(tasks, "_drain_live_evidence_before_finalize", drain)
    monkeypatch.setattr("app.services.ingestion_dlq.record_persist_failure", dead_letter)
    monkeypatch.setattr("app.services.ingestion_pipeline.finalize_run", finalize)
    return box


def _live(run_id: uuid.UUID | str, project_id: uuid.UUID | str) -> Any:
    return tasks.persist_live_session.apply(kwargs={
        "run_id": str(run_id), "project_id": str(project_id), "build_number": "b1",
        "final_state": {"total": 2, "passed": 2}})


def test_a_deleted_run_is_not_brought_back_by_its_late_live_session(db, live):
    run_id, pid = uuid.uuid4(), db.project("a")
    db.add(RunTombstone(run_id=run_id, project_id=pid, deleted_at=datetime(2026, 11, 1, tzinfo=timezone.utc)))
    assert _live(run_id, pid).successful()
    assert db.all(TestRun) == [] and live.finalized == []


def test_a_session_with_an_unusable_project_id_writes_nothing(db, live):
    assert _live(uuid.uuid4(), "not-a-uuid").successful()
    assert db.all(TestRun) == [] and live.finalized == []


def test_a_live_session_that_cannot_be_stored_is_tried_four_times_and_fails(db, live):
    live.error = RuntimeError("live evidence is still pending")
    outcome = _live(uuid.uuid4(), uuid.uuid4())
    assert outcome.failed() and "still pending" in str(outcome.result) and live.drains == 4


def test_a_live_session_that_ran_out_of_retries_is_in_the_dead_letter_list(db, live):
    live.error = RuntimeError("live evidence is still pending")
    run_id = uuid.uuid4()
    _live(run_id, uuid.uuid4())
    assert [entry["run_id"] for entry in live.dead] == [str(run_id)]


@pytest.mark.parametrize("value, expected", [
    ("2026-11-01T10:00:00Z", datetime(2026, 11, 1, 10, tzinfo=timezone.utc)),
    ("2026-11-01T10:00:00", datetime(2026, 11, 1, 10, tzinfo=timezone.utc)),
    ("2026-11-01T12:00:00+02:00", datetime(2026, 11, 1, 10, tzinfo=timezone.utc)),
])
def test_the_completion_time_is_the_sessions_and_naive_means_utc(value, expected):
    other = datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert tasks._live_run_completion_time(value, existing_end_time=other, worker_time=other) == expected


def test_an_unreadable_completion_time_is_refused_not_replaced_by_now():
    now = datetime(2026, 11, 2, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="invalid_live_session_completed_at"):
        tasks._live_run_completion_time("yesterday", existing_end_time=None, worker_time=now)
