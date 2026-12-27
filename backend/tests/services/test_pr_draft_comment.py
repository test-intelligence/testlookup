"""No project or PR strings can enter the fixed GitHub draft comment."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from app.services import github_pr_comment_service as comments
from app.services import pr_draft_comment as sender
from app.services.pr_draft_comment_queue import Claim, LEASE


@pytest.fixture
def claim():
    return Claim(
        uuid4(), uuid4(), "target", "private/repo", 12, 3, datetime.now(timezone.utc)
    )


@pytest.mark.parametrize(
    ("pending", "accepted", "failed", "headline"),
    [
        (2, 0, False, "2 draft tests are ready for review."),
        (1, 1, False, "1 draft test is ready for review."),
        (0, 0, False, "No new draft tests needed."),
        (0, 1, False, "Draft review complete."),
        (2, 0, True, "Draft generation failed."),
    ],
)
def test_counts_only_comment_has_its_own_project_marker(
    claim, pending, accepted, failed, headline
):
    body = sender.render(
        claim,
        sender.Summary(pending, accepted, 0, None, failed),
        "https://qa.example.test/app/",
    )
    assert body.startswith(sender.marker(claim.project) + "\n**" + headline + "**")
    assert claim.repository not in body and comments._marker(claim.project) not in body
    assert str(claim.request) not in body
    assert (
        f"https://qa.example.test/app/test-management?tab=pull-requests&project={claim.project}&prNumber=12"
        in body
    )


@pytest.mark.parametrize(
    "base",
    [
        "",
        "javascript:void(0)",
        "https://a:b@example.test",
        "https://a.test\n[bad]",
        "https://a.test/?token=private",
        "https://a.test/p)",
    ],
)
def test_invalid_dashboard_does_not_produce_a_link(base, claim):
    with pytest.raises(ValueError):
        sender.render(claim, sender.Summary(1, 0, 0, None, False), base)


@pytest.mark.asyncio
async def test_scans_beyond_run_summary_and_foreign_draft_markers_and_stops_at_own(
    claim, monkeypatch
):
    marker = sender.marker(claim.project)
    listing = AsyncMock(
        side_effect=[
            httpx.Response(
                200,
                json=[
                    {"id": 1, "body": comments._marker(claim.project)},
                    {"id": 2, "body": sender.marker(uuid4())},
                ],
            ),
            httpx.Response(200, json=[{"id": 3, "body": marker + "\nprivate body"}]),
        ]
    )
    monkeypatch.setattr(comments, "_COMMENT_PAGE_SIZE", 2)
    monkeypatch.setattr(comments, "_request", listing)
    found = await comments.lookup_comment(
        "https://api.github.com", claim.repository, 12, {}, marker
    )
    assert found.id == 3 and found.body.endswith("private body")
    assert "private body" not in repr(found)
    assert listing.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result",
    [
        None,
        {},
        [{"id": 1}],
        [{"body": "marker", "id": None}],
        [{"id": 4, "body": "other"}],
    ],
)
async def test_uncertain_search_never_authorizes_another_post(result, monkeypatch):
    listing = AsyncMock(
        return_value=httpx.Response(200, json=result)
        if result is not None
        else httpx.Response(200, text="null")
    )
    monkeypatch.setattr(
        comments,
        "_COMMENT_PAGE_SIZE",
        1 if result == [{"id": 4, "body": "other"}] else 100,
    )
    monkeypatch.setattr(comments, "_request", listing)
    with pytest.raises(RuntimeError):
        await comments.lookup_comment(
            "https://api.github.com", "acme/demo", 12, {}, "marker"
        )
    assert {call.args[0] for call in listing.await_args_list} == {"GET"}


def test_delivery_uses_a_durable_lease_longer_than_the_worker():
    from app.worker.celery_app import celery_app
    from app.worker.tasks import update_pr_draft_comment as task
    from app.worker.queue_inventory import AI_ANALYSIS_QUEUE

    entry = celery_app.conf.beat_schedule["update-pr-draft-comment"]
    assert entry["task"] == task.name
    assert entry["options"]["queue"] == task.queue == AI_ANALYSIS_QUEUE
    assert celery_app.conf.task_routes[task.name]["queue"] == AI_ANALYSIS_QUEUE
    assert entry["options"]["expires"] <= entry["schedule"]
    assert 90 < task.soft_time_limit < task.time_limit < LEASE.total_seconds()
