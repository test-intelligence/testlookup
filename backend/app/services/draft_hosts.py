"""Bind a draft operation to the configured provider, host and repository."""

from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    ChangeRequestSettings,
    GitHubIntegration,
    GitLabIntegration,
)
from app.services import (
    change_hosts,
    github_checks_service,
    github_webhook_auth,
    gitlab_integration_service,
    gitlab_webhook_auth,
)
from app.services.change_source import github_repository
from app.services.url_safety import offline_git_origin

Provider = Literal["github", "gitlab"]
Integration = GitHubIntegration | GitLabIntegration


async def get(
    db: AsyncSession, project: UUID, provider: str, *, lock: bool = False
) -> Integration | None:
    if provider == "github":
        return await github_checks_service.get_integration(db, project, for_update=lock)
    if provider == "gitlab":
        return await gitlab_integration_service.get_integration(
            db, project, for_update=lock
        )
    return None


async def selected(
    db: AsyncSession, project: UUID, *, lock: bool = False
) -> Integration | None:
    # Read without locking, then lock integration before settings. The caller
    # rechecks the provider and binding under the settings lock.
    provider = await db.scalar(
        select(ChangeRequestSettings.git_provider).filter_by(project_id=project)
    )
    return await get(db, project, provider, lock=lock) if provider else None


def provider(row: Integration) -> Provider:
    return "gitlab" if isinstance(row, GitLabIntegration) else "github"


def binding(row: Integration) -> str:
    if isinstance(row, GitLabIntegration):
        return gitlab_webhook_auth.binding(row)
    return github_webhook_auth.binding(row)


def base(row: Integration) -> str:
    if isinstance(row, GitLabIntegration):
        return change_hosts.https_base(row.base_url)
    github_webhook_auth.web_origin(row.api_base_url)
    return row.api_base_url.rstrip("/")


def repository(row: Integration) -> str:
    if isinstance(row, GitLabIntegration):
        return change_hosts.gitlab_repository(row.project_path)
    return github_repository(f"{row.repo_owner}/{row.repo_name}")


def offline_read_allowed(row: Integration) -> bool:
    if isinstance(row, GitHubIntegration) and row.auth_kind != "pat":
        return False
    try:
        return offline_git_origin(change_hosts.https_base(base(row)), provider(row))
    except ValueError:
        return False


def matches(row: Integration, host: str, repo: str, number: int, url: str) -> bool:
    try:
        if host != provider(row) or repository(row) != repo:
            return False
        if isinstance(row, GitLabIntegration):
            prefix, suffix = base(row) + "/", f"/-/merge_requests/{number}"
            if not url.startswith(prefix) or not url.endswith(suffix):
                return False
            path = change_hosts.gitlab_repository(url[len(prefix) : -len(suffix)])
            return not path.isdecimal() and (repo.isdecimal() or repo == path)
        root = github_webhook_auth.web_origin(row.api_base_url)
        return url.lower() == f"{root}/{repo}/pull/{number}"
    except ValueError:
        return False
