"""The rows durable background work stands on: upload receipts, the outbox, drop folders, parity runs.

Each function runs against real rows (in-memory SQLite), so "a stale worker
changes nothing" is read back from the table, not from a mock. Row locks and
the PostgreSQL advisory lock itself belong to ``tests/integration``.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import event

from app.models.postgres import (
    AppSetting,
    DropFolderBuild,
    RunDownstreamOutbox,
    SuiteMembershipParityRun,
    UploadDispatchReceipt,
)
from app.services import drop_folder_watcher as watcher
from app.services import run_downstream_outbox as outbox
from app.services import upload_receipts as receipts
from app.worker import suite_parity_runner as runner
from app.worker import upload_receipts as worker_receipts
from tests.worker_task_fakes import TaskDb

NOW = datetime(2026, 11, 2, 12, tzinfo=timezone.utc)
AGES_AGO = datetime(2020, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def db(monkeypatch):
    database = TaskDb(["projects", "app_settings", "upload_dispatch_receipts", "run_downstream_outbox",
                       "drop_folder_builds", "suite_membership_parity_runs"], monkeypatch)

    @event.listens_for(database.engine.sync_engine, "begin")
    def _postgres_functions(connection: Any) -> None:
        raw = connection.connection.dbapi_connection
        raw.create_function("set_config", 3, lambda *_a: None)
        raw.create_function("pg_advisory_xact_lock", 1, lambda _key: None)

    monkeypatch.setattr(outbox, "AsyncSessionLocal", database.session)
    yield database
    database.close()


def _in_session(db: TaskDb, function: Any, *args: Any, **kwargs: Any) -> Any:
    """Run a stage-only service on its own session and commit, as its caller does."""
    async def call() -> Any:
        async with db.session() as session:
            result = await function(session, *args, **kwargs)
            await session.commit()
            return result

    return db.run(call())


# ── upload receipts ──────────────────────────────────────────────────────────


def _reserve(db: TaskDb, pid: uuid.UUID, *, key: str | None = "key", content: str = "c1", actor: str = "u1",
             kind: str = "file") -> UploadDispatchReceipt:
    return db.run(worker_receipts.reserve_upload(
        task_id=str(uuid.uuid4()), run_id=str(uuid.uuid4()), project_id=str(pid), actor_id=actor, kind=kind,
        key_digest=key, content_digest=content, payload_sha256="0" * 64, storage_key="queued/1", task_kwargs={}))


def test_the_same_key_and_content_returns_the_first_receipt(db):
    pid = db.project("a")
    first = _reserve(db, pid)
    assert _reserve(db, pid).task_id == first.task_id
    assert len(db.all(UploadDispatchReceipt)) == 1
    assert first.state == "pending" and first.actor_digest != "u1", "the actor is stored as a digest"


def test_the_same_key_with_other_content_is_refused(db):
    pid = db.project("a")
    _reserve(db, pid)
    with pytest.raises(receipts.UploadIdentityConflict):
        _reserve(db, pid, content="c2")
    assert len(db.all(UploadDispatchReceipt)) == 1


def test_a_key_is_scoped_to_project_and_person_across_upload_kinds(db):
    first, second = db.project("a"), db.project("b")
    rows = [_reserve(db, first), _reserve(db, second, content="c2"), _reserve(db, first, actor="u2", content="c3")]
    assert len({row.task_id for row in rows}) == 3
    for content in ("c1", "c4"):
        with pytest.raises(receipts.UploadIdentityConflict):
            _reserve(db, first, kind="batch", content=content)
    assert len(db.all(UploadDispatchReceipt)) == 3
    assert _reserve(db, first, kind="batch", key="another").task_id != rows[0].task_id


def test_uploads_without_a_key_are_never_merged(db):
    pid = db.project("a")
    assert _reserve(db, pid, key=None).task_id != _reserve(db, pid, key=None).task_id


@pytest.mark.parametrize("exists", [True, False])
def test_a_deleted_or_unknown_project_accepts_no_upload(exists, db):
    pid = db.project("gone", active=False) if exists else uuid.uuid4()
    with pytest.raises(receipts.UploadProjectUnavailable):
        _reserve(db, pid)
    assert db.all(UploadDispatchReceipt) == []


def test_a_full_project_refuses_new_uploads_but_still_answers_a_repeat(db, monkeypatch):
    monkeypatch.setattr(receipts, "MAX_OUTSTANDING_PER_PROJECT", 2)
    pid, other = db.project("a"), db.project("b")
    first = _reserve(db, pid)
    _reserve(db, pid, key="key2")
    with pytest.raises(receipts.UploadAdmissionFull):
        _reserve(db, pid, key="key3")
    assert _reserve(db, pid).task_id == first.task_id
    _reserve(db, other)

    async def finish(session: Any) -> None:
        await receipts.advance_status(session, str(first.task_id), state="succeeded", progress=None, result={},
                                      error=None)
        (await session.get(UploadDispatchReceipt, first.task_id)).payload_deleted_at = NOW

    _in_session(db, finish)
    _reserve(db, pid, key="key3")


def test_a_payload_becomes_ready_once_and_never_after_the_end(db):
    pid = db.project("a")
    row, ended = _reserve(db, pid), _reserve(db, pid, key="key2")
    db.run(worker_receipts.mark_payload_ready(str(row.task_id)))
    [ready] = db.all(UploadDispatchReceipt, UploadDispatchReceipt.task_id == row.task_id)
    assert ready.payload_ready_at is not None
    db.run(worker_receipts.mark_payload_ready(str(row.task_id)))
    [again] = db.all(UploadDispatchReceipt, UploadDispatchReceipt.task_id == row.task_id)
    assert again.payload_ready_at == ready.payload_ready_at

    _in_session(db, receipts.advance_status, str(ended.task_id), state="failed", progress=None, result=None,
                error={"code": "x"})
    db.run(worker_receipts.mark_payload_ready(str(ended.task_id)))
    [closed] = db.all(UploadDispatchReceipt, UploadDispatchReceipt.task_id == ended.task_id)
    assert closed.payload_ready_at is None and closed.completed_at is not None


# ── the outbox: only the holder of the token moves the row ───────────────────


def _intent(db: TaskDb, **values: Any) -> SimpleNamespace:
    row = {"id": uuid.uuid4(), "run_id": uuid.uuid4(), "project_id": uuid.uuid4(), "operation": "run_notifications",
           "input_version": uuid.uuid4().hex, "payload": {}, "queue": "default", "priority": 5,
           "status": "processing", "attempts": 1, "dispatch_failures": 0, "execution_attempts": 1,
           "dispatch_token": uuid.uuid4(), "created_at": AGES_AGO, **values}
    db.add(RunDownstreamOutbox(**row))
    return SimpleNamespace(**row, ids={"outbox_id": row["id"], "dispatch_token": row["dispatch_token"]})


def _row(db: TaskDb, intent: SimpleNamespace) -> RunDownstreamOutbox:
    return db.all(RunDownstreamOutbox, RunDownstreamOutbox.id == intent.id)[0]


@pytest.mark.parametrize("attempts, status", [(1, "pending"), (2, "pending"), (3, "failed")])
def test_a_failed_execution_goes_back_until_its_tries_are_spent(attempts, status, db):
    intent = _intent(db, execution_attempts=attempts)
    assert db.run(outbox.fail_downstream_execution(**intent.ids, error_code="E" * 300)) is True
    row = _row(db, intent)
    assert (row.status, row.lease_expires_at, row.last_error) == (status, None, "E" * 200)
    assert (row.next_attempt_at is None) is (status == "failed")


def _calls(intent: SimpleNamespace, token: uuid.UUID) -> list[Any]:
    ids = {"outbox_id": intent.id, "dispatch_token": token}
    return [outbox.begin_downstream_execution(**ids, task_id="t"), outbox.complete_downstream_execution(**ids),
            outbox.fail_downstream_execution(**ids, error_code="x"),
            outbox.defer_downstream_execution(**ids, reason="x")]


@pytest.mark.parametrize("status", ["published", "processing"])
def test_a_worker_with_an_old_token_changes_nothing(status, db):
    intent = _intent(db, status=status)
    assert [db.run(call) for call in _calls(intent, uuid.uuid4())] == [False] * 4
    assert _in_session(db, outbox.mark_downstream_dispatch_published, outbox_id=intent.id,
                       dispatch_token=uuid.uuid4()) is False
    assert _in_session(db, outbox.mark_downstream_dispatch_failed, outbox_id=intent.id, dispatch_token=uuid.uuid4(),
                       error_code="x") is False
    row = _row(db, intent)
    assert (row.status, row.execution_attempts, row.last_error) == (status, 1, None)


def test_finished_work_is_not_started_failed_or_deferred_again(db):
    intent = _intent(db, status="completed")
    assert [db.run(call) for call in _calls(intent, intent.dispatch_token)] == [False, True, False, False]
    assert _row(db, intent).status == "completed"


def test_only_work_that_began_can_complete(db):
    intent = _intent(db, status="published", execution_attempts=0)
    assert db.run(outbox.complete_downstream_execution(**intent.ids)) is False
    assert db.run(outbox.begin_downstream_execution(**intent.ids, task_id="t1")) is True
    assert db.run(outbox.begin_downstream_execution(**intent.ids, task_id="t2")) is False, "a second copy is fenced"
    assert (_row(db, intent).processing_task_id, _row(db, intent).execution_attempts) == ("t1", 1)
    assert db.run(outbox.complete_downstream_execution(**intent.ids, detail="done")) is True
    row = _row(db, intent)
    assert (row.status, row.completion_detail, row.lease_expires_at) == ("completed", "done", None)


def test_a_fourth_start_is_refused_and_closes_the_row(db):
    intent = _intent(db, status="published", execution_attempts=3)
    assert db.run(outbox.begin_downstream_execution(**intent.ids, task_id="t")) is False
    row = _row(db, intent)
    assert (row.status, row.last_error, row.next_attempt_at) == ("failed", "execution_attempts_exhausted", None)


@pytest.mark.parametrize("failures, status", [(6, "pending"), (7, "failed")])
def test_the_eighth_failed_publish_is_the_last(failures, status, db):
    intent = _intent(db, status="sending", dispatch_failures=failures)
    assert _in_session(db, outbox.mark_downstream_dispatch_failed, **intent.ids, error_code="broker") is True
    row = _row(db, intent)
    assert (row.status, row.dispatch_failures, row.last_error) == (status, failures + 1, "broker")
    assert (row.next_attempt_at is None) is (status == "failed")


@pytest.mark.parametrize("before, answer, after", [
    ("sending", True, "published"), ("processing", True, "processing"), ("completed", True, "completed"),
    ("pending", False, "pending"), ("failed", False, "failed"),
])
def test_marking_published_never_moves_a_row_backwards(before, answer, after, db):
    intent = _intent(db, status=before)
    assert _in_session(db, outbox.mark_downstream_dispatch_published, **intent.ids) is answer
    assert _row(db, intent).status == after


def test_an_operator_requeues_only_the_failures_that_match_and_only_when_asked(db):
    wanted = _intent(db, status="failed", last_error="broker_TypeError", execution_attempts=3, dispatch_failures=8)
    others = [_intent(db, status="failed", last_error="other"), _intent(db, status="completed"),
              _intent(db, status="failed", last_error="broker_TypeError", operation="agent_pipeline")]
    ask = {"operation": "run_notifications", "last_error": "broker_TypeError"}
    [listed] = _in_session(db, outbox.requeue_failed_downstream_operations, **ask)
    assert listed["id"] == str(wanted.id) and _row(db, wanted).status == "failed", "a dry run changes nothing"

    [before] = _in_session(db, outbox.requeue_failed_downstream_operations, **ask, dry_run=False)
    assert (before["execution_attempts"], before["dispatch_failures"]) == (3, 8)
    row = _row(db, wanted)
    assert (row.status, row.execution_attempts, row.dispatch_failures, row.dispatch_token, row.last_error) == (
        "pending", 0, 0, None, None)
    assert [_row(db, other).status for other in others] == ["failed", "completed", "failed"]
    with pytest.raises(ValueError, match="unknown downstream operation"):
        _in_session(db, outbox.requeue_failed_downstream_operations, operation="drop_table")


def test_a_requeue_can_be_limited_to_one_run_and_a_number_of_rows(db):
    old, new = _intent(db, status="failed"), _intent(db, status="failed", created_at=NOW)
    ask = {"operation": "run_notifications"}
    assert [r["id"] for r in _in_session(db, outbox.requeue_failed_downstream_operations, **ask, limit=1)] == [
        str(old.id)]
    assert [r["id"] for r in _in_session(db, outbox.requeue_failed_downstream_operations, **ask,
                                         run_id=new.run_id)] == [str(new.id)]


# ── drop folders ─────────────────────────────────────────────────────────────


def _build(prefix: str, status: str = "pending", *, seen: datetime = NOW) -> DropFolderBuild:
    queued = {"queued_at": seen, "task_id": "t0"} if status == "queued" else {}
    return DropFolderBuild(id=uuid.uuid4(), build_prefix=prefix, project_segment=prefix.split("/")[0], status=status,
                           first_seen_at=seen, last_checked_at=seen, **queued)


def test_only_active_projects_are_polled(db):
    pid = db.project("live")
    db.project("gone", active=False)
    assert _in_session(db, watcher.load_projects) == [(pid, "live")]


def test_the_baseline_is_the_first_sweep_and_never_moves(db):
    assert _in_session(db, watcher.ensure_baseline, NOW) == NOW
    assert _in_session(db, watcher.ensure_baseline, NOW + timedelta(days=3)) == NOW


@pytest.mark.parametrize("stored", [{"at": "garbage"}, {}, ["x"]])
def test_an_unreadable_baseline_restarts_at_now_so_history_is_not_queued(stored, db):
    db.add(AppSetting(key=watcher.BASELINE_KEY, value=stored))
    assert _in_session(db, watcher.ensure_baseline, NOW) == NOW
    assert _in_session(db, watcher.ensure_baseline, NOW + timedelta(days=1)) == NOW, "the repair was stored"


def test_a_folder_without_a_sentinel_is_given_up_after_exactly_a_day(db):
    day = timedelta(hours=24)
    db.add(_build("a/runs/1/", seen=NOW - day), _build("a/runs/2/", seen=NOW - day + timedelta(seconds=1)),
           _build("a/runs/3/", "queued", seen=NOW - 2 * day))
    assert _in_session(db, watcher.abandon_stale_pending, NOW) == 1
    known = _in_session(db, watcher.known_builds, ["a/runs/1/", "a/runs/2/", "a/runs/3/", "a/runs/new/"])
    assert {prefix: build.status for prefix, build in known.items()} == {
        "a/runs/1/": "abandoned", "a/runs/2/": "pending", "a/runs/3/": "queued"}


def test_a_listing_longer_than_one_lookup_is_read_completely(db, monkeypatch):
    monkeypatch.setattr(watcher, "_LOOKUP_CHUNK", 2)
    prefixes = [f"a/runs/{n}/" for n in range(5)]
    db.add(*[_build(prefix) for prefix in prefixes])
    assert sorted(_in_session(db, watcher.known_builds, prefixes)) == prefixes


def test_a_decision_updates_a_pending_folder_and_never_a_finished_one(db):
    earlier = NOW - timedelta(hours=2)
    db.add(_build("a/runs/1/", seen=earlier), _build("a/runs/2/", "queued", seen=earlier))
    decide = watcher.BuildDecision
    _in_session(db, watcher.record_decisions, [
        decide("a/runs/1/", "pending"),
        decide("a/runs/1/", "queued", sentinel_etag="e" * 300, queued_at=NOW, task_id="t1"),
        decide("a/runs/2/", "pending"), decide("a/runs/3/", "refused")], NOW)
    rows = {row.build_prefix: row for row in db.all(DropFolderBuild)}
    first = rows["a/runs/1/"]
    assert (first.status, first.task_id, len(first.sentinel_etag)) == ("queued", "t1", 255)
    assert (first.first_seen_at, first.last_checked_at) == (earlier, NOW)
    assert (rows["a/runs/2/"].status, rows["a/runs/2/"].task_id) == ("queued", "t0")
    assert (rows["a/runs/3/"].status, rows["a/runs/3/"].project_segment) == ("refused", "a")
    _in_session(db, watcher.record_decisions, [], NOW)
    assert len(db.all(DropFolderBuild)) == 3


# ── the suite-membership parity run ──────────────────────────────────────────


@pytest.fixture
def parity(db, monkeypatch):
    from app.services import suite_membership_parity as service

    box = SimpleNamespace(legacy=True, results={}, seen=[], error=None)

    async def legacy(_db: Any, *, fresh: bool) -> bool:
        if isinstance(box.legacy, Exception):
            raise box.legacy
        return box.legacy

    async def compare(_db: Any, project_id: uuid.UUID, *, window_runs: int) -> Any:
        box.seen.append(project_id)
        if box.error:
            raise box.error
        blocking = [SimpleNamespace(reason="r", blocking=flag, project_id=project_id, suite="s", fingerprint="f",
                                    test_name="t", legacy=None, canonical=None)
                    for flag in box.results.get(project_id, [])]
        return SimpleNamespace(keys=10, divergences=blocking, info_counts={}, project_id=project_id)

    monkeypatch.setattr(runner, "legacy_model_active", legacy)
    monkeypatch.setattr(service, "compare_project", compare)
    return box


def _parity(db: TaskDb, trigger: str = "beat") -> dict[str, Any]:
    return db.run(runner.run_parity(trigger, session_factory=db.session))


def test_a_clean_comparison_covers_archived_projects_and_records_its_totals(db, parity):
    projects = {db.project("a"), db.project("b", active=False)}
    parity.results = {next(iter(projects)): [False]}
    result = _parity(db)
    assert (result["status"], result["projects"], result["blocking"], result["expected"]) == ("clean", 2, 0, 1)
    assert set(parity.seen) == projects
    [row] = db.all(SuiteMembershipParityRun)
    assert (str(row.id), row.status, row.keys_compared) == (result["run_id"], "clean", 20)
    assert row.finished_at is not None


def test_one_blocking_difference_is_not_clean(db, parity):
    parity.results = {db.project("a"): [True, False]}
    result = _parity(db, "admin")
    assert (result["status"], result["blocking"], result["expected"]) == ("diffs", 1, 1)
    [row] = db.all(SuiteMembershipParityRun)
    assert (row.trigger, row.status, row.blocking_diffs) == ("admin", "diffs", 1)


def test_a_failed_comparison_is_a_failed_row_with_the_error_type_only(db, parity):
    db.project("a")
    parity.error = RuntimeError("customer data")
    result = _parity(db)
    assert (result["status"], result["error_code"]) == ("failed", "RuntimeError")
    [row] = db.all(SuiteMembershipParityRun)
    assert (row.status, row.error_code) == ("failed", "RuntimeError") and row.finished_at is not None


def test_a_second_comparison_waits_for_the_first(db, parity, monkeypatch):
    async def claimed(*_a: Any) -> None:
        return None

    monkeypatch.setattr(runner, "_claim", claimed)
    assert _parity(db) == {"skipped": "already_running"} and parity.seen == []


def test_after_the_cutover_or_an_unreadable_switch_no_row_is_written(db, parity):
    db.project("a")
    parity.legacy = False
    assert _parity(db) == {"skipped": "cut_over"}
    parity.legacy = ConnectionError("database down")
    assert _parity(db) == {"status": "failed", "error_code": "ConnectionError"}, "a missing day is not a clean day"
    assert db.all(SuiteMembershipParityRun) == [] and parity.seen == []
    with pytest.raises(ValueError, match="unknown parity trigger"):
        _parity(db, "cron")
