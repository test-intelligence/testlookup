"""PostgreSQL fixture shared by PR settings and webhook tests."""

import os
import secrets
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.deps import get_current_user_or_api_key, get_db
from app.models.postgres import (
    GitHubIntegration,
    Project,
    ProjectMember,
    User,
    UserRole,
)
from app.routers.change_request_settings import router
from app.services import secret_service


@pytest.fixture
async def world(monkeypatch):
    dsn = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN")
    if not dsn:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    monkeypatch.setattr(settings, "APP_SECRET_KEY", secrets.token_hex(32))
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", True)
    secret_service.reset_fernet_cache()
    engine = create_async_engine(dsn)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    pid, other = uuid4(), uuid4()
    actors = [
        User(
            id=uuid4(),
            username=f"draft-{uuid4().hex}",
            email=f"{uuid4()}@example.invalid",
            full_name="Draft tester",
            hashed_password="fixture",
            role=role,
        )
        for role in [
            UserRole.QA_LEAD,
            UserRole.TESTER,
            UserRole.QA_LEAD,
            UserRole.ADMIN,
        ]
    ]
    lead, tester, limited, admin = actors
    app = FastAPI()
    app.include_router(router)
    world = SimpleNamespace(
        app=app,
        sessions=sessions,
        pid=pid,
        other=other,
        actor=lead,
        lead=lead,
        tester=tester,
        limited=limited,
        admin=admin,
        path=f"/api/v1/projects/{pid}/change-request-settings",
    )

    async def database():
        async with sessions.begin() as db:
            yield db

    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_user_or_api_key] = lambda: world.actor
    try:
        async with sessions.begin() as db:
            db.add_all(actors)
            for project_id in (pid, other):
                db.add(
                    Project(
                        id=project_id, name=str(project_id), slug=f"draft-{project_id}"
                    )
                )
            await db.flush()
            db.add_all(
                [
                    ProjectMember(user_id=user.id, project_id=pid, role=role)
                    for user, role in [
                        (lead, "QA_LEAD"),
                        (tester, "TESTER"),
                        (limited, "VIEWER"),
                    ]
                ]
            )
            db.add(
                GitHubIntegration(
                    project_id=pid, enabled=True, repo_owner="Acme", repo_name="Demo"
                )
            )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            world.client = client
            yield world
    finally:
        async with sessions.begin() as db:
            await db.execute(delete(Project).where(Project.id.in_([pid, other])))
            await db.execute(delete(User).where(User.pr_draft_project_id.in_([pid, other])))
            await db.execute(delete(User).where(User.id.in_([a.id for a in actors])))
        await engine.dispose()
        secret_service.reset_fernet_cache()
