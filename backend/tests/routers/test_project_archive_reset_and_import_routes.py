"""``/api/v1/projects``: the list, archive and restore, the data reset, and an import upload closed half-way."""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import delete, func, select, update

from app.core.security import hash_token
from app.db import postgres, storage
from app.models.postgres import (
    ApiKey,
    InstanceRetentionPolicy,
    Project,
    ProjectActivityEvent,
    ProjectDataJob,
    ProjectRetentionPolicy,
    ReleaseDecision,
    ReportShareLink,
    RetentionHold,
    SettingsAuditLog,
    TestRun,
    UploadDispatchReceipt,
    UserRole,
)
from app.routers import projects as projects_router
from app.services import project_data_job_service
from app.worker import tasks
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

PROJECTS = "/api/v1/projects"


@pytest.fixture
async def sessions():
    async with database(InstanceRetentionPolicy, ProjectDataJob, ProjectRetentionPolicy, ReleaseDecision,
                        ReportShareLink, RetentionHold, TestRun, UploadDispatchReceipt) as maker:
        yield maker


@pytest.fixture
async def ledger():
    """Where an "attempt" entry goes: production writes it on a connection of its own."""
    async with database() as maker:
        yield maker


@pytest.fixture
def purge(monkeypatch):
    queued = MagicMock()
    monkeypatch.setattr(tasks.purge_reset_run_stores, "delay", queued)
    return queued


@pytest.fixture
async def client(sessions, ledger, purge, monkeypatch, fake_redis):
    monkeypatch.setattr(projects_router, "get_mongo_db", lambda: None)
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        monkeypatch.setattr(postgres, "AsyncSessionLocal", ledger)
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions, name="Checkout")


@pytest.fixture
async def admin(sessions):
    return await make_user(sessions, UserRole.ADMIN, full_name="Ada Admin")


async def _listed(client, user, **params):
    answer = await client.get(PROJECTS, headers=auth(user), params=params)
    assert answer.status_code == 200, answer.text
    return {row["name"]: row for row in answer.json()}


async def _events(maker):
    async with maker() as db:
        return list((await db.execute(select(ProjectActivityEvent.event_type))).scalars())


async def _key_of_project(sessions, user, project):
    await save(sessions, ApiKey(
        id=uuid.uuid4(), user_id=user.id, project_id=project.id, name="ci", key_hash=hash_token("ci"),
        key_hint="qai_xxxx...", scopes=[], is_active=True))
    return {"X-API-Key": "ci"}


# -- the list ---------------------------------------------------------------------


async def test_a_person_sees_their_own_projects_and_an_admin_sees_all(client, sessions, project, admin):
    await make_project(sessions, name="Billing")
    member = await make_user(sessions, UserRole.VIEWER, project)
    assert set(await _listed(client, member)) == {"Checkout"}
    assert list(await _listed(client, admin)) == ["Billing", "Checkout"]
    assert await _listed(client, await make_user(sessions, UserRole.QA_LEAD)) == {}


async def test_each_project_says_whether_old_data_is_cleaned_up(client, sessions, admin):
    for name, enabled in (("On", True), ("Off", False), ("Inherits", None)):
        project = await make_project(sessions, name=name)
        await save(sessions, ProjectRetentionPolicy(id=uuid.uuid4(), project_id=project.id, enabled=enabled))
    await make_project(sessions, name="Never set up")

    async def states():
        return {name: row["retention_status"] for name, row in (await _listed(client, admin)).items()}

    assert await states() == {"On": "enabled", "Off": "disabled", "Inherits": "disabled", "Never set up": "unconfigured"}
    await save(sessions, InstanceRetentionPolicy(id=1, enabled=True))
    assert await states() == {"On": "enabled", "Off": "disabled", "Inherits": "enabled", "Never set up": "enabled"}


# -- archive and restore ----------------------------------------------------------


async def test_a_restored_project_does_not_get_its_keys_and_links_back(client, sessions, project, admin):
    lead = await make_user(sessions, UserRole.QA_LEAD, project, full_name="Lee Lead")
    await _key_of_project(sessions, admin, project)
    await save(sessions, ReportShareLink(
        id=uuid.uuid4(), run_id=uuid.uuid4(), project_id=project.id, token_hash="t",
        expires_at=datetime.now(timezone.utc) + timedelta(days=30)))
    path = f"{PROJECTS}/{project.id}"
    assert (await client.delete(path, headers=auth(lead))).status_code == 204
    assert await _listed(client, lead) == await _listed(client, admin) == {}
    archived = (await _listed(client, admin, include_archived=True))["Checkout"]
    assert (archived["is_active"], archived["archived_by_name"]) == (False, "Lee Lead")
    assert archived["archived_at"] is not None

    assert (await client.post(f"{path}/restore", headers=auth(lead))).status_code == 403
    restored = await client.post(f"{path}/restore", headers=auth(admin))
    assert (restored.status_code, restored.json()) == (200, {
        "restored": True, "project_id": str(project.id), "api_keys_still_revoked": 1,
        "default_qa_lead_reactivated": False})
    shown = (await _listed(client, lead))["Checkout"]
    assert (shown["archived_at"], shown["archived_by_user_id"], shown["archived_by_name"]) == (None, None, None)
    async with sessions() as db:
        assert (await db.execute(select(ApiKey.is_active))).scalars().all() == [False]
        assert (await db.execute(select(ReportShareLink.is_revoked))).scalars().all() == [True]
    assert await _events(sessions) == ["project.archived", "project.restored"]

    again = await client.post(f"{path}/restore", headers=auth(admin))
    assert (again.status_code, again.json()["detail"]) == (409, "This project is not archived.")
    assert await _events(sessions) == ["project.archived", "project.restored"]


async def test_only_an_administrator_in_person_lists_and_restores_archived_projects(client, sessions, admin):
    archived, live = await make_project(sessions, is_active=False), await make_project(sessions)
    lead = await make_user(sessions, UserRole.QA_LEAD, archived, live)
    for headers in (auth(lead), await _key_of_project(sessions, admin, live)):
        refused = await client.get(PROJECTS, headers=headers, params={"include_archived": True})
        assert (refused.status_code, "administrator" in refused.json()["detail"]) == (403, True)
        assert (await client.post(f"{PROJECTS}/{archived.id}/restore", headers=headers)).status_code == 403
    async with sessions() as db:
        assert (await db.get(Project, archived.id)).is_active is False


@pytest.mark.parametrize(("method", "path"), [
    ("GET", ""), ("DELETE", ""), ("POST", "/restore"), ("POST", "/default-qa-lead/reset-password"),
    ("GET", "/data-jobs")])
async def test_an_unknown_project_is_not_found(client, admin, method, path):
    answer = await client.request(method, f"{PROJECTS}/{uuid.uuid4()}{path}", headers=auth(admin))
    assert (answer.status_code, answer.json()["detail"]) == (404, "Project not found")


# -- the data reset ---------------------------------------------------------------


async def _run(sessions, project):
    return await save(sessions, TestRun(id=uuid.uuid4(), project_id=project.id, build_number="1"))


async def _reset(client, project, headers, **body):
    return await client.post(f"{PROJECTS}/{project.id}/reset", headers=headers, json={
        "mode": "runs", "confirmation_name": project.name, **body})


async def _untouched(sessions, runs=1):
    async with sessions() as db:
        assert (await db.execute(select(func.count()).select_from(TestRun))).scalar_one() == runs
        assert (await db.execute(select(func.count()).select_from(SettingsAuditLog))).scalar_one() == 0


async def test_a_reset_removes_the_runs_of_that_project_and_is_recorded(
        client, sessions, ledger, purge, project, admin):
    other = await make_project(sessions)
    run, kept = await _run(sessions, project), await _run(sessions, other)
    answer = await _reset(client, project, auth(admin))
    assert (answer.status_code, answer.json()) == (200, {
        "mode": "runs", "deleted": {"test_runs": 1}, "documents": None})
    async with sessions() as db:
        assert (await db.execute(select(TestRun.id))).scalars().all() == [kept.id]
        [audited] = (await db.execute(select(SettingsAuditLog))).scalars().all()
    assert (audited.setting_key, audited.actor_id) == ("project_reset.runs", admin.id)
    purge.assert_called_once_with(str(project.id), [str(run.id)], [f"uploads/{project.id}/{run.id}/"])
    async with ledger() as db:
        [entry] = (await db.execute(select(ProjectActivityEvent))).scalars().all()
    assert (entry.event_type, entry.summary, entry.actor_name) == (
        "project.reset", "Project data reset (runs) was issued", "Ada Admin")


async def test_the_key_of_a_project_resets_that_project_only(client, sessions, project, admin):
    other = await make_project(sessions)
    await _run(sessions, project)
    await _run(sessions, other)
    key = await _key_of_project(sessions, admin, project)
    assert (await _reset(client, other, key)).status_code == 403
    await _untouched(sessions, runs=2)
    assert (await _reset(client, project, key)).status_code == 200


async def test_a_reset_is_refused_without_the_role_or_the_exact_name(client, sessions, ledger, purge, project, admin):
    await _run(sessions, project)
    lead = await make_user(sessions, UserRole.QA_LEAD, project)
    assert (await _reset(client, project, auth(lead))).status_code == 403
    wrong = await _reset(client, project, auth(admin), confirmation_name="checkout")
    assert (wrong.status_code, wrong.json()["detail"]) == (422, "confirmation_name must match the project name exactly")
    assert (await _reset(client, project, auth(admin), mode="everything")).status_code == 422
    archived = await make_project(sessions, is_active=False)
    assert (await _reset(client, archived, auth(admin))).status_code == 404
    await _untouched(sessions)
    assert await _events(ledger) == []
    purge.assert_not_called()


async def _hold(sessions, project, **values):
    await save(sessions, RetentionHold(
        id=uuid.uuid4(), project_id=project.id, entity_type="project", reason="audit 2026", **values))


async def test_a_project_under_a_hold_is_not_reset(client, sessions, ledger, project, admin, monkeypatch):
    await _run(sessions, project)
    await _hold(sessions, project)
    refused = await _reset(client, project, auth(admin))
    assert (refused.status_code, refused.json()["detail"]) == (409, {"blockers": ["Held: audit 2026"]})
    await _untouched(sessions)
    assert await _events(ledger) == []

    # A hold placed after the first check is still seen under the project's row lock.
    held = projects_router.retention_hold_service.any_live_hold
    monkeypatch.setattr(projects_router.retention_hold_service, "any_live_hold", AsyncMock(side_effect=[
        [], [SimpleNamespace(sentence=lambda: "Held: placed just now")]]))
    late = await _reset(client, project, auth(admin))
    assert (late.status_code, late.json()["detail"]) == (409, {"blockers": ["Held: placed just now"]})
    await _untouched(sessions)
    monkeypatch.setattr(projects_router.retention_hold_service, "any_live_hold", held)

    async with sessions() as db:
        await db.execute(update(RetentionHold).values(released_at=datetime.now(timezone.utc)))
        await db.commit()
    assert (await _reset(client, project, auth(admin))).status_code == 200


async def _pending_upload(sessions, project):
    await save(sessions, UploadDispatchReceipt(
        task_id=uuid.uuid4(), run_id=uuid.uuid4(), project_id=project.id, actor_digest="a", kind="junit",
        request_digest="r", payload_sha256="p", storage_key="k", task_kwargs={}, status_payload={}))


async def test_a_reset_waits_for_uploads_that_are_still_open(client, sessions, project, admin):
    await _run(sessions, project)
    await _pending_upload(sessions, project)
    refused = await _reset(client, project, auth(admin))
    assert (refused.status_code, refused.json()["detail"]) == (
        409, {"blockers": ["Resolve pending uploads before resetting this project."]})
    await _untouched(sessions)
    async with sessions() as db:
        await db.execute(update(UploadDispatchReceipt).values(completed_at=datetime.now(timezone.utc)))
        await db.commit()
    assert (await _reset(client, project, auth(admin))).status_code == 200


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "BUG: a reset refused because an upload is still open is logged as issued (routers/projects.py, "
    "reset_project_data); a reset refused because of a hold is not"))
async def test_a_reset_refused_for_an_open_upload_is_not_logged_as_issued(client, sessions, ledger, project, admin):
    await _pending_upload(sessions, project)
    if (await _reset(client, project, auth(admin))).status_code != 409:
        pytest.fail("the reset was not refused")
    assert await _events(ledger) == []


# -- an import upload that another request closes while a part is on its way ------


IMPORTS = "/api/v1/project-imports/uploads"
PART = b"the only part"


@pytest.fixture
def stored(monkeypatch):
    provider = SimpleNamespace(put_object_stream=AsyncMock())
    monkeypatch.setattr(storage, "get_storage_provider", lambda: provider)
    lock = project_data_job_service.lock_job

    async def _lock(db, job_id):
        await db.commit()  # PostgreSQL re-reads a row it locks; SQLite would answer from the request's old snapshot
        return await lock(db, job_id)

    monkeypatch.setattr(project_data_job_service, "lock_job", _lock)
    return provider.put_object_stream


async def _upload(sessions, admin):
    return await save(sessions, ProjectDataJob(
        id=uuid.uuid4(), kind="import", status="uploading", project_name="Copy", requested_by_id=admin.id, counts={},
        attempts=0, requested_at=datetime.now(timezone.utc),
        options={"parted": True, "parts": 1, "bytes": len(PART), "sha256": "0" * 64},
        upload={"parts": 1, "bytes": len(PART), "received": [], "received_bytes": 0, "part_sha256": {},
                "part_bytes": {}}))


async def _send_part(client, sessions, admin, job, meanwhile):
    """PUT the part; ``meanwhile`` runs once the route has checked the job and waits for the body."""

    async def body():
        async with sessions() as db:
            await db.execute(meanwhile)
            await db.commit()
        yield PART

    return await client.put(f"{IMPORTS}/{job.id}/parts/1", content=body(), headers={
        **auth(admin), "Content-Type": "application/octet-stream", "X-Part-Sha256": hashlib.sha256(PART).hexdigest()})


async def test_a_part_that_arrives_after_the_upload_was_closed_is_not_stored(client, sessions, admin, stored):
    job = await _upload(sessions, admin)
    this = ProjectDataJob.id == job.id
    closed = await _send_part(client, sessions, admin, job, update(ProjectDataJob).where(this).values(status="expired"))
    assert (closed.status_code, closed.json()["detail"]["code"]) == (409, "upload_not_open")

    other = await _upload(sessions, admin)
    differs = await _send_part(client, sessions, admin, other, update(ProjectDataJob).where(
        ProjectDataJob.id == other.id).values(upload={**other.upload, "received": [1], "part_sha256": {"1": "f" * 64}}))
    assert (differs.status_code, differs.json()["detail"]["code"]) == (409, "part_conflict")

    gone = await _upload(sessions, admin)
    missing = await _send_part(
        client, sessions, admin, gone, delete(ProjectDataJob).where(ProjectDataJob.id == gone.id))
    assert (missing.status_code, missing.json()["detail"]["code"]) == (404, "job_not_found")
    stored.assert_not_awaited()


async def test_an_import_is_accepted_while_the_queue_is_down(client, sessions, admin, stored, monkeypatch):
    job = await _upload(sessions, admin)
    unchanged = update(ProjectDataJob).where(ProjectDataJob.id == job.id).values(attempts=0)
    assert (await _send_part(client, sessions, admin, job, unchanged)).status_code == 200
    stored.assert_awaited_once()
    monkeypatch.setattr(
        tasks.import_project_data, "apply_async", MagicMock(side_effect=ConnectionError("the queue is down")))
    accepted = await client.post(f"{IMPORTS}/{job.id}/complete", headers=auth(admin))
    assert (accepted.status_code, accepted.json()["status"]) == (202, "queued"), accepted.text
