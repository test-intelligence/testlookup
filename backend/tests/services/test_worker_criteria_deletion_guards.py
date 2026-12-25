"""The criteria-deletion worker on real job rows: what it refuses, and what it leaves behind.

Jobs, runs, holds records and the settings audit log are real rows in SQLite. Replaced: the object store
(a dictionary), the archive builder, and the cross-store deletion of one run (here the run's row goes).
"""
from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text, update

from app.models.postgres import DeletionJob, SettingsAuditLog
from app.models.postgres import TestRun as RunRow
from app.services import retention_export_service as exports
from app.services.deletion_job_service import candidate_hash
from app.services.retention_hold_service import HoldRef
from app.worker import tasks
from tests.test_retention_export_service import MemStorage
from tests.worker_session_fakes import WholeWorkerDb

ARCHIVE = "exports/job.zip"


class World:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.db = WholeWorkerDb(monkeypatch)
        self.project = self.db.project("shop")
        self.storage = MemStorage()
        self.undeletable: set[uuid.UUID] = set()
        self.refreshed: list[uuid.UUID] = []

        async def nothing_blocks(_db: Any, **_kw: Any) -> list[str]:
            return []

        async def delete(db: Any, *, run: RunRow, **_kw: Any) -> dict[str, Any]:
            if run.id in self.undeletable:
                raise ConnectionError("mongo down")
            await db.delete(run)
            return {"postgres": {"runs": 1, "cases": 3}}

        async def no_documents(*_a: Any, **_kw: Any) -> int:
            return 0

        async def refresh(project_id: uuid.UUID) -> None:
            self.refreshed.append(project_id)

        monkeypatch.setattr("app.db.mongo.get_mongo_db", lambda: object())
        monkeypatch.setattr("app.db.storage.get_storage_provider", lambda: self.storage)
        monkeypatch.setattr("app.services.run_deletion_service.execution_blockers", nothing_blocks)
        monkeypatch.setattr("app.services.run_deletion_service.perform_run_deletion", delete)
        monkeypatch.setattr("app.services.semantic_search.purge_run_documents", no_documents)
        monkeypatch.setattr("app.services.cache_service.bump_analytics_epoch", refresh)

    def runs(self, count: int) -> list[uuid.UUID]:
        ids = [uuid.uuid4() for _ in range(count)]
        self.db.add(*(RunRow(id=run, project_id=self.project, build_number=f"b{n}", status="PASSED")
                      for n, run in enumerate(ids)))
        return ids

    def job(self, runs: list[uuid.UUID], **fields: Any) -> uuid.UUID:
        row = DeletionJob(**{
            "id": uuid.uuid4(), "project_id": self.project, "job_kind": "criteria", "status": "queued",
            "resolved_run_ids": [str(run) for run in runs], "candidate_hash": candidate_hash(runs), **fields})
        job_id = row.id
        self.db.add(row)
        return job_id

    def deliver(self, job: uuid.UUID, project: uuid.UUID | None = None) -> dict[str, Any]:
        return tasks.execute_criteria_deletion_task.apply(args=[str(job), str(project or self.project), None]).get()

    def left(self) -> set[uuid.UUID]:
        return {run.id for run in self.db.all(RunRow)}

    def record(self, job: uuid.UUID) -> DeletionJob:
        [row] = self.db.all(DeletionJob, DeletionJob.id == job)
        return row

    def audited(self) -> list[str]:
        return [row.action for row in self.db.all(SettingsAuditLog)]


@pytest.fixture
def world(monkeypatch):
    world = World(monkeypatch)
    yield world
    world.db.close()


# ── a job is executed once, for its own project, on the set that was confirmed ─


@pytest.mark.parametrize("status", ["running", "completed", "awaiting_collection", "failed"])
def test_a_second_delivery_of_a_started_job_deletes_nothing(status, world):
    runs = world.runs(2)
    answer = world.deliver(world.job(runs, status=status))
    assert answer["executed"] is False and status in answer["reason"]
    assert world.left() == set(runs) and world.refreshed == []


def test_a_second_delivery_of_a_finished_run_deletion_keeps_what_the_first_one_recorded(world):
    [run] = world.runs(1)
    job = world.job([run], job_kind="single_entity", status="running")
    message = [str(run), str(job)]
    assert tasks.delete_run_everywhere.apply(args=message).get()["deleted"] is True
    assert tasks.delete_run_everywhere.apply(args=message).get() == {"deleted": False, "reason": "already_absent"}
    record = world.record(job)
    assert (record.status, record.error, record.counts) == ("completed", None, {"postgres": {"runs": 1, "cases": 3}})
    assert world.left() == set() and world.refreshed == [world.project]


def test_a_job_of_another_project_or_with_a_changed_set_is_not_executed(world):
    runs = world.runs(2)
    job = world.job(runs)
    assert world.deliver(job, project=world.db.project("bank")) == {"executed": False, "reason": "Deletion job not found"}
    swapped = world.job(runs, candidate_hash=candidate_hash(runs[:1]))
    assert "no longer matches its hash" in world.deliver(swapped)["reason"]
    assert world.left() == set(runs)
    assert {world.record(job).status, world.record(swapped).status} == {"queued"}


def test_one_run_that_cannot_be_deleted_is_named_and_the_others_still_go(world):
    first, stuck, last = world.runs(3)
    world.undeletable = {stuck}
    job = world.job([first, stuck, last])
    assert world.deliver(job) == {"executed": True, "status": "partial", "requested": 3, "deleted": 2, "failed": 1}
    record = world.record(job)
    assert (record.status, record.error) == ("partial", f"{stuck}: mongo down")
    assert set(record.resolved_run_ids) == {str(first), str(last)}, "the record names the runs that really went"
    assert record.counts == {"postgres": {"runs": 2, "cases": 6}}
    assert world.left() == {stuck} and world.refreshed == [world.project]


# ── export before delete ─────────────────────────────────────────────────────


def _outcome(runs: list[uuid.UUID]) -> exports.ExportOutcome:
    return exports.ExportOutcome(
        location=ARCHIVE, manifest_sha256="ab" * 32, archive_sha256="cd" * 32, bytes=1234, file_count=2,
        signing={"state": "unsigned"}, run_ids_archived=list(runs), run_ids_excluded=[], missing_run_ids=[], holds=[],
        objects_not_archived=0)


def _export(monkeypatch: pytest.MonkeyPatch, then: Any) -> None:
    async def run_export(_db: Any, *, run_ids: list[uuid.UUID], on_written: Any, **_kw: Any) -> Any:
        await on_written(ARCHIVE)
        return await then(run_ids)

    monkeypatch.setattr(exports, "run_export", run_export)


EXPORTED = {"export_tier": "evidence", "export_target": "retain"}


def test_a_job_failed_while_its_archive_was_built_deletes_nothing(world, monkeypatch):
    runs = world.runs(2)
    job = world.job(runs, **EXPORTED)

    async def the_janitor_gave_up(run_ids: list[uuid.UUID]) -> exports.ExportOutcome:
        async with world.db.session() as session:
            await session.execute(update(DeletionJob).values(status="failed", error="interrupted"))
            await session.commit()
        return _outcome(run_ids)

    _export(monkeypatch, the_janitor_gave_up)
    assert world.deliver(job) == {"executed": False, "status": "failed"}
    record = world.record(job)
    assert (record.status, record.error, record.export_verified_at) == ("failed", "interrupted", None)
    assert world.left() == set(runs) and world.audited() == []


@pytest.mark.parametrize("audit_log", [True, False], ids=["", "with a broken audit log"])
def test_a_failed_export_fails_the_job_and_records_the_holds_it_met(audit_log, world, monkeypatch):
    runs = world.runs(2)
    job = world.job(runs, **EXPORTED)
    hold = HoldRef(id=uuid.uuid4(), entity_type="run", entity_id=runs[0], entity_label="b0", reason="audit",
                   expires_at=None)

    async def too_big(_runs: list[uuid.UUID]) -> Any:
        failed = exports.ExportFailed("build", error_type="MemoryError")
        failed.holds, failed.held_run_ids = [hold], [str(runs[0])]
        raise failed

    _export(monkeypatch, too_big)
    if not audit_log:
        async def drop() -> None:
            async with world.db.engine.begin() as connection:
                await connection.execute(text("DROP TABLE settings_audit_log"))

        world.db.run(drop())
    assert world.deliver(job) == {"executed": False, "status": "failed"}
    record = world.record(job)
    assert record.status == "failed" and "othing was deleted" in record.error
    assert record.export_meta["failure"] == "build"
    assert (record.holds_honoured["runs_kept"], record.holds_honoured["run_ids_kept"]) == (1, [str(runs[0])])
    assert record.holds_honoured["holds"][0]["reason"] == "audit"
    assert world.left() == set(runs)
    if audit_log:
        assert world.audited() == ["export_failed"]


@pytest.mark.parametrize("fault", [None, "storage", "database"])
def test_a_collected_archive_is_forgotten_only_once_it_is_gone(fault, world, monkeypatch):
    from app.services import deletion_job_service

    runs = world.runs(1)
    stamp = tasks.datetime.now(tasks.timezone.utc)
    job = world.job(runs, export_tier="full", export_target="collect", export_location=ARCHIVE,
                    export_verified_at=stamp, acknowledged_at=stamp, export_meta={})
    world.storage.objects[("compliance", ARCHIVE)] = b"zip"

    async def refuse(*_a: Any, **_kw: Any) -> None:
        raise ConnectionError(fault)

    if fault == "storage":
        monkeypatch.setattr(world.storage, "delete_object", refuse)
    if fault == "database":
        monkeypatch.setattr(deletion_job_service, "stage_clear_export_location", refuse)
    assert world.deliver(job)["status"] == "completed", "the runs are gone whatever happens to the archive"
    assert world.left() == set()
    assert world.record(job).export_location == (ARCHIVE if fault else None), "the janitor retries what is left"
