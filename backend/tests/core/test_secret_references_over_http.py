"""What someone who enters ``vault:<path>#<key>`` in a secret field is told, and what is stored of it.

The real app: its routes, roles and error handlers. Reading and resolving a reference is covered by
``tests/regression/test_vault_secret_references.py``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.postgres import AppSetting, GitHubIntegration, SecretRef, UserRole
from tests.routers.router_app import auth, database, make_project, make_user, running_app

POINTER = "vault:testlookup/mail#password"


@pytest.fixture
async def installation(monkeypatch, fake_redis):
    async def reachable(_url: str, **_kw: object) -> None:
        return None

    monkeypatch.setattr("app.services.github_checks_service._ssrf_block_reason", reachable)
    async with database(GitHubIntegration) as sessions:
        async with running_app(sessions, monkeypatch, fake_redis) as client:
            async def rows(model: type) -> list:
                async with sessions() as db:
                    return list((await db.execute(select(model))).scalars())

            yield sessions, client, rows


@pytest.mark.parametrize(("password", "reason"), [
    ("vault:mail", "A Vault reference is vault:<path>#<key>, e.g. vault:testlookup/jira#api_token"),
    ("vault:../root#token", "A Vault reference path may hold letters, digits and _ . - / only (no '..')"),
])
async def test_a_malformed_reference_is_refused_with_the_right_form_and_the_settings_stay(password, reason, installation):
    sessions, client, rows = installation
    admin = await make_user(sessions, UserRole.ADMIN)
    refused = await client.put("/api/v1/settings/smtp", json={"host": "mail.example.test", "password": password}, headers=auth(admin))
    assert (refused.status_code, refused.json()) == (400, {"detail": reason})
    assert (await rows(SecretRef), await rows(AppSetting)) == ([], [])

    saved = await client.put("/api/v1/settings/smtp", json={"host": "mail.example.test", "password": POINTER}, headers=auth(admin))
    assert saved.status_code == 200 and POINTER not in saved.text
    [secret] = await rows(SecretRef)
    assert (secret.provider, secret.external_ref, secret.encrypted_value) == ("vault", POINTER, None)


async def test_a_project_lead_cannot_point_an_integration_at_the_vault_of_the_installation(installation):
    sessions, client, rows = installation
    project = await make_project(sessions)
    lead = await make_user(sessions, UserRole.QA_LEAD, project)
    refused = await client.put(f"/api/v1/projects/{project.id}/github-integration", headers=auth(lead),
                               json={"repo_owner": "acme", "repo_name": "app", "pat": POINTER})
    assert refused.status_code == 400
    assert refused.json()["detail"].startswith("A vault: reference can only be set by an administrator")
    assert (await rows(SecretRef), await rows(GitHubIntegration)) == ([], []), "nothing is saved, not even the repository"
