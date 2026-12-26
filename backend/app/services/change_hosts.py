"""Select one project's change reader by explicit provider and repository.

Multiple integrations can coexist. A missing or disabled integration must never
fall back to a different provider, a deployment token or a build-supplied URL.
"""

import re
from dataclasses import dataclass, field
from typing import Literal, TypedDict, overload
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.services import feature_flags, github_target, gitlab_integration_service
from app.services.change_source import ChangeUnavailable, github_repository
from app.services.url_safety import offline_git_origins

Sessions = async_sessionmaker[AsyncSession]


@dataclass(frozen=True)
class GitLabTarget:
    base_url: str
    project_path: str
    pat: str = field(repr=False)

    @property
    def api_base(self) -> str:
        return self.base_url


def gitlab_repository(value: str) -> str:
    """GitLab project ID or a complete namespace, including any subgroups."""
    if re.fullmatch(r"[1-9][0-9]{0,18}", value):
        return value
    if len(value) > 512 or not re.fullmatch(
        r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+", value
    ):
        raise ValueError("Expected a GitLab namespace/project or numeric project ID.")
    if any(part in {".", ".."} for part in value.split("/")):
        raise ValueError("Invalid GitLab namespace.")
    return value


def https_base(value: str) -> str:
    """Reject user info and ambiguous bases before attaching a credential."""
    url = urlsplit(value)
    if (
        url.scheme != "https"
        or not url.hostname
        or any(c.isspace() for c in value)
        or "%" in url.netloc
        or url.netloc.endswith(":")
        or url.username is not None
        or url.port == 0
        or "?" in value
        or "#" in value
        or "\\" in value
        or not value.isprintable()
        or not re.fullmatch(r"(?:/[a-zA-Z0-9_.-]+)*/?", url.path)
        or any(p in {".", ".."} for p in url.path.split("/"))
    ):
        raise ValueError("Invalid Git host API base.")
    return value.rstrip("/")


async def _private_target(
    sessions: Sessions, project_id: UUID, provider: str, repository: str
) -> github_target.GitHubTarget | GitLabTarget:
    """Only PAT reads. An App exchange would require a separate outbound POST."""
    from app.models.postgres import BitbucketIntegration
    from app.services import draft_hosts, github_auth, secret_service

    denied = "Offline mode blocks this Git host or credential."
    if provider not in {"github", "gitlab"} or not offline_git_origins(provider):
        raise ChangeUnavailable(denied)
    async with sessions() as db:
        row = await draft_hosts.get(db, project_id, provider)
        if (
            not row
            or not row.enabled
            or isinstance(row, BitbucketIntegration)
            or not row.has_pat
            or row.project_id != project_id
            or not draft_hosts.offline_read_allowed(row)
            or draft_hosts.repository(row) != repository
        ):
            raise ChangeUnavailable(denied)
        base = https_base(draft_hosts.base(row))
        if provider == "github":
            token = await secret_service.read_secret(
                db, github_auth.PAT_SCOPE, github_auth.pat_key(project_id)
            )
            if token:
                return github_target.GitHubTarget(base, repository, token)
        elif await feature_flags.is_enabled(
            "gitlab", db=db, project_id=project_id, fresh=True
        ):
            token = await secret_service.read_secret(
                db,
                gitlab_integration_service.SECRET_SCOPE,
                gitlab_integration_service._secret_key(project_id),
            )
            if token:
                return GitLabTarget(base, repository, token)
    raise ChangeUnavailable(denied)


class ReadOptions(TypedDict, total=False):
    private_git_read: bool


def read_options() -> ReadOptions:
    return {"private_git_read": True} if settings.AI_OFFLINE_MODE else {}


@overload
async def resolve(
    sessions: Sessions,
    project_id: UUID,
    provider: Literal["github"],
    repository: str,
) -> github_target.GitHubTarget: ...


@overload
async def resolve(
    sessions: Sessions,
    project_id: UUID,
    provider: Literal["gitlab"],
    repository: str,
) -> GitLabTarget: ...


async def resolve(
    sessions: Sessions,
    project_id: UUID,
    provider: str,
    repository: str,
) -> github_target.GitHubTarget | GitLabTarget:
    """Leave the credential session before the caller makes any HTTP request."""
    if settings.AI_OFFLINE_MODE:
        try:
            return await _private_target(sessions, project_id, provider, repository)
        except ValueError:
            raise ChangeUnavailable("Offline mode blocks this Git host.") from None
    if provider == "github":
        async with sessions() as db:
            result = await github_target.resolve_github_target(
                db,
                project_id,
                ci_repo=github_repository(repository),
                check_gate=False,
                release_before_http=True,
            )
        if result.target is None:
            raise ChangeUnavailable(
                {
                    "no_integration": "Connect this project to GitHub first.",
                    "integration_disabled": "This project's GitHub integration is disabled.",
                    "repo_mismatch": "The repository does not match this project's GitHub integration.",
                }.get(
                    result.reason or "",
                    "GitHub access denied. Check the repository and integration permissions.",
                )
            )
        return result.target

    if provider == "gitlab":
        try:
            repo = gitlab_repository(repository)
            async with sessions() as db:
                if not await feature_flags.is_enabled(
                    "gitlab", db=db, project_id=project_id, fresh=True
                ):
                    raise ChangeUnavailable(
                        "GitLab access is disabled for this project."
                    )
                lab = await gitlab_integration_service.load_gitlab_target(
                    db, project_id
                )
            if (
                lab.reason
                or lab.project_id != str(project_id)
                or lab.project_path != repo
                or not lab.base_url
                or not lab.pat
            ):
                raise ChangeUnavailable(
                    "Check the GitLab project path, integration and read permissions."
                )
            return GitLabTarget(https_base(lab.base_url), repo, lab.pat)
        except ValueError:
            raise ChangeUnavailable(
                "Check the GitLab integration address and project path."
            ) from None
    raise ChangeUnavailable("This provider cannot be used for repository access.")
