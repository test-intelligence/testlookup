"""Webhooks: changing and removing a subscription, sending a failed delivery again, and the upload notifications."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.postgres import (
    FeatureFlag,
    ProjectActivityEvent,
    SecretRef,
    SettingsAuditLog,
    UserRole,
    WebhookDelivery,
    WebhookSubscription,
)
from app.services import webhook_service
from app.worker import tasks
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save
from tests.session_factory_fakes import use_own_sessions

HOOKS = "/api/v1/webhooks"


@pytest.fixture
async def sessions():
    async with database(FeatureFlag, WebhookDelivery, WebhookSubscription) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    monkeypatch.setattr(webhook_service, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(settings, "OUTBOUND_WEBHOOK_PRIVATE_ALLOWED_HOSTS", "hooks.example.com")
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def audit(client, monkeypatch):
    """The audit rows of a change are written in a session of their own, which needs its own SQLite file."""
    async with database() as maker:
        use_own_sessions(monkeypatch, maker)
        yield maker


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def lead(sessions, project):
    return await make_user(sessions, UserRole.QA_LEAD, project)


@pytest.fixture
async def viewer(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


@pytest.fixture
async def outsider(sessions):
    return await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))


@pytest.fixture
async def hook(sessions, project):
    return await _subscription(sessions, project)


async def _subscription(sessions, project, **values):
    return await save(sessions, WebhookSubscription(**{
        "id": uuid.uuid4(), "project_id": project.id, "name": "Chat", "target_url": "https://hooks.example.com/a",
        "events": ["run.completed"], "enabled": True, "max_retries": 5, **values}))


async def _delivery(sessions, hook, status, **values):
    return await save(sessions, WebhookDelivery(**{
        "id": uuid.uuid4(), "subscription_id": hook.id, "event_type": "run.completed", "event_payload": {"run": 7},
        "status": status, "attempt_count": 5, **values}))


async def _rows(sessions, model):
    async with sessions() as db:
        return (await db.execute(select(model))).scalars().all()


def _change(**values):
    return {"name": "Chat", "target_url": "https://hooks.example.com/a", "events": ["run.completed"], **values}


# ── subscriptions ────────────────────────────────────────────────────────────


async def test_a_lead_changes_a_webhook_and_its_secret_is_never_shown(client, sessions, audit, lead, hook):
    answer = await client.patch(f"{HOOKS}/{hook.id}", headers=auth(lead), json=_change(
        name="Alerts", target_url="https://hooks.example.com/b", events=["run.completed", "release.decided"],
        enabled=False, max_retries=2, secret="shared-with-receiver"))

    assert answer.status_code == 200
    body = answer.json()
    assert (body["name"], body["target_url"], body["enabled"], body["disabled_reason"], body["max_retries"]) == (
        "Alerts", "https://hooks.example.com/b", False, "manual", 2)
    assert body["has_secret"] is True and "shared-with-receiver" not in answer.text
    (stored,) = await _rows(sessions, WebhookSubscription)
    assert (stored.name, stored.events, stored.updated_by_user_id) == (
        "Alerts", ["run.completed", "release.decided"], lead.id)
    assert len(await _rows(sessions, SecretRef)) == 1
    assert {event.event_type for event in await _rows(sessions, ProjectActivityEvent)} == {
        "webhook.disabled", "webhook.updated"}
    assert [(row.setting_key, row.action) for row in await _rows(audit, SettingsAuditLog)] == [
        (f"webhook_subscription:{hook.id}", "update")]


async def test_a_deleted_webhook_is_gone_and_the_deletion_is_on_record(client, sessions, audit, lead, hook):
    kept = await _subscription(sessions, SimpleNamespace(id=hook.project_id), name="Other")

    answer = await client.delete(f"{HOOKS}/{hook.id}", headers=auth(lead))

    assert (answer.status_code, answer.content) == (204, b"")
    assert (await client.get(f"{HOOKS}/{hook.id}", headers=auth(lead))).status_code == 404
    assert [row.id for row in await _rows(sessions, WebhookSubscription)] == [kept.id]
    assert [event.event_type for event in await _rows(sessions, ProjectActivityEvent)] == ["webhook.deleted"]
    assert [(row.setting_key, row.action) for row in await _rows(audit, SettingsAuditLog)] == [
        (f"webhook_subscription:{hook.id}", "delete")]


async def test_only_a_lead_of_the_project_changes_removes_or_replays(client, sessions, hook, viewer, outsider, lead):
    failed = await _delivery(sessions, hook, "FAILED")
    calls = [("PATCH", f"{HOOKS}/{{id}}", _change(name="Mine")), ("DELETE", f"{HOOKS}/{{id}}", None),
             ("POST", f"{HOOKS}/{{id}}/deliveries/{failed.id}/replay", None)]

    for person, subscription, status in (
            (viewer, hook.id, 403), (outsider, hook.id, 403), (lead, uuid.uuid4(), 404)):
        for method, path, body in calls:
            answer = await client.request(method, path.format(id=subscription), json=body, headers=auth(person))
            assert answer.status_code == status, (method, status)

    assert [row.name for row in await _rows(sessions, WebhookSubscription)] == ["Chat"]
    assert [row.id for row in await _rows(sessions, WebhookDelivery)] == [failed.id]


async def test_a_change_to_an_address_inside_the_network_is_refused(client, sessions, lead, hook):
    answer = await client.patch(
        f"{HOOKS}/{hook.id}", json=_change(name="Sneaky", target_url="http://127.0.0.1:9000/x"), headers=auth(lead))

    assert answer.status_code == 422
    (stored,) = await _rows(sessions, WebhookSubscription)
    assert (stored.name, stored.target_url) == ("Chat", "https://hooks.example.com/a")


@pytest.mark.parametrize("stored, shown", [
    ("http://[fd00::1]:9000/hook/token", "http://[fd00::1]:9000/..."),
    ("https://hooks.example.com:notaport/token", "..."),
])
async def test_an_unusual_address_shows_a_viewer_no_more_than_its_host(
        client, sessions, project, viewer, stored, shown):
    hook = await _subscription(sessions, project, target_url=stored)

    assert (await client.get(f"{HOOKS}/{hook.id}", headers=auth(viewer))).json()["target_url"] == shown


# ── sending a delivery again ─────────────────────────────────────────────────


@pytest.fixture
def sent(monkeypatch):
    """The deliveries handed to the worker."""
    ids = []
    monkeypatch.setattr(tasks.deliver_webhook, "delay", lambda *, delivery_id: ids.append(delivery_id))
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    return ids


@pytest.mark.parametrize("status", ["FAILED", "DLQ"])
async def test_a_failed_delivery_is_sent_again_as_a_new_one(client, sessions, project, lead, hook, sent, status):
    await save(sessions, FeatureFlag(
        id=uuid.uuid4(), key="outbound_webhooks", enabled_global=True, enabled_projects=[str(project.id)],
        rollout_percent=100))
    failed = await _delivery(sessions, hook, status)

    answer = await client.post(f"{HOOKS}/{hook.id}/deliveries/{failed.id}/replay", headers=auth(lead))

    assert answer.status_code == 200
    new_id = answer.json()["delivery_id"]
    assert answer.json()["status"] == "PENDING" and sent == [new_id]
    rows = {str(row.id): row for row in await _rows(sessions, WebhookDelivery)}
    assert (rows[new_id].status, rows[new_id].attempt_count, rows[new_id].event_payload) == ("PENDING", 0, {"run": 7})
    assert rows[str(failed.id)].status == status and len(rows) == 2


async def test_a_delivery_that_succeeded_is_elsewhere_or_may_not_go_out_is_not_sent_again(
        client, sessions, project, lead, hook, sent):
    other_hook = await _subscription(sessions, project, name="Other")
    done, waiting = await _delivery(sessions, hook, "SUCCESS"), await _delivery(sessions, hook, "PENDING")
    elsewhere, failed = await _delivery(sessions, other_hook, "FAILED"), await _delivery(sessions, hook, "FAILED")

    answers = {
        name: await client.post(f"{HOOKS}/{hook.id}/deliveries/{row.id}/replay", headers=auth(lead))
        for name, row in (("done", done), ("waiting", waiting), ("elsewhere", elsewhere), ("switched off", failed))}

    assert {name: answer.status_code for name, answer in answers.items()} == {
        "done": 409, "waiting": 409, "elsewhere": 404, "switched off": 503}
    assert "SUCCESS" in answers["done"].json()["detail"]
    assert sent == [] and len(await _rows(sessions, WebhookDelivery)) == 4


# ── the object store's upload notifications ──────────────────────────────────


@pytest.fixture
def queued(monkeypatch):
    """The uploads handed to the ingestion worker."""
    keys = []

    def _delay(*, sentinel_key, minio_prefix):
        keys.append((sentinel_key, minio_prefix))
        return SimpleNamespace(id="task-1")

    monkeypatch.setattr(tasks.ingest_test_run, "delay", _delay)
    monkeypatch.setattr(settings, "MINIO_BUCKET_NAME", "results")
    monkeypatch.setattr(settings, "WEBHOOK_SECRET", "for-this-test")
    return keys


async def test_records_that_name_no_object_do_not_stop_the_upload_beside_them(client, queued):
    upload = {"bucket": {"name": "results"}, "object": {"key": "pay%2Fruns%2F7%2Fupload_complete.json"}}
    records = [{"s3": "gone"}, {"eventName": "no storage part"}, {"s3": {"object": {"size": 3}}}, {"s3": upload}]
    body = {"EventName": "s3:ObjectCreated:Put", "Key": "", "Records": records}

    unsigned = await client.post("/webhooks/minio", json=body)
    answer = await client.post("/webhooks/minio", json=body, headers={"X-Webhook-Secret": "for-this-test"})

    assert unsigned.status_code == 403
    assert (answer.status_code, answer.json()["status"], answer.json()["project_id"]) == (200, "queued", "pay")
    assert queued == [("pay/runs/7/upload_complete.json", "pay/runs/7/")]


@pytest.mark.parametrize("body", [{"EventName": "s3:ObjectCreated:Put"}, ["not", "an", "event"]])
async def test_a_body_that_is_no_notification_is_accepted_and_ignored(client, queued, body):
    answer = await client.post("/webhooks/minio", json=body, headers={"X-Webhook-Secret": "for-this-test"})

    assert (answer.status_code, answer.json()) == (200, {"status": "ignored", "reason": "parse_error"})
    assert queued == []
