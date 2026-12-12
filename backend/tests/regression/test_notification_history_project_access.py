"""Inbox visibility and read state follow the current credential's project access."""
import uuid

import pytest
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.schema import CreateTable

from app.core.deps import _bind_api_key_project
from app.models.postgres import DigestSubscription, NotificationLog, ProjectMember, User, UserRole
from app.services import notification_service as inbox
from app.services.activity.live_vocab import ERASURE_REQUEST_DECLINED_EVENT, IN_APP_CHANNEL

pytestmark = pytest.mark.regression


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type, _compiler, **_kw):
    return "JSON"


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for model in (NotificationLog, ProjectMember, User, DigestSubscription):
            await conn.execute(CreateTable(model.__table__))
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def _notification(user, project, *, personal=False):
    return NotificationLog(
        id=uuid.uuid4(), user_id=user.id, project_id=project,
        channel=IN_APP_CHANNEL if personal else "email",
        event_type=ERASURE_REQUEST_DECLINED_EVENT if personal else "run_failed",
        title="Notification", body="Example", is_read=False,
    )


async def _unread_ids(db, user):
    rows = await inbox.list_notification_history(db, user, unread_only=True)
    assert await inbox.unread_notification_count(db, user) == len(rows)
    return {row.id for row in rows}


async def test_bound_admin_key_can_only_read_or_mark_its_project(db):
    user = User(id=uuid.uuid4(), role=UserRole.ADMIN)
    other_user = User(id=uuid.uuid4(), role=UserRole.VIEWER)
    project = uuid.uuid4()
    own = _notification(user, project)
    foreign = _notification(user, uuid.uuid4())
    personal = _notification(user, None, personal=True)
    other = _notification(other_user, project)
    db.add_all([own, foreign, personal, other])
    await db.flush()
    _bind_api_key_project(user, project)

    assert await _unread_ids(db, user) == {own.id}
    await inbox.mark_notification_read(db, foreign.id, user)
    await inbox.mark_all_notifications_read(db, user)
    assert await _unread_ids(db, user) == set()
    read = (await db.scalars(select(NotificationLog.id).where(NotificationLog.is_read.is_(True)))).all()
    assert read == [own.id]

    _bind_api_key_project(user, None)
    assert await _unread_ids(db, user) == {foreign.id, personal.id}


async def test_membership_removal_hides_existing_rows_and_preserves_personal_bell(db):
    user = User(id=uuid.uuid4(), role=UserRole.VIEWER)
    project = uuid.uuid4()
    summary = _notification(user, project)
    orphan = _notification(user, None)  # the project FK uses ON DELETE SET NULL
    personal = _notification(user, None, personal=True)
    db.add_all([summary, orphan, personal, ProjectMember(user_id=user.id, project_id=project)])
    await db.flush()
    assert await _unread_ids(db, user) == {summary.id, personal.id}

    await db.execute(delete(ProjectMember).where(ProjectMember.user_id == user.id))
    assert await _unread_ids(db, user) == {personal.id}
    await inbox.mark_notification_read(db, personal.id, user)
    await inbox.mark_all_notifications_read(db, user)
    assert await _unread_ids(db, user) == set()
    await db.refresh(summary)
    await db.refresh(orphan)
    assert not summary.is_read and not orphan.is_read


async def test_event_subscriptions_require_current_membership_or_workspace_authority(db):
    from app.services.notification.manager import _digest_rows_still_deliverable
    from app.worker.tasks import _event_digest_recipients

    project = uuid.uuid4()
    user = User(id=uuid.uuid4(), role=UserRole.ADMIN, email="user@example.test", username="user",
                hashed_password="!unusable", is_active=True)
    membership = ProjectMember(user_id=user.id, project_id=project)
    project_subscription = DigestSubscription(user_id=user.id, project_id=project, name="Project",
                                              schedule="PER_RUN", channel="email")
    workspace = DigestSubscription(user_id=user.id, project_id=None, name="Workspace",
                                   schedule="PER_RUN", channel="email")
    db.add_all([user, membership, project_subscription, workspace])
    await db.flush()
    query = _event_digest_recipients(project)
    subscriptions = [project_subscription, workspace]
    queued = [_notification(user, project) for _ in subscriptions]
    routes = {row.id: {"digest_subscription_id": str(sub.id)} for row, sub in zip(queued, subscriptions)}

    async def names():
        staged = {sub.name for sub, _email in (await db.execute(query)).all()}
        deliverable = await _digest_rows_still_deliverable(db, queued, routes)
        assert {sub.name for row, sub in zip(queued, subscriptions) if row.id in deliverable} == staged
        return staged

    assert await names() == {"Project", "Workspace"}
    user.role = UserRole.VIEWER
    await db.flush()
    assert await names() == {"Project"}
    await db.delete(membership)
    await db.flush()
    assert await names() == set()
    user.role = UserRole.ADMIN
    user.is_active = False
    await db.flush()
    assert await names() == set()
