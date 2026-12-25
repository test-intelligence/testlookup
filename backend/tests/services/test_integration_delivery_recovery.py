"""Small integration services: what is recovered, what is refused, and what another tenant never sees."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import unquote

import httpx
import pytest
from sqlalchemy import func, select

from app.models.postgres import (
    AgentPipelineRun,
    DecisionReportSupersessionRequest,
    FederatedIdentity,
    GitLabIntegration,
    IdentityEvent,
    LiveSession,
    NotificationEventType,
    Release,
    WebhookDelivery,
    WebhookSubscription,
)
from app.services import (
    artifact_store,
    decision_report_supersession_service as supersession,
    gitlab_integration_service,
    gitlab_release_sync,
    notification_transitions,
    sso_service,
    stream_service,
    webhook_service,
)
from tests.integration_world_fakes import T0, Wire, add_project, add_run, open_world
from tests.session_factory_fakes import use_sessions


@pytest.fixture
async def maker(monkeypatch):
    async with open_world() as sessions:
        use_sessions(monkeypatch, sessions)
        for module in (webhook_service, supersession):
            monkeypatch.setattr(module, "AsyncSessionLocal", sessions)
        yield sessions


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── webhooks: rows the broker lost ───────────────────────────────────────────


async def _subscription(maker, project_id) -> uuid.UUID:
    sid = uuid.uuid4()
    async with maker() as db:
        db.add(WebhookSubscription(id=sid, project_id=project_id, name="hook", events=["run.completed"],
                                   target_url="https://hooks.example/x"))
        await db.commit()
    return sid


async def _delivery(maker, subscription_id, status="PENDING", **fields) -> uuid.UUID:
    did = uuid.uuid4()
    async with maker() as db:
        db.add(WebhookDelivery(id=did, subscription_id=subscription_id, event_type="run.completed",
                               event_payload={"run": 1}, status=status, **{"created_at": T0, **fields}))
        await db.commit()
    return did


async def _load(maker, delivery_id) -> WebhookDelivery:
    async with maker() as db:
        return await db.get(WebhookDelivery, delivery_id)


@pytest.fixture
def broker(monkeypatch):
    """The Celery task: records publications, or refuses them while ``down``."""
    state = SimpleNamespace(sent=[], down=False)

    def publish(**kwargs):
        if state.down:
            raise ConnectionError("broker away")
        state.sent.append(kwargs)

    monkeypatch.setattr(
        "app.worker.tasks.deliver_webhook",
        SimpleNamespace(apply_async=publish, delay=lambda **kwargs: publish(kwargs=kwargs)),
    )
    return state


async def test_the_relay_publishes_due_rows_once_and_leaves_the_rest(maker, broker):
    sid = await _subscription(maker, await add_project(maker))
    due = await _delivery(maker, sid)
    crashed_token = uuid.uuid4()
    crashed = await _delivery(maker, sid, "PROCESSING", dispatch_token=crashed_token,
                              dispatch_lease_expires_at=_now() - timedelta(minutes=1))
    for status, fields in (
        ("PENDING", {"next_dispatch_at": _now() + timedelta(hours=1)}),
        ("PROCESSING", {"dispatch_lease_expires_at": _now() + timedelta(hours=1)}),
        ("SUCCESS", {}), ("DLQ", {}),
    ):
        await _delivery(maker, sid, status, **fields)

    assert await webhook_service.relay_pending_webhook_deliveries() == {"claimed": 2, "published": 2, "failed": 0}
    assert {call["kwargs"]["delivery_id"] for call in broker.sent} == {str(due), str(crashed)}
    # The crashed worker's token is replaced, so it cannot finish a delivery that was handed to another.
    assert (await _load(maker, crashed)).dispatch_token != crashed_token
    assert await webhook_service.relay_pending_webhook_deliveries() == {"claimed": 0, "published": 0, "failed": 0}


async def test_a_queued_message_keeps_its_token_when_it_is_published_again(maker, broker):
    sid = await _subscription(maker, await add_project(maker))
    token = uuid.uuid4()
    await _delivery(maker, sid, "SENDING", dispatch_token=token, dispatch_lease_expires_at=_now() - timedelta(seconds=5))
    await webhook_service.relay_pending_webhook_deliveries()
    assert broker.sent[0]["kwargs"]["dispatch_token"] == str(token)


async def test_a_busy_project_does_not_starve_another(maker, broker):
    busy = await _subscription(maker, await add_project(maker))
    quiet = await _subscription(maker, await add_project(maker))
    for minute in range(5):
        await _delivery(maker, busy, created_at=T0 + timedelta(minutes=minute))
    waiting = await _delivery(maker, quiet, created_at=T0 + timedelta(hours=1))
    await webhook_service.relay_pending_webhook_deliveries(limit=2)
    assert str(waiting) in {call["kwargs"]["delivery_id"] for call in broker.sent}


async def test_a_broker_outage_backs_off_and_finally_gives_up(maker, broker):
    sid = await _subscription(maker, await add_project(maker))
    first = await _delivery(maker, sid)
    last = await _delivery(maker, sid, dispatch_failures=webhook_service._MAX_WEBHOOK_DISPATCH_ATTEMPTS - 1)
    spent = await _delivery(maker, sid, dispatch_failures=webhook_service._MAX_WEBHOOK_DISPATCH_ATTEMPTS)
    broker.down = True
    before = _now()
    assert await webhook_service.relay_pending_webhook_deliveries() == {"claimed": 2, "published": 0, "failed": 2}
    row = await _load(maker, first)
    assert (row.status, row.dispatch_failures, row.error) == ("PENDING", 1, "broker_ConnectionError")
    assert row.next_dispatch_at > before and row.dispatch_lease_expires_at is None
    row = await _load(maker, last)
    assert row.status == "FAILED" and row.next_dispatch_at is None
    row = await _load(maker, spent)
    assert row.status == "FAILED" and row.error == "webhook dispatch attempts exhausted"


@pytest.fixture
def webhooks_on(monkeypatch):
    allowed: list = [None]

    async def is_enabled(key, *, db=None, project_id=None, user=None, any_scope=False):
        return any_scope or allowed[0] is None or project_id in allowed[0]

    monkeypatch.setattr(webhook_service.settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr("app.services.feature_flags.is_enabled", is_enabled)
    return allowed


@pytest.mark.parametrize("status", ["FAILED", "DLQ"])
async def test_a_replay_is_a_new_row_and_the_old_outcome_stays(maker, broker, webhooks_on, status):
    sid = await _subscription(maker, await add_project(maker))
    old = await _delivery(maker, sid, status, attempt_count=5, error="HTTP 500")
    new = await webhook_service.replay_delivery(old)
    assert new not in (None, old)
    kept, fresh = await _load(maker, old), await _load(maker, new)
    assert (kept.status, kept.attempt_count, kept.error) == (status, 5, "HTTP 500")
    assert (fresh.status, fresh.attempt_count, fresh.event_payload) == ("PENDING", 0, {"run": 1})
    assert broker.sent == [{"kwargs": {"delivery_id": str(new)}}]


async def test_a_replay_during_a_broker_outage_is_kept_for_the_relay(maker, broker, webhooks_on):
    sid = await _subscription(maker, await add_project(maker))
    broker.down = True
    new = await webhook_service.replay_delivery(await _delivery(maker, sid, "FAILED"))
    broker.down = False
    await webhook_service.relay_pending_webhook_deliveries()
    assert [call["kwargs"]["delivery_id"] for call in broker.sent] == [str(new)]


async def test_what_may_not_be_replayed_creates_nothing(maker, broker, webhooks_on, monkeypatch):
    project = await add_project(maker)
    sid = await _subscription(maker, project)
    failed = await _delivery(maker, sid, "FAILED")
    for delivery in (await _delivery(maker, sid, "SUCCESS"), await _delivery(maker, sid, "PENDING"), uuid.uuid4()):
        assert await webhook_service.replay_delivery(delivery) is None
    webhooks_on[0] = {uuid.uuid4()}
    assert await webhook_service.replay_delivery(failed) is None
    webhooks_on[0] = None
    monkeypatch.setattr(webhook_service.settings, "AI_OFFLINE_MODE", True)
    assert await webhook_service.replay_delivery(failed) is None
    async with maker() as db:
        assert await db.scalar(select(func.count(WebhookDelivery.id))) == 3
    assert broker.sent == []


# ── GitLab milestones become releases ────────────────────────────────────────


@pytest.fixture
def gitlab(monkeypatch):
    state = SimpleNamespace(answer=httpx.Response(200, json=[]), block=None, flag=True)

    async def is_enabled(*_args, **_kwargs):
        return state.flag

    async def egress(_url, *, scope=None):
        return state.block

    async def read_secret(_db, _scope, _key):
        return "stored-token-for-tests"

    def answer(_request):
        if isinstance(state.answer, Exception):
            raise state.answer
        return state.answer

    state.wire = Wire(answer)
    monkeypatch.setattr(gitlab_integration_service.settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr("app.services.feature_flags.is_enabled", is_enabled)
    monkeypatch.setattr("app.services.url_safety.egress_block_reason", egress)
    monkeypatch.setattr("app.services.secret_service.read_secret", read_secret)
    monkeypatch.setattr(gitlab_release_sync, "create_integration_http_client", state.wire.client)
    return state


async def _gitlab_project(maker, **fields) -> uuid.UUID:
    pid = await add_project(maker)
    async with maker() as db:
        db.add(GitLabIntegration(id=uuid.uuid4(), project_id=pid, **{
            "enabled": True, "base_url": "https://gitlab.example", "project_path": "acme/web", **fields}))
        await db.commit()
    return pid


async def _sync(maker, project_id):
    async with maker() as db:
        result = await gitlab_release_sync.sync_milestones(db, project_id)
        await db.commit()
        return result


async def test_a_renamed_milestone_renames_its_release_and_keeps_the_teams_edits(maker, gitlab):
    pid, other = await _gitlab_project(maker), await _gitlab_project(maker)
    gitlab.answer = httpx.Response(200, json=[
        {"iid": 7, "title": " v1.0 ", "description": "First", "web_url": "https://gitlab.example/m/7"},
        {"iid": 8, "title": "  "}, {"title": "no iid"}, "junk",
    ])
    assert await _sync(maker, pid) == {"created": 1, "updated": 0, "skipped": 3}
    assert await _sync(maker, other) == {"created": 1, "updated": 0, "skipped": 3}  # same iid, its own release
    async with maker() as db:
        release = await db.scalar(select(Release).where(Release.project_id == pid))
        release.description = "Edited by the team"
        await db.commit()
    gitlab.answer = httpx.Response(200, json=[{"iid": 7, "title": "v1.0 GA", "description": "Changed"}])
    assert await _sync(maker, pid) == {"created": 0, "updated": 1, "skipped": 0}
    async with maker() as db:
        rows = {r.project_id: r for r in await db.scalars(select(Release))}
    assert len(rows) == 2
    assert (rows[pid].name, rows[pid].description, rows[pid].external_id) == ("v1.0 GA", "Edited by the team", "7")
    assert rows[other].name == "v1.0"
    request = gitlab.wire.requests[0]
    assert unquote(request.url.path) == "/api/v4/projects/acme/web/milestones"
    assert request.headers["private-token"] == "stored-token-for-tests"


@pytest.mark.parametrize(
    ("fields", "change", "why", "sent"),
    [
        ({"enabled": False}, {}, "disabled", 0),
        ({"project_path": ""}, {}, "no project path or token", 0),
        ({}, {"flag": False}, "flag is off", 0),
        ({}, {"block": "blocked_target:10.0.0.5"}, "not allowed", 0),
        ({}, {"answer": httpx.Response(401, text="bad")}, "returned 401", 1),
        ({}, {"answer": httpx.Response(200, text="<html>Sign in</html>")}, "answer could not be read", 1),
        ({}, {"answer": httpx.Response(200, json={"message": "moved"})}, "answer could not be read", 1),
        ({}, {"answer": httpx.ConnectError("refused by 10.0.0.5")}, r"could not be reached \(ConnectError\)", 1),
    ],
)
async def test_a_sync_that_cannot_run_says_why_and_writes_nothing(maker, gitlab, fields, change, why, sent):
    pid = await _gitlab_project(maker, **fields)
    for name, value in change.items():
        setattr(gitlab, name, value)
    with pytest.raises(gitlab_release_sync.GitLabSyncUnavailable, match=why):
        await _sync(maker, pid)
    assert len(gitlab.wire.requests) == sent
    async with maker() as db:
        assert await db.scalar(select(func.count(Release.id))) == 0


async def test_a_sync_offline_or_unconfigured_is_refused(maker, gitlab, monkeypatch):
    pid = await add_project(maker)
    with pytest.raises(gitlab_release_sync.GitLabSyncUnavailable, match="No GitLab integration"):
        await _sync(maker, pid)
    monkeypatch.setattr(gitlab_release_sync.settings, "AI_OFFLINE_MODE", True)
    with pytest.raises(gitlab_release_sync.GitLabSyncUnavailable, match="AI_OFFLINE_MODE"):
        await _sync(maker, await _gitlab_project(maker))
    assert gitlab.wire.requests == []


# ── one supersession request per parent pipeline ─────────────────────────────


async def test_a_supersession_is_requested_once_and_only_by_the_parents_own_project(maker):
    pid, other = await add_project(maker), await add_project(maker)
    run = await add_run(maker, pid)
    enabled, disabled = uuid.uuid4(), uuid.uuid4()
    async with maker() as db:
        db.add(AgentPipelineRun(id=enabled, test_run_id=run,
                                execution_metadata={"async_decision_report_supersession_enabled": True}))
        db.add(AgentPipelineRun(id=disabled, test_run_id=run,
                                execution_metadata={"async_decision_report_supersession_enabled": "true"}))
        await db.commit()

    async def ask(project=pid, parent=enabled, reason="r" * 300):
        return await supersession.schedule_decision_report_supersession(
            project_id=str(project), test_run_id=str(run), parent_pipeline_run_id=str(parent), reason=reason)

    first = await ask()
    again = await ask(reason="another reason")
    assert first == again and first["attempts"] == 0 and len(first["reason"]) == 120
    with pytest.raises(ValueError, match="parent_not_found"):
        await ask(project=other)
    with pytest.raises(ValueError, match="disabled"):
        await ask(parent=disabled)
    async with maker() as db:
        assert await db.scalar(select(func.count(DecisionReportSupersessionRequest.id))) == 1


# ── identity sync health ─────────────────────────────────────────────────────


async def test_sync_status_counts_one_configuration_and_recent_failures(maker):
    a, b = uuid.uuid4(), uuid.uuid4()
    now = _now()
    async with maker() as db:
        for index, config in enumerate((a, a, b)):
            db.add(FederatedIdentity(id=uuid.uuid4(), user_id=uuid.uuid4(), sso_config_id=config, external_id=f"x{index}"))
        for config, kind, ok, age in (
            (a, "sso_login", True, timedelta(hours=5)), (a, "sso_login", True, timedelta(hours=3)),
            (a, "sso_login", False, timedelta(hours=1)), (a, "sso_login", False, timedelta(hours=25)),
            (b, "sso_login", True, timedelta(minutes=1)), (b, "scim_user_updated", True, timedelta(hours=2)),
        ):
            db.add(IdentityEvent(id=uuid.uuid4(), sso_config_id=config, event_type=_event(kind), success=ok,
                                 created_at=now - age))
        await db.commit()
        one = await sso_service.get_sync_status(db, a)
        everything = await sso_service.get_sync_status(db)
        nothing = await sso_service.get_sync_status(db, uuid.uuid4())
    assert one == {"total_federated_users": 2, "last_sso_login_at": now - timedelta(hours=3),
                   "last_scim_sync_at": None, "recent_failures": 1}
    assert everything["total_federated_users"] == 3
    assert everything["last_scim_sync_at"] == now - timedelta(hours=2)
    assert nothing == {"total_federated_users": 0, "last_sso_login_at": None, "last_scim_sync_at": None,
                       "recent_failures": 0}


def _event(name: str) -> str:
    from app.models.postgres import IdentityEventType

    return IdentityEventType[name.upper()].value


# ── which project a session token belongs to ─────────────────────────────────


async def test_a_session_token_resolves_only_its_own_session(maker, monkeypatch):
    pid = await add_project(maker)
    session_id, neighbour = uuid.uuid4(), uuid.uuid4()
    async with maker() as db:
        for sid, owner in ((session_id, pid), (neighbour, await add_project(maker))):
            db.add(LiveSession(id=sid, project_id=owner, run_id="ci-1", client_name="ci", session_token_hash=sid.hex,
                               started_at=T0))
        await db.commit()
    held = {stream_service.session_token_key("tok"): str(session_id),
            stream_service.session_token_key("slug"): "ci-1",
            stream_service.session_token_key("orphan"): (orphan := str(uuid.uuid4()))}

    async def get(key):
        return held.get(key)

    monkeypatch.setattr(stream_service, "get_redis", lambda: SimpleNamespace(get=get))
    resolve = stream_service.resolve_project_id_for_session
    assert await resolve(str(session_id), "tok") == pid
    assert await resolve(str(neighbour), "tok") is None  # a real session, but not this token's
    assert await resolve(str(session_id), "unknown") is None
    assert await resolve("ci-1", "slug") is None
    assert await resolve(orphan, "orphan") is None

    async def gone(_key):
        raise ConnectionError("redis away")

    monkeypatch.setattr(stream_service, "get_redis", lambda: SimpleNamespace(get=gone))
    assert await resolve(str(session_id), "tok") is None


# ── quarantine notices ───────────────────────────────────────────────────────


@pytest.fixture
def notices(monkeypatch):
    sent: list[tuple] = []

    async def deliver(project_id, _run, events, render, metadata):
        title, body = render(events[0])
        sent.append((project_id, title, body, metadata))

    monkeypatch.setattr("app.services.notification.manager._load_and_notify", deliver)
    return sent


def _policy(monkeypatch, *, on=True, events=("test.quarantined",)):
    async def policy(_db, _project_id):
        return SimpleNamespace(transitions_enabled=on, enabled_events=list(events))

    monkeypatch.setattr(notification_transitions, "get_effective_policy", policy)


async def test_a_quarantine_notice_names_the_tests_and_says_how_many_it_left_out(maker, monkeypatch, notices):
    _policy(monkeypatch)
    pid = await add_project(maker, "Checkout")
    limit = notification_transitions.MAX_TRANSITION_LINES
    tests = [{"test_name": "test_a", "detail": "3 of 5"}, {"test_fingerprint": "fp"}, {}]
    tests += [{"test_name": f"t{n}"} for n in range(limit)]
    await notification_transitions.dispatch_quarantine_transitions(pid, NotificationEventType.TEST_QUARANTINED, tests)
    ((project, title, body, metadata),) = notices
    assert project == pid and metadata["project_name"] == "Checkout"
    assert title.endswith(f"{limit + 3} tests quarantined — Checkout")
    lines = body.splitlines()
    assert "test_a — 3 of 5" in lines[0] and "fp" in lines[1] and "unknown test" in lines[2]
    assert len(lines) == limit + 1 and lines[-1] == "…and 3 more"


async def test_a_quarantine_notice_is_held_when_the_policy_or_the_event_says_so(maker, monkeypatch, notices):
    pid = await add_project(maker)
    send = notification_transitions.dispatch_quarantine_transitions
    one = [{"test_name": "t"}]
    _policy(monkeypatch, on=False)
    await send(pid, NotificationEventType.TEST_QUARANTINED, one)
    _policy(monkeypatch, events=("test.unquarantined",))
    await send(pid, NotificationEventType.TEST_QUARANTINED, one)
    _policy(monkeypatch)
    await send(pid, NotificationEventType.TEST_QUARANTINED, [])
    assert notices == []


async def test_a_notification_outage_does_not_break_the_quarantine(maker, monkeypatch):
    _policy(monkeypatch)
    tried = []

    async def broken(*args):
        tried.append(args)
        raise RuntimeError("smtp down")

    monkeypatch.setattr("app.services.notification.manager._load_and_notify", broken)
    await notification_transitions.dispatch_quarantine_transitions(
        await add_project(maker), NotificationEventType.TEST_QUARANTINED, [{"test_name": "t"}])
    assert len(tried) == 1, "the notice was attempted, and its failure stayed here"


# ── evidence bundles in object storage ───────────────────────────────────────


@pytest.fixture
def storage(monkeypatch):
    held: dict[tuple[str, str], tuple[bytes, str]] = {}

    async def put_object(*, key, content, content_type, bucket):
        held[(bucket, key)] = (content, content_type)

    async def get_presigned_url(*, key, expiry, bucket):
        if (bucket, key) not in held:
            raise FileNotFoundError(key)
        return f"https://store.example/{bucket}/{key}?expires={expiry}"

    provider = SimpleNamespace(put_object=put_object, get_presigned_url=get_presigned_url, held=held)
    monkeypatch.setattr("app.db.storage.get_storage_provider", lambda: provider)
    return provider


async def test_a_stored_bundle_can_be_downloaded_by_its_reference(storage):
    uri = await artifact_store.store_evidence_bundle("pipe-1", b"PK-bundle")
    ((_, key),) = storage.held
    assert storage.held[(uri.split("/", 1)[0], key)] == (b"PK-bundle", "application/zip")
    assert "/pipe-1/" in key
    assert await artifact_store.get_artifact_presigned_url(uri, expiry=60) == f"https://store.example/{uri}?expires=60"


async def test_storage_failures_give_no_reference_and_no_link(storage):
    async def broken(**_kwargs):
        raise ConnectionError("minio away")

    storage.put_object = broken
    assert await artifact_store.store_evidence_bundle("pipe-1", b"x") == ""
    for uri in ("", "no-slash", "bucket/missing"):
        assert await artifact_store.get_artifact_presigned_url(uri) is None
