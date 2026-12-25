"""Retention, deletion jobs and personal data: what a refused change or a queue that is down leaves behind."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.postgres import (
    AccessAuditLog,
    CompliancePack,
    DeletionJob,
    InstanceRetentionPolicy,
    ProjectActivityEvent,
    ProjectRetentionPolicy,
    Release,
    RetentionHold,
    SettingsAuditLog,
    SubjectErasureRequest,
    SubjectRightsJob,
    TestCase,
    TestRun,
    UserRole,
)
from app.services import retention_service, storage_accounting_service, subject_rights_job_service
from app.services.deletion_job_service import candidate_hash
from app.worker import tasks
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

MANIFEST = "ab" * 32


@pytest.fixture
async def sessions():
    async with database(
            CompliancePack, DeletionJob, InstanceRetentionPolicy, ProjectRetentionPolicy, Release, RetentionHold,
            SubjectErasureRequest, SubjectRightsJob, TestCase, TestRun) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions, name="Payments")


@pytest.fixture
async def admin(sessions):
    return await make_user(sessions, UserRole.ADMIN, full_name="Ada")


@pytest.fixture
async def lead(sessions, project):
    return await make_user(sessions, UserRole.QA_LEAD, project)


@pytest.fixture
def queue_down(monkeypatch):
    """The broker refuses every job; the list says which were offered to it."""
    offered = []

    def _refuse(name):
        def send(*args, **kwargs):
            offered.append((name, *(args or kwargs["args"])))
            raise ConnectionError("broker down")
        return send

    monkeypatch.setattr(tasks.execute_criteria_deletion_task, "delay", _refuse("deletion"))
    monkeypatch.setattr(tasks.erase_subject_data, "apply_async", _refuse("erasure"))
    monkeypatch.setattr(tasks.export_subject_data, "apply_async", _refuse("export"))
    return offered


async def _rows(sessions, model):
    async with sessions() as db:
        return (await db.execute(select(model))).scalars().all()


async def _reload(sessions, row):
    async with sessions() as db:
        return await db.get(type(row), row.id)


def _path(project, rest):
    return f"/api/v1/projects/{getattr(project, 'id', project)}/{rest}"


# ── the policy ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("change, detail", [
    ({"inherit": ["colour"]}, "unknown_inherit_field"),
    ({"runs_days": 60, "inherit": ["runs_days"]}, "inherit_conflict"),
    ({"pause_days": 3, "resume": True}, "pause_conflict"),
    ({"runs_days": 3000}, "audit_days must be >= runs_days"),
])
async def test_a_policy_change_that_breaks_a_rule_names_it_and_stores_nothing(
        client, sessions, project, admin, lead, change, detail):
    first = await client.put(_path(project, "retention-policy"), json={"runs_days": 120}, headers=auth(admin))
    assert (first.status_code, first.json()["runs_days"]) == (200, 120)

    refused = await client.put(
        _path(project, "retention-policy"), json={"enabled": True, **change}, headers=auth(admin))

    assert refused.status_code == 422
    answer = refused.json()["detail"]
    assert detail in (answer["code"] if isinstance(answer, dict) else answer)
    stored = (await client.get(_path(project, "retention-policy"), headers=auth(lead))).json()
    assert (stored["enabled"], stored["runs_days"], stored["purge_paused_until"]) == (False, 120, None)
    assert len(await _rows(sessions, SettingsAuditLog)) == 1


async def test_only_an_administrator_changes_the_policy(client, sessions, project, lead):
    answer = await client.put(_path(project, "retention-policy"), json={"runs_days": 40}, headers=auth(lead))

    assert answer.status_code == 403
    assert await _rows(sessions, ProjectRetentionPolicy) == []


async def test_a_dry_run_names_the_holds_and_the_floor_that_keep_runs(client, project, admin, monkeypatch):
    hold_id = uuid.uuid4()

    async def run_purge(_db, *, project_id, mode):
        assert (project_id, mode) == (project.id, "preview")
        counts = dict.fromkeys(
            ("runs", "test_cases", "minio_objects", "event_archive_rows", "audit_rows", "compliance_packs_expired"), 0)
        return {
            "cutoffs": {}, "candidates": counts,
            "holds": {"project_held": False, "runs_kept": 4, "packs_kept": 0, "active": [{
                "hold_id": str(hold_id), "entity_type": "release", "entity_label": "release 2.0", "reason": "audit",
                "runs_kept": 4, "packs_kept": 0}]},
            "floor": {"keep_last_runs": 10, "runs_kept": 6, "latest_passed_kept": True, "suites_kept": 1},
        }

    monkeypatch.setattr(retention_service, "run_purge", run_purge)

    body = (await client.post(_path(project, "retention-policy/preview"), headers=auth(admin))).json()

    assert body["holds"]["runs_kept"] == 4
    assert [(hold["hold_id"], hold["reason"]) for hold in body["holds"]["active"]] == [(str(hold_id), "audit")]
    assert body["floor"] == {"keep_last_runs": 10, "runs_kept": 6, "latest_passed_kept": True, "suites_kept": 1}


# ── what the project's data takes up ─────────────────────────────────────────


async def test_the_storage_figure_is_this_projects_and_says_which_store_did_not_answer(
        client, sessions, project, admin, lead, monkeypatch):
    other = await make_project(sessions)
    run = await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=project.id, build_number="1", status="PASSED", minio_prefix="runs/one/"))
    await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=other.id, build_number="1", status="PASSED", minio_prefix="runs/two/"))
    await save(sessions, TestCase(
        id=uuid.uuid4(), test_run_id=run.id, test_fingerprint="f", test_name="t", status="PASSED"))
    objects = {"runs/one/report.json": 700, "runs/two/report.json": 9000}

    async def list_objects(prefix, bucket=None):
        return [{"Key": key, "Size": size} for key, size in objects.items() if key.startswith(prefix)]

    class NoDocuments:
        def __getitem__(self, _name):
            raise ConnectionError("documents are down")

    monkeypatch.setattr(
        storage_accounting_service, "get_storage_provider", lambda: SimpleNamespace(list_objects=list_objects))
    monkeypatch.setattr(storage_accounting_service, "get_mongo_db", NoDocuments)

    answer = await client.get(_path(project, "storage"), headers=auth(admin))

    assert answer.status_code == 200
    body = answer.json()
    stores = {store["store"]: (store["measured"], store["bytes"], store["items"]) for store in body["stores"]}
    assert stores == {
        "object_storage": (True, 700, 1), "postgres": (True, None, 2),
        "mongo": (False, None, None), "reports": (False, None, None)}
    assert (body["total_bytes"], body["fully_measured"]) == (700, False)
    assert (await client.get(_path(project, "storage"), headers=auth(lead))).status_code == 403
    assert (await client.get(_path(uuid.uuid4(), "storage"), headers=auth(admin))).status_code == 404


# ── deletion jobs ────────────────────────────────────────────────────────────


async def _job(sessions, project, **values):
    runs = [str(uuid.uuid4()) for _ in range(3)]
    now = datetime.now(timezone.utc)
    return await save(sessions, DeletionJob(**{
        "id": uuid.uuid4(), "project_id": project.id, "job_kind": "criteria", "status": "completed",
        "requested_at": now, "resolved_run_ids": runs, "candidate_hash": candidate_hash(runs), **values}))


def _waiting(**values):
    """A job whose verified archive waits for the administrator."""
    now = datetime.now(timezone.utc)
    return {
        "status": "awaiting_collection", "export_tier": "evidence", "export_target": "collect", "export_bytes": 12,
        "export_manifest_sha256": MANIFEST, "export_location": "archives/secret-place.zip",
        "export_verified_at": now, "collect_expires_at": now + timedelta(hours=5), **values}


async def test_deletion_jobs_are_listed_newest_first_with_what_their_archive_holds(
        client, sessions, project, admin, lead):
    now = datetime.now(timezone.utc)
    other = await make_project(sessions)
    foreign = await _job(sessions, other)
    old = await _job(sessions, project, requested_at=now - timedelta(days=2),
                     export_meta={"estimates": {"tiers": [{"tier": "full", "archive_bytes": 5}]}})
    new = await _job(sessions, project, **_waiting(requested_at=now - timedelta(days=1), export_meta={
        "run_count": 2, "file_count": 7, "objects_not_archived": 1, "missing_run_ids": ["m"],
        "run_ids_excluded": ["held"], "signing": {"state": "signed"}}))

    listed = await client.get(_path(project, "deletion/jobs"), headers=auth(admin))
    newest = await client.get(_path(project, "deletion/jobs"), params={"limit": 1}, headers=auth(admin))
    one = await client.get(_path(project, f"deletion/jobs/{new.id}"), headers=auth(admin))

    body = listed.json()
    assert ([job["id"] for job in body["jobs"]], body["total"]) == ([str(new.id), str(old.id)], 2)
    assert ([job["id"] for job in newest.json()["jobs"]], newest.json()["total"]) == ([str(new.id)], 2)
    assert [job["export_summary"] for job in body["jobs"]] == [{
        "run_count": 2, "file_count": 7, "objects_not_archived": 1, "missing_runs": 1, "excluded_runs": 1,
        "signing_state": "signed"}, None]
    assert one.json() == body["jobs"][0]
    assert "secret-place" not in listed.text + one.text
    for path in ("deletion/jobs", f"deletion/jobs/{new.id}"):
        assert (await client.get(_path(project, path), headers=auth(lead))).status_code == 403
    for unknown in (foreign.id, uuid.uuid4()):
        missing = await client.get(_path(project, f"deletion/jobs/{unknown}"), headers=auth(admin))
        assert (missing.status_code, missing.json()["detail"]) == (404, "Deletion job not found")


async def test_a_deletion_that_already_ran_is_not_started_again_with_an_archive(
        client, sessions, project, admin, queue_down):
    done = await _job(sessions, project)
    body = {"job_id": str(done.id), "confirmation_name": "Payments", "export": {"tier": "full", "target": "retain"}}

    refused = await client.post(_path(project, "deletion/execute"), json=body, headers=auth(admin))
    nowhere = await client.post(_path(uuid.uuid4(), "deletion/execute"), json=body, headers=auth(admin))

    assert refused.status_code == 409 and "job is completed" in refused.json()["detail"]
    assert (nowhere.status_code, nowhere.json()["detail"]) == (404, "Project not found")
    stored = await _reload(sessions, done)
    assert (stored.status, stored.export_tier) == ("completed", None)
    assert queue_down == [] and await _rows(sessions, SettingsAuditLog) == []


async def test_an_archive_with_no_stored_file_is_not_counted_as_collected(client, sessions, project, admin):
    job = await _job(sessions, project, **_waiting(export_location=None))

    answer = await client.post(_path(project, f"deletion/jobs/{job.id}/collect"), headers=auth(admin))

    assert (answer.status_code, answer.json()["detail"]["code"]) == (502, "archive_unreadable")
    assert (await _reload(sessions, job)).collected_at is None
    assert await _rows(sessions, SettingsAuditLog) == []


async def test_a_confirmed_archive_is_queued_for_deletion_even_while_the_queue_is_down(
        client, sessions, project, admin, lead, queue_down):
    job = await _job(sessions, project, **_waiting(collected_at=datetime.now(timezone.utc), requested_by_id=lead.id))

    answer = await client.post(
        _path(project, f"deletion/jobs/{job.id}/acknowledge"), json={"manifest_sha256": MANIFEST}, headers=auth(admin))

    assert (answer.status_code, answer.json()["status"]) == (200, "queued")
    assert queue_down == [("deletion", str(job.id), str(project.id), str(lead.id))]
    stored = await _reload(sessions, job)
    assert (stored.status, stored.acknowledged_by_id) == ("queued", admin.id)
    assert [row.action for row in await _rows(sessions, SettingsAuditLog)] == ["export_acknowledged"]
    assert [event.event_type for event in await _rows(sessions, ProjectActivityEvent)] == [
        "retention.export_acknowledged"]


# ── holds ────────────────────────────────────────────────────────────────────


async def test_a_hold_needs_a_project_and_leaves_only_with_a_reason(client, sessions, project, admin):
    hold = {"entity_type": "project", "reason": "Regulator asked for it"}
    nowhere = await client.post(_path(uuid.uuid4(), "retention-holds"), json=hold, headers=auth(admin))
    assert (nowhere.status_code, nowhere.json()["detail"]) == (404, "Project not found")
    assert await _rows(sessions, RetentionHold) == []
    placed = (await client.post(_path(project, "retention-holds"), json=hold, headers=auth(admin))).json()

    refused = await client.post(
        _path(project, f"retention-holds/{placed['id']}/release"), json={"reason": "  x "}, headers=auth(admin))

    assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "reason_length")
    live = (await client.get(_path(project, "retention-holds"), headers=auth(admin))).json()
    assert [(item["id"], item["state"]) for item in live["items"]] == [(placed["id"], "live")]
    assert [event.event_type for event in await _rows(sessions, ProjectActivityEvent)] == ["retention_hold.placed"]


# ── a person's erasure and export ────────────────────────────────────────────


async def test_an_erasure_locks_the_account_and_waits_when_the_queue_is_down(
        client, sessions, project, admin, queue_down):
    person = await make_user(sessions, UserRole.TESTER, project)
    signed_in = auth(person)

    answer = await client.post(
        f"/api/v1/users/{person.id}/erasure", json={"confirm_username": person.username}, headers=auth(admin))

    assert (answer.status_code, answer.json()["status"]) == (202, "queued")
    (job,) = await _rows(sessions, SubjectRightsJob)
    assert (job.kind, job.status, job.subject_user_id) == ("erasure", "queued", person.id)
    assert queue_down == [("erasure", str(job.id))]
    assert (await _reload(sessions, person)).is_active is False
    assert (await client.get("/api/v1/auth/me", headers=signed_in)).status_code == 401


async def test_an_erasure_that_someone_else_just_started_is_not_started_twice(
        client, sessions, project, admin, queue_down, monkeypatch):
    person = await make_user(sessions, UserRole.TESTER, project)
    look = subject_rights_job_service.live_job

    async def started_in_the_meantime(db, *, subject_id, kind):
        found = await look(db, subject_id=subject_id, kind=kind)
        await db.commit()
        await save(sessions, SubjectRightsJob(
            id=uuid.uuid4(), kind="erasure", status="queued", source="scim", subject_user_id=person.id, counts={},
            attempts=0, requested_at=datetime.now(timezone.utc)))
        return found

    monkeypatch.setattr(subject_rights_job_service, "live_job", started_in_the_meantime)

    answer = await client.post(
        f"/api/v1/users/{person.id}/erasure", json={"confirm_username": person.username}, headers=auth(admin))

    assert (answer.status_code, answer.json()["detail"]["code"]) == (409, "erasure_running")
    assert [job.source for job in await _rows(sessions, SubjectRightsJob)] == ["scim"]
    assert queue_down == [] and await _rows(sessions, AccessAuditLog) == []


async def test_an_export_asked_for_while_the_queue_is_down_stays_queued(client, sessions, lead, queue_down):
    answer = await client.post("/api/v1/me/data-export", headers=auth(lead))

    assert (answer.status_code, answer.json()["status"]) == (202, "queued")
    (job,) = await _rows(sessions, SubjectRightsJob)
    assert (job.kind, job.status, job.error_code) == ("export", "queued", None)
    assert queue_down == [("export", str(job.id))]


async def test_an_export_whose_file_was_never_stored_is_reported_and_the_attempt_recorded(client, sessions, lead):
    now = datetime.now(timezone.utc)
    job = await save(sessions, SubjectRightsJob(
        id=uuid.uuid4(), kind="export", status="succeeded", source="self", subject_user_id=lead.id,
        requested_by_id=lead.id, storage_key=None, counts={}, attempts=1, requested_at=now, finished_at=now,
        expires_at=now + timedelta(hours=1)))

    answer = await client.get(f"/api/v1/subject-data-jobs/{job.id}/download", headers=auth(lead))

    assert (answer.status_code, answer.json()["detail"]["code"]) == (502, "archive_unreadable")
    (attempt,) = await _rows(sessions, AccessAuditLog)
    assert (attempt.action, attempt.actor_user_id) == ("subject_export_downloaded", lead.id)
    assert (await _reload(sessions, job)).status == "succeeded"
