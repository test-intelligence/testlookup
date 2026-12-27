"""Exercise the real snapshot and policy checks across simulated model calls."""

import json
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.models.postgres import ChangeRequestSettings, ChangeSnapshot, User
from app.services import change_snapshots as snapshots
from app.services import pr_draft_generation as gen
from app.services import pr_draft_material as material
from app.services.pr_draft_author import DraftAuthorBlocked
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_material_postgres import collect, ready as ready
from tests.services.test_pr_draft_generation import answer

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
async def generating(ready, monkeypatch, request):
    w = ready
    monkeypatch.setattr(
        material.defect_jira_service,
        "resolve_jira_config",
        AsyncMock(return_value={"enabled": False}),
    )
    async with w.sessions.begin() as db:
        (await db.get(ChangeRequestSettings, w.pid)).max_cases = getattr(
            request, "param", 1
        )
    w.context = await collect(w)
    async with w.sessions.begin() as db:
        row = await snapshots.advance(db, w.pid, w.snapshot, w.revision, "generating")
        w.revision = row.revision
    return w


async def generate(w, call):
    return await gen.generate_for_snapshot(
        w.sessions, w.pid, w.snapshot, w.revision, w.context, call
    )


async def test_invalid_then_valid_retry_has_no_reply_or_held_locks(generating):
    w = generating
    calls = []

    async def call(system, user):
        assert w.sessions.kw["bind"].pool.checkedout() == 0
        async with w.sessions.begin() as db:
            assert await db.scalar(
                select(ChangeSnapshot)
                .filter_by(id=w.snapshot)
                .with_for_update(nowait=True)
            )
            assert await db.scalar(
                select(ChangeRequestSettings)
                .filter_by(project_id=w.pid)
                .with_for_update(nowait=True)
            )
        assert system == gen.get_prompt_text(gen.PROMPT)
        assert user.startswith("Case limit 1.") and user.endswith(w.context.payload)
        assert "leaked" not in user
        calls.append(user)
        obj = answer()
        if len(calls) == 1:
            obj["cases"].append(dict(obj["cases"][0], title="leaked"))
        return json.dumps(obj)

    result = await generate(w, call)
    assert len(calls) == 2 and "did not pass validation" in calls[1]
    assert result.model_dump() == answer()


async def test_two_invalid_answers_record_only_a_safe_failure(generating):
    w = generating
    call = AsyncMock(return_value="pretend credentials")
    with pytest.raises(gen.InvalidDraftOutput, match="twice"):
        await generate(w, call)
    assert call.await_count == 2
    async with w.sessions() as db:
        row = await db.get(ChangeSnapshot, w.snapshot)
        assert (row.state, row.reason, row.revision) == (
            "failed",
            gen.INVALID,
            w.revision + 1,
        )
    with pytest.raises(snapshots.StaleSnapshot):
        await generate(w, call)
    assert call.await_count == 2


async def test_empty_answer_is_never_retried(generating):
    call = AsyncMock(
        return_value=json.dumps({"cases": [], "behaviours": [], "reason": "No change"})
    )
    assert (await generate(generating, call)).reason == "No change"
    call.assert_awaited_once()


async def test_provider_failure_belongs_to_job_not_format_retry(generating):
    call = AsyncMock(side_effect=TimeoutError)
    with pytest.raises(TimeoutError):
        await generate(generating, call)
    call.assert_awaited_once()


@pytest.mark.parametrize("change", ["payload", "evidence", "digest"])
async def test_modified_context_cannot_reach_provider(generating, change):
    w = generating
    if change == "payload":
        w.context = replace(w.context, payload="another PR")
    elif change == "digest":
        w.context = replace(w.context, digest="1" * 64)
    else:
        w.context.items["E1"] = replace(w.context.items["E1"], source="other.py")
    call = AsyncMock()
    with pytest.raises(snapshots.StaleSnapshot):
        await generate(w, call)
    call.assert_not_awaited()


@pytest.mark.parametrize("change", ["commit", "exclusion", "sponsor", "disable"])
async def test_revalidate_before_retry(generating, change):
    w = generating

    async def raced(system, user):
        async with w.sessions.begin() as db:
            if change == "commit":
                await snapshots.observe(
                    db, w.pid, w.source.change.model_copy(update={"head_sha": "a" * 40})
                )
            elif change == "exclusion":
                (await db.get(ChangeRequestSettings, w.pid)).excluded_paths = [
                    "cart.py"
                ]
            elif change == "sponsor":
                (await db.get(User, w.lead.id)).is_active = False
            else:
                (await db.get(ChangeRequestSettings, w.pid)).enabled = False
        return "invalid"

    call = AsyncMock(side_effect=raced)
    expected = (
        DraftAuthorBlocked
        if change in ("sponsor", "disable")
        else snapshots.StaleSnapshot
    )
    with pytest.raises(expected):
        await generate(w, call)
    call.assert_awaited_once()
    async with w.sessions() as db:
        assert (await db.get(ChangeSnapshot, w.snapshot)).state != "failed"
