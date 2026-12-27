"""The deployment's GitHub App, binding it to a project's repository, and a project's GitHub and GitLab settings.

GitHub itself is replaced at ``github_auth.verify_installation_repository``; the host allow-list
(``_ssrf_block_reason``) is answered here, not looked up in DNS.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from sqlalchemy import select

from app.models.postgres import (
    AppSetting,
    ChangeRequestSettings,
    GitHubIntegration,
    GitLabIntegration,
    ProjectActivityEvent,
    ProjectMember,
    SecretRef,
    SettingsAuditLog,
    User,
    UserRole,
)
from app.services import github_app_setup_state, github_auth, secret_service
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

SETTINGS = "/api/v1/settings/github-app"
INSTALL, CALLBACK = "/api/v1/github/app/install-url", "/api/v1/github/app/setup-callback"
GITHUB_API = "https://api.github.com"
HOOK = "words the webhook signs with"


def _pem(key) -> str:
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()


@pytest.fixture(scope="module")
def app_key() -> str:
    return _pem(rsa.generate_private_key(public_exponent=65537, key_size=2048))


class _SetupStore:
    """Redis as the setup transactions use it: SET NX EX and GETDEL."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.down = False

    async def set(self, key, value, ex=None, nx=False):
        if self.down:
            raise ConnectionError("store down")
        assert ex == 600 and nx and key not in self.values
        self.values[key] = value
        return True

    async def getdel(self, key):
        if self.down:
            raise ConnectionError("store down")
        return self.values.pop(key, None)


@pytest.fixture
async def sessions():
    async with database(GitHubIntegration, GitLabIntegration, ChangeRequestSettings) as maker:
        yield maker


@pytest.fixture
def store(monkeypatch):
    fake = _SetupStore()
    monkeypatch.setattr(github_app_setup_state, "get_redis", lambda: fake)
    return fake


@pytest.fixture
async def client(sessions, store, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def people(sessions):
    project, other = await make_project(sessions), await make_project(sessions)
    return {
        "project": project, "other": other,
        "admin": await make_user(sessions, UserRole.ADMIN),
        "lead": await make_user(sessions, UserRole.QA_LEAD, project),
        "engineer": await make_user(sessions, UserRole.QA_ENGINEER, project),
        "viewer": await make_user(sessions, UserRole.VIEWER, project),
    }


async def _rows(sessions, model):
    async with sessions() as db:
        return (await db.execute(select(model))).scalars().all()


async def _secret(sessions, scope, name):
    async with sessions() as db:
        return await secret_service.read_secret(db, scope, name)


async def _put_app(client, people, **values):
    body = {"app_id": "4242", "slug": "lookup-app", **values}
    return await client.put(SETTINGS, json=body, headers=auth(people["admin"]))


# -- the deployment's App ------------------------------------------------------------------------


async def test_the_app_credentials_are_kept_encrypted_and_never_shown(client, sessions, people, app_key):
    empty = (await client.get(SETTINGS, headers=auth(people["admin"]))).json()
    saved = await _put_app(client, people, private_key=app_key, webhook_secret=HOOK)
    read = await client.get(SETTINGS, headers=auth(people["admin"]))

    assert (empty["configured"], empty["app_id"], empty["private_key_set"]) == (False, None, False)
    assert saved.json() == read.json() == {"app_id": "4242", "slug": "lookup-app", "private_key_set": True,
                                           "webhook_secret_set": True, "configured": True}
    assert await _secret(sessions, "github_app", "private_key") == app_key
    at_rest = "".join(row.encrypted_value for row in await _rows(sessions, SecretRef))
    assert HOOK not in at_rest and "PRIVATE KEY" not in at_rest
    (audit,) = await _rows(sessions, SettingsAuditLog)
    assert audit.actor_id == people["admin"].id
    assert set(audit.changed_fields) == {"app_id", "slug", "private_key", "webhook_secret"}


async def test_a_secret_left_out_is_kept_and_an_empty_one_is_erased(client, sessions, people, app_key):
    await _put_app(client, people, private_key=app_key, webhook_secret=HOOK)

    renamed = (await _put_app(client, people, slug="renamed")).json()
    cleared = (await _put_app(client, people, private_key="")).json()

    assert (renamed["slug"], renamed["private_key_set"], renamed["configured"]) == ("renamed", True, True)
    assert (cleared["private_key_set"], cleared["webhook_secret_set"], cleared["configured"]) == (False, True, False)
    assert {row.key_name: bool(row.encrypted_value) for row in await _rows(sessions, SecretRef)} == {
        "private_key": False, "webhook_secret": True}


async def test_a_key_github_would_not_accept_is_refused_and_nothing_is_stored(client, sessions, people):
    for bad in ("not a key", _pem(ec.generate_private_key(ec.SECP256R1()))):
        response = await _put_app(client, people, private_key=bad, webhook_secret=HOOK)
        assert response.status_code == 422 and "RSA private key" in response.json()["detail"]
    assert await _rows(sessions, SecretRef) == [] == await _rows(sessions, AppSetting)


async def test_new_credentials_drop_the_tokens_minted_with_the_old_ones(client, people, app_key, monkeypatch):
    monkeypatch.setitem(github_auth._cache, (GITHUB_API, 7), ("minted-before", 4102444800.0))
    await _put_app(client, people, private_key=app_key)
    assert github_auth._cache == {}


async def test_only_an_administrator_reads_or_changes_the_app(client, sessions, people):
    for call in (client.get(SETTINGS, headers=auth(people["lead"])),
                 client.put(SETTINGS, json={"app_id": "1", "slug": "x"}, headers=auth(people["lead"])),
                 client.get(INSTALL, params={"project_id": str(people["project"].id)}, headers=auth(people["lead"]))):
        assert (await call).status_code == 403
    assert await _rows(sessions, AppSetting) == []


# -- installing it on a project's repository ----------------------------------------------------------


@pytest.fixture
async def repository(sessions, people):
    now = datetime.now(timezone.utc)
    return await save(sessions, GitHubIntegration(
        id=uuid.uuid4(), project_id=people["project"].id, repo_owner="acme", repo_name="payments",
        api_base_url=GITHUB_API, enabled=True, has_pat=False, created_at=now, updated_at=now))


@pytest.fixture
async def configured(client, people, app_key):
    assert (await _put_app(client, people, private_key=app_key)).status_code == 200


@pytest.fixture
def github(monkeypatch):
    """GitHub confirms every installation; the list holds what it was asked."""
    asked = []

    async def _confirms(api_base, installation_id, app, owner, name):
        asked.append((api_base, installation_id, app["app_id"], owner, name))

    monkeypatch.setattr(github_auth, "verify_installation_repository", _confirms)
    return asked


async def _install_url(client, people, project="project"):
    return await client.get(INSTALL, params={"project_id": str(people[project].id)}, headers=auth(people["admin"]))


async def _state(client, people) -> str:
    return (await _install_url(client, people)).json()["url"].split("state=")[1]


async def _callback(client, people, state, person="admin", installation_id=777):
    return await client.post(CALLBACK, json={"installation_id": installation_id, "state": state},
                             headers=auth(people[person]))


async def _binding(sessions):
    (row,) = await _rows(sessions, GitHubIntegration)
    return row.auth_kind, row.installation_id


async def test_an_administrator_binds_the_installation_github_confirmed_once(
    client, sessions, people, repository, configured, github,
):
    link = (await _install_url(client, people)).json()
    state = link["url"].split("state=")[1]
    assert link["url"].startswith("https://github.com/apps/lookup-app/installations/new?state=")
    assert link["expires_in"] == 600

    done = await _callback(client, people, state)
    replayed = await _callback(client, people, state, installation_id=888)

    assert done.json() == {"project_id": str(people["project"].id), "installation_id": 777, "auth_kind": "app"}
    assert github == [(GITHUB_API, 777, "4242", "acme", "payments")]
    assert replayed.status_code == 400
    assert await _binding(sessions) == ("app", 777)
    (event,) = await _rows(sessions, ProjectActivityEvent)
    assert (event.event_type, event.project_id) == ("integration.connected", people["project"].id)
    assert "installation_id" in (await _rows(sessions, SettingsAuditLog))[-1].changed_fields


async def test_a_link_is_given_only_when_the_app_and_the_repository_belong_together(
    client, sessions, people, store, app_key, monkeypatch,
):
    async def _refused(expected_words, project="project"):
        response = await _install_url(client, people, project)
        assert response.status_code == 409 and expected_words in response.json()["detail"]

    await _refused("App is not configured")
    await _put_app(client, people, private_key=app_key)
    await _refused("Save the project's GitHub repository")
    now = datetime.now(timezone.utc)
    await save(sessions, GitHubIntegration(
        id=uuid.uuid4(), project_id=people["project"].id, repo_owner="acme", repo_name="payments",
        api_base_url="https://github.acme.test/api/v3", enabled=True, created_at=now, updated_at=now))
    await _refused("must match the deployment GitHub App")
    assert store.values == {}


async def test_setup_says_try_again_when_its_store_is_down_and_binds_nothing(
    client, sessions, people, store, repository, configured, github,
):
    state = await _state(client, people)
    store.down = True
    for response in (await _install_url(client, people), await _callback(client, people, state)):
        assert response.status_code == 503 and "temporarily unavailable" in response.json()["detail"]
    assert await _binding(sessions) == ("pat", None) and github == []

    store.down = False
    assert (await _callback(client, people, state)).status_code == 200  # the link outlived the outage


async def test_an_installation_github_does_not_confirm_is_not_bound(
    client, sessions, people, repository, configured, monkeypatch,
):
    async def _refuses(*_a):
        raise github_auth.GitHubAppUnavailable("404")

    monkeypatch.setattr(github_auth, "verify_installation_repository", _refuses)
    state = await _state(client, people)

    response = await _callback(client, people, state)

    assert response.status_code == 409 and "did not confirm" in response.json()["detail"]
    assert await _binding(sessions) == ("pat", None) and await _rows(sessions, ProjectActivityEvent) == []
    assert (await _callback(client, people, state)).status_code == 400  # a refusal spends the link


@pytest.mark.parametrize("change", ["repository", "app", "removed"])
async def test_a_link_for_settings_that_changed_since_binds_nothing(
    client, sessions, people, repository, configured, github, change,
):
    state = await _state(client, people)
    if change == "app":
        await _put_app(client, people, app_id="9999")
    else:
        async with sessions() as db:
            row = await db.get(GitHubIntegration, repository.id)
            if change == "removed":
                await db.delete(row)
            else:
                row.repo_name = "other-repo"
            await db.commit()

    assert (await _callback(client, people, state)).status_code == 409
    assert github == [] and all(r.installation_id is None for r in await _rows(sessions, GitHubIntegration))


async def test_a_repository_changed_while_github_was_answering_is_not_bound(
    client, sessions, people, repository, configured, monkeypatch,
):
    async def _changed_meanwhile(*_a):
        async with sessions() as db:
            (await db.get(GitHubIntegration, repository.id)).repo_name = "other-repo"
            await db.commit()

    monkeypatch.setattr(github_auth, "verify_installation_repository", _changed_meanwhile)
    response = await _callback(client, people, await _state(client, people))

    assert response.status_code == 409 and "changed while it was in progress" in response.json()["detail"]
    assert await _binding(sessions) == ("pat", None)


async def test_a_link_forwarded_to_someone_else_does_not_work_for_them(
    client, sessions, people, repository, configured, github,
):
    response = await _callback(client, people, await _state(client, people), person="lead")
    assert response.status_code == 400 and github == [] and await _binding(sessions) == ("pat", None)


async def test_an_administrator_demoted_meanwhile_binds_nothing_and_the_link_is_spent(
    client, sessions, people, repository, configured, github,
):
    state = await _state(client, people)

    async def _role(role):
        async with sessions() as db:
            (await db.get(User, people["admin"].id)).role = role.value
            await db.commit()

    await _role(UserRole.QA_LEAD)
    await save(sessions, ProjectMember(
        id=uuid.uuid4(), user_id=people["admin"].id, project_id=people["project"].id, role="QA_LEAD"))
    assert (await _callback(client, people, state)).status_code == 403
    assert github == [] and await _binding(sessions) == ("pat", None)
    await _role(UserRole.ADMIN)
    assert (await _callback(client, people, state)).status_code == 400


# -- a project's own GitHub repository ------------------------------------------------------------------


def _github(project) -> str:
    return f"/api/v1/projects/{project.id}/github-integration"


@pytest.fixture
def allowed_hosts(monkeypatch):
    """The host allow-list says yes, or gives the reason in ``refusal[0]``."""
    refusal = [None]

    async def _reason(_url, scope=None):
        return refusal[0]

    for service in ("github_checks_service", "gitlab_integration_service"):
        monkeypatch.setattr(f"app.services.{service}._ssrf_block_reason", _reason)
    return refusal


async def test_disconnecting_github_removes_the_repository_and_its_token(client, sessions, people, allowed_hosts):
    url, lead = _github(people["project"]), auth(people["lead"])
    saved = await client.put(url, headers=lead, json={"repo_owner": "acme", "repo_name": "payments", "pat": "tok-1"})
    assert saved.status_code == 200 and "tok-1" not in saved.text

    assert (await client.delete(url, headers=lead)).status_code == 204

    assert await _rows(sessions, GitHubIntegration) == []
    (secret,) = await _rows(sessions, SecretRef)
    assert not await _secret(sessions, secret.scope, secret.key_name)
    assert [e.event_type for e in await _rows(sessions, ProjectActivityEvent)] == ["integration.disconnected"]
    assert "pat" in (await _rows(sessions, SettingsAuditLog))[-1].changed_fields
    assert (await client.delete(url, headers=lead)).status_code == 204  # nothing left to remove
    assert len(await _rows(sessions, ProjectActivityEvent)) == 1


async def test_only_a_lead_of_the_project_disconnects_its_repository(client, sessions, people, repository):
    outsider = await make_user(sessions, UserRole.QA_LEAD, people["other"])
    for person in (people["engineer"], people["viewer"], outsider):
        assert (await client.delete(_github(people["project"]), headers=auth(person))).status_code == 403
    assert len(await _rows(sessions, GitHubIntegration)) == 1


# -- GitLab ------------------------------------------------------------------------------------------------


def _gitlab(project) -> str:
    return f"/api/v1/projects/{project.id}/integrations/gitlab"


CONFIG = {"enabled": True, "base_url": "https://gitlab.com", "project_path": "acme/payments"}


async def _put_gitlab(client, people, person="lead", **values):
    return await client.put(_gitlab(people["project"]), json={**CONFIG, **values}, headers=auth(people[person]))


async def test_an_unconfigured_project_shows_the_gitlab_defaults(client, sessions, people):
    body = (await client.get(_gitlab(people["project"]), headers=auth(people["viewer"]))).json()
    assert (body["enabled"], body["base_url"], body["project_path"], body["has_token"]) == (
        False, "https://gitlab.com", "", False)
    assert await _rows(sessions, GitLabIntegration) == []
    assert (await client.get(_gitlab(people["other"]), headers=auth(people["viewer"]))).status_code == 403


async def test_a_gitlab_token_is_stored_kept_and_cleared_but_never_shown(client, sessions, people, allowed_hosts):
    saved = await _put_gitlab(client, people, token="tok-1", mr_comment_mode="always")
    assert saved.status_code == 200 and "tok-1" not in saved.text
    assert (saved.json()["has_token"], saved.json()["mr_comment_mode"], saved.json()["project_path"]) == (
        True, "always", "acme/payments")
    (secret,) = await _rows(sessions, SecretRef)

    kept = (await _put_gitlab(client, people, project_path="acme/other")).json()
    assert (kept["has_token"], kept["project_path"]) == (True, "acme/other")
    assert await _secret(sessions, secret.scope, secret.key_name) == "tok-1"

    cleared = (await _put_gitlab(client, people, token="")).json()
    assert cleared["has_token"] is False and not await _secret(sessions, secret.scope, secret.key_name)
    assert (await client.get(_gitlab(people["project"]), headers=auth(people["viewer"]))).json() == cleared


async def test_a_gitlab_host_that_is_not_allowed_is_refused_and_not_saved(client, sessions, people, allowed_hosts):
    allowed_hosts[0] = "resolves to a private address"
    response = await _put_gitlab(client, people, token="tok-1")
    assert response.status_code == 422 and "private address" not in response.text  # says no more than that
    assert await _rows(sessions, GitLabIntegration) == [] == await _rows(sessions, SecretRef)


async def test_a_comment_mode_nobody_can_set_reads_as_the_safe_default(client, sessions, people):
    now = datetime.now(timezone.utc)
    await save(sessions, GitLabIntegration(
        id=uuid.uuid4(), project_id=people["project"].id, base_url="https://gitlab.com", project_path="a/b",
        enabled=True, mr_comment_mode="shout", commit_status_enabled=False, has_pat=False, last_error="403",
        created_at=now, updated_at=now))
    body = (await client.get(_gitlab(people["project"]), headers=auth(people["viewer"]))).json()
    assert (body["mr_comment_mode"], body["commit_status_enabled"], body["last_error"]) == ("failures_only", False, "403")


async def test_a_member_below_lead_changes_and_probes_nothing(client, sessions, people, allowed_hosts):
    assert (await _put_gitlab(client, people, person="engineer")).status_code == 403
    probe = await client.post(f"{_gitlab(people['project'])}/test", headers=auth(people["engineer"]))
    assert probe.status_code == 403
    assert await _rows(sessions, GitLabIntegration) == [] == await _rows(sessions, ProjectActivityEvent)


@pytest.mark.parametrize("ok", [True, False])
async def test_a_gitlab_probe_reports_and_records_its_verdict(client, sessions, people, monkeypatch, ok):
    async def _probe(_db, project_id):
        assert project_id == people["project"].id
        return {"ok": ok, "detail": "reachable" if ok else "401 from GitLab"}

    monkeypatch.setattr("app.services.gitlab_integration_service.test_connection", _probe)
    response = await client.post(f"{_gitlab(people['project'])}/test", headers=auth(people["lead"]))

    assert response.json()["ok"] is ok
    (event,) = await _rows(sessions, ProjectActivityEvent)
    assert (event.event_type, event.context["ok"], event.context["provider"]) == ("integration.tested", ok, "GitLab")
