"""A project delegation can manage only its owner's subscriptions in that project."""
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.deps import _bind_api_key_project
from app.models.postgres import DigestSubscription, User
from app.models.schemas import DigestSubscriptionUpdate
from app.routers import digests


@pytest.fixture
async def subscriptions():
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(DigestSubscription.__table__.create)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            owner = User(id=uuid.uuid4())
            project = uuid.uuid4()
            rows = [
                DigestSubscription(user_id=user_id, project_id=project_id, name=name)
                for user_id, project_id, name in [
                    (owner.id, project, "Local"),
                    (owner.id, uuid.uuid4(), "Other project"),
                    (owner.id, None, "Workspace"),
                    (uuid.uuid4(), project, "Other owner"),
                ]
            ]
            db.add_all(rows)
            await db.commit()
            yield db, _bind_api_key_project(owner, project), rows
    finally:
        await engine.dispose()


async def test_subscription_list_uses_owner_and_key_binding(subscriptions):
    db, owner, (local, foreign, global_row, _) = subscriptions
    assert await digests.list_subscriptions(db, owner) == [local]
    _bind_api_key_project(owner, None)
    assert set(await digests.list_subscriptions(db, owner)) == {local, foreign, global_row}


@pytest.mark.parametrize("operation", [
    digests.get_subscription, digests.update_subscription, digests.pause_subscription,
    digests.resume_subscription, digests.delete_subscription,
])
async def test_subscription_operations_use_the_same_boundary(subscriptions, operation):
    db, owner, (local, *hidden) = subscriptions
    args = {"db": db, "current_user": owner}
    if operation is digests.update_subscription:
        args["payload"] = DigestSubscriptionUpdate(name="Renamed")
    for row in hidden:
        with pytest.raises(HTTPException) as exc:
            await operation(sub_id=row.id, **args)
        assert exc.value.status_code == 404
    result = await operation(sub_id=local.id, **args)
    if operation is digests.delete_subscription:
        assert await db.get(DigestSubscription, local.id) is None
    else:
        assert result.id == local.id
