"""W28 TCM-01 / TCM-02 / TCM-05 on real PostgreSQL (committed rows).

* review OFF: a tester moves a Draft case to Active and back to Draft, each
  move committed with its version;
* review ON: a QA lead approves a case they wrote straight from Review
  requested, with a reason: ONE version for the approval, and the pending
  review row decided by them;
* a project row inserted without naming the setting reads review off, and
  the two policy reads agree with the stored value;
* the edit path commits: an Active case keeps its status, the version names
  its source and owner, the "edited after approval" marker is set with review
  on, and the audit row (a JSON column) stores the owner and suite ids;
* a recorded plan execution stores the case version it ran against.

Self-owned, project-scoped fixtures, removed afterwards (the
``test_test_case_lifecycle_postgres.py`` pattern). Requires
``TESTLOOKUP_POSTGRES_TEST_DSN`` and a database migrated to head.
"""
from __future__ import annotations

import os
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.postgres import (
    GenerationBatch,
    KnowledgeChunk,
    KnowledgeSource,
    ManagedTestCase,
    Project,
    ProjectMember,
    TestCaseAuditLog as AuditLogModel,
    TestCaseReview as ReviewModel,
    TestCaseVersion as VersionModel,
    TestPlan as PlanModel,
    TestPlanItem as PlanItemModel,
    TestSuite as SuiteModel,
    User,
    UserRole,
)
from app.models.schemas import ManagedTestCaseUpdate
from app.routers.rag_generation import get_case_citations
from app.services import feature_flags, rag_generation_service, rag_retrieval_service, rag_review_service
from app.services.test_case_lifecycle_service import transition
from app.services.test_case_review_policy import (
    project_requires_case_review,
    review_required_by_project,
)
from app.services.test_management_service import (
    record_test_plan_execution,
    update_managed_test_case,
)

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


@pytest.fixture
async def pg_engine():
    engine = create_async_engine(_dsn(), pool_size=2, max_overflow=0)
    try:
        yield engine
    finally:
        await engine.dispose()


def _person(role: UserRole, label: str, token: str) -> User:
    return User(
        id=uuid.uuid4(),
        email=f"w28-{label}-{token}@example.invalid",
        username=f"w28-{label}-{token}",
        full_name=f"W28 {label.title()}",
        hashed_password="not-a-real-password",
        role=role,
    )


@pytest.fixture
async def world(pg_engine):
    token = uuid.uuid4().hex[:12]
    tester = _person(UserRole.TESTER, "tester", token)
    lead = _person(UserRole.QA_LEAD, "lead", token)
    owner = _person(UserRole.TESTER, "owner", token)
    project = Project(id=uuid.uuid4(), name=f"W28 review {token}", slug=f"w28-review-{token}")
    factory = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with factory() as session:
        session.add_all([tester, lead, owner, project])
        await session.flush()
        session.add(ProjectMember(id=uuid.uuid4(), user_id=owner.id, project_id=project.id, role="TESTER"))
        await session.commit()
    try:
        yield SimpleNamespace(
            factory=factory, tester=tester, lead=lead, owner=owner, project=project, token=token
        )
    finally:
        async with factory() as session:
            case_ids = select(ManagedTestCase.id).where(ManagedTestCase.project_id == project.id)
            await session.execute(delete(AuditLogModel).where(AuditLogModel.project_id == project.id))
            await session.execute(delete(ReviewModel).where(ReviewModel.test_case_id.in_(case_ids)))
            await session.execute(delete(VersionModel).where(VersionModel.test_case_id.in_(case_ids)))
            await session.execute(delete(PlanModel).where(PlanModel.project_id == project.id))
            await session.execute(delete(ManagedTestCase).where(ManagedTestCase.project_id == project.id))
            await session.execute(delete(SuiteModel).where(SuiteModel.project_id == project.id))
            await session.execute(delete(Project).where(Project.id == project.id))
            await session.execute(delete(User).where(User.id.in_([tester.id, lead.id, owner.id])))
            await session.commit()


async def _case(session, world, *, status="draft", author=None, version=1) -> ManagedTestCase:
    case = ManagedTestCase(
        id=uuid.uuid4(),
        project_id=world.project.id,
        title="Pay with a card",
        status=status,
        version=version,
        author_id=(author or world.tester).id,
        steps=[{"step_number": 1, "action": "Open checkout", "expected_result": "The cart shows"}],
    )
    session.add(case)
    await session.commit()
    return case


async def _versions(session, case_id) -> list[VersionModel]:
    return list(
        (
            await session.execute(
                select(VersionModel).where(VersionModel.test_case_id == case_id).order_by(VersionModel.version)
            )
        ).scalars()
    )


async def _status(session, case_id) -> str:
    return (
        await session.execute(select(ManagedTestCase.status).where(ManagedTestCase.id == case_id))
    ).scalar_one()


async def test_review_off_a_tester_moves_draft_to_active_and_back(world):
    async with world.factory() as session:
        case = await _case(session, world)
        await transition(session, case.id, "activate", world.tester, expected_version=1, review_required=False)
        await session.commit()
        assert await _status(session, case.id) == "active"
        await transition(session, case.id, "revise", world.tester, expected_version=2, review_required=False)
        await session.commit()
        assert await _status(session, case.id) == "draft"

        versions = await _versions(session, case.id)
        assert [(v.version, v.change_type, v.status, v.source) for v in versions] == [
            (2, "activate", "active", "person"),
            (3, "revise", "draft", "person"),
        ]
        audits = (
            await session.execute(
                select(AuditLogModel.policy_snapshot).where(AuditLogModel.entity_id == case.id)
            )
        ).scalars().all()
        assert [snapshot["review_required"] for snapshot in audits] == [False, False]


async def test_review_on_a_lead_self_approves_from_review_requested(world):
    async with world.factory() as session:
        case = await _case(session, world, author=world.lead)
        await transition(session, case.id, "request_review", world.lead, review_required=True)
        await session.commit()
        await transition(
            session, case.id, "approve", world.lead,
            reason="Walked through it with the team", expected_version=2, review_required=True,
        )
        await session.commit()

        assert await _status(session, case.id) == "approved"
        versions = await _versions(session, case.id)
        assert [(v.version, v.change_type) for v in versions] == [(2, "request_review"), (3, "approve")]
        (review,) = (
            await session.execute(select(ReviewModel).where(ReviewModel.test_case_id == case.id))
        ).scalars().all()
        assert review.status == "approved"
        assert review.reviewer_id == world.lead.id
        assert review.human_notes == "Walked through it with the team"
        assert review.reviewed_at is not None
        snapshot = (
            await session.execute(
                select(AuditLogModel.policy_snapshot).where(
                    AuditLogModel.entity_id == case.id, AuditLogModel.action == "approve"
                )
            )
        ).scalar_one()
        assert snapshot["self_approval"] is True and snapshot["review_required"] is True


async def test_a_project_without_the_setting_reads_review_off(world, pg_engine):
    async with world.factory() as session:
        other = uuid.uuid4()
        await session.execute(
            text("INSERT INTO projects (id, name, slug) VALUES (:id, :n, :s)"),
            {"id": other, "n": f"W28 bare {world.token}", "s": f"w28-bare-{world.token}"},
        )
        await session.commit()
        try:
            assert await project_requires_case_review(session, other) is False
            assert await project_requires_case_review(session, world.project.id) is False
            await session.execute(
                update(Project).where(Project.id == world.project.id).values(require_case_review=True)
            )
            await session.commit()
            assert await project_requires_case_review(session, world.project.id) is True
            assert await review_required_by_project(session, {world.project.id, other}) == {
                world.project.id: True,
                other: False,
            }
            assert await review_required_by_project(session, set()) == {}
        finally:
            await session.execute(delete(Project).where(Project.id == other))
            await session.commit()


async def test_an_edit_commits_without_a_status_change_and_with_its_marker(world):
    async with world.factory() as session:
        await session.execute(
            update(Project).where(Project.id == world.project.id).values(require_case_review=True)
        )
        await session.commit()
        case = await _case(session, world, status="active")

        await update_managed_test_case(
            session,
            case.id,
            ManagedTestCaseUpdate(
                expected_version=1,
                steps=[
                    {"step_number": 1, "action": "Open checkout", "expected_result": "The cart shows"},
                    {"step_number": 2, "action": "Pay", "expected_result": "Paid"},
                ],
                assignee_id=world.owner.id,
                suite_name=f"Checkout {world.token}",
            ),
            world.tester,
        )
        await session.commit()

        row = (
            await session.execute(select(ManagedTestCase).where(ManagedTestCase.id == case.id))
        ).scalar_one()
        assert row.status == "active" and row.version == 2
        assert row.edited_since_approval_version == 2
        assert row.assignee_id == world.owner.id and row.test_suite_id is not None
        (version,) = await _versions(session, case.id)
        assert (version.change_type, version.source, version.assignee_id) == ("updated", "person", world.owner.id)
        audit = (
            await session.execute(
                select(AuditLogModel.new_values).where(
                    AuditLogModel.entity_id == case.id, AuditLogModel.action == "updated"
                )
            )
        ).scalar_one()
        assert audit["assignee_id"] == str(world.owner.id)
        assert audit["test_suite_id"] == str(row.test_suite_id)


async def test_a_recorded_execution_stores_the_case_version(world):
    async with world.factory() as session:
        case = await _case(session, world, status="active", version=3)
        plan = PlanModel(id=uuid.uuid4(), project_id=world.project.id, name=f"W28 plan {world.token}")
        session.add(plan)
        await session.flush()
        item = PlanItemModel(id=uuid.uuid4(), plan_id=plan.id, test_case_id=case.id)
        session.add(item)
        await session.commit()

        await record_test_plan_execution(session, plan.id, item.id, "passed", None, None, world.tester)
        await session.commit()

        stored = (
            await session.execute(
                select(PlanItemModel.executed_case_version, func.count()).where(
                    PlanItemModel.id == item.id
                ).group_by(PlanItemModel.executed_case_version)
            )
        ).one()
        assert stored == (3, 1)



async def test_grounded_draft_disposition_and_distinct_lifecycle_reviewer(world, monkeypatch):
    requester = world.lead
    reviewer = world.owner
    reviewer.role = UserRole.QA_ENGINEER
    source_id = uuid.uuid4()
    vector_id = f"draft-review-{world.token}"
    document = "The checkout discount survives a refresh."
    cited_case = {
        "title": "Checkout discount survives refresh",
        "steps": [{"step_number": 1, "action": "Refresh checkout", "expected_result": "Discount remains"}],
        "evidence_ids": ["EVIDENCE-1"],
    }
    vector_collection = SimpleNamespace(query=lambda **_kwargs: {
        "ids": [[vector_id]],
        "documents": [[document]],
        "distances": [[0.1]],
        "metadatas": [[{
            "source_id": str(source_id),
            "section_heading": "Checkout requirements",
            "requirement_id": "CHECKOUT-1",
        }]],
    })

    generation_enabled = True

    async def feature_is_enabled(name, **_kwargs):
        return name == "knowledge_rag" and generation_enabled

    monkeypatch.setattr(feature_flags, "is_enabled", feature_is_enabled)
    monkeypatch.setattr(
        rag_retrieval_service, "_get_or_create_knowledge_collection", AsyncMock(return_value=vector_collection),
    )
    monkeypatch.setattr(rag_generation_service, "_call_llm_generate", AsyncMock(return_value=[cited_case]))
    async with world.factory() as session:
        await session.execute(update(User).where(User.id == reviewer.id).values(role=reviewer.role))
        await session.execute(
            update(ProjectMember).where(
                ProjectMember.user_id == reviewer.id,
                ProjectMember.project_id == world.project.id,
            ).values(role="QA_ENGINEER")
        )
        await session.execute(
            update(Project).where(Project.id == world.project.id).values(require_case_review=True)
        )
        session.add(ProjectMember(user_id=requester.id, project_id=world.project.id, role="QA_LEAD"))
        session.add(KnowledgeSource(
            id=source_id,
            project_id=world.project.id,
            source_type="uploaded_document",
            title="Checkout requirements",
            canonical_url=f"{world.project.id}/checkout.md",
            content_hash="a" * 64,
        ))
        await session.flush()
        session.add(KnowledgeChunk(
            source_id=source_id,
            project_id=world.project.id,
            vector_id=vector_id,
            chunk_index=0,
        ))
        await session.commit()

        result = await rag_generation_service.grounded_generate(
            session,
            project_id=world.project.id,
            prompt_text="Draft checkout coverage",
            source_ids=[source_id],
            generation_config=None,
            current_user=requester,
            persist=True,
        )
    case_id = uuid.UUID(result.created_ids[0])

    # Pausing new generation leaves existing drafts reviewable and citable.
    generation_enabled = False
    async with world.factory() as session:
        with pytest.raises(HTTPException, match="Knowledge RAG feature is not enabled") as refused:
            await rag_generation_service.grounded_generate(
                session, world.project.id, "Draft checkout coverage", [source_id], None, requester,
                persist=True,
            )
        assert refused.value.status_code == 503
        assert await _status(session, case_id) == "draft"
        await rag_review_service.accept_case(session, result.batch_id, case_id, None, reviewer)
        await session.commit()

    async with world.factory() as session:
        assert await _status(session, case_id) == "draft"
        batch = await session.get(GenerationBatch, result.batch_id)
        assert batch.cases_accepted == 1
        citations = await get_case_citations(case_id, db=session, current_user=reviewer)
        assert [(citation["chunk_vector_id"], citation["chunk_text_preview"]) for citation in citations] == [
            (vector_id, document),
        ]
        with pytest.raises(HTTPException) as direct_activation:
            await transition(session, case_id, "activate", requester, expected_version=1, review_required=True)
        assert direct_activation.value.status_code == 409
        await session.rollback()

    async with world.factory() as session:
        for action, actor, version in (
            ("request_review", requester, 1),
            ("claim_review", reviewer, 2),
            ("approve", reviewer, 3),
            ("activate", requester, 4),
        ):
            await transition(
                session, case_id, action, actor, expected_version=version,
                review_required=True, reason="Checked the checkout requirement",
            )
            await session.commit()

    async with world.factory() as session:
        assert await _status(session, case_id) == "active"
        versions = await _versions(session, case_id)
        assert [(v.version, v.change_type, v.status) for v in versions] == [
            (1, "created", "draft"),
            (2, "request_review", "review_requested"),
            (3, "claim_review", "under_review"),
            (4, "approve", "approved"),
            (5, "activate", "active"),
        ]
        review = await session.scalar(select(ReviewModel).where(ReviewModel.test_case_id == case_id))
        assert review.reviewer_id == reviewer.id
        assert review.status == "approved"


async def test_description_generation_and_requirements_access(world, monkeypatch):
    import httpx
    from fastapi import FastAPI, HTTPException
    from app.core.deps import get_current_active_user, get_db
    from app.routers import test_management_ai as api
    from app.services import test_management_ai_service as svc, test_case_ai_agent as ai
    from app.worker import tasks
    from app.models.postgres import RequirementCoverage

    app = FastAPI()
    app.include_router(api.router)

    async def database():
        async with world.factory() as session:
            yield session

    app.dependency_overrides[get_db] = database
    actor = world.tester
    app.dependency_overrides[get_current_active_user] = lambda: actor
    limit = AsyncMock()
    monkeypatch.setattr(api, "refuse_past_the_generation_limit", limit)
    queue = Mock(return_value=SimpleNamespace(id="job"))
    monkeypatch.setattr(tasks.extract_case_requirements_task, "delay", queue)
    owner = AsyncMock()
    monkeypatch.setattr(svc, "record_ai_task_owner", owner)
    pid = world.project.id
    body = dict(project_id=str(pid), requirements="Check checkout")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:

        async def extract():
            return await client.post("/cases/ai-requirements/async", json=body)

        assert (await extract()).status_code == 403
        actor = world.owner
        actor.role = UserRole.VIEWER
        assert (await extract()).status_code == 403
        actor.role = UserRole.TESTER
        limit.side_effect = HTTPException(429, "Limit")
        assert (await extract()).status_code == 429
        queue.assert_not_called()
        limit.side_effect = None
        response = await extract()
        assert response.status_code == 200, response.text
        queue.assert_called_once_with("Check checkout", str(pid))
        owner.assert_awaited_once_with("job", user_id=actor.id, project_id=pid)
        monkeypatch.setattr(
            svc,
            "_read_ai_task_owner",
            AsyncMock(return_value=(str(actor.id), str(pid))),
        )
        monkeypatch.setattr(
            svc,
            "get_ai_task_status",
            lambda key: dict(task_id=key, status="success", result={}),
        )
        assert (await client.get("/cases/ai-task/job")).status_code == 200
        actor = world.tester
        assert (await client.get("/cases/ai-task/job")).status_code == 404
        actor = world.owner
        monkeypatch.setattr(
            ai,
            "run_tool_for_project",
            AsyncMock(
                return_value={
                    "test_cases": [
                        dict(
                            title="Apply discount",
                            objective="Limit",
                            requirement_refs=["R1", "R9"],
                            verification=["Reject 91%"],
                        )
                    ]
                }
            ),
        )
        confirmation = dict(
            items=[
                dict(
                    id="R1",
                    ears="Reject excess",
                    source="checkout",
                    blocking_ambiguity="Which tier?",
                )
            ],
            continue_unanswered=True,
        )
        response = await client.post(
            "/cases/ai-generate",
            json={**body, "confirmed": confirmation, "persist": True},
        )
        assert response.status_code == 200, response.text
        cid = uuid.UUID(response.json()["created_ids"][0])
    async with world.factory() as db:
        case = await db.get(ManagedTestCase, cid)
        assert (
            case.status == "draft" and case.expected_result == "Must check:\nReject 91%"
        )
        batch = await db.get(GenerationBatch, case.generation_batch_id)
        assert (
            batch.generation_mode == "raw"
            and batch.generation_config["confirmed"]["continue_unanswered"]
        )
        assert batch.generation_config["case_requirements"] == {str(cid): ["R1"]}
        assert not await db.scalar(
            select(RequirementCoverage).filter_by(batch_id=batch.id)
        )
        assert (await _versions(db, cid))[0].source == "ai"
        with pytest.raises(HTTPException) as denied:
            await rag_review_service.get_batch_preview(db, batch.id, world.tester)
        assert denied.value.status_code == 403
        with pytest.raises(HTTPException) as blocked:
            await rag_review_service.accept_case(db, batch.id, cid, None, world.tester)
        assert blocked.value.status_code == 403
        db.add(ProjectMember(id=uuid.uuid4(), user_id=world.lead.id, project_id=pid, role="QA_LEAD"))
        await db.flush()
        accepted = await rag_review_service.accept_case(db, batch.id, cid, None, world.lead)
        await db.commit()
        assert accepted.status == "draft"
        assert accepted.expected_result == "Must check:\nReject 91%"


def _discount_case(percent: int, outcome: str) -> dict:
    return {
        "title": f"Apply a {percent}% discount",
        "objective": "Check the discount cap",
        "test_data": f"{percent}%",
        "steps": [
            {
                "step_number": 1,
                "action": f"Enter {percent}% at checkout",
                "expected_result": outcome,
            }
        ],
        "verification": [outcome],
        "requirement_refs": ["R1"],
    }


@pytest.fixture
async def gap_batch(world, monkeypatch):
    """Use the same confirmed, persisted drafts as the description worker."""
    from app.db import postgres
    from app.services import case_generation as cases

    async def is_enabled(key, *, project_id=None, user=None, **kwargs):
        return (
            key == "case_gap_review"
            and project_id == world.project.id
            and user is not None
        )

    monkeypatch.setattr(postgres, "AsyncSessionLocal", world.factory)
    monkeypatch.setattr(feature_flags, "is_enabled", is_enabled)
    description = "Discounts up to 90% are allowed."
    confirmed = cases.safe_confirmation(
        {
            "items": [
                {
                    "id": "R1",
                    "ears": "Reject discounts over 90%.",
                    "source": description,
                    "ambiguity": "Does 90% qualify?",
                    "answer": "Yes, the cap is inclusive.",
                }
            ],
        },
        description,
    )
    original = _discount_case(90, "The discount applies")
    pid = world.project.id
    async with world.factory() as db:
        saved = await cases.save(
            db,
            pid,
            world.owner,
            description,
            cases.prepare({"test_cases": [original]}, pid, confirmed),
            confirmed,
        )
        db.add(ProjectMember(user_id=world.lead.id, project_id=pid, role="QA_LEAD"))
        await db.commit()
    return SimpleNamespace(
        id=uuid.UUID(saved["batch_id"]),
        original_id=uuid.UUID(saved["created_ids"][0]),
        confirmed=confirmed,
        original=original,
    )


async def test_missing_cases_queue_is_limited_to_enabled_batch_creator(
    world, gap_batch, monkeypatch
):
    import httpx
    from fastapi import FastAPI
    from app.core.deps import get_current_active_user, get_db
    from app.routers import test_management_ai as api
    from app.services import test_management_ai_service as svc
    from app.worker import tasks

    app = FastAPI()
    app.include_router(api.router)

    async def database():
        async with world.factory() as session:
            yield session

    actor = world.tester
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_active_user] = lambda: actor
    limit = AsyncMock()
    owner = AsyncMock()

    def dispatch(*, args, task_id):
        owner.assert_awaited_once_with(task_id, user_id=actor.id, project_id=pid)
        return SimpleNamespace(id=task_id)

    queue = Mock(side_effect=dispatch)
    monkeypatch.setattr(api, "refuse_past_the_generation_limit", limit)
    monkeypatch.setattr(tasks.check_missing_cases_task, "apply_async", queue)
    monkeypatch.setattr(svc, "record_ai_task_owner", owner)
    pid = world.project.id
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:

        async def request(batch_id=gap_batch.id):
            return await client.post(
                "/cases/ai-missing/async",
                json={"project_id": str(pid), "batch_id": str(batch_id)},
            )

        assert (await request()).status_code == 403  # outside the project
        actor = world.lead
        assert (await request()).status_code == 404  # member, not the author
        actor = world.owner
        with monkeypatch.context() as viewer:
            viewer.setattr(actor, "role", UserRole.VIEWER)
            assert (await request()).status_code == 403
        assert (await request(uuid.uuid4())).status_code == 404
        with monkeypatch.context() as disabled:
            disabled.setattr(feature_flags, "is_enabled", AsyncMock(return_value=False))
            assert (await request()).status_code == 404
        limit.side_effect = HTTPException(429, "Limit")
        assert (await request()).status_code == 429
        queue.assert_not_called()
        owner.assert_not_awaited()
        limit.side_effect = None
        owner.side_effect = RuntimeError("Owner storage unavailable")
        assert (await request()).status_code == 503
        owner.assert_awaited_once()
        queue.assert_not_called()
        owner.reset_mock(side_effect=True)
        response = await request()
        assert response.status_code == 200, response.text
        task_id = response.json()["task_id"]
        assert str(uuid.UUID(task_id)) == task_id
        queue.assert_called_once_with(
            args=(str(gap_batch.id), str(pid), str(actor.id)), task_id=task_id
        )


@pytest.mark.parametrize(
    "reason", ["disabled", "wrong_author", "unconfirmed", "grounded", "revoked", "archived"]
)
async def test_missing_cases_worker_refuses_ineligible_batches_before_model(
    world, gap_batch, monkeypatch, reason
):
    from app.services import case_gap_review as review, case_generation as cases

    pid, uid = world.project.id, world.owner.id
    ask = AsyncMock()
    monkeypatch.setattr(review, "ask", ask)
    async with world.factory.begin() as db:
        batch = await db.get(GenerationBatch, gap_batch.id)
        if reason == "disabled":
            monkeypatch.setattr(
                feature_flags, "is_enabled", AsyncMock(return_value=False)
            )
        elif reason == "archived":
            await db.execute(update(Project).filter_by(id=pid).values(is_active=False))
        elif reason == "wrong_author":
            uid = world.lead.id
        elif reason == "unconfirmed":
            batch.generation_config = {**batch.generation_config, "confirmed": None}
        elif reason == "grounded":
            batch.generation_mode = "grounded"
        elif reason == "revoked":
            await db.execute(
                delete(ProjectMember).filter_by(project_id=pid, user_id=uid)
            )
    with pytest.raises(cases.AICasesNotBuilt):
        await review.run(gap_batch.id, pid, uid)
    ask.assert_not_awaited()


def _gap_answers(batch):
    challenge = {
        "verdict": "gaps_found",
        "scenarios_reviewed": 1,
        "gaps": [
            {
                "title": title,
                "category": "boundary",
                "severity": "high",
                "rationale": title,
            }
            for title in ("Exceed limit", "At limit", "Allow unlimited codes")
        ],
    }
    settle = {
        "decisions": [
            {
                "gap_id": "G1",
                "reason": "Check immediately above the cap.",
                "case": _discount_case(91, "The discount is refused"),
            },
            {"gap_id": "G2", "reason": "Check the exact cap.", "case": batch.original},
            {
                "gap_id": "G3",
                "reason": "Outside the requirement.",
                "case": None,
                "question": "Can discounts be combined?",
            },
        ],
    }
    return challenge, settle


async def test_missing_cases_append_once_without_rewriting_existing_drafts(
    world, gap_batch, monkeypatch
):
    from app.services import case_gap_review as review, case_generation as cases

    pid, uid = world.project.id, world.owner.id
    ask = AsyncMock(side_effect=_gap_answers(gap_batch))
    monkeypatch.setattr(review, "ask", ask)
    result = await review.run(gap_batch.id, pid, uid)
    assert result["batch_id"] == str(gap_batch.id)
    (added,) = result["created_ids"]
    (draft,) = result["test_cases"]
    assert draft["review_reason"] == "Check immediately above the cap."
    assert len(result["rejected"]) == 2
    assert {
        "title": "Allow unlimited codes",
        "reason": "Outside the requirement.",
    } in result["rejected"]
    assert result["open_questions"] == ["Can discounts be combined?"]
    with pytest.raises(cases.AICasesNotBuilt):
        await review.run(gap_batch.id, pid, uid)
    assert [call.args[:2] for call in ask.await_args_list] == [
        (pid, "test_case_challenge"),
        (pid, "test_case_settle"),
    ]

    async with world.factory() as db:
        batch = await db.get(GenerationBatch, gap_batch.id)
        assert batch.cases_generated == 2
        assert batch.created_by_id == uid and batch.generation_mode == "raw"
        assert batch.generation_config["confirmed"] == gap_batch.confirmed
        assert batch.generation_config["case_requirements"] == {
            str(gap_batch.original_id): ["R1"],
            added: ["R1"],
        }
        metadata = batch.generation_config["gap_review"]
        assert metadata["added"] == {added: draft["review_reason"]}
        assert metadata["rejected"] == result["rejected"]
        assert metadata["open_questions"] == result["open_questions"]
        assert set(metadata["prompts"]) == {"test_case_challenge", "test_case_settle"}
        assert "gap_claim" not in batch.generation_config
        original = await db.get(ManagedTestCase, gap_batch.original_id)
        assert original.title == gap_batch.original["title"]
        assert original.version == 1 and original.status == "draft"
        (first,) = await _versions(db, original.id)
        assert (
            first.steps == original.steps
            and first.expected_result == original.expected_result
        )
        new = await db.get(ManagedTestCase, uuid.UUID(added))
        assert new.generation_batch_id == original.generation_batch_id == batch.id
        assert new.ai_generated and new.author_id == uid and new.project_id == pid
        assert new.title == draft["title"] == "Apply a 91% discount"
        assert new.expected_result == "Must check:\nThe discount is refused"
        (version,) = await _versions(db, new.id)
        assert (version.version, version.source, version.status) == (1, "ai", "draft")
        assert version.steps == new.steps and version.changed_by_id == uid
        assert await db.scalar(
            select(AuditLogModel.id).filter_by(entity_id=new.id, action="ai_generated")
        )


async def test_missing_cases_sound_batch_finishes_without_settlement(
    world, gap_batch, monkeypatch
):
    from app.services import case_gap_review as review, case_generation as cases

    ask = AsyncMock(
        return_value={"gaps": [], "verdict": "plan_is_sound", "scenarios_reviewed": 1}
    )
    monkeypatch.setattr(review, "ask", ask)
    args = gap_batch.id, world.project.id, world.owner.id
    result = await review.run(*args)
    assert result["created_ids"] == result["test_cases"] == result["rejected"] == []
    with pytest.raises(cases.AICasesNotBuilt):
        await review.run(*args)
    ask.assert_awaited_once()
    assert ask.await_args.args[:2] == (world.project.id, "test_case_challenge")
    async with world.factory() as db:
        batch = await db.get(GenerationBatch, gap_batch.id)
        assert batch.cases_generated == 1
        assert batch.generation_config["confirmed"] == gap_batch.confirmed


async def test_missing_cases_overlapping_jobs_and_retry_after_failed_settlement(
    world, gap_batch, monkeypatch
):
    import asyncio
    from app.services import case_gap_review as review, case_generation as cases

    args = gap_batch.id, world.project.id, world.owner.id
    challenge, settlement = _gap_answers(gap_batch)
    calls = []

    async def answer(project_id, prompt_id, payload):
        calls.append(prompt_id)
        if len(calls) == 1:
            # A second worker starts with its own session while the first has
            # released its database locks and is waiting for the model.
            async with world.factory() as db:
                batch = await db.get(GenerationBatch, gap_batch.id)
                assert "gap_claim" in batch.generation_config
            async with asyncio.timeout(5):
                with pytest.raises(cases.AICasesNotBuilt) as duplicate:
                    await review.run(*args)
                assert str(duplicate.value) == cases.ALREADY_CHECKED
            return challenge
        if len(calls) == 2:
            raise cases.AICasesNotBuilt(cases.TIMEOUT)
        return challenge if prompt_id == "test_case_challenge" else settlement

    monkeypatch.setattr(review, "ask", answer)
    with pytest.raises(cases.AICasesNotBuilt) as failed:
        await review.run(*args)
    assert str(failed.value) == cases.TIMEOUT
    assert calls == ["test_case_challenge", "test_case_settle"]
    async with world.factory() as db:
        batch = await db.get(GenerationBatch, gap_batch.id)
        assert batch.cases_generated == 1
        assert not {"gap_claim", "gap_review"}.intersection(batch.generation_config)
    result = await review.run(*args)
    assert len(result["created_ids"]) == 1
    assert calls == ["test_case_challenge", "test_case_settle"] * 2


@pytest.mark.parametrize("change", ["revoke", "edit", "archive"])
@pytest.mark.parametrize("during", ["test_case_challenge", "test_case_settle"])
async def test_missing_cases_recheck_access_and_version_after_each_call(
    world, gap_batch, monkeypatch, change, during
):
    from app.services import case_gap_review as review, case_generation as cases

    pid, uid = world.project.id, world.owner.id
    challenge, settle = _gap_answers(gap_batch)
    calls = []

    async def answer(project_id, prompt_id, payload):
        calls.append(prompt_id)
        if prompt_id == during:
            async with world.factory() as db:
                await db.execute(text("SET LOCAL lock_timeout = '2s'"))
                if change == "revoke":
                    await db.execute(
                        delete(ProjectMember).filter_by(project_id=pid, user_id=uid)
                    )
                elif change == "archive":
                    await db.execute(update(Project).filter_by(id=pid).values(is_active=False))
                else:
                    await update_managed_test_case(
                        db,
                        gap_batch.original_id,
                        ManagedTestCaseUpdate(
                            expected_version=1, title="Edited by the tester"
                        ),
                        world.owner,
                    )
                await db.commit()
        return challenge if prompt_id == "test_case_challenge" else settle

    monkeypatch.setattr(review, "ask", answer)
    with pytest.raises(cases.AICasesNotBuilt):
        await review.run(gap_batch.id, pid, uid)
    assert calls == (
        ["test_case_challenge"]
        if during == "test_case_challenge"
        else ["test_case_challenge", "test_case_settle"]
    )
    async with world.factory() as db:
        batch = await db.get(GenerationBatch, gap_batch.id)
        assert batch.cases_generated == 1
        assert not {"gap_claim", "gap_review"}.intersection(batch.generation_config)
        assert batch.generation_config["case_requirements"] == {
            str(gap_batch.original_id): ["R1"]
        }
        (original,) = (
            await db.scalars(select(ManagedTestCase).filter_by(project_id=pid))
        ).all()
        assert original.id == gap_batch.original_id
        if change == "edit":
            assert original.version == 2 and original.title == "Edited by the tester"


async def test_missing_cases_hold_permissions_only_while_saving(world, gap_batch, monkeypatch):
    from app.services import case_gap_review as review

    pid, uid = world.project.id, world.owner.id
    rows = (
        select(Project.id).filter_by(id=pid),
        select(User.id).filter_by(id=uid),
        select(ProjectMember.id).filter_by(project_id=pid, user_id=uid),
    )
    answers = iter(_gap_answers(gap_batch))
    append = review._append

    async def try_lock(query):
        async with world.factory.begin() as other:
            assert await other.scalar(query.with_for_update(nowait=True))

    async def ask(*args):
        for query in rows:
            await try_lock(query)
        return next(answers)

    async def saving(*args):
        for query in rows:
            with pytest.raises(DBAPIError) as exc:
                await try_lock(query)
            assert exc.value.orig.sqlstate == "55P03"  # lock_not_available
        return await append(*args)

    monkeypatch.setattr(review, "ask", ask)
    monkeypatch.setattr(review, "_append", saving)
    result = await review.run(gap_batch.id, pid, uid)
    assert len(result["created_ids"]) == 1
    for query in rows:
        await try_lock(query)


async def test_missing_cases_cannot_revive_a_redacted_rejection(world, gap_batch, monkeypatch):
    from app.services import case_gap_review as review, case_generation as cases
    from app.services.rag_redaction_service import redact_prompt

    pid, uid = world.project.id, world.owner.id
    title = "Invite qa@example.org"
    async with world.factory.begin() as db:
        batch = await db.get(GenerationBatch, gap_batch.id)
        prior = await cases.stage_generated_case(db, batch, world.owner, {"title": title})
        prior.status = "rejected"
        batch.cases_generated += 1
        batch.generation_config = {
            **batch.generation_config,
            "case_requirements": {**batch.generation_config["case_requirements"], str(prior.id): ["R1"]},
        }
    challenge, settlement = _gap_answers(gap_batch)
    redacted = redact_prompt(title)[0]
    assert redacted != title
    settlement["decisions"][0]["case"]["title"] = redacted
    ask = AsyncMock(side_effect=[challenge, settlement])
    monkeypatch.setattr(review, "ask", ask)
    result = await review.run(gap_batch.id, pid, uid)
    assert result["created_ids"] == []
    assert any(row["title"] == redacted for row in result["rejected"])
    async with world.factory() as db:
        batch = await db.get(GenerationBatch, gap_batch.id)
        assert batch.cases_generated == 2 and batch.generation_config["gap_review"]["added"] == {}
        assert (await db.get(ManagedTestCase, prior.id)).status == "rejected"
