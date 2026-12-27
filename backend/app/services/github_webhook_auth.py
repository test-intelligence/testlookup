"""GitHub webhook authenticity and target checks shared by setup and intake."""

from __future__ import annotations

import hashlib
import hmac
import json
from urllib.parse import urlsplit

from app.core.config import _is_placeholder_secret, settings
from app.models.postgres import GitHubIntegration
from app.services.change_source import github_repository
from app.services.url_safety import same_api_base


def binding(row: GitHubIntegration) -> str:
    """Bind consent and any project key to this integration, repository and auth method."""
    values = [
        str(row.id),
        row.api_base_url.rstrip("/"),
        row.repo_owner.lower(),
        row.repo_name.lower(),
        row.auth_kind,
        row.installation_id if row.auth_kind == "app" else None,
    ]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def usable(secret: str | None) -> bool:
    return bool(
        secret
        and not _is_placeholder_secret(secret)
        and secret.strip().lower()
        not in {
            "secret",
            "changeme",
            "change-me",
            "placeholder",
            "your-secret",
            "webhook-secret",
        }
    )


def signature(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.digest(secret.encode(), body, "sha256").hex()


def authentic(secret: str | None, body: bytes, supplied: str | None) -> bool:
    if not secret or not usable(secret) or not supplied or len(supplied) != 71:
        return False
    return hmac.compare_digest(signature(secret, body).encode("ascii"), supplied.encode("utf-8"))


def web_origin(api_base: str) -> str:
    parts = urlsplit(api_base)
    if parts.scheme != "https" or not parts.hostname or parts.username is not None:
        raise ValueError("Invalid GitHub API base")
    host = "github.com" if parts.netloc.lower() == "api.github.com" else parts.netloc.lower()
    return f"https://{host}"


def matches(row: GitHubIntegration, event: dict, *, app: bool) -> bool:
    if not row.enabled or row.auth_kind != ("app" if app else "pat"):
        return False
    if app:
        installation = event.get("installation")
        if (
            not isinstance(installation, dict)
            or type(installation.get("id")) is not int
            or not row.installation_id
            or row.installation_id != installation["id"]
            or not same_api_base(row.api_base_url, settings.GITHUB_APP_API_BASE_URL)
        ):
            return False
    repo = event.get("repository")
    if not isinstance(repo, dict):
        return False
    name = repo.get("full_name")
    link = repo.get("html_url")
    if not isinstance(name, str) or not isinstance(link, str):
        return False
    try:
        expected = github_repository(f"{row.repo_owner}/{row.repo_name}")
        return (
            github_repository(name) == expected
            and link.lower().rstrip("/") == f"{web_origin(row.api_base_url)}/{expected}"
        )
    except ValueError:
        return False


def check_ping(row: GitHubIntegration, secret: str | None) -> bool:
    """Exercise the same body verification and target checks without making a network call."""
    if not secret:
        return False
    name = f"{row.repo_owner}/{row.repo_name}"
    try:
        repo = {"full_name": name, "html_url": f"{web_origin(row.api_base_url)}/{name}"}
    except ValueError:
        return False
    event: dict = {"repository": repo, "zen": "TestLookup configuration check"}
    if row.auth_kind == "app":
        event["installation"] = {"id": row.installation_id}
    body = json.dumps(event).encode()
    return authentic(secret, body, signature(secret, body)) and matches(
        row, json.loads(body), app=row.auth_kind == "app"
    )
