"""Uploads: a retry resumes the one receipt it names, and a refused reservation says what to do."""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.models.postgres import ProjectActivityEvent, ProjectMember, TestRun, UserRole
from app.routers import ingest
from app.services import ingestion_backpressure, ingestion_rate_limit, upload_receipts
from app.worker import upload_dispatch
from app.worker import upload_receipts as boundary
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

UPLOADS = "/api/v1/ingest/uploads"
BATCH = {"build_number": "42", "results": [{"test_name": "pays", "status": "PASSED"}]}


@pytest.fixture
async def sessions():
    async with database(TestRun) as maker:
        yield maker


@pytest.fixture
def published(monkeypatch):
    sent: list = []

    async def _publish(_task, *, kwargs, task_id):
        sent.append((task_id, kwargs))

    monkeypatch.setattr(upload_dispatch, "publish_upload", _publish)
    monkeypatch.setattr(ingestion_backpressure, "enforce_redis_memory_backpressure", AsyncMock())
    monkeypatch.setattr(ingestion_rate_limit, "enforce_ingest_rate_limit", AsyncMock())
    return sent


@pytest.fixture
async def client(sessions, upload_receipt_store, published, monkeypatch, fake_redis):
    free = ingest._PREPARATION_SLOTS._value
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac
    assert ingest._PREPARATION_SLOTS._value == free  # every path gives its slot back


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def engineer(sessions, project):
    return await make_user(sessions, UserRole.QA_ENGINEER, project)


@pytest.fixture
async def receipt(upload_receipt_store, project):
    task_id = str(uuid.uuid4())
    row = await boundary.reserve_upload(
        task_id=task_id, run_id=str(uuid.uuid4()), project_id=str(project.id), kind="batch", storage_key="k",
        task_kwargs={"build_number": "42"})
    row.payload_ready_at = row.created_at
    row.payload_sha256, row.payload_size = "0" * 64, 1
    return row


@pytest.fixture(autouse=True)
def payload_ready(monkeypatch):
    check = AsyncMock()
    monkeypatch.setattr(boundary, "ensure_payload_ready", check)
    return check


async def _resumed(sessions) -> list[str]:
    async with sessions() as db:
        rows = (await db.execute(select(ProjectActivityEvent))).scalars().all()
    return [r.entity_id for r in rows if r.event_type == "run.upload_resumed"]


def _unconfirmed(response, receipt) -> bool:
    return (response.status_code, response.headers.get("X-Upload-Task-ID"), response.headers.get("X-Upload-Run-ID"),
            response.headers.get("Location")) == (
        503, str(receipt.task_id), str(receipt.run_id), f"{UPLOADS}/{receipt.task_id}")


async def test_a_retry_resumes_the_same_task_and_run(client, sessions, engineer, receipt, published):
    response = await client.post(f"{UPLOADS}/{receipt.task_id}/retry", headers=auth(engineer))
    assert response.status_code == 202, response.text
    assert (response.json()["task_id"], response.json()["run_id"]) == (str(receipt.task_id), str(receipt.run_id))
    assert published == [
        (str(receipt.task_id), {"build_number": "42", "upload_receipt_id": str(receipt.task_id)})]
    assert await _resumed(sessions) == [str(receipt.run_id)]


async def test_a_finished_upload_is_not_sent_again(client, sessions, engineer, receipt, published):
    receipt.state = sorted(upload_receipts.TERMINAL_STATES)[0]
    response = await client.post(f"{UPLOADS}/{receipt.task_id}/retry", headers=auth(engineer))
    assert (response.status_code, response.json()["run_id"]) == (202, str(receipt.run_id))
    assert published == [] and await _resumed(sessions) == []


async def test_an_upload_that_finished_while_waiting_for_the_lock_is_not_sent_again(
    client, sessions, engineer, receipt, published, monkeypatch,
):
    done = SimpleNamespace(**{**vars(receipt), "state": sorted(upload_receipts.TERMINAL_STATES)[0]})
    monkeypatch.setattr(boundary, "read_upload", AsyncMock(return_value=done))
    response = await client.post(f"{UPLOADS}/{receipt.task_id}/retry", headers=auth(engineer))
    assert response.status_code == 202
    assert published == [] and await _resumed(sessions) == []


@pytest.mark.parametrize("broken,behaviour", [
    ("acquire_upload_lock", {"return_value": None}), ("acquire_upload_lock", {"side_effect": OSError("down")}),
    ("read_upload", {"return_value": None}), ("ensure_payload_ready", {"side_effect": RuntimeError("no payload")}),
])
async def test_a_retry_that_cannot_be_confirmed_points_at_the_upload(
    client, sessions, engineer, receipt, published, monkeypatch, broken, behaviour,
):
    monkeypatch.setattr(boundary, broken, AsyncMock(**behaviour))
    response = await client.post(f"{UPLOADS}/{receipt.task_id}/retry", headers=auth(engineer))
    assert _unconfirmed(response, receipt), response.text
    assert published == [] and await _resumed(sessions) == []
    assert boundary.release_upload_lock.await_count == (0 if broken == "acquire_upload_lock" else 1)


async def test_a_retry_while_every_slot_is_busy_waits_for_the_caller(client, engineer, receipt, monkeypatch):
    monkeypatch.setattr(ingest, "_PREPARATION_SLOTS", SimpleNamespace(
        acquire=lambda blocking: False, release=lambda: None, _value=ingest._PREPARATION_SLOTS._value))
    assert _unconfirmed(await client.post(f"{UPLOADS}/{receipt.task_id}/retry", headers=auth(engineer)), receipt)


async def test_only_those_who_may_upload_to_the_project_retry(client, sessions, project, receipt, published):
    viewer = await make_user(sessions, UserRole.VIEWER, project)
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    reader_here = await make_user(sessions, UserRole.QA_ENGINEER)
    await save(sessions, ProjectMember(user_id=reader_here.id, project_id=project.id, role="VIEWER"))
    path = f"{UPLOADS}/{receipt.task_id}/retry"
    for user in (viewer, outsider, reader_here):
        assert (await client.post(path, headers=auth(user))).status_code == 403
    assert (await client.post(path)).status_code == 401
    unknown = await client.post(f"{UPLOADS}/{uuid.uuid4()}/retry", headers=auth(outsider))
    assert unknown.status_code == 404 and published == []


# -- staging a new upload ---------------------------------------------------------


async def _post(client, user, project):
    return await client.post("/api/v1/ingest", json={**BATCH, "project_id": str(project.id)}, headers=auth(user))


async def test_a_batch_is_stored_then_queued(client, engineer, project, published, monkeypatch, upload_receipt_store):
    from app.db import storage

    objects: dict = {}

    async def _put(key, content, content_type):
        objects[key] = content

    monkeypatch.setattr(storage, "get_storage_provider", lambda: SimpleNamespace(put_object=_put))
    response = await _post(client, engineer, project)
    assert response.status_code == 202, response.text
    [row] = upload_receipt_store.values()
    assert (response.json()["task_id"], response.json()["run_id"]) == (str(row.task_id), str(row.run_id))
    assert row.payload_ready_at is not None and b"pays" in objects[row.storage_key]
    assert [task for task, _ in published] == [str(row.task_id)]


@pytest.mark.parametrize("error,status,retry_after", [
    (upload_receipts.UploadIdentityConflict("different content"), 409, None),
    (upload_receipts.UploadProjectUnavailable("archived"), 409, None),
    (upload_receipts.UploadAdmissionFull("full"), 503, "60"),
])
async def test_a_refused_reservation_queues_nothing(
    client, engineer, project, published, monkeypatch, error, status, retry_after,
):
    monkeypatch.setattr(boundary, "reserve_upload", AsyncMock(side_effect=error))
    response = await _post(client, engineer, project)
    assert (response.status_code, response.headers.get("Retry-After")) == (status, retry_after)
    assert str(error) in response.text and published == []


async def test_a_reservation_that_may_have_committed_names_the_upload_to_check(
    client, engineer, project, published, monkeypatch,
):
    monkeypatch.setattr(boundary, "reserve_upload", AsyncMock(side_effect=OSError("connection reset")))
    response = await _post(client, engineer, project)
    task = response.headers["X-Upload-Task-ID"]
    assert response.status_code == 503 and f"{UPLOADS}/{task}" in response.text and published == []


@pytest.mark.parametrize("behaviour", [{"return_value": None}, {"side_effect": OSError("down")}])
async def test_a_reserved_upload_without_its_lock_is_unconfirmed(
    client, engineer, project, published, monkeypatch, upload_receipt_store, behaviour,
):
    monkeypatch.setattr(boundary, "acquire_upload_lock", AsyncMock(**behaviour))
    response = await _post(client, engineer, project)
    [row] = upload_receipt_store.values()
    assert _unconfirmed(response, row) and published == []


async def test_a_repeat_of_a_finished_upload_returns_it_without_queueing(
    client, engineer, project, receipt, published, monkeypatch,
):
    receipt.state = sorted(upload_receipts.TERMINAL_STATES)[0]
    monkeypatch.setattr(boundary, "reserve_upload", AsyncMock(return_value=receipt))
    monkeypatch.setattr(boundary, "acquire_upload_lock", AsyncMock(return_value=None))  # nothing left to lock
    response = await _post(client, engineer, project)
    assert (response.status_code, response.json()["task_id"]) == (202, str(receipt.task_id))
    assert published == []


async def test_a_busy_server_asks_for_another_try(client, engineer, project, monkeypatch, upload_receipt_store):
    monkeypatch.setattr(ingest, "_PREPARATION_SLOTS", SimpleNamespace(
        acquire=lambda blocking: False, release=lambda: None, _value=ingest._PREPARATION_SLOTS._value))
    response = await _post(client, engineer, project)
    assert response.status_code == 503 and int(response.headers["Retry-After"]) >= 1
    assert upload_receipt_store == {}
