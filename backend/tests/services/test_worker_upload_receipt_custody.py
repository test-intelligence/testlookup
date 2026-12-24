"""The durable receipt of an upload, on the worker's side: who may work on it, what its owner reads, when its bytes go.

Real receipt rows (with their CHECK constraints), a real Celery task on ``UploadTrackedTask`` and the real status writer.
The object store and the PostgreSQL session lock are held in memory: the lock's own SQL and the reservation need a real
server (``tests/integration/test_upload_receipts_postgres.py``). ``tests/regression/test_upload_receipts.py`` covers HTTP.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from celery import Celery

from app.models.postgres import Project, UploadDispatchReceipt as Receipt
from app.services import upload_receipts as receipts
from app.services.upload_status import set_status
from app.worker import upload_receipts as custody
from app.worker.loop_runner import run_async
from tests.worker_task_fakes import TaskDb

REPORT = b'<testsuite><testcase name="pays"/></testsuite>'


class LockConnection(SimpleNamespace):
    """The connection that holds the session lock; ``closed`` is what a lost server connection looks like."""

    async def execute(self, _statement: Any) -> None: ...

    async def rollback(self) -> None: ...


class Uploads:
    """``accept()`` a file, then ``deliver()`` its message. ``during`` is what happens while the task body runs."""

    def __init__(self, monkeypatch: Any) -> None:
        self.db = TaskDb(["projects", "upload_dispatch_receipts"], monkeypatch)
        self.project = self.db.project("shop")
        self.objects: dict[str, bytes] = {}
        self.deleted: list[str] = []
        self.stuck: set[str] = set()
        self.locks: dict[str, LockConnection] = {}
        self.worked: list[str] = []
        self.during: Any = lambda _task_id: None
        self.celery = Celery("receipt-custody", broker="memory://", backend="cache+memory://", set_as_current=False)

        @self.celery.task(bind=True, base=custody.UploadTrackedTask, name=receipts.TASK_NAMES["file"], shared=False)
        def ingest(task: Any, *_args: Any, **_kwargs: Any) -> str:
            self.worked.append(task.request.id)
            run_async(set_status(task.request.id, state="ingesting", progress={"total": 1}))
            self.during(task.request.id)
            run_async(set_status(task.request.id, state="succeeded", result={"total": 1}))
            return "ingested"

        async def lock(task_id: str) -> LockConnection | None:
            if task_id in self.locks:
                return None
            self.locks[task_id] = LockConnection(closed=False, invalidated=False)
            return self.locks[task_id]

        async def unlock(connection: LockConnection, task_id: str) -> None:
            assert self.locks.pop(task_id) is connection

        self.task = ingest
        monkeypatch.setattr(custody, "acquire_upload_lock", lock)
        monkeypatch.setattr(custody, "release_upload_lock", unlock)
        monkeypatch.setattr("app.db.storage.get_storage_provider", lambda: self)

    async def get_object_content(self, key: str) -> bytes:
        return self.objects[key]

    async def delete_object(self, key: str) -> None:
        if key in self.stuck:
            raise ConnectionError("storage is down")
        self.deleted.append(key)
        self.objects.pop(key, None)

    def accept(self, **over: Any) -> str:
        task_id = uuid.uuid4()
        self.objects[str(task_id)] = REPORT
        self.db.add(Receipt(**{
            "task_id": task_id, "run_id": uuid.uuid4(), "project_id": self.project, "actor_digest": "a", "kind": "file",
            "request_digest": "r", "payload_sha256": hashlib.sha256(REPORT).hexdigest(), "storage_key": str(task_id),
            "task_kwargs": {"file_name": "junit.xml"}, "state": "pending", "status_payload": {}, **over,
        }))
        return str(task_id)

    def finished(self, days: float, *, cleaned: float | None = None, **over: Any) -> str:
        """An upload that ended ``days`` ago, its bytes deleted ``cleaned`` days ago or not at all."""
        now = datetime.now(timezone.utc)
        return self.accept(state="succeeded", completed_at=now - timedelta(days=days),
                           payload_deleted_at=None if cleaned is None else now - timedelta(days=cleaned), **over)

    def deliver(self, task_id: str, *args: Any, as_task: str | None = None, **over: Any) -> Any:
        message = {"file_name": "junit.xml", "upload_receipt_id": task_id, **over}
        return self.task.apply(args=args, kwargs=message, task_id=as_task or task_id, throw=True).get()

    def row(self, task_id: str) -> Any:
        [row] = self.db.all(Receipt, Receipt.task_id == uuid.UUID(task_id))
        return row

    def sweep(self, **options: Any) -> dict[str, int]:
        return self.db.run(custody.sweep_terminal_uploads(**options))


@pytest.fixture
def uploads(monkeypatch):
    world = Uploads(monkeypatch)
    yield world
    world.celery.close()
    world.db.close()


# ── one delivery ─────────────────────────────────────────────────────────────


def test_an_upload_is_worked_on_once_and_its_bytes_go_when_it_has_ended(uploads):
    task_id, other = uploads.accept(), uploads.accept()

    def halfway(running: str) -> None:  # its owner can follow it, and a crash now leaves all that is needed to go on
        row = uploads.row(running)
        assert (row.state, row.status_payload["progress"], row.task_kwargs) == ("ingesting", {"total": 1}, {"file_name": "junit.xml"})
        assert running in uploads.objects

    uploads.during = halfway
    assert uploads.deliver(task_id) == "ingested"
    row = uploads.row(task_id)
    assert (row.state, row.status_payload) == ("succeeded", {"progress": None, "result": {"total": 1}, "error": None})
    assert row.payload_ready_at <= row.completed_at <= row.payload_deleted_at and row.task_kwargs == {}
    assert uploads.deliver(task_id) == {"duplicate": True, "task_id": task_id}
    assert (uploads.worked, list(uploads.objects), uploads.row(other).state, uploads.locks) == ([task_id], [other], "pending", {})


def test_an_upload_that_another_worker_holds_is_left_to_it(uploads):
    task_id = uploads.accept()
    held = uploads.db.run(custody.acquire_upload_lock(task_id))
    assert uploads.deliver(task_id) == {"duplicate": True, "task_id": task_id}
    assert (uploads.worked, uploads.locks, list(uploads.objects), uploads.row(task_id).state) == ([], {task_id: held}, [task_id], "pending")


def test_a_message_that_outlived_its_receipt_does_nothing(uploads):
    task_id = str(uuid.uuid4())
    assert uploads.deliver(task_id) == {"expired": True, "task_id": task_id}
    assert (uploads.worked, uploads.db.all(Receipt), uploads.locks) == ([], [], {})


@pytest.mark.parametrize(("args", "over"), [
    ((), {"file_name": "other.xml"}), ((), {"project_id": "another"}), (("run-1",), {}), ((), {"as_task": str(uuid.UUID(int=7))}),
], ids=["another file", "an added field", "positional", "another task"])
def test_a_message_that_is_not_the_accepted_one_is_refused_and_the_upload_can_still_be_resumed(args, over, uploads):
    task_id = uploads.accept()
    with pytest.raises(ValueError, match="does not match its"):
        uploads.deliver(task_id, *args, **over)
    assert (uploads.worked, uploads.row(task_id).state, list(uploads.objects), uploads.locks) == ([], "pending", [task_id], {})
    assert uploads.deliver(task_id) == "ingested"


def test_a_receipt_of_the_other_kind_of_upload_is_refused(uploads):
    task_id = uploads.accept(kind="batch")
    with pytest.raises(ValueError, match="metadata does not match"):
        uploads.deliver(task_id)
    assert uploads.worked == []


@pytest.mark.parametrize("gone", [False, True], ids=["switched off", "deleted"])
def test_an_upload_for_a_project_that_no_longer_takes_any_ends_and_says_why(gone, uploads):
    project = uuid.uuid4()
    if not gone:
        uploads.db.add(Project(id=project, name="Old", slug="old", is_active=False))
    task_id = uploads.accept(project_id=project)
    assert uploads.deliver(task_id) == {"refused": True, "task_id": task_id}
    row = uploads.row(task_id)
    assert (row.state, row.status_payload["error"]) == (
        "failed", {"code": "project_unavailable", "message": "The upload project is no longer active."})
    assert (uploads.worked, uploads.objects, row.completed_at is not None) == ([], {}, True)


def test_bytes_that_are_not_the_accepted_ones_are_not_ingested(uploads):
    task_id = uploads.accept()
    uploads.objects[task_id] = REPORT.replace(b"pays", b"pray")
    with pytest.raises(ValueError, match="content does not match its receipt"):
        uploads.deliver(task_id)
    row = uploads.row(task_id)
    assert (uploads.worked, row.state, row.payload_ready_at, list(uploads.objects), uploads.locks) == ([], "pending", None, [task_id], {})


@pytest.mark.parametrize("lost", ["closed", "invalidated"])
def test_a_worker_that_lost_its_lock_cannot_say_how_the_upload_ended(lost, uploads):
    task_id = uploads.accept()
    uploads.during = lambda running: setattr(uploads.locks[running], lost, True)
    with pytest.raises(RuntimeError, match="lock connection was lost"):
        uploads.deliver(task_id)
    assert (uploads.row(task_id).state, list(uploads.objects)) == ("ingesting", [task_id])
    uploads.during = lambda _running: None
    assert uploads.deliver(task_id) == "ingested", "the next delivery takes it up again"


def test_a_worker_cannot_write_the_status_of_an_upload_it_did_not_claim(uploads):
    task_id, other = uploads.accept(), uploads.accept()
    uploads.during = lambda _running: run_async(set_status(other, state="failed"))
    with pytest.raises(RuntimeError, match="does not match the claimed receipt"):
        uploads.deliver(task_id)
    assert (uploads.row(task_id).state, uploads.row(other).state) == ("ingesting", "pending")


def test_an_upload_has_ended_well_even_when_its_bytes_cannot_be_deleted_yet(uploads):
    task_id = uploads.accept()
    uploads.stuck = {task_id}
    assert uploads.deliver(task_id) == "ingested"
    row = uploads.row(task_id)
    assert (row.state, row.payload_deleted_at, row.storage_key, uploads.locks) == ("succeeded", None, task_id, {})
    uploads.stuck = set()
    assert uploads.sweep() == {"cleaned": 1, "failed": 0, "expired": 0} and uploads.objects == {}


# ── the hourly sweep ─────────────────────────────────────────────────────────


def test_the_sweep_deletes_what_has_ended_and_never_what_is_still_to_be_done(uploads):
    old = datetime.now(timezone.utc) - timedelta(days=400)
    waiting = uploads.accept(created_at=old)
    working = uploads.accept(created_at=old, state="ingesting", payload_ready_at=old)
    recent, expired = uploads.finished(29.9), uploads.finished(30.1, cleaned=30)
    late = uploads.finished(3, cleaned=2)  # its bytes arrived again after a lost answer from the store
    assert uploads.sweep() == {"cleaned": 3, "failed": 0, "expired": 1}
    assert {str(row.task_id) for row in uploads.db.all(Receipt)} == {waiting, working, recent, late}
    assert (set(uploads.objects), expired in uploads.objects) == ({waiting, working}, False)


def test_a_receipt_stays_until_its_bytes_are_really_gone_and_does_not_stop_the_others(uploads):
    stuck, other = uploads.finished(90), uploads.finished(80)
    uploads.stuck = {stuck}
    assert uploads.sweep() == {"cleaned": 1, "failed": 1, "expired": 1}
    assert [str(row.task_id) for row in uploads.db.all(Receipt)] == [stuck] and list(uploads.objects) == [stuck]
    uploads.stuck = set()
    assert uploads.sweep() == {"cleaned": 1, "failed": 0, "expired": 1}
    assert uploads.db.all(Receipt) == [] and uploads.objects == {}
    assert other in uploads.deleted


def test_the_sweep_takes_turns_and_starts_with_what_was_never_deleted(uploads):
    uploads.accept()  # still waiting for a worker: it takes no turn
    long_ago, never, lately = uploads.finished(9, cleaned=8), uploads.finished(1), uploads.finished(9, cleaned=2)
    assert [uploads.sweep(limit=0)["cleaned"] for _ in range(3)] == [1, 1, 1], "at least one each time"
    assert uploads.deleted == [never, long_ago, lately]


def test_one_sweep_never_takes_more_than_a_hundred(uploads):
    for _ in range(101):
        uploads.finished(1)
    assert uploads.sweep(limit=1000) == {"cleaned": 100, "failed": 0, "expired": 0}


# ── an operator gives up on an upload ────────────────────────────────────────


def test_an_operator_can_end_a_stranded_upload_and_a_late_message_does_nothing(uploads):
    task_id = uploads.accept(state="ingesting")
    assert uploads.db.run(custody.abandon_upload(task_id, confirmation_task_id=task_id)) is True
    row = uploads.row(task_id)
    assert (row.state, row.status_payload["error"]["code"], uploads.locks) == ("failed", "operator_abandoned", {})
    assert uploads.deliver(task_id) == {"duplicate": True, "task_id": task_id} and uploads.worked == []


def test_an_upload_is_not_given_up_by_mistake(uploads):
    waiting, running, done = uploads.accept(), uploads.accept(state="ingesting"), uploads.finished(1)
    held = uploads.db.run(custody.acquire_upload_lock(running))
    with pytest.raises(ValueError, match="Confirmation must match"):
        uploads.db.run(custody.abandon_upload(waiting, confirmation_task_id=running))
    with pytest.raises(RuntimeError, match="upload is active"):
        uploads.db.run(custody.abandon_upload(running, confirmation_task_id=running))
    for nothing_to_stop in (done, str(uuid.uuid4())):
        assert uploads.db.run(custody.abandon_upload(nothing_to_stop, confirmation_task_id=nothing_to_stop)) is False
    assert [uploads.row(one).state for one in (waiting, running, done)] == ["pending", "ingesting", "succeeded"]
    assert uploads.locks == {running: held}
