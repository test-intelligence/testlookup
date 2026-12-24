# ruff: noqa: F811
"""Worker tasks that meet a failure or run out of time: what is stored, what waits for the next pass, and what is said.

The uploads, the suite comparisons and the drop folder run on the worlds of the test files that first built them; the
placeholder backfill and the knowledge sync run on real rows.
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import metrics
from app.models.postgres import TestCase, TestRun
from app.services import drop_folder_watcher as dfw
from app.worker import tasks
from tests.services import test_worker_ingest_failures as uploads
from tests.services.test_worker_ingest_failures import live, upload  # noqa: F401
from tests.services.test_worker_run_followups import _keys, _precompute, suites  # noqa: F401
from tests.test_drop_folder_watcher_sweep import PID, T0, _result, env  # noqa: F401
from tests.worker_session_fakes import WorkerDb
from tests.worker_task_fakes import LockRedis


@pytest.fixture
def db(monkeypatch):
    database = WorkerDb(["projects", "app_settings", "test_runs", "test_cases", "run_tombstones", "knowledge_sources"], monkeypatch)
    yield database
    database.close()


# ── deliveries ───────────────────────────────────────────────────────────────


def test_the_notification_relay_names_only_the_kind_of_its_failure(monkeypatch):
    answers: list[Any] = [ConnectionError("https://hooks.example.test/T0/private-path"), {"sent": 3, "retried": 1}]

    async def relay() -> Any:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("app.services.notification.manager.relay_pending_notification_deliveries", relay)
    outcome = tasks.relay_pending_notification_deliveries.apply()
    assert outcome.failed() and str(outcome.result) == "ConnectionError: notification delivery relay failed"
    assert tasks.relay_pending_notification_deliveries.apply().get() == {"sent": 3, "retried": 1}


def test_a_run_completed_webhook_that_could_not_be_stored_stays_with_the_outbox(monkeypatch):
    fence = uploads.Fence(monkeypatch)

    async def refuse(*_a: Any, **_kw: Any) -> None:
        raise ConnectionError("db restarting")

    monkeypatch.setattr("app.services.webhook_service.emit_event", refuse)
    sent = tasks.dispatch_run_completed_webhook.apply(
        kwargs={"project_id": "p1", "payload": {"run_id": "r1"}}, headers=fence.ids)
    assert sent.get()["deferred"] is True, "the relay sends it again"
    assert fence.seen == [("begin", None), ("fail", "task_ConnectionError")]


@pytest.mark.parametrize("answer", [{"status": "SUCCESS"}, {"status": "DLQ", "retry": False},
                                    {"skipped": "delivery_already_terminal"}], ids=["answered", "given up", "delivered before"])
def test_a_webhook_that_is_finished_is_not_sent_again(answer, monkeypatch):
    calls: list[uuid.UUID] = []

    async def deliver(delivery: uuid.UUID, *, dispatch_token: uuid.UUID | None) -> dict[str, Any]:
        calls.append(delivery)
        return answer

    monkeypatch.setattr("app.services.webhook_service.deliver", deliver)
    delivery = uuid.uuid4()
    assert tasks.deliver_webhook.apply(args=[str(delivery)]).get() == answer and calls == [delivery]


# ── suite comparisons ────────────────────────────────────────────────────────


def test_a_generator_that_leaves_no_report_is_a_failure_of_each_suite(db, suites, monkeypatch):
    async def never(*_a: Any, **_kw: Any) -> bool:
        return False

    monkeypatch.setattr("app.services.run_compare_ai_service.is_report_ready", never)
    outcome = _precompute(suites)
    assert outcome.failed() and all(name in str(outcome.result).lower() for name in ("api", "checkout", "web"))
    assert _keys(db) == {"failed:api", "failed:checkout", "failed:web"}, "half a report is not kept"


def test_a_failure_that_cannot_be_noted_does_not_cost_the_other_suites(db, suites, monkeypatch):
    async def refuse(*_a: Any, **_kw: Any) -> None:
        raise ConnectionError("db restarting")

    monkeypatch.setattr("app.services.run_compare_ai_service.mark_failed", refuse)
    suites.broken = {"api"}
    outcome = _precompute(suites)
    assert outcome.failed() and "checkout" not in str(outcome.result)
    assert _keys(db) == {"report:checkout", "report:web"}


# ── rows that a pass writes ──────────────────────────────────────────────────


def test_a_backfill_that_could_not_be_committed_is_a_failure_and_the_next_pass_does_it(db, monkeypatch):
    epochs: list[list[str]] = []

    async def bump(project_ids: list[str]) -> None:
        epochs.append(project_ids)

    monkeypatch.setattr("app.services.cache_service.bump_analytics_epochs", bump)
    project, run = db.project("a"), uuid.uuid4()
    db.add(TestRun(id=run, project_id=project, build_number="b", failed_tests=2, broken_tests=1))
    commit, refusals = AsyncSession.commit, [ConnectionError("db restarting")]

    async def once_refused(session: AsyncSession) -> None:
        if refusals:
            raise refusals.pop()
        await commit(session)

    monkeypatch.setattr(AsyncSession, "commit", once_refused)
    outcome = tasks.backfill_placeholder_test_cases.apply()
    assert isinstance(outcome.result, ConnectionError)
    assert (db.all(TestCase), epochs) == ([], [])

    assert tasks.backfill_placeholder_test_cases.apply().get()["rows_synthesised"] == 3
    assert sorted(case.status for case in db.all(TestCase)) == ["BROKEN", "FAILED", "FAILED"]
    assert tasks.backfill_placeholder_test_cases.apply().get()["rows_synthesised"] == 0
    assert epochs == [[str(project)], []]


def test_a_sync_of_a_source_that_was_deleted_says_so_and_is_not_tried_again(db):
    gone = str(uuid.uuid4())
    assert tasks.sync_knowledge_source.apply(args=[gone]).get() == {"status": "not_found", "source_id": gone}


# ── uploads ──────────────────────────────────────────────────────────────────


def _allure(test: str, **fields: Any) -> str:
    return json.dumps({"uuid": test, "name": test, "status": "passed", "start": 1_000, "stop": 3_000,
                       "labels": [{"name": "suite", "value": "Cart"}], **fields})


def test_the_fixture_time_of_a_zipped_allure_folder_reaches_the_run(upload, monkeypatch):
    finished: dict[str, Any] = {}

    async def finalize(**kwargs: Any) -> None:
        finished.update(kwargs)

    monkeypatch.setattr("app.services.ingestion_pipeline.finalize_run", finalize)
    upload.stored = uploads._zip({
        "allure-results/one-result.json": _allure("one"), "allure-results/two-result.json": _allure("two"),
        "allure-results/c-container.json": json.dumps({"children": ["one", "two"], "befores": [{"start": 0, "stop": 700}],
                                                       "afters": [{"start": 3_000, "stop": 3_050}]})})
    assert uploads._upload("allure-results.zip", "archive", file_storage_key="queued/3").successful()
    assert sorted(result["test_name"] for result in upload.results) == ["one", "two"]
    [suite] = finished["report_timings"]["suites"]
    assert (suite["name"], suite["setup_ms"], suite["teardown_ms"]) == ("Cart", 700, 50)


@pytest.fixture
def answers(upload, monkeypatch) -> list[dict[str, Any]]:
    """What the page that waits for the upload is told, last."""
    told: list[dict[str, Any]] = []

    async def set_status(_task_id: str, *, result: dict[str, Any] | None = None, **_kw: Any) -> bool:
        told.append(result or {})
        return True

    monkeypatch.setattr("app.services.upload_status.set_status", set_status)
    return told


@pytest.mark.parametrize(("entries", "lost"), [
    ({"shard-1.xml": uploads.JUNIT.format(name="kept"), "out/shard-2.xml": "<testsuite><testcase"}, "out/shard-2.xml"),
    ({"shard-1.xml": uploads.JUNIT.format(name="kept"), "shard-2.XML": ""}, "shard-2.XML"),
    ({"shard-1.xml": uploads.JUNIT.format(name="kept"), "2.json": '{"uuid": "2", "name": "lost", "status": "fai'}, "2.json"),
    ({"1-result.json": _allure("kept"), "2-result.json": _allure("lost")[:40]}, "2-result.json"),
    ({"1-result.json": _allure("kept"), "2-result.json": "null"}, "2-result.json"),
], ids=["cut-off junit", "empty junit", "cut-off allure file", "cut-off in an allure folder", "nothing in an allure folder"])
def test_an_upload_with_an_unreadable_report_is_not_called_complete(entries, lost, upload, answers):
    """The shard that crashed left half a report: the upload said 'complete' and the gate took the run as fully measured."""
    upload.stored = uploads._zip(entries)
    assert uploads._upload("shards.zip", "archive", file_storage_key="queued/4").successful()
    assert answers[-1]["total"] == 1, "the readable report is stored"
    assert (answers[-1]["complete"], answers[-1]["unreadable"], answers[-1]["unreadable_files"]) == (False, 1, [lost])
    assert upload.run.ingestion_complete is False
    assert upload.run.ingestion_rejection_reasons == [{"error_type": "UnreadableReport", "files": 1}]


@pytest.mark.parametrize("entries", [
    {"junit.xml": uploads.JUNIT.format(name="kept"), "run.log": "<testsuite", "page.html": "<html><br>", "screen.png": "\x89PNG",
     "testng-failed.xml": "<suite name='again'/>", "package.json": '["not", "a", "result"]'},
    {"1-result.json": _allure("kept"), "c-container.json": "{cut", "environment.properties": "os=linux", "a-attachment.json": "{cut"},
], ids=["junit", "allure folder"])
def test_the_other_files_of_a_results_folder_do_not_make_it_incomplete(entries, upload, answers):
    upload.stored = uploads._zip(entries)
    assert uploads._upload("results.zip", "archive", file_storage_key="queued/5").successful()
    assert (answers[-1]["total"], answers[-1]["complete"], "unreadable" in answers[-1]) == (1, True, False)
    assert (upload.run.ingestion_complete, upload.run.ingestion_rejection_reasons) == (True, None)


def test_the_upload_names_the_first_twenty_unreadable_reports():
    summary = tasks._summarize_upload(ingested=1, attempted=1, rejected=0, status_counts={},
                                      unreadable_files=[f"{shard}-{'x' * 300}.xml" for shard in range(25)])
    assert (summary["complete"], summary["unreadable"], len(summary["unreadable_files"])) == (False, 25, 20)
    assert {len(name) for name in summary["unreadable_files"]} == {200}


def test_a_lock_that_cannot_be_released_does_not_lose_a_build_from_the_bucket(monkeypatch):
    """The bucket tells of a build once: when the retries are spent, the dead letter is all that is left of it."""
    redis, tries = LockRedis(), []

    async def gone(*_keys: str) -> int:
        raise ConnectionError("redis went away")

    async def no_storage(_sentinel: Any, prefix: str) -> None:
        tries.append(prefix)
        raise TimeoutError("object store did not answer")

    redis.delete = gone
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: redis)
    monkeypatch.setattr("app.services.ingestion.process_sentinel", no_storage)
    outcome = tasks.ingest_test_run.apply(args=[{"project_id": "shop", "build_number": "42"}, "drops/shop/42/"])
    assert outcome.failed() and tries == ["drops/shop/42/"] * 4, "the first try and three more"
    [letter] = redis.stream
    assert letter["error"] == "TimeoutError: object store did not answer"
    assert json.loads(letter["kwargs"])["minio_prefix"] == "drops/shop/42/"


def test_a_stored_build_is_not_read_again_because_the_search_index_could_not_be_queued(monkeypatch):
    read: list[str] = []

    async def store(_sentinel: Any, prefix: str) -> None:
        read.append(prefix)

    def refuse(**_kw: Any) -> None:
        raise ConnectionError("broker down")

    monkeypatch.setattr("app.db.redis_client.get_redis", lambda redis=LockRedis(): redis)
    monkeypatch.setattr("app.services.ingestion.process_sentinel", store)
    monkeypatch.setattr(tasks.reindex_search, "apply_async", refuse)
    outcome = tasks.ingest_test_run.apply(args=[{"project_id": "shop", "build_number": "42"}, "drops/shop/42/"])
    assert outcome.successful() and read == ["drops/shop/42/"]


def test_an_upload_fails_with_its_own_error_and_is_counted_when_its_status_cannot_be_written(upload, monkeypatch):
    async def no_final_status(_task_id: str, *, state: str, **_kw: Any) -> bool:
        if state == "failed":
            raise TimeoutError("redis went away")
        return True

    monkeypatch.setattr("app.services.upload_status.set_status", no_final_status)
    upload.create_error = ConnectionError("database down")
    counted = metrics.upload_failures_total.labels(code="infra_error")._value
    before = counted.get()
    outcome = uploads._upload(file_content=uploads.JUNIT.format(name="t"))
    assert isinstance(outcome.result, ConnectionError) and upload.attempts == 4
    assert counted.get() == before + 1, "the alert still sees the failure"


# ── a live run that closes ───────────────────────────────────────────────────


@pytest.mark.parametrize(("known", "shown"), [(None, "Checkout"), ("Nightly", "Nightly")])
def test_a_closing_live_run_takes_the_suite_of_its_session_only_when_it_has_none(known, shown, db, live, monkeypatch):
    async def nothing(*_a: Any, **_kw: Any) -> None:
        return None

    for name in ("stream_service.finalize_closed_session_redis", "cache_service.bump_analytics_epoch",
                 "high_volume_detector.is_high_volume"):
        monkeypatch.setattr(f"app.services.{name}", nothing)
    project, run = db.project("a"), uuid.uuid4()
    db.add(TestRun(id=run, project_id=project, build_number="b1", primary_suite_name=known,
                   suite_names=[known] if known else None))
    closed = tasks.persist_live_session.apply(kwargs={
        "run_id": str(run), "project_id": str(project), "build_number": "b1", "suite_name": " Checkout ",
        "final_state": {"total": 2, "passed": 2}})
    assert closed.successful()
    [row] = db.all(TestRun)
    assert (row.primary_suite_name, row.suite_names, row.total_tests) == (shown, [shown], 2)


# ── the drop folder ──────────────────────────────────────────────────────────


async def test_a_sweep_out_of_time_keeps_what_it_checked_and_the_rest_comes_next(env, monkeypatch):
    clock, head = SimpleNamespace(now=0.0), env.store.head_object

    async def slow_head(key: str) -> Any:
        clock.now += dfw.SWEEP_DEADLINE_SECONDS / 2
        return await head(key)

    monkeypatch.setattr(tasks, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(env.store, "head_object", slow_head)
    monkeypatch.setattr("random.shuffle", lambda prefixes: prefixes.sort())
    first, second = PID, uuid.UUID(int=PID.int + 1)
    env.world.projects = [(first, str(first)), (second, str(second))]
    await env.sweep(T0)
    env.store.listed.clear()
    for build in "abc":
        env.store.drop(_result(str(first), build), T0)
        env.store.drop(_result(str(second), build), T0)

    out = await env.sweep(T0)
    assert (out["capped"], out["heads"], env.store.listed) == ("deadline", 2, [f"{first}/runs/"]), "the second project waits"
    assert sorted(env.world.rows) == [f"{first}/runs/a/", f"{first}/runs/b/"]

    monkeypatch.setattr("random.shuffle", lambda prefixes: prefixes.sort(reverse=True))
    await env.sweep(T0)
    assert sorted(env.world.rows)[2:] == [f"{second}/runs/a/", f"{second}/runs/b/"]
