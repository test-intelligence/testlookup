"""Exercise the settings API, persisted overrides and delivery policy against migrated PostgreSQL."""
import os
import uuid

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.deps import get_current_active_user
from app.db.postgres import get_db
from app.models.postgres import (
    Project, ProjectActivityEvent, ProjectMember, TestCase as Case, TestRun as Run, TestSuiteOwner as Owner, User, UserRole,
)
from app.routers.notifications import router
from app.services.notification.report_content import recipient_sections_batch, save_preference
from app.services.notification.suite_owner_email import prepare_suite_owner_email

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
async def db():
    dsn = os.environ.get("TESTLOOKUP_POSTGRES_TEST_DSN")
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as conn:
            txn = await conn.begin()
            async with AsyncSession(bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint") as db:
                yield db
            await txn.rollback()
    finally:
        await engine.dispose()


async def test_role_policy_personal_choices_and_current_project_membership(db):
    tag = uuid.uuid4().hex[:12]
    projects = [Project(name=f"{tag}-{i}", slug=f"{tag}-{i}") for i in range(2)]
    lead, viewer, peer, admin = [
        User(username=f"{tag}-{i}", email=f"{tag}-{i}@example.com", hashed_password="unused", role=role)
        for i, role in enumerate([UserRole.QA_LEAD, UserRole.VIEWER, UserRole.VIEWER, UserRole.ADMIN])
    ]
    db.add_all([*projects, lead, viewer, peer, admin])
    await db.flush()
    project, other = projects
    db.add_all([ProjectMember(project_id=project.id, user_id=p.id, role=p.role) for p in [lead, viewer, peer]])
    db.add(ProjectMember(project_id=other.id, user_id=viewer.id, role=viewer.role))
    await db.commit()
    app = FastAPI()
    app.include_router(router)
    actor = viewer
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_active_user] = lambda: actor
    prefix = f"/api/v1/notifications/projects/{project.id}"
    personal, roles = f"{prefix}/email-report-content", f"{prefix}/email-report-roles"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = (await client.get(personal)).json()
        assert first == dict(roles=["VIEWER"], using_defaults=True, can_manage_roles=False,
                             available_sections=["project", "results", "trends"],
                             selected_sections=["project", "results", "trends"])
        assert (await client.put(roles, json={"role": "VIEWER", "allowed_sections": []})).status_code == 403
        assert (await client.put(personal, json={"sections": ["failures"]})).status_code == 422
        assert (await client.put(personal, json={"sections": ["results", "trends"]})).status_code == 200
        assert (await client.get(personal)).json()["selected_sections"] == ["results", "trends"]
        assert (await client.put(personal, json={"sections": ["results", "trends"]})).status_code == 200
        events = (await db.scalars(select(ProjectActivityEvent).where(
            ProjectActivityEvent.project_id == project.id, ProjectActivityEvent.event_type == "notification_pref.updated",
        ))).all()
        assert len(events) == 1 and events[0].entity_label == "Email report sections"
        actor = lead
        assert (await client.get(personal)).json()["can_manage_roles"]
        before = (await client.get(roles)).json()["roles"]
        assert len(before) == 9
        for invalid in ({"role": "VIEWER", "allowed_sections": ["failures"]},
                        {"role": "AGENT", "allowed_sections": []}):
            assert (await client.put(roles, json=invalid)).status_code == 422
        payload = {"role": "VIEWER", "allowed_sections": ["project", "results"]}
        changed = await client.put(roles, json=payload)
        assert changed.status_code == 200, changed.text
        assert changed.json()["roles"][0] == {
            "role": "VIEWER", "allowed_sections": ["project", "results"],
            "supported_sections": ["project", "results", "trends"],
        }
        assert (await client.put(roles, json=payload)).json() == changed.json()
        actor = viewer
        assert (await client.get(personal)).json()["selected_sections"] == ["results"]
        other_path = f"/api/v1/notifications/projects/{other.id}/email-report-content"
        assert (await client.get(other_path)).json() == first
        assert (await client.put(personal, json={"sections": []})).json()["selected_sections"] == []
        assert (await recipient_sections_batch(db, {(viewer.id, project.id), (peer.id, project.id)})) == {
            (viewer.id, project.id): frozenset(), (peer.id, project.id): frozenset({"project", "results"}),
        }
        reset = (await client.put(personal, json={"sections": None})).json()
        assert reset["using_defaults"] and reset["selected_sections"] == ["project", "results"]
        # A disabled out-of-project legacy account with the same mailbox
        # makes outbound delivery ambiguous; UI preferences stay editable.
        db.add(User(username=f"{tag}-old", email=viewer.email.upper(), hashed_password="unused",
                    role=UserRole.TESTER, is_active=False))
        await db.flush()
        key = (viewer.id, project.id)
        assert (await recipient_sections_batch(db, {key}))[key] == frozenset()
        assert (await client.get(personal)).json() == reset
        await db.execute(delete(ProjectMember).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == viewer.id,
        ))
        peer.is_active = False
        await db.flush()
        assert (await client.get(personal)).status_code == 403
        assert (await client.put(personal, json={"sections": None})).status_code == 403
        actor = lead
        assert (await client.get(other_path)).status_code == 403
        only_admin = await recipient_sections_batch(db, {(p.id, project.id) for p in (viewer, peer, admin)})
        assert set(only_admin) == {(admin.id, project.id)}
        assert "ai" in only_admin[(admin.id, project.id)]


async def test_recurring_failure_mail_requires_current_owner_and_filters_every_surface(db):
    tag = uuid.uuid4().hex[:12]
    project = Project(name=f"Owner project {tag}", slug=f"owner-{tag}")
    owner = User(username=f"owner-{tag}", email=f"owner-{tag}@example.com", hashed_password="unused", role="QA_LEAD")
    db.add_all([project, owner])
    await db.flush()
    membership = ProjectMember(project_id=project.id, user_id=owner.id, role="QA_LEAD")
    suite = Owner(project_id=project.id, suite_name="Private suite", owner_user_id=owner.id)
    run = Run(project_id=project.id, build_number="Private build", status="FAILED")
    db.add_all([membership, suite, run])
    await db.flush()
    db.add(Case(test_run_id=run.id, test_name="Private test", test_fingerprint=tag, suite_name="Private suite", status="FAILED"))
    await db.flush()
    kwargs = dict(project_id=project.id, test_name="Private test", days=7, fail_count=4,
                  owner_id=str(owner.id), to_email=owner.email, triggered_by="Requester")
    full = await prepare_suite_owner_email(db, **kwargs)
    assert full is not None
    title, body, meta = full
    assert "Private test" in title and "Private suite" in body and "Reported failures: 4" in body
    assert meta["build_number"] == "Private build" and meta["project_name"] == project.name
    await save_preference(db, owner.id, project.id, ["project"])
    restricted = await prepare_suite_owner_email(db, **kwargs)
    assert restricted == ("TestLookup notification", "A notification is available in TestLookup.", {"project_name": project.name})
    # A rolling-deployment job that predates owner IDs, even for the same address.
    assert (await prepare_suite_owner_email(db, **{**kwargs, "owner_id": None}))[2] == {}
    for change in ({"owner_id": str(uuid.uuid4())}, {"to_email": owner.email.upper()}):
        assert await prepare_suite_owner_email(db, **{**kwargs, **change}) is None
    await db.delete(membership)
    await db.flush()
    assert await prepare_suite_owner_email(db, **kwargs) is None
    await db.delete(suite)
    await db.flush()
    assert await prepare_suite_owner_email(db, **kwargs) is None
