"""A shared path does not grant access to a different provider or project."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, select

from app.core.config import settings
from app.models.postgres import GitHubIntegration, GitLabIntegration, SecretRef
from app.services import (
    change_hosts as hosts,
    github_auth,
    gitlab_integration_service as gitlab,
    secret_service,
)
from app.services.change_source import ChangeUnavailable
from tests.integration.pr_draft_world import world as world

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_only_the_requested_project_host_and_credential_can_resolve(
    world, monkeypatch
):
    w = world
    monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
    monkeypatch.setattr(hosts.feature_flags, "is_enabled", AsyncMock(return_value=True))
    keys = [
        (github_auth.PAT_SCOPE, github_auth.pat_key(w.pid), "fake-github-only"),
        (gitlab.SECRET_SCOPE, gitlab._secret_key(w.pid), "fake-gitlab-only"),
    ]
    try:
        async with w.sessions.begin() as db:
            hub = await db.scalar(select(GitHubIntegration).filter_by(project_id=w.pid))
            hub.has_pat = True
            db.add(
                GitLabIntegration(
                    project_id=w.pid,
                    enabled=True,
                    base_url="https://git.example.invalid",
                    project_path="acme/demo",
                    has_pat=True,
                )
            )
            for scope, key, value in keys:
                await secret_service.store_secret(db, scope, key, value, w.lead.id)
        hub_target = await hosts.resolve(w.sessions, w.pid, "github", "acme/demo")
        lab_target = await hosts.resolve(w.sessions, w.pid, "gitlab", "acme/demo")
        assert hub_target.pat == keys[0][2] and lab_target.pat == keys[1][2]
        assert "fake-" not in repr((hub_target, lab_target))
        with monkeypatch.context() as offline:
            offline.setattr(settings, "AI_OFFLINE_MODE", True)
            offline.setattr(
                settings,
                "INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_GITLAB",
                "https://git.example.invalid",
            )
            offline.setattr(
                settings,
                "INTEGRATION_PRIVATE_ORIGIN_ALLOWLIST_GITHUB",
                "https://api.github.com,https://git.example.invalid",
            )
            assert (
                await hosts.resolve(w.sessions, w.pid, "gitlab", "acme/demo")
                == lab_target
            )
            with pytest.raises(ChangeUnavailable):
                await hosts.resolve(w.sessions, w.pid, "github", "acme/demo")
            async with w.sessions.begin() as db:
                hub = await db.scalar(
                    select(GitHubIntegration).filter_by(project_id=w.pid)
                )
                hub.api_base_url = "https://git.example.invalid/api/v3"
            assert (
                await hosts.resolve(w.sessions, w.pid, "github", "acme/demo")
            ).pat == keys[0][2]
            async with w.sessions.begin() as db:
                hub = await db.scalar(
                    select(GitHubIntegration).filter_by(project_id=w.pid)
                )
                hub.auth_kind = "app"
            with pytest.raises(ChangeUnavailable):
                await hosts.resolve(w.sessions, w.pid, "github", "acme/demo")
            async with w.sessions.begin() as db:
                hub = await db.scalar(
                    select(GitHubIntegration).filter_by(project_id=w.pid)
                )
                hub.api_base_url = hub_target.api_base
                hub.auth_kind = "pat"
        for provider in ("github", "gitlab"):
            with pytest.raises(ChangeUnavailable):
                await hosts.resolve(w.sessions, w.other, provider, "acme/demo")
            with pytest.raises(ChangeUnavailable):
                await hosts.resolve(w.sessions, w.pid, provider, "acme/foreign")
        async with w.sessions.begin() as db:
            lab = await db.scalar(select(GitLabIntegration).filter_by(project_id=w.pid))
            lab.enabled = False
        with pytest.raises(ChangeUnavailable):
            await hosts.resolve(w.sessions, w.pid, "gitlab", "acme/demo")
        assert (
            await hosts.resolve(w.sessions, w.pid, "github", "acme/demo") == hub_target
        )
    finally:
        async with w.sessions.begin() as db:
            for scope, key, _ in keys:
                await db.execute(delete(SecretRef).filter_by(scope=scope, key_name=key))
