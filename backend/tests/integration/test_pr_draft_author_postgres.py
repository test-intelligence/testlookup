"""The job author under real row locks, permissions, lifecycle and audit rules."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select, update

from app.core.agent_principals import load_agent_scope
from app.core.config import settings
from app.models.postgres import (
    ApiKey,
    GenerationBatch,
    ManagedTestCase,
    ProjectMember,
    User,
    TestCaseAuditLog as Audit,
    TestCaseComment as Comment,
    TestCaseVersion as Version,
)
from app.routers.test_management_cases import case_response
from app.services import (
    agent_principal_service as agents,
    change_request_settings as drafts,
)
from app.services import pr_draft_author as authors
from app.services.case_generation import stage_generated_case
from app.services.rag_review_service import accept_case
from app.services.test_case_lifecycle_service import (
    retire_untouched_pr_draft,
    transition,
)
from tests.integration.pr_draft_world import world as world

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
async def enabled(world, monkeypatch):
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(
        drafts.feature_flags, "is_enabled", AsyncMock(return_value=True)
    )
    config = (await world.client.get(world.path)).json()
    world.target = {"target": config["target"]}
    response = await world.client.put(world.path, json=world.target | {"enabled": True})
    assert response.json()["enabled"]
    return world


async def generate(db, project_id):
    author = await authors.resolve_author(db, project_id)
    batch = GenerationBatch(
        project_id=project_id, created_by_id=author.id, generation_mode=authors.MODE
    )
    db.add(batch)
    await db.flush()
    case = await stage_generated_case(db, batch, author, {"title": "Check the total"})
    return author, batch, case


@pytest.mark.parametrize("flag", ["is_service_account", "is_synthetic"])
async def test_only_a_human_qa_lead_can_sponsor(world, flag):
    setattr(world.lead, flag, True)
    config = (await world.client.get(world.path)).json()
    assert not config["can_edit"]
    response = await world.client.put(
        world.path, json={"target": config["target"], "enabled": True}
    )
    assert response.status_code == 403


async def test_concurrent_first_use_has_one_identity_and_no_credential(enabled):
    w = enabled

    async def get_author():
        async with w.sessions.begin() as db:
            return await authors.resolve_author(db, w.pid)

    first, second = await asyncio.gather(get_author(), get_author())
    assert first.id == second.id != w.lead.id
    assert first.full_name == authors.NAME and first.sponsor_user_id == w.lead.id
    assert first.role == "AGENT" and first.is_synthetic and not first.has_local_password
    async with w.sessions.begin() as db:
        assert not await db.scalar(select(ProjectMember.id).filter_by(user_id=first.id))
        assert not await db.scalar(select(ApiKey.id).filter_by(user_id=first.id))
        assert (await load_agent_scope(db, first, w.pid)).project_id is None
        with pytest.raises(agents.AgentPrincipalError, match="job"):
            await agents.update_agent(db, first, actor=w.admin, project_ids=[w.other])
        with pytest.raises(agents.AgentPrincipalError, match="job"):
            await agents.mint_agent_key(
                db,
                first,
                actor=w.admin,
                project_id=w.pid,
                name="key",
                scopes=["project:read"],
            )
        with pytest.raises(authors.DraftAuthorBlocked):
            await authors.resolve_author(db, w.other)


async def test_draft_only_including_direct_calls_and_human_actions(enabled):
    w = enabled
    async with w.sessions.begin() as db:
        author, batch, case = await generate(db, w.pid)
        assert (
            case.status == "draft" and case.author_id == author.id and case.version == 1
        )
        response = await case_response(db, case, w.lead)
        assert (
            response.draft_author
            == "TestLookup draft tests · Sponsored by Draft tester"
        )
        for actor, wrong in [
            (w.lead, batch),
            (author, GenerationBatch(project_id=w.other, generation_mode=authors.MODE)),
            (author, GenerationBatch(project_id=w.pid, generation_mode="raw")),
            (
                author,
                GenerationBatch(
                    id=uuid4(), project_id=w.pid, generation_mode=authors.MODE
                ),
            ),
        ]:
            with pytest.raises(authors.DraftAuthorBlocked):
                await stage_generated_case(db, wrong, actor, {"title": "Wrong author"})
        for action in [
            "request_review",
            "claim_review",
            "approve",
            "activate",
            "deprecate",
        ]:
            with pytest.raises(HTTPException) as exc:
                await transition(
                    db, case.id, action, author, reason="No", review_required=False
                )
            assert exc.value.status_code == 403
        assert case.status == "draft" and case.version == 1
        assert await retire_untouched_pr_draft(db, w.pid, case.id, closed=True)
        assert not await retire_untouched_pr_draft(db, w.pid, case.id, closed=True)
        assert case.status == "deprecated" and case.deprecated_by_id == author.id
        assert case.deprecation_reason == "Pull request closed without merging"
        assert (
            await db.scalars(
                select(Version.version)
                .filter_by(test_case_id=case.id)
                .order_by(Version.version)
            )
        ).all() == [1, 2]
        assert set(
            await db.scalars(
                select(Audit.action).filter_by(entity_id=case.id, actor_id=author.id)
            )
        ) == {"ai_generated", "deprecate"}


async def test_a_batch_without_live_evidence_cannot_be_accepted(enabled):
    w = enabled
    async with w.sessions.begin() as db:
        _, batch, case = await generate(db, w.pid)
        with pytest.raises(HTTPException) as error:
            async with db.begin_nested():
                await accept_case(db, batch.id, case.id, None, w.admin)
        assert error.value.status_code == 409
        await db.refresh(case)
        assert case.version == 1 and case.status == "draft"


async def test_human_work_and_other_batches_cannot_be_retired(enabled):
    w = enabled
    async with w.sessions.begin() as db:
        for changes in [
            {"version": 2},
            {"assignee_id": w.lead.id},
            {"author_id": w.lead.id},
            {"status": "active"},
            {"ai_generated": False},
            {"generation_batch_id": None},
            {"last_executed_at": datetime.now(timezone.utc)},
            {"status": "review_requested"},
            {},
        ]:
            _, _, case = await generate(db, w.pid)
            for key, value in changes.items():
                setattr(case, key, value)
            if not changes:
                db.add(
                    Comment(
                        test_case_id=case.id, author_id=w.tester.id, content="Keep this"
                    )
                )
            await db.flush()
            assert not await retire_untouched_pr_draft(db, w.pid, case.id, closed=False)
            assert case.status != "deprecated"


async def test_revoked_or_demoted_sponsor_cannot_use_stale_objects(enabled):
    w = enabled
    async with w.sessions.begin() as db:
        author, batch, case = await generate(db, w.pid)
    async with w.sessions() as db:
        await db.get(User, w.lead.id)
        async with w.sessions.begin() as other:
            await other.execute(
                update(User).where(User.id == w.lead.id).values(is_active=False)
            )
        with pytest.raises(authors.DraftAuthorBlocked, match="sponsor is inactive"):
            await stage_generated_case(db, batch, author, {"title": "Stale"})
        assert not await db.scalar(
            select(ManagedTestCase.id).filter_by(title="Stale", project_id=w.pid)
        )
    async with w.sessions.begin() as db:
        await db.execute(
            update(User).where(User.id == w.lead.id).values(is_active=True)
        )
        await db.execute(
            update(ProjectMember).filter_by(user_id=w.lead.id).values(role="VIEWER")
        )
        with pytest.raises(authors.DraftAuthorBlocked, match="QA lead access"):
            await retire_untouched_pr_draft(db, w.pid, case.id, closed=False)


async def test_sponsor_change_preserves_attribution_and_revocation(enabled):
    w = enabled
    async with w.sessions.begin() as db:
        old, batch, case = await generate(db, w.pid)
        await db.execute(
            update(User)
            .where(User.id == w.lead.id)
            .values(erased_at=datetime.now(timezone.utc), is_active=False)
        )
    w.actor = w.admin
    for value in (False, True):
        response = await w.client.put(w.path, json=w.target | {"enabled": value})
        assert response.json()["enabled"] == value
    async with w.sessions.begin() as db:
        current = await authors.resolve_author(db, w.pid)
        assert old.id != current.id and current.sponsor_user_id == w.admin.id
        assert (await authors.author_labels(db, [case]))[case.id].endswith(
            "Erased user"
        )
        assert not await retire_untouched_pr_draft(db, w.pid, case.id, closed=True)
        with pytest.raises(authors.DraftAuthorBlocked):
            await stage_generated_case(db, batch, old, {"title": "Wrong sponsor"})
        current.is_active = False
        await db.flush()
        with pytest.raises(authors.DraftAuthorBlocked, match="revoked"):
            await authors.resolve_author(db, w.pid)
