"""Project settings through real route guards and PostgreSQL transactions."""

import os
import secrets
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.deps import get_current_user_or_api_key, get_db
from app.models.postgres import (
    ChangeRequestSettings,
    FeatureFlag,
    GitHubIntegration,
    Project,
    ProjectActivityEvent,
    ProjectMember,
    User,
    UserRole,
)
from app.routers.change_request_settings import router
from app.services import change_request_settings as drafts
from app.services import github_webhook_auth as hooks
from app.services import github_checks_service, project_reset_service, secret_service

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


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
            await db.execute(delete(User).where(User.id.in_([a.id for a in actors])))
        await engine.dispose()
        secret_service.reset_fernet_cache()


async def test_new_project_off_and_cross_project_and_role_checks(world):
    client, path = world.client, world.path
    state = (await client.get(path)).json()
    assert not state["enabled"] and not state["comment_enabled"]
    assert state["max_cases"] == 8 and "dependabot[bot]" in state["excluded_bots"]
    assert state["can_edit"] and state["repository"] == "Acme/Demo"
    assert state["webhook_path"].endswith(str(world.pid))
    assert "Offline mode" in str(state["blockers"]) and "GitHub access" in str(
        state["blockers"]
    )
    other = path.replace(str(world.pid), str(world.other))
    assert (await client.get(other)).status_code == 403
    assert (await client.put(other, json={"target": None})).status_code == 403
    for actor in (world.tester, world.limited):
        world.actor = actor
        assert not (await client.get(path)).json()["can_edit"]
        assert (
            await client.put(path, json={"target": state["target"], "enabled": True})
        ).status_code == 403
        for action in ("webhook-secret", "test"):
            assert (
                await client.post(f"{path}/{action}", json={"target": state["target"]})
            ).status_code == 403
    async with world.sessions() as db:
        assert await db.get(ChangeRequestSettings, world.pid) is None
        assert (
            await db.scalar(select(FeatureFlag.id).filter_by(key=drafts.FLAG))
            is not None
        )


async def test_saved_controls_preserve_sponsor_and_audit_only_changed_fields(world):
    client, path = world.client, world.path
    state = (await client.get(path)).json()
    update = {
        "target": state["target"],
        "enabled": True,
        "comment_enabled": False,
        "max_cases": 4,
        "excluded_bots": ["Updater[bot]"],
        "excluded_paths": ["internal/private/**"],
    }
    assert (await client.put(path, json=update | {"max_cases": 9})).status_code == 422
    assert (
        await client.put(path, json=update | {"sponsor_id": str(world.admin.id)})
    ).status_code == 422
    result = await client.put(path, json=update)
    assert result.status_code == 200 and result.json()["enabled"]
    assert result.json()["excluded_bots"] == ["updater[bot]"]
    world.actor = world.admin
    update["max_cases"] = 5
    for _ in range(2):
        assert (await client.put(path, json=update)).status_code == 200
    async with world.sessions() as db:
        saved = await db.get(ChangeRequestSettings, world.pid)
        assert saved.sponsor_id == world.lead.id and saved.max_cases == 5
        events = (
            await db.scalars(
                select(ProjectActivityEvent).filter_by(project_id=world.pid)
            )
        ).all()
        assert len(events) == 2 and {e.event_type for e in events} == {
            "project.updated"
        }
        assert "internal/private" not in str([vars(e) for e in events])
    await client.put(path, json=update | {"enabled": False})
    async with world.sessions() as db:
        assert (await db.get(ChangeRequestSettings, world.pid)).sponsor_id is None


async def test_rotated_secret_shown_once_and_encrypted_until_reset(world):
    client, path = world.client, world.path
    state = (await client.get(path)).json()
    body = {"target": state["target"]}
    assert not (await client.post(path + "/test", json=body)).json()["success"]
    previous = None
    for _ in range(2):
        response = await client.post(path + "/webhook-secret", json=body)
        assert (
            response.status_code == 200
            and response.headers["cache-control"] == "no-store"
        )
        secret = response.json()["secret"]
        assert len(secret) == 64 and secret != previous
        assert (await client.post(path + "/test", json=body)).json()["success"]
        view = await client.get(path)
        assert view.json()["webhook_configured"] and secret not in view.text
        async with world.sessions() as db:
            row = await drafts.settings_row(db, world.pid)
            assert not row.enabled and secret not in row.webhook_ciphertext
            saved = secret_service.decrypt_value(row.webhook_ciphertext)
            assert saved == secret
            if previous:
                assert not hooks.authentic(
                    saved, b"ping", hooks.signature(previous, b"ping")
                )
            events = (
                await db.scalars(
                    select(ProjectActivityEvent).filter_by(project_id=world.pid)
                )
            ).all()
            assert secret not in str([vars(e) for e in events])
        previous = secret
    async with world.sessions() as db:
        await project_reset_service.reset_project(
            db, project_id=world.pid, mode="full", confirmation_name=str(world.pid)
        )
    assert not (await client.get(path)).json()["webhook_configured"]


async def test_changed_repository_cannot_inherit_opt_in_or_an_old_form(world):
    client, path = world.client, world.path
    old = {"target": (await client.get(path)).json()["target"]}
    await client.post(path + "/webhook-secret", json=old)
    assert (await client.put(path, json=old | {"enabled": True})).status_code == 200
    async with world.sessions.begin() as db:
        integration = await db.scalar(
            select(GitHubIntegration).filter_by(project_id=world.pid)
        )
        integration.repo_name = "new"
    current = (await client.get(path)).json()
    assert (
        current["target"] != old["target"]
        and not current["webhook_configured"]
        and not current["enabled"]
    )
    assert (await client.put(path, json=old | {"enabled": True})).status_code == 409
    assert (await client.post(path + "/webhook-secret", json=old)).status_code == 409
    assert (
        await client.put(path, json={"target": current["target"], "enabled": True})
    ).status_code == 200
    assert not (await client.get(path)).json()["webhook_configured"]


async def test_return_to_old_target_cannot_revive_consent_or_secret(world):
    client, path = world.client, world.path
    old = {"target": (await client.get(path)).json()["target"]}
    await client.post(path + "/webhook-secret", json=old)
    saved = await client.put(
        path,
        json=old
        | {
            "enabled": True,
            "comment_enabled": True,
            "excluded_paths": ["private/**"],
        },
    )
    assert saved.json()["enabled"]
    edit = await client.put(path, json=old | {"max_cases": 2})
    assert edit.json()["enabled"] and edit.json()["excluded_paths"] == ["private/**"]
    for name in ["Other", "Demo"]:
        async with world.sessions.begin() as db:
            await github_checks_service.upsert_integration(
                db,
                project_id=world.pid,
                actor=world.lead,
                enabled=True,
                repo_owner="Acme",
                repo_name=name,
                api_base_url="https://api.github.com",
                pat=None,
            )
    state = (await client.get(path)).json()
    assert state["target"] == old["target"]
    assert (
        not state["enabled"]
        and not state["comment_enabled"]
        and not state["webhook_configured"]
    )
    assert state["excluded_paths"] == ["private/**"] and state["max_cases"] == 2
    async with world.sessions() as db:
        row = await drafts.settings_row(db, world.pid)
        assert row.webhook_ciphertext is row.sponsor_id is row.target_hash is None


async def test_shared_repository_separates_secrets_and_rejects_cross_project_targets(
    world,
):
    world.actor = world.admin
    async with world.sessions.begin() as db:
        db.add(
            GitHubIntegration(
                project_id=world.other,
                enabled=True,
                repo_owner="Acme",
                repo_name="Demo",
            )
        )
    client, first = world.client, world.path
    second = first.replace(str(world.pid), str(world.other))
    a, b = [
        dict(target=(await client.get(p)).json()["target"]) for p in (first, second)
    ]
    assert a != b
    assert (await client.post(second + "/webhook-secret", json=a)).status_code == 409
    secret_a = (await client.post(first + "/webhook-secret", json=a)).json()["secret"]
    assert not (await client.post(second + "/test", json=b)).json()["success"]
    secret_b = (await client.post(second + "/webhook-secret", json=b)).json()["secret"]
    assert secret_a != secret_b
    assert (await client.post(second + "/test", json=b)).json()["success"]


async def test_app_requires_admin_managed_secret_and_exposes_enterprise_host(
    world, monkeypatch
):
    client, path = world.client, world.path
    base = "https://git.example.invalid/api/v3"
    monkeypatch.setattr(settings, "GITHUB_APP_API_BASE_URL", base)
    async with world.sessions.begin() as db:
        row = await db.scalar(select(GitHubIntegration).filter_by(project_id=world.pid))
        row.api_base_url, row.auth_kind, row.installation_id = base, "app", 123
    state = (await client.get(path)).json()
    assert state["repository"] == "git.example.invalid/Acme/Demo"
    assert state["webhook_path"].endswith("/app")
    target = {"target": state["target"]}
    assert (await client.post(path + "/webhook-secret", json=target)).status_code == 409

    async def secret(db):
        return "local-test-only-github-app-secret"

    monkeypatch.setattr(drafts.github_auth, "app_webhook_secret", secret)
    assert (await client.post(path + "/test", json=target)).json()["success"]
