"""Exercise connection binding, signed events, polling and drafting with real transactions."""

import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import httpx
import pytest
from app.core.config import settings
from sqlalchemy import select
from sqlalchemy.orm import undefer

from app.models.postgres import (
    BitbucketIntegration,
    ChangeRequest,
    ChangeSnapshot,
    DraftCommentDelivery,
)
from app.routers import (
    bitbucket,
    bitbucket_deliveries,
    github_deliveries,
    integration_health,
    change_requests,
)
from app.services import (
    bitbucket_integration as integration,
    bitbucket_source,
    pr_draft_comment as sender,
    github_poll,
    github_refresh,
    github_webhook_auth,
    pr_draft_jobs as jobs,
    pr_draft_review as review,
)
from app.services.bitbucket_cloud import Cloud
from app.services.bitbucket_dc import DataCenter
from app.services.bitbucket_source import CLOUD, Target
from app.services.change_source import ChangeUnavailable, UpdatedPull
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_jobs_postgres import age, job as job
from tests.integration.test_pr_draft_material_postgres import ready as ready

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]
TOKEN = "synthetic-reader-fixture"
REPO = "acme/demo"


@pytest.fixture(params=["bitbucket_dc", "bitbucket_cloud"])
async def enabled(job, request, monkeypatch):
    w = job
    w.provider = request.param
    w.cloud = w.provider == "bitbucket_cloud"
    w.app.include_router(bitbucket.router)
    w.app.include_router(bitbucket_deliveries.router)
    w.app.include_router(change_requests.router)
    redis = AsyncMock()
    redis.incr.return_value = 1
    monkeypatch.setattr(github_deliveries.redis_client, "get_redis", lambda: redis)
    w.base = CLOUD if w.cloud else "https://stash.example.invalid/bb"
    w.connection = f"/api/v1/projects/{w.pid}/bitbucket/{w.provider}"
    w.get = w.path + "?git_provider=" + w.provider
    w.payload = dict(
        expected_id=None,
        repository=REPO,
        token=TOKEN,
        api_base=w.base,
        comment_author="{2e644b49-f04f-40ec-a5ba-e0662a22699d}" if w.cloud else "234",
    )
    for user in (w.tester, w.limited):
        w.actor = user
        assert (await w.client.put(w.connection, json=w.payload)).status_code == 403
    w.actor = w.lead
    for invalid in ({"comment_author": "human"}, {"extra": TOKEN}):
        bad = await w.client.put(w.connection, json=w.payload | invalid)
        assert bad.status_code == 422 and TOKEN not in bad.text
    created = await w.client.put(w.connection, json=w.payload)
    assert created.status_code == 200, created.text[:130]
    assert (
        TOKEN not in created.text
        and TOKEN not in (await w.client.get(w.connection)).text
    )
    assert (await w.client.put(w.connection, json=w.payload)).status_code == 409
    w.payload["expected_id"] = created.json()["id"]
    async with w.sessions() as db:
        item = await db.scalar(
            select(BitbucketIntegration)
            .filter_by(project_id=w.pid)
            .options(undefer(BitbucketIntegration.token_ciphertext))
        )
        assert TOKEN not in item.token_ciphertext
    status = (await w.client.get(w.get)).json()
    assert status["active_elsewhere"] and not status["enabled"]
    w.target = dict(git_provider=w.provider, target=status["target"])
    github = (await w.client.get(w.path)).json()
    assert (
        await w.client.put(w.path, json={"enabled": False, "target": github["target"]})
    ).status_code == 200
    result = await w.client.put(
        w.path, json=w.target | {"enabled": True, "comment_enabled": True}
    )
    assert result.status_code == 200, result.text[:145]
    assert result.json()["enabled"]
    w.endpoint = result.json()["webhook_path"]
    secret = await w.client.post(w.path + "/webhook-secret", json=w.target)
    assert secret.headers["cache-control"] == "no-store"
    w.secret = secret.json()["secret"]
    assert w.secret not in (await w.client.get(w.get)).text
    assert (await w.client.post(w.path + "/test", json=w.target)).json()["success"]
    w.url = Target(w.provider, w.base, REPO, TOKEN).link(11)
    w.source = w.source.model_copy(
        update={
            "change": w.source.change.model_copy(
                update={"provider": w.provider, "url": w.url}
            )
        }
    )
    edition = Cloud if w.cloud else DataCenter
    monkeypatch.setattr(edition, "read", w.read)
    monkeypatch.setattr(edition, "agent_credit", AsyncMock(return_value=None))
    monkeypatch.setattr(
        edition,
        "updates",
        AsyncMock(
            return_value=(
                [UpdatedPull(11, datetime.now(UTC), w.source.change.head_sha, "open")],
                False,
            )
        ),
    )
    return w


async def send(w, repo="demo", *, secret=True, invalid=False):
    if w.cloud:
        event = "pullrequest:created"
        name = {"full_name": "acme/" + repo}
        payload = {
            "repository": name,
            "pullrequest": {"id": 11, "destination": {"repository": name}},
        }
    else:
        event = "pr:opened"
        payload = {
            "eventKey": event,
            "pullRequest": {
                "id": 11,
                "toRef": {"repository": {"project": {"key": "ACME"}, "slug": repo}},
            },
        }
    body = json.dumps(payload).encode()
    headers = {"X-Event-Key": event}
    if secret:
        headers["X-Hub-Signature"] = github_webhook_auth.signature(
            "wrong" if invalid else w.secret, body
        )
    return (await w.client.post(w.endpoint, content=body, headers=headers)).status_code


async def test_webhook_poll_and_current_head_only(enabled):
    w = enabled
    assert await send(w, secret=False) == 401
    assert await send(w, invalid=True) == 401
    assert await send(w, repo="foreign") == 202
    assert await github_refresh._one(w.worker) == "idle"
    assert (await github_poll.sweep(w.worker))["queued"] == 1
    assert await github_refresh._one(w.worker) == "processed"
    async with w.sessions() as db:
        request = await db.scalar(
            select(ChangeRequest).filter_by(project_id=w.pid, provider=w.provider)
        )
        assert request.url == w.url and review._root(request)
        w.snapshot = await db.scalar(
            select(ChangeSnapshot.id).filter_by(change_request_id=request.id)
        )
        from app.models.schemas import IntegrationHealthRow

        rows = await integration_health._project_rows(db, {w.pid})
        health = IntegrationHealthRow.model_validate(
            next(r for r in rows if r["provider"] == w.provider)
        )
        assert (
            health.pr_poll_enabled
            and health.last_pr_poll_at
            and health.status == "healthy"
        )
        assert not any(
            r["provider"] == w.provider
            for r in await integration_health._project_rows(db, {w.other})
        )
    await age(w)
    assert await jobs.run_one(w.worker) == "drafted"
    assert await send(w) == 202 and await send(w) == 202
    assert await github_refresh._one(w.worker) == "processed"
    assert await github_refresh._one(w.worker) == "idle"
    await age(w)
    assert await jobs.run_one(w.worker) == "idle"
    w.call.assert_awaited_once()
    jobs.github_change_source.for_project.assert_not_called()


async def test_cannot_reuse_a_retired_credential_or_webhook(enabled):
    w = enabled

    async def resolve():
        return await integration.for_project(
            w.worker, w.pid, REPO, provider=w.provider, expected=w.target["target"]
        )

    assert (await resolve()).target.token == TOKEN
    assert (await w.client.put(w.connection, json=w.payload)).status_code == 409
    await w.client.put(w.path, json=w.target | {"enabled": False})
    updated = await w.client.put(
        w.connection, json=w.payload | {"token": "another-fixture-value"}
    )
    assert (
        updated.status_code == 200 and updated.json()["id"] != w.payload["expected_id"]
    )
    with pytest.raises(ChangeUnavailable):
        await resolve()
    assert await send(w) == 401
    assert (
        await w.client.put(w.path, json=w.target | {"enabled": True})
    ).status_code == 409
    assert (
        await w.client.delete(
            w.connection, params={"expected_id": updated.json()["id"]}
        )
    ).status_code == 204
    assert (await w.client.get(w.connection)).json() is None


async def test_one_owned_project_comment_and_safe_retries(enabled, monkeypatch):
    w = enabled
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://qa.example.test")
    assert await send(w) == 202
    assert await github_refresh._one(w.worker) == "processed"
    async with w.sessions() as db:
        request = await db.scalar(
            select(ChangeRequest).filter_by(project_id=w.pid, provider=w.provider)
        )
        w.snapshot = await db.scalar(
            select(ChangeSnapshot.id).filter_by(change_request_id=request.id)
        )
    await age(w)
    assert await jobs.run_one(w.worker) == "drafted"

    def note(body, author):
        if w.cloud:
            return {"id": 12, "user": {"uuid": author}, "content": {"raw": body}}
        return {"id": 12, "version": 7, "author": {"id": int(author)}, "text": body}

    author = w.payload["comment_author"]
    notes = [note(sender.marker(w.other), author)]
    writes = []
    malformed = False
    root = Target(w.provider, w.base, REPO, TOKEN).pulls + "/11"

    def remote(req):
        assert req.headers["authorization"] == "Bearer " + TOKEN
        if req.method == "GET":
            assert str(req.url).split("?")[0] == root + (
                "/comments" if w.cloud else "/activities"
            )
            if malformed:
                return httpx.Response(
                    200, json={"values": [], "next": "https://untrusted.invalid"}
                )
            items = (
                {"values": notes, "page": 1}
                if w.cloud
                else {
                    "values": [{"comment": r} for r in notes],
                    "size": len(notes),
                    "start": 0,
                    "isLastPage": True,
                }
            )
            return httpx.Response(200, json=items)
        writes.append(req.method)
        assert str(req.url) == root + "/comments" + (
            "/12" if req.method == "PUT" else ""
        )
        payload = json.loads(req.content)
        if not w.cloud:
            assert payload.get("version") == (7 if req.method == "PUT" else None)
        body = payload["content"]["raw"] if w.cloud else payload["text"]
        assert (
            body.startswith(sender.marker(w.pid))
            and TOKEN not in body
            and "Awaiting review" in body
        )
        notes[:] = [notes[0], note(body, author)]
        return httpx.Response(201)

    async def retry():
        async with w.sessions.begin() as db:
            entry = await db.get(DraftCommentDelivery, request.id)
            entry.due_at = datetime.now(UTC)
        return await sender.run_one(w.worker)

    monkeypatch.setattr(
        bitbucket_source,
        "create_integration_http_client",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(remote)),
    )
    monkeypatch.setattr(
        bitbucket_source, "egress_block_reason", AsyncMock(return_value=None)
    )
    assert await sender.run_one(w.worker) == "created"
    assert await retry() == "unchanged"
    notes[-1] = note(sender.marker(w.pid) + " old", author)
    assert await retry() == "updated"
    notes.append(notes[-1])
    assert await retry() == "failed"
    notes.pop()
    notes[-1] = note(sender.marker(w.pid), "777")
    assert await retry() == "failed"
    malformed = True
    assert await retry() == "failed"
    assert writes == ["POST", "PUT"]
    async with w.sessions() as db:
        entry = await db.get(DraftCommentDelivery, request.id)
        assert entry.failures == 3 and entry.due_at
        assert "Bitbucket" in entry.last_error and TOKEN not in entry.last_error
