"""Project polling, checkpointing and webhook convergence on PostgreSQL."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update

from app.core.config import settings
from app.models.postgres import ChangeDelivery, ChangeRequest, ChangeRequestSettings, ChangeSnapshot
from app.routers import github_deliveries, integration_health
from app.services import change_request_settings as drafts
from app.services import github_poll as poll
from app.services import github_refresh as refresh
from app.services import github_webhook_auth
from app.services.change_source import Change, ChangeUnavailable, FetchedChange
from app.services.github_change_source import UpdatedPull
from tests.integration.pr_draft_world import world as world

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
NOW = datetime(2026, 10, 22, tzinfo=timezone.utc)
ITEM = UpdatedPull(7, NOW, "a" * 40, "open")


@pytest.fixture
async def enabled(world, monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(drafts.feature_flags, "is_enabled", AsyncMock(return_value=True))
    client, path = world.client, world.path
    config = (await client.get(path)).json()
    world.target = {"target": config["target"]}
    world.webhook = config["webhook_path"]
    response = await client.put(path, json=world.target | {"enabled": True})
    assert response.json()["enabled"] and not response.json()["webhook_configured"]
    return world


async def options(w):
    async with w.sessions() as db:
        return await drafts.settings_row(db, w.pid)


async def jobs(w):
    async with w.sessions() as db:
        return (await db.scalars(select(ChangeDelivery).filter_by(project_id=w.pid))).all()


async def due(w, when):
    async with w.sessions.begin() as db:
        claims = await poll.claim(db, when)
        return next((c for c in claims if c.project_id == w.pid), None)


def fetched(state="open"):
    return FetchedChange(
        change=Change(
            provider="github",
            repository="acme/demo",
            number=7,
            head_sha=ITEM.head,
            base_sha="b" * 40,
            base_branch="main",
            is_fork=False,
            title="Current state",
            state=state,
            closed_at=None if state == "open" else NOW,
            url="https://github.com/acme/demo/pull/7",
        )
    )


async def test_no_webhook_poll_creates_one_snapshot_and_later_detects_merge(enabled, monkeypatch):
    w = enabled
    reader = SimpleNamespace(
        target=SimpleNamespace(api_base="https://api.github.com"),
        updates=AsyncMock(return_value=([ITEM], False)),
        read=AsyncMock(return_value=fetched()),
    )
    monkeypatch.setattr(poll.github, "for_project", AsyncMock(return_value=reader))
    assert (await poll.sweep(w.sessions))["queued"] == 1
    reader.updates.assert_awaited_once_with("acme/demo", 1, None)
    assert await refresh._one(w.sessions) == "processed"
    saved = await options(w)
    assert saved.last_poll_at and saved.poll_through <= saved.last_poll_at < saved.poll_due_at
    async with w.sessions.begin() as db:
        pr = await db.scalar(select(ChangeRequest).filter_by(project_id=w.pid))
        assert pr.number == 7 and pr.state == "open"
        health = await integration_health._project_rows(db, {w.pid})
        assert len(health) == 1 and health[0]["last_pr_poll_at"] == saved.last_poll_at.isoformat()
        assert await integration_health._project_rows(db, {w.other}) == []
        await db.execute(update(ChangeRequestSettings).filter_by(project_id=w.pid).values(poll_due_at=None))
    reader.updates.return_value = ([UpdatedPull(7, NOW + timedelta(minutes=1), ITEM.head, "closed")], False)
    reader.read.return_value = fetched("merged")
    assert (await poll.sweep(w.sessions))["queued"] == 1
    reader.updates.assert_awaited_with("acme/demo", 1, saved.poll_through - poll.OVERLAP)
    assert await refresh._one(w.sessions) == "processed"
    async with w.sessions() as db:
        pr = await db.scalar(select(ChangeRequest).filter_by(project_id=w.pid))
        assert pr.state == "merged" and pr.closed_at == NOW
        snapshots = (await db.scalars(select(ChangeSnapshot).filter_by(change_request_id=pr.id))).all()
        assert len(snapshots) == 1 and snapshots[0].reason == "merged"


async def test_page_and_receipts_commit_together_and_retry_waits_for_github(enabled):
    w = enabled
    first = await due(w, NOW)
    assert first.page == 1 and first.since is None and await due(w, NOW) is None
    async with w.sessions() as db:
        assert await poll.complete(db, first, NOW, ([ITEM], True)) == 1
        await db.rollback()
    assert not await jobs(w) and (await options(w)).poll_page == 1
    async with w.sessions.begin() as db:
        assert await poll.complete(db, first, NOW, ([ITEM], True)) == 1
    assert not (await options(w)).last_poll_at
    second = await due(w, NOW)
    assert second.page == 2
    async with w.sessions.begin() as db:
        await poll.complete(db, second, NOW, ChangeUnavailable("Rate limited", retry_after=600))
    failed = await options(w)
    assert failed.poll_due_at >= NOW + timedelta(minutes=10)
    assert failed.last_poll_at is None and failed.poll_error == "Rate limited"
    assert await due(w, NOW + timedelta(minutes=9)) is None
    retry = await due(w, failed.poll_due_at)
    assert retry.page == 2
    async with w.sessions.begin() as db:
        assert await poll.complete(db, retry, failed.poll_due_at, ([ITEM], False)) == 0
    completed = await options(w)
    assert completed.poll_page == 1 and completed.poll_through == NOW and completed.poll_error is None
    assert completed.last_poll_at == failed.poll_due_at and len(await jobs(w)) == 1


async def test_lost_lease_and_disabled_project_cannot_update_progress(enabled):
    w = enabled
    first = await due(w, NOW)
    second = await due(w, NOW + poll.LEASE)
    async with w.sessions.begin() as db:
        assert await poll.complete(db, first, NOW + poll.LEASE, ([ITEM], False)) == 0
    for enabled in (False, True):
        assert (await w.client.put(w.path, json=w.target | {"enabled": enabled})).status_code == 200
    async with w.sessions.begin() as db:
        assert await poll.complete(db, second, NOW + poll.LEASE, ([ITEM], False)) == 0
    assert not await jobs(w) and not (await options(w)).last_poll_at


async def test_webhook_and_poll_for_same_commit_converge(enabled, monkeypatch):
    w = enabled
    w.app.include_router(github_deliveries.router)
    counter = AsyncMock()
    counter.incr.return_value = 1
    monkeypatch.setattr(github_deliveries.redis_client, "get_redis", lambda: counter)
    secret = (await w.client.post(w.path + "/webhook-secret", json=w.target)).json()["secret"]
    raw = json.dumps(
        {
            "pull_request": {},
            "number": ITEM.number,
            "repository": {"full_name": "acme/demo", "html_url": "https://github.com/acme/demo"},
        }
    ).encode()
    response = await w.client.post(
        w.webhook,
        content=raw,
        headers={
            "X-GitHub-Event": "pull_request",
            "X-GitHub-Delivery": "delivery-7",
            "X-Hub-Signature-256": github_webhook_auth.signature(secret, raw),
        },
    )
    assert response.status_code == 202
    current = await due(w, NOW)
    async with w.sessions.begin() as db:
        assert await poll.complete(db, current, NOW, ([ITEM], False)) == 1
    reader = SimpleNamespace(
        target=SimpleNamespace(api_base="https://api.github.com"), read=AsyncMock(return_value=fetched())
    )
    monkeypatch.setattr(poll.github, "for_project", AsyncMock(return_value=reader))
    for _ in range(2):
        assert await refresh._one(w.sessions) == "processed"
    async with w.sessions() as db:
        request = await db.scalar(select(ChangeRequest).filter_by(project_id=w.pid))
        rows = (await db.scalars(select(ChangeSnapshot).filter_by(change_request_id=request.id))).all()
        assert len(rows) == 1 and rows[0].attempt == 1 and rows[0].state == "ready"


async def test_reenable_can_recover_an_unchanged_pr_after_a_cancelled_refresh(enabled):
    w = enabled
    first = await due(w, NOW)
    async with w.sessions.begin() as db:
        assert await poll.complete(db, first, NOW, ([ITEM], False)) == 1
    for on in (False, True):
        assert (await w.client.put(w.path, json=w.target | {"enabled": on})).status_code == 200
    second = await due(w, NOW + timedelta(minutes=20))
    async with w.sessions.begin() as db:
        assert await poll.complete(db, second, NOW + timedelta(minutes=20), ([ITEM], False)) == 1
    assert len([job for job in await jobs(w) if job.finished_at is None]) == 1


async def test_offline_and_kill_switch_skip_host_and_do_not_invent_success(enabled, monkeypatch):
    w = enabled
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    assert await due(w, NOW) is None
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(drafts.feature_flags, "is_enabled", AsyncMock(return_value=False))
    assert await due(w, NOW + timedelta(minutes=2)) is None
    assert not (await options(w)).last_poll_at
