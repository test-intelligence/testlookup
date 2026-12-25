"""Deleting a project's data by request, and the archive that must exist first.

The routes run in the real app on a real (SQLite) session; the export runs the
real archive builder. The rule under test is the same in both: a refusal or an
unproven archive leaves the project exactly as it was.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.postgres import DeletionJob, InstanceRetentionPolicy, ProjectRetentionPolicy, User, UserRole
from app.services import compliance_signing, deletion_job_service, retention_hold_service
from app.services import retention_export_content as content
from app.services import retention_export_service as export
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save
from tests.worker_task_fakes import LockRedis, TaskDb

NOW = datetime(2026, 11, 2, 12, tzinfo=timezone.utc)


# ── the routes ───────────────────────────────────────────────────────────────


@pytest.fixture
async def world(monkeypatch):
    from app.worker import tasks

    async with database(ProjectRetentionPolicy, InstanceRetentionPolicy, DeletionJob) as sessions:
        async with running_app(sessions, monkeypatch, LockRedis()) as client:
            project = await make_project(sessions, name="Payments")
            box = SimpleNamespace(
                client=client, sessions=sessions, project=project, purges=[], deletions=[], broker_error=None,
                admin=await make_user(sessions, UserRole.ADMIN, project))

            def dispatch(*args: Any) -> None:
                box.deletions.append(args)
                if box.broker_error:
                    raise box.broker_error

            monkeypatch.setattr(tasks.run_retention_purges, "apply_async", lambda *, kwargs: box.purges.append(kwargs))
            monkeypatch.setattr(tasks.execute_criteria_deletion_task, "delay", dispatch)
            yield box


async def _post(world: Any, path: str, body: dict[str, Any], *, project: Any = None, user: User | None = None) -> Any:
    target = (project or world.project).id
    return await world.client.post(f"/api/v1/projects/{target}/{path}", json=body, headers=auth(user or world.admin))


async def _policy(world: Any, project: Any, *, enabled: bool) -> None:
    await save(world.sessions, ProjectRetentionPolicy(project_id=project.id, enabled=enabled))


async def test_a_purge_needs_the_exact_name_and_an_enabled_policy(world):
    confirm = {"confirmation_name": "Payments"}
    assert (await _post(world, "retention-policy/purge", confirm)).status_code == 409
    await _policy(world, world.project, enabled=True)
    for wrong in ("payments", "Payments "):
        assert (await _post(world, "retention-policy/purge", {"confirmation_name": wrong})).status_code == 422
    assert world.purges == []
    answer = await _post(world, "retention-policy/purge", confirm)
    assert (answer.status_code, answer.json()) == (202, {"queued": True})
    assert world.purges == [{"project_id": str(world.project.id)}], "only the named project is purged"


async def test_an_archived_project_is_not_purged(world):
    archived = await make_project(world.sessions, name="Old", is_active=False)
    await _policy(world, archived, enabled=True)
    answer = await _post(world, "retention-policy/purge", {"confirmation_name": "Old"}, project=archived)
    assert answer.status_code == 404 and world.purges == []


@pytest.mark.parametrize("path, body", [
    ("retention-policy/purge", {"confirmation_name": "Payments"}), ("retention-policy/preview", {}),
    ("deletion/execute", {"confirmation_name": "Payments", "job_id": str(uuid.uuid4())}),
])
async def test_a_project_lead_may_not_delete_data(path, body, world):
    lead = await make_user(world.sessions, UserRole.QA_LEAD, world.project)
    assert (await _post(world, path, body, user=lead)).status_code == 403
    assert world.purges == [] and world.deletions == []


async def test_a_preview_says_what_was_not_measured(world, monkeypatch):
    seen: list[dict[str, Any]] = []

    async def run_purge(_db: Any, **kwargs: Any) -> dict[str, Any]:
        seen.append(kwargs)
        counts = dict.fromkeys(("test_cases", "event_archive_rows", "audit_rows", "compliance_packs_expired"), 0)
        return {"cutoffs": {"runs": NOW}, "candidates": {**counts, "runs": 3, "minio_objects": 0, "search_index_documents": None},
                "unmeasured": ["search_index_documents"], "references_broken": [], "references_measured": False}

    monkeypatch.setattr("app.services.retention_service.run_purge", run_purge)
    answer = await _post(world, "retention-policy/preview", {})
    assert answer.status_code == 200
    body = answer.json()
    assert (body["candidates"]["runs"], body["candidates"]["search_index_documents"]) == (3, None)
    assert (body["unmeasured"], body["references_measured"]) == (["search_index_documents"], False)
    assert seen == [{"project_id": world.project.id, "mode": "preview"}]


async def _job(world: Any, project: Any, **values: Any) -> uuid.UUID:
    runs = [str(uuid.uuid4()), str(uuid.uuid4())]
    job = DeletionJob(**{"id": uuid.uuid4(), "project_id": project.id, "job_kind": "criteria", "status": "previewed",
                         "resolved_run_ids": runs, "candidate_hash": deletion_job_service.candidate_hash(runs),
                         **values})
    await save(world.sessions, job)
    return job.id


async def _status(world: Any, job_id: uuid.UUID) -> str:
    async with world.sessions() as db:
        return (await db.get(DeletionJob, job_id)).status


def _execute(job_id: uuid.UUID, name: str = "Payments") -> dict[str, Any]:
    return {"job_id": str(job_id), "confirmation_name": name}


async def test_a_previewed_set_is_executed_once(world):
    job_id = await _job(world, world.project)
    first = await _post(world, "deletion/execute", _execute(job_id))
    assert first.status_code == 202 and first.json()["run_count"] == 2
    assert world.deletions == [(str(job_id), str(world.project.id), str(world.admin.id))]
    assert await _status(world, job_id) == "queued"
    assert (await _post(world, "deletion/execute", _execute(job_id))).status_code == 409
    assert len(world.deletions) == 1


async def test_a_refused_execution_deletes_nothing_and_leaves_the_preview(world):
    other = await make_project(world.sessions, name="Other")
    foreign, drifted = await _job(world, other), await _job(world, world.project, candidate_hash="0" * 64)
    own = await _job(world, world.project)
    answers = [(await _post(world, "deletion/execute", body)).status_code for body in (
        _execute(foreign), _execute(uuid.uuid4()), _execute(drifted), _execute(own, "payments"))]
    assert answers == [404, 404, 409, 422]
    assert world.deletions == []
    assert [await _status(world, job) for job in (foreign, drifted, own)] == ["previewed"] * 3


async def test_a_dead_broker_still_accepts_because_the_queued_row_is_relayed(world):
    world.broker_error = ConnectionError("broker down")
    job_id = await _job(world, world.project)
    assert (await _post(world, "deletion/execute", _execute(job_id))).status_code == 202
    assert await _status(world, job_id) == "queued"


# ── the archive that must be proven before anything is deleted ───────────────


PROJECT, RUN = uuid.uuid4(), uuid.uuid4()


class Store:
    """An object store whose write or re-read can fail."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.write_error: Exception | None = None
        self.read_errors: list[Exception] = []

    async def put_object_stream(self, key: str, spool: Any, **_kw: Any) -> None:
        if self.write_error:
            raise self.write_error
        spool.seek(0)
        self.objects[key] = spool.read()

    async def stream_object(self, key: str, bucket: str | None = None) -> Any:
        if self.read_errors:
            raise self.read_errors.pop(0)
        yield self.objects[key]

    async def delete_object(self, key: str, bucket: str | None = None) -> None:
        self.objects.pop(key, None)


class StorageRefused(Exception):
    def __init__(self, status: int) -> None:
        self.response = {"ResponseMetadata": {"HTTPStatusCode": status}}


@pytest.fixture
def archive(monkeypatch):
    box = SimpleNamespace(store=Store(), waits=[], members_error=None, db=None)

    async def no_holds(*_a: Any, **_kw: Any) -> dict[Any, Any]:
        return {}

    async def members(*_a: Any, **_kw: Any) -> Any:
        if box.members_error:
            raise box.members_error
        yield "runs.json", b"[]"

    async def no_keys(_db: Any) -> dict[str, str]:
        return {}

    async def no_key(*_a: Any, **_kw: Any) -> None:
        return None

    class Session:
        async def execute(self, _statement: Any) -> Any:
            return SimpleNamespace(all=lambda: [(RUN,)])

    monkeypatch.setattr(retention_hold_service, "holds_covering_runs", no_holds)
    monkeypatch.setattr(content, "run_members", members)
    monkeypatch.setattr(compliance_signing, "public_keys", no_keys)
    monkeypatch.setattr(compliance_signing, "active_signing_key", no_key)
    box.db = Session()
    return box


async def _export(archive: Any, **extra: Any) -> Any:
    async def sleep(seconds: float) -> None:
        archive.waits.append(seconds)

    return await export.run_export(
        archive.db, job_id=uuid.uuid4(), project_id=PROJECT, run_ids=[RUN], mongo=None, storage=archive.store,
        choice={"tier": "summary", "target": "collect"}, now=NOW, sleep=sleep, **{"deletion": {}, **extra})


@pytest.mark.parametrize("error, waits, reason", [
    (StorageRefused(503), [30, 60], "storage did not answer"), (asyncio.TimeoutError(), [30, 60], "did not answer"),
    (StorageRefused(403), [], "storage refused the read"), (KeyError("gone"), [], "storage refused the read"),
])
async def test_an_archive_that_cannot_be_read_back_is_a_failed_export(error, waits, reason, archive, monkeypatch):
    monkeypatch.setattr(export, "EXPORT_VERIFY_ATTEMPTS", 3)
    archive.store.read_errors = [error] * 5
    with pytest.raises(export.ExportFailed) as failed:
        await _export(archive)
    assert failed.value.code == "unverified" and reason in failed.value.message
    assert archive.waits == waits, "only an outage is worth waiting for"
    assert archive.store.objects == {}, "an unproven archive is not left behind"


@pytest.mark.parametrize("break_it, code", [
    (lambda box, mp: setattr(box, "members_error", RuntimeError("row of a customer")), "build"),
    (lambda box, mp: setattr(box.store, "write_error", ConnectionError("row of a customer")), "write"),
    (lambda box, mp: mp.setattr(compliance_signing, "public_keys", _broken), "unverified"),
    (lambda box, mp: mp.setattr(export, "deletion_document", _broken), "build"),
])
async def test_every_failed_step_names_its_kind_and_not_the_data(break_it, code, archive, monkeypatch):
    break_it(archive, monkeypatch)
    with pytest.raises(export.ExportFailed) as failed:
        await _export(archive, deletion=None if code == "build" else {})
    assert failed.value.code == code and "customer" not in failed.value.message
    assert archive.store.objects == {}


async def _broken(*_a: Any, **_kw: Any) -> None:
    raise RuntimeError("row of a customer")


@pytest.mark.parametrize("result, reason", [
    ({"chain": "broken", "signature": "valid"}, "chain broken"),
    ({"chain": "intact", "manifest_matches_record": False, "signature": "valid"}, "digest mismatch"),
    ({"chain": "intact", "manifest_matches_record": True, "signature": "invalid"}, "signature invalid"),
    ({"chain": "intact", "signature": "unsigned"}, "not verified"),
])
def test_the_reason_an_archive_was_not_verified(result, reason):
    assert export._unverified_reason(result) == reason


def test_the_deletion_record_names_the_person_never_the_address_and_only_in_its_project(monkeypatch):
    db = TaskDb(["projects", "users", "deletion_jobs"], monkeypatch)
    try:
        pid, other, person, job_id = db.project("a"), db.project("b"), uuid.uuid4(), uuid.uuid4()
        db.add(User(id=person, email="dana@example.test", username="dana", full_name="Dana Q", hashed_password="x",
                    role="ADMIN"),
               DeletionJob(id=job_id, project_id=pid, job_kind="criteria", status="running",
                           criteria={"older_than_days": 90}, candidate_hash="h" * 64, requested_at=NOW,
                           requested_by_id=person))

        async def read(project_id: uuid.UUID) -> dict[str, Any]:
            async with db.session() as session:
                return await export.deletion_document(session, job_id=job_id, project_id=project_id)

        document = db.run(read(pid))
        assert document == {
            "project_name": "Project a", "criteria": {"older_than_days": 90}, "candidate_hash": "h" * 64,
            "requested_by": {"id": str(person), "name": "Dana Q"}, "requested_at": NOW.isoformat()}
        assert db.run(read(other)) == {}
    finally:
        db.close()
