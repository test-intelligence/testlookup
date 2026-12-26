"""PR draft opt-in. Read the current installation and project gates independently."""

from __future__ import annotations

import re
import secrets
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.core.agent_principals import is_agent, sponsor_is_usable
from app.core.config import settings
from app.models.postgres import (
    AppSetting,
    ChangeRequestSettings,
    GitHubIntegration,
    Project,
    User,
)
from app.services import (
    ai_config_resolver,
    feature_flags,
    github_auth,
    github_checks_service,
    github_webhook_auth as hooks,
    llm_policy_service,
    llm_pricing,
    secret_service,
)
from app.services.activity.service import ActorRef, record
from app.services.change_source import github_repository
from app.services.url_safety import same_api_base

FLAG = "pr_test_drafts"
INACTIVE_SPONSOR = (
    "The sponsor is inactive. A QA lead must switch drafting off and back on."
)


def human_sponsor(user: User | None) -> bool:
    return bool(
        user
        and sponsor_is_usable(user)
        and not is_agent(user)
        and not user.is_service_account
        and not user.is_synthetic
    )


Target = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
PathPattern = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)
]
BotLogin = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
DEFAULT_BOTS = ("dependabot[bot]", "renovate[bot]")


class DraftOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, from_attributes=True)
    enabled: bool = False
    max_cases: int = Field(default=8, ge=1, le=8)
    acceptance_limit: int = Field(default=50, ge=0, le=100)
    excluded_paths: list[PathPattern] = Field(default_factory=list, max_length=100)
    excluded_bots: list[BotLogin] = Field(
        default_factory=lambda: list(DEFAULT_BOTS), max_length=100
    )
    comment_enabled: bool = False

    @field_validator("excluded_paths")
    @classmethod
    def paths(cls, patterns: list[str]) -> list[str]:
        for pattern in patterns:
            if (
                not pattern.isprintable()
                or pattern.startswith("/")
                or "\\" in pattern
                or ".." in pattern.split("/")
            ):
                raise ValueError("Use repository-relative paths with forward slashes.")
        return list(dict.fromkeys(patterns))

    @field_validator("excluded_bots")
    @classmethod
    def bots(cls, bots: list[str]) -> list[str]:
        if any(not re.fullmatch(r"[a-zA-Z0-9_.-]+(?:\[bot\])?", name) for name in bots):
            raise ValueError(
                "Use exact bot logins, including the [bot] suffix when present."
            )
        return list(dict.fromkeys(name.lower() for name in bots))


class DraftSettingsUpdate(DraftOptions):
    target: Target | None


class DraftSettingsRead(DraftOptions):
    target: Target | None
    repository: str | None
    auth_kind: Literal["pat", "app"] | None
    provider: str | None
    model: str | None
    model_warning: bool
    webhook_path: str
    webhook_configured: bool
    blockers: list[str]
    can_edit: bool


class DraftWebhookTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: Target


class DraftWebhookSecret(BaseModel):
    secret: str = Field(repr=False)


class DraftWebhookTest(BaseModel):
    success: bool
    message: str


def model_blockers(config: dict[str, Any]) -> list[str]:
    provider = str(config.get("provider") or "").strip().lower()
    model = str(config.get("model") or "").strip()
    if not model or provider not in llm_policy_service.KNOWN_PROVIDERS:
        return ["Choose a model in AI Configuration."]
    reasons = []
    allowed = llm_policy_service.configured_provider_allowlist()
    if allowed and provider not in allowed:
        reasons.append("The selected model provider is blocked by installation policy.")
    if provider not in llm_pricing.SELF_HOSTED_PROVIDERS:
        key = "google_api_key" if provider == "gemini" else f"{provider}_api_key"
        if not str(config.get(key) or "").strip():
            reasons.append("Configure credentials for the selected model.")
        if llm_pricing.generation_price(provider, model) is None:
            reasons.append(
                "Configure verified input and output prices for this paid model."
            )
    return reasons


async def _access(db: AsyncSession, integration: GitHubIntegration) -> bool:
    if integration.auth_kind == "pat":
        return integration.has_pat and await secret_service.has_secret(
            db, github_auth.PAT_SCOPE, github_auth.pat_key(integration.project_id)
        )
    if not integration.installation_id or not same_api_base(
        integration.api_base_url, settings.GITHUB_APP_API_BASE_URL
    ):
        return False
    app = await db.scalar(
        select(AppSetting).where(AppSetting.key == github_auth.APP_SETTING_KEY)
    )
    return bool(
        app
        and app.value
        and app.value.get("app_id")
        and app.value.get("slug")
        and await secret_service.has_secret(
            db, github_auth.APP_SCOPE, github_auth.APP_PRIVATE_KEY
        )
    )


async def settings_row(
    db: AsyncSession, project_id: UUID, *, lock: bool = False
) -> ChangeRequestSettings | None:
    stmt = (
        select(ChangeRequestSettings)
        .filter_by(project_id=project_id)
        .options(undefer(ChangeRequestSettings.webhook_ciphertext))
        .execution_options(populate_existing=True)
    )
    if lock:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


async def active_for(
    db: AsyncSession, integration: GitHubIntegration, row: ChangeRequestSettings | None
) -> bool:
    """Re-evaluate before background work. Never depend on an earlier UI response."""
    return bool(
        row
        and row.enabled
        and row.project_id == integration.project_id
        and integration.enabled
        and row.target_hash == hooks.binding(integration)
        and not settings.AI_OFFLINE_MODE
        and await feature_flags.is_enabled(
            FLAG, db=db, project_id=row.project_id, fresh=True
        )
        and await db.scalar(
            select(Project.id).filter_by(id=row.project_id, is_active=True)
        )
        and row.sponsor_id
        and await db.scalar(
            select(User.id).filter_by(
                id=row.sponsor_id,
                is_active=True,
                principal_type="human",
                erased_at=None,
                is_service_account=False,
                is_synthetic=False,
            )
        )
    )


async def describe(
    db: AsyncSession, project_id: UUID, *, can_edit: bool
) -> DraftSettingsRead:
    if not await db.scalar(select(Project.id).filter_by(id=project_id, is_active=True)):
        raise HTTPException(404, "Project not found.")
    integration = await github_checks_service.get_integration(db, project_id)
    row = await settings_row(db, project_id)
    binding = hooks.binding(integration) if integration else None
    bound = bool(row and binding and row.target_hash == binding)
    options = DraftOptions.model_validate(row) if row else DraftOptions()
    if not bound:
        options.enabled = False
        options.comment_enabled = False
    blockers = []
    if not await feature_flags.is_enabled(
        FLAG, db=db, project_id=project_id, fresh=True
    ):
        blockers.append(
            "An administrator must enable pr_test_drafts for this project in Feature Flags."
        )
    if settings.AI_OFFLINE_MODE:
        blockers.append("Offline mode blocks GitHub access.")
    if not integration or not integration.enabled:
        blockers.append("Connect and enable a GitHub repository for this project.")
    elif not await _access(db, integration):
        blockers.append(
            "GitHub access is missing. Check the token or App installation and test the connection."
        )
    if row and row.enabled and not bound:
        blockers.append(
            "The GitHub connection changed. Confirm the new repository before enabling drafts."
        )
    if row and row.enabled and bound:
        sponsor = await db.get(User, row.sponsor_id) if row.sponsor_id else None
        if not human_sponsor(sponsor):
            blockers.append(INACTIVE_SPONSOR)
    try:
        config = await ai_config_resolver.get_effective_ai_config(
            db=db, fresh=True, fail_closed=True
        )
    except RuntimeError:
        config = {}
    blockers.extend(model_blockers(config))
    if (
        config.get("offline_mode")
        and config.get("provider") in llm_policy_service.REMOTE_PROVIDERS
    ):
        blockers.append("AI offline mode blocks the selected hosted model.")
    provider, model = config.get("provider"), config.get("model")
    app = integration is not None and integration.auth_kind == "app"
    if app:
        configured = await secret_service.has_secret(
            db, github_auth.APP_SCOPE, github_auth.APP_WEBHOOK_SECRET
        )
    else:
        configured = bool(bound and row and row.webhook_ciphertext)
    repository = None
    if integration:
        repository = f"{integration.repo_owner}/{integration.repo_name}"
        try:
            origin = hooks.web_origin(integration.api_base_url)
        except ValueError:
            blockers.append("Check the GitHub API base.")
        else:
            if origin != "https://github.com":
                repository = f"{origin.removeprefix('https://')}/{repository}"
    return DraftSettingsRead(
        **options.model_dump(),
        target=binding,
        provider=provider,
        model=model,
        model_warning=bool(model and (provider, model) != ("openai", "gpt-6.3-astra")),
        repository=repository,
        auth_kind=("app" if app else "pat") if integration else None,
        webhook_path="/api/v1/webhooks/github/app"
        if app
        else f"/api/v1/webhooks/github/projects/{project_id}",
        webhook_configured=configured,
        blockers=blockers,
        can_edit=can_edit,
    )


async def _locked(
    db: AsyncSession, project_id: UUID, expected: str | None
) -> tuple[Project, GitHubIntegration | None, ChangeRequestSettings | None]:
    # Lock the project even on first use, when there is no settings row yet.
    project = await db.scalar(
        select(Project).filter_by(id=project_id, is_active=True).with_for_update()
    )
    if not project:
        raise HTTPException(404, "Project not found.")
    integration = await github_checks_service.get_integration(
        db, project_id, for_update=True
    )
    current = hooks.binding(integration) if integration else None
    if current != expected:
        raise HTTPException(
            409,
            "The GitHub connection changed. Reload settings and check the repository.",
        )
    return project, integration, await settings_row(db, project_id, lock=True)


async def _audit(
    db: AsyncSession, project: Project, actor: User, fields: list[str]
) -> None:
    await record(
        db,
        project_id=project.id,
        event_type="project.updated",
        actor=ActorRef.from_user(actor),
        entity_id=project.id,
        entity_label=project.name,
        changed_fields=fields,
        context={"changed": "Pull request drafting · " + ", ".join(fields)},
        strict=True,
    )


async def save(
    db: AsyncSession, project_id: UUID, update: DraftSettingsUpdate, actor: User
) -> None:
    project, integration, row = await _locked(db, project_id, update.target)
    if row:
        # Omitted safety filters must survive a partial edit or reconnection.
        current = DraftOptions.model_validate(row)
        if row.target_hash != update.target:
            current.enabled = current.comment_enabled = False
        update = DraftSettingsUpdate.model_validate(
            current.model_dump() | update.model_dump(exclude_unset=True)
        )
    if update.enabled:
        if not integration or not integration.enabled:
            raise HTTPException(409, "Connect and enable a GitHub repository first.")
        try:
            github_repository(f"{integration.repo_owner}/{integration.repo_name}")
            hooks.web_origin(integration.api_base_url)
        except ValueError:
            raise HTTPException(
                409, "Check the GitHub API base, repository owner and name."
            ) from None
    if not row:
        row = ChangeRequestSettings(project_id=project_id)
        db.add(row)
    previous = row.enabled and row.target_hash == update.target
    if row.enabled and (not update.enabled or not previous):
        await github_checks_service.cancel_pending_refreshes(db, project_id)
    if not previous or not update.enabled:
        row.poll_page = 1
        row.poll_failures = 0
        row.poll_through = row.poll_started_at = row.poll_due_at = None
        row.poll_error = None
    if row.target_hash != update.target:
        row.last_poll_at = None
        row.webhook_ciphertext = None
    values = update.model_dump(exclude={"target"})
    values["target_hash"] = update.target
    values["sponsor_id"] = (
        (row.sponsor_id if previous else actor.id) if update.enabled else None
    )
    changed = [key for key, value in values.items() if getattr(row, key) != value]
    for key, value in values.items():
        setattr(row, key, value)
    await db.flush()
    if changed:
        await _audit(db, project, actor, changed)


async def rotate(
    db: AsyncSession, project_id: UUID, target: str, actor: User
) -> DraftWebhookSecret:
    project, integration, row = await _locked(db, project_id, target)
    if not integration or integration.auth_kind != "pat":
        raise HTTPException(
            409, "GitHub App webhooks use the installation's App secret."
        )
    if not row:
        row = ChangeRequestSettings(project_id=project_id)
        db.add(row)
    changed = ["repository_webhook_secret"]
    if row.target_hash != target:
        changed.extend(["enabled", "comment_enabled", "sponsor_id", "target_hash"])
        row.enabled = row.comment_enabled = False
        row.sponsor_id = None
    row.target_hash = target
    secret = secrets.token_hex(32)
    row.webhook_ciphertext = secret_service.encrypt_value(secret)
    await db.flush()
    await _audit(db, project, actor, changed)
    return DraftWebhookSecret(secret=secret)


async def test_event(
    db: AsyncSession, project_id: UUID, target: str, actor: User
) -> DraftWebhookTest:
    project, integration, row = await _locked(db, project_id, target)
    secret = None
    if integration and integration.auth_kind == "app":
        secret = await github_auth.app_webhook_secret(db)
    elif row and row.target_hash == target and row.webhook_ciphertext:
        secret = secret_service.decrypt_value(row.webhook_ciphertext)
    ok = bool(integration and hooks.check_ping(integration, secret))
    await record(
        db,
        project_id=project_id,
        event_type="integration.tested",
        actor=ActorRef.from_user(actor),
        entity_id=project.id,
        entity_type="integration",
        entity_label="GitHub PR webhook",
        context={"provider": "GitHub PR webhook", "ok": ok},
        strict=True,
    )
    return DraftWebhookTest(
        success=ok,
        message=(
            "The signed test event passed locally. Check delivery from GitHub separately."
            if ok
            else "Local test failed. Check that the integration is enabled and the webhook secret is configured."
        ),
    )
