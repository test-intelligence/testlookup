"""Drive publication from real generation and review transactions with GitHub stubbed."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.postgres import (
    ChangeRequestSettings as Policy,
    ChangeSnapshot,
    DraftCommentDelivery as Delivery,
    GenerationBatch,
    GitHubIntegration,
    ManagedTestCase,
)
from app.services import (
    github_change_source as github,
    github_pr_comment_service as comments,
    github_webhook_auth,
    pr_draft_comment as sender,
    pr_draft_comment_queue as queue,
    pr_draft_queue as jobs,
    rag_review_service as reviews,
    change_snapshots as snapshots,
)
from app.services.github_target import GitHubTarget
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.integration.test_pr_draft_persistence_postgres import (
    disable_score as disable_score,
    save,
    two_cases,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.parametrize("generating", [2], indirect=True),
]


@pytest.fixture
async def configured(generating, monkeypatch):
    w = generating
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://qa.example.test/")
    async with w.sessions.begin() as db:
        (await db.get(Policy, w.pid)).comment_enabled = True
        w.request = (await db.get(ChangeSnapshot, w.snapshot)).change_request_id
    w.source_api = github.GitHubChangeSource(
        GitHubTarget("https://api.github.com", "acme/demo", "fixture")
    )
    w.resolve = AsyncMock(return_value=w.source_api)
    monkeypatch.setattr(github, "for_project", w.resolve)
    monkeypatch.setattr(github, "egress_block_reason", AsyncMock(return_value=None))
    w.timeline = [
        {"id": 21, "body": comments._marker(w.pid) + "\nTest run"},
        {"id": 22, "body": sender.marker(w.other) + "\nOther project"},
    ]
    w.calls = []

    async def request(method, url, *, headers, json_body=None, params=None):
        assert w.sessions.kw["bind"].pool.checkedout() == 0
        assert headers["Authorization"] == "Bearer fixture"
        w.calls.append(method)
        if method == "PATCH":
            expected = (
                22 if json_body["body"].startswith(sender.marker(w.other)) else 23
            )
            assert (
                url
                == f"https://api.github.com/repos/acme/demo/issues/comments/{expected}"
            )
            found = next(item for item in w.timeline if item["id"] == expected)
            found["body"] = json_body["body"]
            return httpx.Response(200, json=found)
        assert url == "https://api.github.com/repos/acme/demo/issues/11/comments"
        if method == "GET":
            return httpx.Response(200, json=w.timeline)
        assert method == "POST"
        w.timeline.append({"id": 23, "body": json_body["body"]})
        return httpx.Response(201, json=w.timeline[-1])

    w.http = request
    monkeypatch.setattr(comments, "_request", request)
    return w


async def test_create_once_coalesce_reviews_and_only_edit_this_projects_marker(
    configured,
):
    w = configured
    saved = await save(w, two_cases())
    assert await sender.run_one(w.sessions) == "created"
    assert await sender.run_one(w.sessions) == "idle"
    body = w.timeline[-1]["body"]
    assert body.startswith(sender.marker(w.pid) + "\n**2 draft tests are ready")
    assert f"&project={w.pid}&prBatch={saved.batch_id}" in body
    assert w.source.change.title not in body and "return 2" not in body
    for item in two_cases()["cases"]:
        assert item["title"] not in body and item["expected_result"] not in body
    async with w.sessions.begin() as db:
        await queue.schedule(db, await db.get(ChangeSnapshot, w.snapshot), w.pid)
    assert await sender.run_one(w.sessions) == "unchanged"
    first, second = saved.case_ids
    async with w.sessions.begin() as db:
        await reviews.accept_case(db, saved.batch_id, first, None, w.lead)
        await reviews.reject_case(db, saved.batch_id, second, "other", w.lead)
    assert await sender.run_one(w.sessions) == "updated"
    assert w.calls == ["GET", "POST", "GET", "GET", "PATCH"]
    assert w.timeline[0]["body"].endswith("Test run") and w.timeline[1][
        "body"
    ].endswith("Other project")
    body = w.timeline[2]["body"]
    assert "Draft review complete" in body and "Accepted 1 · Rejected 1" in body
    assert len(w.timeline) == 3


async def test_two_enabled_projects_share_a_repository_without_sharing_comments(
    configured,
):
    w = configured
    saved = await save(w, two_cases())
    async with w.sessions.begin() as db:
        integration = GitHubIntegration(
            project_id=w.other, enabled=True, repo_owner="acme", repo_name="demo"
        )
        db.add(integration)
        await db.flush()
        db.add(
            Policy(
                project_id=w.other,
                enabled=True,
                comment_enabled=True,
                sponsor_id=w.admin.id,
                target_hash=github_webhook_auth.binding(integration),
            )
        )
        other = await snapshots.observe(db, w.other, w.source.change)
        await snapshots.advance(db, w.other, other.id, other.revision, "fetching")
        await snapshots.advance(
            db, w.other, other.id, other.revision, "failed", reason="private"
        )
        await queue.schedule(db, other, w.other)
    assert await sender.run_one(w.sessions) == "created"
    assert await sender.run_one(w.sessions) == "updated"
    assert await sender.run_one(w.sessions) == "idle"
    summary, before, after = (item["body"] for item in w.timeline)
    assert summary == comments._marker(w.pid) + "\nTest run"
    assert (
        before.startswith(sender.marker(w.other))
        and "Draft generation failed" in before
    )
    assert (
        f"project={w.other}&prNumber=11" in before and str(saved.batch_id) not in before
    )
    assert (
        after.startswith(sender.marker(w.pid))
        and f"project={w.pid}&prBatch={saved.batch_id}" in after
    )
    assert str(w.other) not in after and str(w.pid) not in before


@pytest.mark.parametrize("kind", ["no_tests", "failed"])
async def test_empty_or_unpriced_generation_does_not_publish_any_reason(
    configured, kind
):
    w = configured
    if kind == "no_tests":
        await save(w, {"behaviours": [], "cases": [], "reason": "private reason"})
    else:
        async with w.sessions.begin() as db:
            row = await db.get(ChangeSnapshot, w.snapshot)
            row.generation_deadline = datetime.now(timezone.utc) + jobs.LEASE
            snapshots.fail_job(row, "private reason")
            await jobs.record(db, row, w.pid, 11, "unpriced")
    assert await sender.run_one(w.sessions) == "created"
    body = w.timeline[2]["body"]
    assert (
        "No new draft tests needed" if kind == "no_tests" else "Draft generation failed"
    ) in body
    assert "private reason" not in body and w.source.change.title not in body


@pytest.mark.parametrize(
    "blocked", ["off", "disabled", "offline", "host", "sponsor", "egress"]
)
async def test_decision_to_post_is_scoped_and_rechecked(
    configured, monkeypatch, blocked
):
    w = configured
    if blocked == "off":
        async with w.sessions.begin() as db:
            (await db.get(Policy, w.pid)).comment_enabled = False
    await save(w, two_cases())
    if blocked == "disabled":
        async with w.sessions.begin() as db:
            (await db.get(Policy, w.pid)).comment_enabled = False
    elif blocked == "offline":
        monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    elif blocked == "sponsor":
        async with w.sessions.begin() as db:
            (await db.get(Policy, w.pid)).sponsor_id = None
    elif blocked == "host":
        w.resolve.return_value = github.GitHubChangeSource(
            GitHubTarget("https://elsewhere.invalid", "acme/demo", "fixture")
        )
    elif blocked == "egress":
        monkeypatch.setattr(
            github, "egress_block_reason", AsyncMock(return_value="blocked")
        )
    assert await sender.run_one(w.sessions) == {
        "off": "idle",
        "offline": "offline",
        "egress": "failed",
    }.get(blocked, "skipped")
    assert w.calls == []
    if blocked not in {"egress", "host"}:
        w.resolve.assert_not_awaited()


@pytest.mark.parametrize("lost", [False, True])
async def test_delivery_failure_preserves_drafts_and_lost_reply_does_not_duplicate(
    configured, monkeypatch, lost
):
    w = configured
    saved = await save(w, two_cases())

    async def unavailable(method, url, **kwargs):
        if method == "GET":
            return await w.http(method, url, **kwargs)
        if lost:
            await w.http(method, url, **kwargs)
            raise httpx.ReadTimeout("private token")
        return httpx.Response(403, text="private scope error")

    monkeypatch.setattr(comments, "_request", unavailable)
    assert await sender.run_one(w.sessions) == "failed"
    assert await sender.run_one(w.sessions) == "idle"
    async with w.sessions.begin() as db:
        delivery = await db.get(Delivery, w.request)
        assert delivery.failures == 1 and delivery.last_error == sender.ERROR
        assert delivery.due_at and delivery.lease_until is None
        delivery.due_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        assert (await db.get(GenerationBatch, saved.batch_id)).status == "complete"
        assert (
            len(
                (
                    await db.scalars(
                        select(ManagedTestCase).filter_by(
                            generation_batch_id=saved.batch_id
                        )
                    )
                ).all()
            )
            == 2
        )
    monkeypatch.setattr(comments, "_request", w.http)
    assert await sender.run_one(w.sessions) == ("unchanged" if lost else "created")
    assert len(w.timeline) == 3 and w.calls.count("POST") == 1


@pytest.mark.parametrize("stage", ["generation", "review"])
async def test_a_delivery_constraint_error_cannot_undo_a_draft_or_decision(
    configured, monkeypatch, stage
):
    w = configured
    if stage == "generation":
        insert = queue.insert
        monkeypatch.setattr(
            queue, "insert", lambda model: insert(model).values(revision=0)
        )
    saved = await save(w, two_cases())
    first = saved.case_ids[0]
    if stage == "review":
        update = queue.update
        monkeypatch.setattr(
            queue, "update", lambda model: update(model).values(target_hash=None)
        )
        async with w.sessions.begin() as db:
            await reviews.accept_case(db, saved.batch_id, first, None, w.lead)
    async with w.sessions() as db:
        assert (await db.get(GenerationBatch, saved.batch_id)).status == "complete"
        case = await db.get(ManagedTestCase, first)
        row = await db.get(Delivery, w.request)
        if stage == "generation":
            assert row is None and case.pr_draft_decision == "pending"
        else:
            assert row.revision == 1 and case.pr_draft_decision == "accepted"


async def test_recovery_after_interruption_ignores_late_completion(configured):
    w = configured
    await save(w, two_cases())
    now = datetime.now(timezone.utc)
    async with w.sessions.begin() as db:
        first = await queue.claim(db, now)
    async with w.sessions.begin() as db:
        assert await queue.claim(db, now) is None
        second = await queue.claim(db, now + queue.LEASE)
        assert second.deadline > first.deadline
    async with w.sessions.begin() as db:
        await queue.finish(db, first, sender.ERROR)
        row = await db.get(Delivery, w.request)
        assert row.lease_until == second.deadline and row.failures == 0


@pytest.mark.parametrize("event", ["decision", "disable"])
async def test_concurrent_worker_and_change_during_listing(
    configured, monkeypatch, event
):
    w = configured
    saved = await save(w, two_cases())
    listed, release = asyncio.Event(), asyncio.Event()

    async def paused(method, url, **kwargs):
        result = await w.http(method, url, **kwargs)
        listed.set()
        await release.wait()
        return result

    monkeypatch.setattr(comments, "_request", paused)
    async with asyncio.timeout(12):
        task = asyncio.create_task(sender.run_one(w.sessions))
        await listed.wait()
        assert await sender.run_one(w.sessions) == "idle"
        async with w.sessions.begin() as db:
            if event == "decision":
                await reviews.accept_case(
                    db, saved.batch_id, saved.case_ids[0], None, w.lead
                )
            else:
                (await db.get(Policy, w.pid)).comment_enabled = False
        release.set()
        assert await task == "skipped"
    assert w.calls == ["GET"]
    if event == "decision":
        assert await sender.run_one(w.sessions) == "created"
        assert "1 draft test is ready" in w.timeline[-1]["body"]
    else:
        assert await sender.run_one(w.sessions) == "idle"
