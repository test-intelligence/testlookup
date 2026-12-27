"""Authenticated deliveries through the real routes, PostgreSQL, and refresh worker."""

import asyncio
import json
import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, update

from app.core.config import settings
from app.models.postgres import (
    ChangeDelivery,
    ChangeRequest,
    ChangeSnapshot,
    GitHubIntegration,
    RetentionHold,
)
from app.routers import github_deliveries as intake
from app.services import change_request_settings as drafts
from app.services import github_refresh as refresh
from app.services import github_webhook_auth as hooks
from app.services.change_source import Change, ChangedFile, ChangeUnavailable, FetchedChange
from tests.integration.pr_draft_world import world as world

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
APP = "/api/v1/webhooks/github/app"
EVENT = {
    "action": "closed",
    "pull_request": {"state": "closed", "title": "private event data"},
    "number": 17,
    "repository": {"full_name": "ACME/demo", "html_url": "https://github.com/Acme/Demo"},
}


@pytest.fixture
async def live(world, monkeypatch):
    world.app.include_router(intake.router)
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(drafts.feature_flags, "is_enabled", AsyncMock(return_value=True))
    counter = AsyncMock()
    counter.incr.return_value = 1
    monkeypatch.setattr(intake.redis_client, "get_redis", lambda: counter)
    world.counter = counter
    world.actor = world.admin
    async with world.sessions.begin() as db:
        db.add(GitHubIntegration(project_id=world.other, enabled=True, repo_owner="Acme", repo_name="Demo"))
    world.urls, world.keys = [], []
    for pid in (world.pid, world.other):
        path = f"/api/v1/projects/{pid}/change-request-settings"
        state = (await world.client.get(path)).json()
        body = {"target": state["target"]}
        saved = await world.client.put(path, json=body | {"enabled": True})
        assert saved.json()["enabled"]
        world.urls.append(state["webhook_path"])
        world.keys.append((await world.client.post(path + "/webhook-secret", json=body)).json()["secret"])
    return world


async def send(w, *, url=None, key=None, data=EVENT, identifier=None, event="pull_request"):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    headers = {"X-GitHub-Event": event, "X-GitHub-Delivery": identifier or str(uuid4())}
    if key != "":
        headers["X-Hub-Signature-256"] = hooks.signature(key or w.keys[0], raw)
    return await w.client.post(url or w.urls[0], content=raw, headers=headers)


async def rows(w, model=ChangeDelivery):
    async with w.sessions() as db:
        return (await db.scalars(select(model).where(model.project_id.in_([w.pid, w.other])))).all()


async def test_authenticate_before_parsing_and_bound_work(live, monkeypatch):
    w = live
    for key in ("", "wrong", w.keys[1]):
        assert (await send(w, key=key, data=b"{invalid")).status_code == 401
    assert (await send(w, data=b"{invalid")).status_code == 400
    assert (await send(w, data=EVENT | {"number": True})).status_code == 400
    assert (await send(w, url=w.urls[1])).status_code == 401
    assert (await send(w, data=b"x" * (intake.MAX_BODY + 1))).status_code == 413
    bad = EVENT["repository"] | {"html_url": "https://other.invalid/Acme/Demo"}
    assert (await send(w, data=EVENT | {"repository": bad})).status_code == 202
    assert (await send(w, event="ping")).status_code == 202
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    assert (await send(w)).status_code == 202
    w.counter.incr.return_value = intake.PER_MINUTE + 1
    limited = await send(w)
    assert limited.status_code == 429 and "retry-after" in limited.headers
    w.counter.incr.side_effect = ConnectionError()
    assert (await send(w)).status_code == 503
    assert not await rows(w) and not await rows(w, ChangeRequest)


async def test_same_project_deduplication_and_isolation_without_contacting_github(live, monkeypatch):
    w = live
    unavailable = AsyncMock(side_effect=TimeoutError)
    monkeypatch.setattr(refresh.github_change_source, "for_project", unavailable)
    delivery = str(uuid4())
    async with asyncio.timeout(2):
        assert (await send(w, identifier=delivery)).status_code == 202
    duplicates = await asyncio.gather(
        send(w, identifier=delivery), send(w), send(w, identifier=delivery, data=EVENT | {"number": 18})
    )
    assert all(result.status_code == 202 for result in duplicates)
    assert (await send(w, url=w.urls[1], key=w.keys[1], identifier=delivery)).status_code == 202
    receipts = await rows(w)
    assert len(receipts) == 2 and {r.project_id for r in receipts} == {w.pid, w.other}
    assert all(r.number == 17 and not r.attempts for r in receipts)
    assert "private event data" not in str([vars(r) for r in receipts])
    assert not await rows(w, ChangeRequest)
    unavailable.assert_not_called()


async def test_app_matches_every_enabled_installation_and_rejects_placeholder(live, monkeypatch):
    w = live
    async with w.sessions.begin() as db:
        await db.execute(
            update(GitHubIntegration)
            .where(GitHubIntegration.project_id.in_([w.pid, w.other]))
            .values(auth_kind="app", installation_id=45)
        )
    for pid in (w.pid, w.other):
        path = f"/api/v1/projects/{pid}/change-request-settings"
        state = (await w.client.get(path)).json()
        assert not state["enabled"]
        await w.client.put(path, json={"target": state["target"], "enabled": True})
    read = AsyncMock(return_value="changeme")
    monkeypatch.setattr(intake.github_auth, "app_webhook_secret", read)
    key = secrets.token_hex()
    event = EVENT | {"installation": {"id": 45}}
    assert (await send(w, url=APP, key="changeme", data=event)).status_code == 401
    read.return_value = key
    assert (await send(w, url=APP, data=event)).status_code == 401
    assert (await send(w, url=APP, key=key, data=EVENT)).status_code == 400
    await send(w, url=APP, key=key, data=EVENT | {"installation": {"id": 46}})
    assert not await rows(w)
    assert (await send(w, url=APP, key=key, data=event)).status_code == 202
    assert {r.project_id for r in await rows(w)} == {w.pid, w.other}


def authoritative(head="a", author="human"):
    return FetchedChange(
        change=Change(
            provider="github",
            repository="acme/demo",
            number=17,
            title="From current GitHub",
            base_sha="0" * 40,
            base_branch="main",
            head_sha=head * 40,
            is_fork=False,
            state="open",
            url="https://github.com/Acme/Demo/pull/17",
            author_login=author,
        ),
        files=(ChangedFile(path="module.py", digest="e" * 64, content="private file contents"),),
    )


def reader(monkeypatch, read):
    source = SimpleNamespace(target=SimpleNamespace(api_base="https://api.github.com"), read=read)
    monkeypatch.setattr(refresh.github_change_source, "for_project", AsyncMock(return_value=source))


async def snapshots(w):
    async with w.sessions() as db:
        return (
            await db.scalars(
                select(ChangeSnapshot).join(ChangeRequest).where(ChangeRequest.project_id == w.pid)
            )
        ).all()


async def test_worker_uses_authoritative_state_and_does_not_rerecord_duplicate_head(live, monkeypatch):
    w = live
    read = AsyncMock(return_value=authoritative())
    reader(monkeypatch, read)
    for action in ("closed", "edited"):
        assert (await send(w, data=EVENT | {"action": action})).status_code == 202
        assert (await refresh.sweep(w.sessions)).get("processed") == 1
    (request,) = await rows(w, ChangeRequest)
    assert request.state == "open" and request.title == "From current GitHub"
    (snapshot,) = await snapshots(w)
    assert snapshot.attempt == 1 and snapshot.state == "ready"
    assert snapshot.files[0]["path"] == "module.py"
    assert "private file contents" not in str(vars(snapshot))
    read.return_value = authoritative("b", "DEPENDABOT[bot]")
    await send(w, data=EVENT | {"action": "synchronize"})
    await refresh.sweep(w.sessions)
    by_state = {r.state: r for r in await snapshots(w)}
    assert set(by_state) == {"superseded", "skipped"}
    assert by_state["skipped"].reason == "Excluded bot"


async def test_project_hook_to_github_http_and_committed_snapshot(live, monkeypatch):
    """Keep the real target resolver, reader, state writer and SQL transactions."""
    w = live
    await send(w)
    provider = refresh.github_change_source
    calls = []

    async def credential(db, scope, name):
        assert scope == "github_integration" and name == f"project:{w.pid}:pat"
        return "synthetic-test-token"

    def respond(request):
        calls.append(request.url.path)
        assert request.url.host == "api.github.com"
        assert request.headers["Authorization"] == "Bearer synthetic-test-token"
        if request.url.path.endswith("/files"):
            return httpx.Response(
                200,
                json=[
                    {
                        "filename": "source.py",
                        "status": "modified",
                        "patch": "+new",
                        "sha": "f" * 40,
                    }
                ],
            )
        if request.url.path.endswith("/git/commits/" + "c" * 40):
            return httpx.Response(200, json={"sha": "c" * 40, "message": "Private details\n\nCo-authored-by: Codex"})
        if "/git/blobs/" in request.url.path:
            return httpx.Response(200, content=b"private file contents")
        assert request.url.path.endswith("/pulls/17")
        repo = {"full_name": "Acme/Demo"}
        return httpx.Response(
            200,
            json={
                "number": 17,
                "draft": False,
                "state": "open",
                "changed_files": 1,
                "title": "Authoritative",
                "user": {"login": "author"},
                "base": {"repo": repo, "sha": "b" * 40, "ref": "main"},
                "head": {"repo": repo, "sha": "c" * 40},
            },
        )

    monkeypatch.setattr(intake.secret_service, "read_secret", credential)
    monkeypatch.setattr(provider, "egress_block_reason", AsyncMock(return_value=None))
    monkeypatch.setattr(
        provider,
        "create_integration_http_client",
        lambda **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    )
    assert await refresh._one(w.sessions) == "processed"
    assert len(calls) == 5 and calls[0] == calls[-2]
    (pr,) = await rows(w, ChangeRequest)
    assert (pr.authorship, pr.authorship_reason) == ("agent", "trailer")
    assert "Private details" not in str(vars(pr))
    (snapshot,) = await snapshots(w)
    assert snapshot.head_sha == "c" * 40 and snapshot.state == "ready"
    assert snapshot.files[0]["path"] == "source.py"
    assert "private file contents" not in str(vars(snapshot))



async def test_authorship_filter_correction_and_new_head(live, monkeypatch):
    from app.models.postgres import ProjectActivityEvent
    from app.routers import change_requests

    w = live
    w.app.include_router(change_requests.router)
    w.actor = w.lead
    base = f"/api/v1/projects/{w.pid}/change-requests"
    read = AsyncMock(return_value=authoritative().model_copy(update={"head_branch": "codex/cleanup"}))
    reader(monkeypatch, read)
    await send(w)
    assert (await refresh.sweep(w.sessions))["processed"] == 1

    (item,) = (await w.client.get(base + "?authorship=agent")).json()["items"]
    assert item["authorship_reason"] == "branch" and "prefix" in item["authorship_description"]
    assert (await w.client.get(base + "?authorship=person")).json()["total"] == 0
    assert (await w.client.get(base + "?authorship=author")).status_code == 422
    url = base + "/" + item["id"]
    assert (await w.client.get(url)).json()["can_correct"]
    form = dict(head=item["head_sha"], previous="agent", previous_reason="branch", label="person")
    w.actor = w.limited
    assert not (await w.client.get(url)).json()["can_correct"]
    assert (await w.client.post(url + "/authorship", json=form)).status_code == 403
    w.actor = w.lead
    with monkeypatch.context() as patch:
        patch.setattr(change_requests.pr_authorship, "api_key_grant", lambda user: object())
        assert (await w.client.post(url + "/authorship", json=form)).status_code == 403
    assert (await w.client.post(url + "/authorship", json=form | {"head": "b" * 40})).status_code == 409
    assert (await w.client.post(url + "/authorship", json=form)).status_code == 204
    assert (await w.client.post(url + "/authorship", json=form)).status_code == 409
    read.return_value = authoritative("b")
    assert (await send(w, data=EVENT | {"action": "synchronize"})).status_code == 202
    assert (await refresh.sweep(w.sessions))["processed"] == 1
    latest = (await w.client.get(url)).json()
    assert latest["head_sha"] == "b" * 40 and latest["authorship_reason"] == "manual"
    assert (await w.client.get(base + "/measures")).json()["authorship_counts"] == {"person": 1}
    events = await rows(w, ProjectActivityEvent)
    assert sum(e.event_type == "test_library.pr_authorship_changed" for e in events) == 1


async def test_expired_claim_loses_to_replacement_and_second_event_cannot_overtake(live):
    w = live
    for action in ("opened", "synchronize"):
        await send(w, data=EVENT | {"action": action})
    now = datetime.now(timezone.utc)
    async with w.sessions.begin() as db:
        first = await refresh._claim(db, now)
        async with w.sessions.begin() as other:
            assert await refresh._claim(other, now) is None
    async with w.sessions.begin() as db:
        second = await refresh._claim(db, now + refresh.LEASE)
        assert first.id == second.id and second.attempt == 2
    async with w.sessions.begin() as db:
        assert await refresh._finish(db, first, now, authoritative()) == "stale"
    async with w.sessions.begin() as db:
        assert await refresh._finish(db, second, now, authoritative("b")) == "processed"
    assert (await rows(w, ChangeRequest))[0].head_sha == "b" * 40


async def test_rate_limit_and_switch_off_during_fetch_block_stale_write(live, monkeypatch):
    w = live
    await send(w)
    reader(monkeypatch, AsyncMock(side_effect=ChangeUnavailable("Rate limited", retry_after=600)))
    before = datetime.now(timezone.utc)
    assert await refresh._one(w.sessions) == "retry"
    (job,) = await rows(w)
    assert job.next_attempt_at >= before + timedelta(seconds=600) and job.reason == "Rate limited"
    assert not await rows(w, ChangeRequest)
    async with w.sessions.begin() as db:
        await db.execute(
            update(ChangeDelivery).where(ChangeDelivery.id == job.id).values(next_attempt_at=before)
        )

    async def turn_off(repo, number):
        target = (await w.client.get(w.path)).json()["target"]
        assert (await w.client.put(w.path, json={"target": target, "enabled": False})).status_code == 200
        return authoritative()

    reader(monkeypatch, turn_off)
    assert await refresh._one(w.sessions) == "stale"
    assert not await rows(w, ChangeRequest)


async def test_expiry_respects_holds_and_leaves_pending_work(live):
    w = live
    await send(w)
    await send(w, url=w.urls[1], key=w.keys[1])
    now = datetime.now(timezone.utc)
    async with w.sessions() as db:
        db.add(RetentionHold(project_id=w.other, entity_type="project", reason="review"))
        await db.flush()
        await db.execute(
            update(ChangeDelivery)
            .where(ChangeDelivery.project_id.in_([w.pid, w.other]))
            .values(finished_at=now - refresh.RETENTION)
        )
        await send(w, data=EVENT | {"number": 19})
        await refresh.expire(db, now)
        retained = (
            await db.execute(
                select(ChangeDelivery.project_id, ChangeDelivery.number).where(
                    ChangeDelivery.project_id.in_([w.pid, w.other])
                )
            )
        ).all()
        assert set(retained) == {(w.other, 17), (w.pid, 19)}


async def test_reenable_cannot_resurrect_a_previously_claimed_delivery(live):
    w = live
    await send(w)
    now = datetime.now(timezone.utc)
    async with w.sessions.begin() as db:
        claim = await refresh._claim(db, now)
    target = (await w.client.get(w.path)).json()["target"]
    for enabled in [False, True]:
        assert (await w.client.put(w.path, json={"target": target, "enabled": enabled})).status_code == 200
    async with w.sessions.begin() as db:
        assert await refresh._finish(db, claim, now, authoritative()) == "stale"
    assert not await rows(w, ChangeRequest)


async def test_promoted_test_delivery_cannot_spawn_another_generation(live,monkeypatch):
    change = authoritative().model_copy(update={"head_branch": "testlookup/pytest-" + "b" * 32})
    reader(monkeypatch,AsyncMock(return_value=change))
    assert (await send(live)).status_code == 202
    assert (await refresh.sweep(live.sessions)).get("ignored")==1
    assert not await snapshots(live)
