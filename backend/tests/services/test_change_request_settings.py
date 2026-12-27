"""Draft controls and local setup checks do not need GitHub or a model."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.services import change_request_settings as drafts
from app.services import github_webhook_auth as hooks


def integration(**overrides):
    return SimpleNamespace(
        **(
            {
                "id": uuid4(),
                "project_id": uuid4(),
                "repo_owner": "Example",
                "repo_name": "Repository",
                "enabled": True,
                "auth_kind": "pat",
                "api_base_url": "https://api.github.com",
                "installation_id": None,
            }
            | overrides
        )
    )


@pytest.mark.parametrize(
    "values",
    [
        {"max_cases": True},
        {"max_cases": 0},
        {"max_cases": 9},
        {"enabled": "true"},
        {"enabled": 1},
        {"excluded_paths": ["../secret"]},
        {"excluded_paths": ["/absolute"]},
        {"excluded_paths": ["bad\x00name"]},
        {"excluded_paths": ["a"] * 101},
        {"excluded_bots": ["@all"]},
        {"excluded_bots": ["*"]},
        {"webhook_ciphertext": "injected"},
        {"sponsor_id": str(uuid4())},
    ],
)
def test_reject_ambiguous_settings(values):
    with pytest.raises(ValidationError):
        drafts.DraftSettingsUpdate(target=None, **values)


def test_normalized_filters_and_defaults():
    options = drafts.DraftSettingsUpdate(
        target=None,
        excluded_paths=[" vendor/** ", "vendor/**", "safe.txt"],
        excluded_bots=["Renovate[bot]", "renovate[bot]"],
    )
    assert options.excluded_bots == ["renovate[bot]"]
    assert options.excluded_paths == ["vendor/**", "safe.txt"]
    assert not options.enabled and not options.comment_enabled and options.max_cases == 8


def test_local_and_hosted_model_checks_do_not_confuse_quality_with_price(monkeypatch):
    monkeypatch.setattr(drafts.llm_policy_service, "configured_provider_allowlist", lambda: frozenset())
    assert not drafts.model_blockers({"provider": "ollama", "model": "local-only"})
    assert drafts.model_blockers({"model": "", "provider": "ollama"})
    assert len(drafts.model_blockers({"provider": "openai", "model": "unknown-paid"})) == 2
    assert (
        "prices"
        in drafts.model_blockers(
            {"provider": "openai", "model": "unknown-paid", "openai_api_key": "fixture"}
        )[0]
    )
    monkeypatch.setattr(drafts.llm_policy_service, "configured_provider_allowlist", lambda: {"openai"})
    assert "policy" in drafts.model_blockers({"provider": "ollama", "model": "local-only"})[0]


@pytest.mark.parametrize(
    "secret", ["", "secret", "change-me-generate-with-openssl-rand-hex-32", "placeholder", "<secret>"]
)
def test_refuse_placeholder_even_with_the_correct_digest(secret):
    assert not hooks.authentic(secret, b"body", hooks.signature(secret, b"body"))


def test_github_signature_matches_the_documented_test_vector_and_is_bound_to_the_raw_bytes():
    secret = "It's a Secret to Everybody"
    body = b"Hello, World!"
    digest = "sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17"
    assert hooks.authentic(secret, body, digest)
    assert not hooks.authentic(secret, b"Hello, World!\n", digest)
    assert not hooks.authentic("other", body, digest)
    for value in (None, "", "sha1=test", digest.upper(), "ü" * 71):
        assert not hooks.authentic(secret, body, value)


@pytest.mark.parametrize("app", [False, True])
def test_signed_target_matches_the_project_host_repository_and_app_installation(monkeypatch, app):
    base = "https://git.example.invalid:8443/api/v3"
    monkeypatch.setattr(hooks.settings, "GITHUB_APP_API_BASE_URL", base)
    row = integration(
        api_base_url=base, auth_kind="app" if app else "pat", installation_id=43 if app else None
    )
    repo = {
        "full_name": "example/repository",
        "html_url": "https://git.example.invalid:8443/Example/Repository",
    }
    event = {"repository": repo, "installation": {"id": 43}}
    assert hooks.matches(row, event, app=app)
    assert hooks.check_ping(row, "local-test-only")
    assert not hooks.matches(row, event, app=not app)
    if app:
        for wrong in (None, {"id": 44}, {"id": True}, {"id": "43"}):
            assert not hooks.matches(row, event | {"installation": wrong}, app=True)
    for bad in (
        {"full_name": "other/repo"},
        {"html_url": "https://github.com/Example/Repository"},
        {"html_url": "https://git.example.invalid:8443/Example/Repository/extra"},
    ):
        assert not hooks.matches(row, event | {"repository": repo | bad}, app=app)
    row.enabled = False
    assert not hooks.matches(row, event, app=app)


@pytest.mark.asyncio
async def test_project_and_installation_flags_sponsor_and_offline_mode_all_gate_work(monkeypatch):
    integration_row = integration()
    pid = integration_row.project_id
    row = SimpleNamespace(
        enabled=True, project_id=pid, git_provider="github", sponsor_id=uuid4(), target_hash=hooks.binding(integration_row)
    )
    db = AsyncMock()
    db.scalar.return_value = pid
    flag = AsyncMock(return_value=True)
    monkeypatch.setattr(drafts.feature_flags, "is_enabled", flag)
    monkeypatch.setattr(drafts.settings, "AI_OFFLINE_MODE", False)
    assert await drafts.active_for(db, integration_row, row)
    flag.assert_awaited_once_with("pr_test_drafts", db=db, project_id=pid, fresh=True)
    row.git_provider = "bitbucket_dc"
    assert not await drafts.active_for(db, integration_row, row)
    row.git_provider = "github"
    flag.return_value = False
    assert not await drafts.active_for(db, integration_row, row)
    flag.return_value = True
    assert not await drafts.active_for(db, integration_row, None)
    assert not await drafts.active_for(db, integration(), row)
    row.enabled = False
    assert not await drafts.active_for(db, integration_row, row)
    row.enabled = True
    db.scalar.side_effect = [pid, None]
    assert not await drafts.active_for(db, integration_row, row)
    monkeypatch.setattr(drafts.settings, "AI_OFFLINE_MODE", True)
    assert not await drafts.active_for(db, integration_row, row)
