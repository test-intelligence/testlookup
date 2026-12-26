"""Bounded, read-only GitHub and GitHub Enterprise inputs for PR drafts.

Only use the configured integration host. Never follow URLs in a response, even
for forks. The file list supplies immutable blob IDs for the observed head.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.http_client import create_integration_http_client
from app.services import change_hosts, github_target
from app.services.change_source import (
    UpdatedPull,
    MAX_FILES as _MAX_FILES,
    MAX_PATCH as _MAX_PATCH,
    MAX_CONTENT as _MAX_CONTENT,
    MAX_TOTAL as _MAX_TOTAL,
    LIST_LIMIT as _LIST_LIMIT,
    Change,
    ChangeState,
    ChangedFile,
    ChangeUnavailable,
    FetchedChange,
    excluded_path,
    file_digest,
    github_repository,
    ignored_source_path,
)
from app.services.redaction_service import redact_text
from app.services.url_safety import IntegrationScope, egress_block_reason, offline_git_origin

_MAX_PAGE = 8 * 1024 * 1024
_MAX_TRANSFER = 32 * 1024 * 1024
_PER_PAGE = 100
_BAD_DATA = "GitHub returned incomplete or invalid pull request data."
_NO_ACCESS = "GitHub access denied. Check the repository and integration permissions."
_OFFLINE = "Offline mode blocks access to GitHub."
_UNAVAILABLE = "GitHub could not be reached. Try again later."
_TOO_LARGE = "GitHub response exceeded the download limit."


def _check_online(url: str) -> None:
    if settings.AI_OFFLINE_MODE and not offline_git_origin(url, IntegrationScope.GITHUB):
        raise ChangeUnavailable(_OFFLINE)


async def for_project(
    sessions: async_sessionmaker[AsyncSession],
    project_id: UUID,
    repository: str,
    *,
    excluded_paths: tuple[str, ...] = (),
    excluded_bots: tuple[str, ...] = (),
) -> GitHubChangeSource:
    """Resolve the project on a disposable session. Check runs have a separate gate."""
    target = await change_hosts.resolve(sessions, project_id, "github", repository)
    return GitHubChangeSource(target, excluded_paths=excluded_paths, excluded_bots=excluded_bots)


@dataclass
class _Download:
    client: httpx.AsyncClient
    remaining: int

    async def get(self, url: str, *, blob: bool = False) -> bytes | None:
        _check_online(url)
        headers = {"Accept": "application/vnd.github.raw+json" if blob else "application/vnd.github+json"}
        async with self.client.stream("GET", url, headers=headers) as response:
            status = response.status_code
            retry = response.headers.get("Retry-After", "")
            if status == 429 or (
                status == 403 and (retry or response.headers.get("X-RateLimit-Remaining") == "0")
            ):
                delay = int(retry) if re.fullmatch(r"[0-9]{1,8}", retry) else None
                reset = response.headers.get("X-RateLimit-Reset", "")
                if re.fullmatch(r"[0-9]{1,10}", reset):
                    delay = max(delay or 0, int(reset) - int(time.time()) + 1)
                raise ChangeUnavailable("GitHub rate limit reached. Try again later.", retry_after=delay)
            if status == 404:
                if blob:
                    return None
                raise ChangeUnavailable("Pull request not found or no longer accessible.")
            if status in {401, 403}:
                raise ChangeUnavailable(_NO_ACCESS)
            if status != 200:
                raise ChangeUnavailable(_UNAVAILABLE)
            data = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=16384):
                self.remaining -= len(chunk)
                if self.remaining < 0:
                    raise ChangeUnavailable(_TOO_LARGE)
                data.extend(chunk)
                if blob and len(data) > _MAX_CONTENT:
                    break
                if len(data) > _MAX_PAGE:
                    raise ChangeUnavailable(_TOO_LARGE)
            return bytes(data)

    async def json(self, url: str) -> Any:
        return json.loads(await self.get(url) or b"")


@dataclass(frozen=True, repr=False)
class _Details:
    change: Change
    description: str
    count: int
    head_branch: str


async def _details(download: _Download, url: str, repo: str, number: int, link: str) -> _Details:
    raw = await download.json(url)
    base = raw["base"]
    head = raw["head"]
    if (
        raw["number"] != number
        or github_repository(base["repo"]["full_name"]) != repo
        or raw["state"] not in ("open", "closed")
        or type(raw["changed_files"]) is not int
        or raw["changed_files"] < 0
    ):
        raise ChangeUnavailable(_BAD_DATA)
    head_repo = (head.get("repo") or {}).get("full_name")
    if not isinstance(raw.get("draft"), bool):
        raise ChangeUnavailable(_BAD_DATA)
    state: ChangeState = "open"
    if raw["state"] == "closed":
        # Retirement needs affirmative evidence the PR was not merged.
        if type(raw.get("merged")) is not bool:
            raise ChangeUnavailable(_BAD_DATA)
        state = "merged" if raw["merged"] else "closed"
    elif raw.get("draft"):
        state = "draft"
    kind = (raw.get("user") or {}).get("type")
    change = Change(
        provider="github",
        repository=repo,
        number=number,
        title=redact_text(raw["title"])[:512],
        author_login=(raw.get("user") or {}).get("login"),
        account_type="bot" if kind == "Bot" else "user" if kind == "User" else "unknown",
        url=link,
        state=state,
        closed_at=raw.get("closed_at"),
        base_sha=base["sha"],
        base_branch=base["ref"],
        head_sha=head["sha"],
        # An open pull may report a temporary test merge, never expose that as a merge.
        merge_sha=raw.get("merge_commit_sha") if state == "merged" else None,
        is_fork=not head_repo or github_repository(head_repo) != repo,
    )
    return _Details(
        change, redact_text((raw.get("body") or "")[:16384]),
        raw["changed_files"], redact_text(head.get("ref") or "")[:1024],
    )


@dataclass
class _Files:
    patterns: tuple[str, ...]
    remaining: int
    slots: int

    async def item(self, download: _Download, root: str, raw: dict[str, Any]) -> ChangedFile:
        path = raw["filename"]
        if not path or path.startswith("/") or ".." in path.split("/") or "\x00" in path:
            raise ChangeUnavailable(_BAD_DATA)
        previous = raw.get("previous_filename")
        if excluded_path(path, self.patterns) or (previous and excluded_path(previous, self.patterns)):
            return ChangedFile(path=path, omitted="excluded")
        ignored = ignored_source_path(path) or (ignored_source_path(previous) if previous else None)
        if ignored:
            return ChangedFile(path=path, omitted=ignored)
        patch = raw.get("patch")
        if not patch:
            return ChangedFile(path=path, omitted="unavailable")
        size = len(patch.encode())
        if self.slots <= 0 or size > min(self.remaining, _MAX_PATCH):
            return ChangedFile(path=path, omitted="limit")
        self.slots -= 1
        content = None
        if raw["status"] != "removed":
            sha = raw["sha"]
            if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", sha):
                raise ChangeUnavailable(_BAD_DATA)
            data = await download.get(f"{root}/git/blobs/{sha}", blob=True)
            if data is None:
                return ChangedFile(path=path, omitted="unavailable")
            size += len(data)
            if len(data) > _MAX_CONTENT or size > self.remaining:
                return ChangedFile(path=path, omitted="limit")
            try:
                if b"\x00" in data:
                    return ChangedFile(path=path, omitted="binary")
                content = redact_text(data.decode("utf-8"))
            except UnicodeDecodeError:
                return ChangedFile(path=path, omitted="binary")
        self.remaining -= size
        patch = redact_text(patch)
        digest = file_digest(patch, content)
        return ChangedFile(path=path, digest=digest, patch=patch, content=content)


def _updated(item: dict, repo: str) -> UpdatedPull:
    number = item["number"]
    updated = datetime.fromisoformat(item["updated_at"])
    head = item["head"]["sha"]
    if (
        type(number) is not int
        or not 0 < number < 2**63
        or updated.tzinfo is None
        or item["state"] not in ("open", "closed")
        or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", head)
        or github_repository(item["base"]["repo"]["full_name"]) != repo
    ):
        raise ChangeUnavailable(_BAD_DATA)
    return UpdatedPull(number, updated.astimezone(timezone.utc), head, item["state"])


@dataclass(frozen=True)
class GitHubChangeSource:
    target: github_target.GitHubTarget
    excluded_paths: tuple[str, ...] = ()
    excluded_bots: tuple[str, ...] = ()

    async def _root(self, repository: str) -> tuple[str, str, str]:
        _check_online(self.target.api_base)
        repo = github_repository(repository)
        if repo != github_repository(self.target.repo):
            raise ChangeUnavailable(_NO_ACCESS)
        base = self.target.api_base.rstrip("/")
        parts = urlsplit(base)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.query
            or parts.fragment
            or "\\" in base
        ):
            raise ChangeUnavailable(_NO_ACCESS)
        root = f"{base}/repos/{repo}"
        if await egress_block_reason(root, scope=IntegrationScope.GITHUB, **change_hosts.read_options()):
            raise ChangeUnavailable("The configured GitHub host is blocked by outbound policy.")
        host = "github.com" if parts.hostname == "api.github.com" else parts.netloc
        return repo, root, host

    async def python_tree(self, repository: str, commit: str) -> dict[str, str]:
        """Use only Git objects on the configured host, never an archive redirect."""
        from app.services.pytest_sandbox import MAX_PACKET, validate_python_path

        sha_pattern = r"[a-f0-9]{40}(?:[a-f0-9]{24})?"
        if not re.fullmatch(sha_pattern, commit):
            raise ChangeUnavailable(_BAD_DATA)
        _, root, _ = await self._root(repository)
        try:
            async with create_integration_http_client(
                scope=IntegrationScope.GITHUB, timeout=15.0, **change_hosts.read_options()
            ) as client:
                client.headers["Authorization"] = f"Bearer {self.target.pat}"
                download = _Download(client, _MAX_TRANSFER)
                info = await download.json(f"{root}/git/commits/{commit}")
                tree = info["tree"]["sha"]
                if info["sha"] != commit or not re.fullmatch(sha_pattern, tree):
                    raise ChangeUnavailable(_BAD_DATA)
                body = await download.json(f"{root}/git/trees/{tree}?recursive=1")
                if body["sha"] != tree or body["truncated"] is not False or len(body["tree"]) > 10000:
                    raise ChangeUnavailable(_TOO_LARGE)
                result: dict[str, str] = {}
                seen = set()
                remaining = MAX_PACKET
                for item in body["tree"]:
                    path = item["path"]
                    if path.casefold() in seen:
                        raise ChangeUnavailable(_BAD_DATA)
                    seen.add(path.casefold())
                    if (item["type"], item["mode"]) == ("tree", "040000"):
                        continue
                    if item["type"] != "blob" or item["mode"] not in {"100644", "100755"}:
                        raise ChangeUnavailable(_BAD_DATA)
                    if not path.endswith(".py") or excluded_path(path, self.excluded_paths) or ignored_source_path(path):
                        continue
                    validate_python_path(path)
                    sha = item["sha"]
                    if not re.fullmatch(sha_pattern, sha):
                        raise ChangeUnavailable(_BAD_DATA)
                    if len(result) >= 80 or item["size"] > min(remaining, _MAX_CONTENT):
                        raise ChangeUnavailable(_TOO_LARGE)
                    data = await download.get(f"{root}/git/blobs/{sha}", blob=True)
                    if data is None or len(data) != item["size"]:
                        raise ChangeUnavailable(_BAD_DATA)
                    remaining -= len(data)
                    result[path] = data.decode("utf-8")
                if result:
                    return result
        except httpx.HTTPError:
            raise ChangeUnavailable(_UNAVAILABLE) from None
        except (ValueError, AttributeError, KeyError, TypeError, RecursionError):
            pass
        raise ChangeUnavailable(_BAD_DATA)

    async def updates(
        self, repository: str, page: int, since: datetime | None
    ) -> tuple[list[UpdatedPull], bool]:
        """Initial open PR scan, then all states since the last completed scan.

        GitHub's pulls endpoint has no since filter. Stop at an older timestamp
        only if the page is in the requested order. Never follow Link URLs.
        """
        if type(page) is not int or page < 1:
            raise ChangeUnavailable(_BAD_DATA)
        repo, root, _ = await self._root(repository)
        state = "open" if since is None else "all"
        url = f"{root}/pulls?state={state}&sort=updated&direction=desc&per_page={_PER_PAGE}&page={page}"
        try:
            async with create_integration_http_client(scope=IntegrationScope.GITHUB, timeout=15.0, **change_hosts.read_options()) as client:
                client.headers["Authorization"] = f"Bearer {self.target.pat}"
                raw = await _Download(client, _MAX_PAGE).json(url)
            if not isinstance(raw, list) or len(raw) > _PER_PAGE:
                raise ChangeUnavailable(_BAD_DATA)
            items = [_updated(item, repo) for item in raw]
            if any(a.updated < b.updated for a, b in zip(items, items[1:])):
                raise ChangeUnavailable(_BAD_DATA)
            relevant = [item for item in items if since is None or item.updated >= since]
            return relevant, len(relevant) == _PER_PAGE
        except httpx.HTTPError:
            raise ChangeUnavailable(_UNAVAILABLE) from None
        except KeyError, AttributeError, TypeError, ValueError, RecursionError, OverflowError:
            raise ChangeUnavailable(_BAD_DATA) from None

    async def agent_credit(self, repository: str, head: str) -> bool | None:
        """Inspect only the specified head. Discard commit text immediately."""
        from app.services.pr_authorship import trailer

        if not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", head):
            return None
        _, root, _ = await self._root(repository)
        async with create_integration_http_client(
            scope=IntegrationScope.GITHUB, timeout=5.0, **change_hosts.read_options()
        ) as client:
            client.headers["Authorization"] = f"Bearer {self.target.pat}"
            raw = await _Download(client, 131072).json(f"{root}/git/commits/{head}")
        return trailer(raw, head, "sha")

    async def read(self, repository: str, number: int) -> FetchedChange:
        if type(number) is not int or not 0 < number < 2**63:
            raise ChangeUnavailable(_NO_ACCESS)
        repo, root, host = await self._root(repository)
        url = f"{root}/pulls/{number}"
        link = f"https://{host}/{repo}/pull/{number}"
        try:
            async with create_integration_http_client(scope=IntegrationScope.GITHUB, timeout=15.0, **change_hosts.read_options()) as client:
                client.headers["Authorization"] = f"Bearer {self.target.pat}"
                download = _Download(client, _MAX_TRANSFER)
                for _ in range(3):
                    before = await _details(download, url, repo, number, link)
                    from app.services.change_source import delivery_branch

                    if delivery_branch(before.head_branch):
                        return FetchedChange(change=before.change, head_branch=before.head_branch)
                    if (
                        before.change.state != "open"
                        or (before.change.author_login or "").lower() in self.excluded_bots
                    ):
                        return FetchedChange(change=before.change, description=before.description, head_branch=before.head_branch)
                    files = []
                    budget = _Files(self.excluded_paths, _MAX_TOTAL, _MAX_FILES)
                    for start in range(0, min(before.count, _LIST_LIMIT), _PER_PAGE):
                        page = await download.json(
                            f"{url}/files?per_page={_PER_PAGE}&page={1 + start // _PER_PAGE}"
                        )
                        if not isinstance(page, list) or len(page) > _PER_PAGE:
                            raise ChangeUnavailable(_BAD_DATA)
                        for raw in page:
                            files.append(await budget.item(download, root, raw))
                        if len(page) < _PER_PAGE:
                            break
                    after = await _details(download, url, repo, number, link)
                    if before != after:
                        continue
                    if len(files) != min(before.count, _LIST_LIMIT) or len({f.path for f in files}) != len(
                        files
                    ):
                        raise ChangeUnavailable(_BAD_DATA)
                    return FetchedChange(
                        change=after.change,
                        description=after.description,
                        head_branch=after.head_branch,
                        files=tuple(files),
                        unlisted_files=after.count - len(files),
                    )
        except httpx.HTTPError:
            raise ChangeUnavailable(_UNAVAILABLE) from None
        except KeyError, AttributeError, TypeError, ValueError, RecursionError:
            raise ChangeUnavailable(_BAD_DATA) from None
        raise ChangeUnavailable("The pull request changed repeatedly during the read. Try again later.")
