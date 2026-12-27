"""From authenticated GitLab events to a project-scoped draft, with no live model or Git host."""

import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.postgres import (
    ChangeDelivery,
    ChangeRequest,
    ChangeSnapshot,
    DraftCommentDelivery,
    GitLabIntegration,
)
from app.routers import change_requests, github_deliveries, gitlab_deliveries
from app.services import (
    change_hosts,
    github_poll,
    github_refresh,
    gitlab_change_source as lab,
    gitlab_integration_service as integration,
    gitlab_webhook_auth as auth,
    pr_draft_comment as sender,
    pr_draft_jobs as jobs,
    pr_draft_review as review,
)
from app.services.change_source import UpdatedPull
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_jobs_postgres import age, job as job
from tests.integration.test_pr_draft_material_postgres import ready as ready

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

REPO = "acme/demo"
BASE = "https://git.example.invalid/lab"
URL = f"{BASE}/{REPO}/-/merge_requests/11"


@pytest.fixture
async def enabled(job, monkeypatch):
    w = job
    w.app.include_router(gitlab_deliveries.router)
    w.app.include_router(github_deliveries.router)
    redis = AsyncMock()
    redis.incr.return_value = 1
    monkeypatch.setattr(github_deliveries.redis_client, "get_redis", lambda: redis)
    async with w.sessions.begin() as db:
        db.add(
            GitLabIntegration(
                project_id=w.pid, enabled=True, base_url=BASE, project_path=REPO
            )
        )

    w.get = w.path + "?git_provider=gitlab"
    lab_options = (await w.client.get(w.get)).json()
    assert lab_options["active_elsewhere"] and not lab_options["enabled"]
    w.target = {"git_provider": "gitlab", "target": lab_options["target"]}
    assert (
        await w.client.post(w.path + "/webhook-secret", json=w.target)
    ).status_code == 409
    github = (await w.client.get(w.path)).json()
    assert (
        await w.client.put(w.path, json={"enabled": False, "target": github["target"]})
    ).status_code == 200
    result = await w.client.put(
        w.path, json=w.target | {"enabled": True, "comment_enabled": True}
    )
    assert result.json()["git_provider"] == "gitlab" and result.json()["enabled"]
    w.endpoint = result.json()["webhook_path"]
    secret = await w.client.post(w.path + "/webhook-secret", json=w.target)
    assert secret.headers["cache-control"] == "no-store"
    w.secret = secret.json()["secret"]
    assert (
        w.secret.startswith("whsec_")
        and w.secret not in (await w.client.get(w.get)).text
    )
    assert (await w.client.post(w.path + "/test", json=w.target)).json()["success"]
    w.source = w.source.model_copy(
        update={
            "change": w.source.change.model_copy(
                update={"provider": "gitlab", "url": URL}
            )
        }
    )
    w.reader = SimpleNamespace(
        target=change_hosts.GitLabTarget(BASE, REPO, "stub"),
        read=w.read,
        updates=AsyncMock(),
        _root=AsyncMock(return_value=BASE + "/api/v4/projects/acme%2Fdemo"),
    )
    monkeypatch.setattr(lab, "for_project", AsyncMock(return_value=w.reader))
    return w


async def send(w, event="evt1", *, url=URL, plain=None, invalid=False):
    body = json.dumps(
        {
            "object_kind": "merge_request",
            "project": {"id": 33, "path_with_namespace": REPO},
            "object_attributes": {
                "iid": 11,
                "target_project_id": 33,
                "url": url,
                "title": event,
            },
        }
    ).encode()
    stamp = str(int(time.time()))
    headers = (
        {"x-gitlab-token": plain}
        if plain
        else {
            "webhook-id": event,
            "webhook-timestamp": stamp,
            "webhook-signature": auth._sign(w.secret, event, stamp, body),
        }
    )
    return (
        await w.client.post(
            w.endpoint, content=body + (b" " if invalid else b""), headers=headers
        )
    ).status_code


async def test_both_auth_modes_and_retiring_a_binding(enabled):
    w = enabled
    assert await send(w, invalid=True) == 401
    assert await send(w, plain=w.secret) == 401
    assert await send(w, url="https://gitlab.com/acme/demo/-/merge_requests/11") == 202
    assert await github_refresh._one(w.worker) == "idle"
    old = w.secret
    new = (
        await w.client.post(
            w.path + "/webhook-secret", json=w.target | {"mode": "legacy"}
        )
    ).json()["secret"]
    assert (await w.client.get(w.get)).json()["legacy_webhook"]
    assert await send(w, plain=old) == 401
    assert await send(w) == 401
    assert await send(w, plain=new) == 202
    assert await send(w, plain=new) == 202
    async with w.sessions.begin() as db:
        assert (
            len(
                (
                    await db.scalars(select(ChangeDelivery).filter_by(project_id=w.pid))
                ).all()
            )
            == 1
        )
        for path in ("new/demo", REPO):
            await integration.upsert_integration(
                db,
                project_id=w.pid,
                actor=w.lead,
                enabled=True,
                base_url=BASE,
                project_path=path,
            )
    assert await send(w, plain=new) == 401
    assert not (await w.client.get(w.get)).json()["enabled"]
    assert await github_refresh._one(w.worker) == "idle"
    w.read.assert_not_called()


async def test_offline_private_poll_local_model_and_no_note(enabled, monkeypatch):
    w = enabled
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    monkeypatch.setattr(
        settings,
        "INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_GITLAB",
        "https://git.example.invalid",
    )
    monkeypatch.setattr(
        settings, "INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_GITHUB", "https://github.com"
    )
    w.reader.updates.return_value = (
        [
            UpdatedPull(
                11, datetime.now(timezone.utc), w.source.change.head_sha, "opened"
            )
        ],
        False,
    )
    assert (await github_poll.sweep(w.worker))["queued"] == 1
    assert await github_refresh._one(w.worker) == "processed"
    async with w.sessions() as db:
        request = (
            await db.scalars(
                select(ChangeRequest).filter_by(project_id=w.pid, provider="gitlab")
            )
        ).one()
        w.snapshot = (
            await db.scalar(
                select(ChangeSnapshot).filter_by(change_request_id=request.id)
            )
        ).id
    await age(w)
    w.config.update(provider="ollama", model="offline-local", offline_mode=True)
    w.llm._provider, w.llm._model = "ollama", "offline-local"
    w.inner.num_ctx, w.inner.num_predict = 32768, 4096
    assert await jobs.run_one(w.worker) == "drafted"
    w.call.assert_awaited_once()
    async with w.sessions() as db:
        assert await db.get(DraftCommentDelivery, request.id) is None
    assert await sender.run_one(w.worker) == "offline"
    assert await jobs.run_one(w.worker) == "idle"
    jobs.github_change_source.for_project.assert_not_called()


async def test_reject_foreign_host_response_before_a_snapshot_is_saved(enabled):
    w = enabled
    change = w.source.change.model_copy(
        update={"url": URL.replace(BASE, "https://other.invalid")}
    )
    w.source = w.source.model_copy(update={"change": change})
    assert await send(w) == 202
    assert await github_refresh._one(w.worker) == "failed"
    async with w.sessions() as db:
        assert not await db.scalar(
            select(ChangeRequest.id).filter_by(project_id=w.pid, provider="gitlab")
        )
    w.call.assert_not_called()


async def test_poll_webhook_draft_and_unchanged_head(enabled):
    w = enabled
    w.app.include_router(change_requests.router)
    w.reader.updates.return_value = (
        [
            UpdatedPull(
                11, datetime.now(timezone.utc), w.source.change.head_sha, "opened"
            )
        ],
        False,
    )
    assert (await github_poll.sweep(w.worker))["queued"] == 1
    assert await github_refresh._one(w.worker) == "processed"
    async with w.sessions() as db:
        request = (
            await db.scalars(
                select(ChangeRequest).filter_by(project_id=w.pid, provider="gitlab")
            )
        ).one()
        w.snapshot = (
            await db.scalar(
                select(ChangeSnapshot).filter_by(change_request_id=request.id)
            )
        ).id
        assert request.url == URL and review._root(request) == URL.removesuffix(
            "/merge_requests/11"
        )
    await age(w)
    result = (
        await w.client.get(
            f"/api/v1/projects/{w.pid}/change-requests", params={"q": "!11"}
        )
    ).json()
    assert result["git_provider"] == "gitlab"
    assert {pr["provider"] for pr in result["items"]} == {"github", "gitlab"}
    assert await jobs.run_one(w.worker) == "drafted"
    assert await send(w) == 202
    assert await send(w) == 202
    assert await github_refresh._one(w.worker) == "processed"
    assert await github_refresh._one(w.worker) == "idle"
    await age(w)
    assert await jobs.run_one(w.worker) == "idle"
    w.call.assert_awaited_once()
    jobs.github_change_source.for_project.assert_not_called()


async def test_one_mr_note_and_fail_closed_listing(enabled, monkeypatch):
    w = enabled
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://qa.example.test")
    assert await send(w) == 202
    assert await github_refresh._one(w.worker) == "processed"
    async with w.sessions() as db:
        request = (
            await db.scalars(
                select(ChangeRequest).filter_by(project_id=w.pid, provider="gitlab")
            )
        ).one()
        w.snapshot = (
            await db.scalar(
                select(ChangeSnapshot).filter_by(change_request_id=request.id)
            )
        ).id
    await age(w)
    assert await jobs.run_one(w.worker) == "drafted"
    notes = [{"id": 8, "body": sender.marker(w.other)}]
    writes = []

    def remote(req):
        assert req.headers["private-token"] == "stub"
        if req.url.path.endswith("/user"):
            return httpx.Response(200, json={"id": 13})
        base = "/lab/api/v4/projects/acme/demo/merge_requests/11/notes"
        if req.method == "GET":
            assert req.url.path == base
            return httpx.Response(200, json=notes)
        writes.append(req.method)
        assert req.url.path == base + ("/12" if req.method == "PUT" else "")
        note = json.loads(req.content)
        assert note["body"].startswith(sender.marker(w.pid))
        notes[:] = [notes[0], dict(note, id=12, author={"id": 13})]
        return httpx.Response(200)

    def client(**kwargs):
        return httpx.AsyncClient(transport=httpx.MockTransport(remote))

    async def requeue():
        async with w.sessions.begin() as db:
            entry = await db.get(DraftCommentDelivery, request.id)
            entry.due_at = datetime.now(timezone.utc)

    monkeypatch.setattr(sender, "create_integration_http_client", client)
    assert await sender.run_one(w.worker) == "created"
    await requeue()
    assert await sender.run_one(w.worker) == "unchanged"
    notes[-1]["body"] = sender.marker(w.pid) + " old"
    await requeue()
    assert await sender.run_one(w.worker) == "updated"
    notes[-1]["author"]["id"] = 88
    await requeue()
    assert await sender.run_one(w.worker) == "failed"
    notes[:] = [notes[0]] * 100
    await requeue()
    assert await sender.run_one(w.worker) == "failed"
    assert writes == ["POST", "PUT"]
