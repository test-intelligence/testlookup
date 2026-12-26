"""Read one GitLab merge request through the configured project, without following host links."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote, urlencode
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.http_client import create_integration_http_client
from app.services import change_hosts
from app.services.change_source import (
    LIST_LIMIT,
    MAX_CONTENT,
    MAX_FILES,
    MAX_PATCH,
    MAX_TOTAL,
    Change,
    ChangedFile,
    ChangeState,
    ChangeUnavailable,
    FetchedChange,
    UpdatedPull,
    excluded_path,
    file_digest,
    ignored_source_path,
)
from app.services.redaction_service import redact_text
from app.services.url_safety import (
    IntegrationScope,
    egress_block_reason,
    offline_git_origin,
)

_INVALID = "GitLab returned invalid or incomplete merge request data."
_DENIED = "Check GitLab project access and read permissions."
_PAGE = 100
_PAGE_BYTES = 8 * 1024 * 1024


async def for_project(
    sessions: async_sessionmaker[AsyncSession],
    project_id: UUID,
    repository: str,
    *,
    excluded_paths: tuple[str, ...] = (),
    excluded_bots: tuple[str, ...] = (),
) -> GitLabChangeSource:
    target = await change_hosts.resolve(sessions, project_id, "gitlab", repository)
    return GitLabChangeSource(target, excluded_paths, excluded_bots)


@dataclass
class _Download:
    client: httpx.AsyncClient
    remaining: int = 32 * 1024 * 1024

    async def get(self, url: str, *, blob: bool = False) -> bytes | None:
        if settings.AI_OFFLINE_MODE and not offline_git_origin(
            url, IntegrationScope.GITLAB
        ):
            raise ChangeUnavailable("Offline mode blocks GitLab.")
        async with self.client.stream("GET", url) as response:
            if response.status_code == 429:
                retry = response.headers.get("Retry-After", "")
                delay = int(retry) if re.fullmatch(r"[0-9]{1,8}", retry) else None
                raise ChangeUnavailable(
                    "GitLab rate limit reached. Try again later.", retry_after=delay
                )
            if blob and response.status_code == 404:
                return None
            if response.status_code in {401, 403, 404}:
                raise ChangeUnavailable(_DENIED)
            if response.status_code != 200:
                raise ChangeUnavailable("GitLab did not return the requested change.")
            body = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=65536):
                self.remaining -= len(chunk)
                if self.remaining < 0 or len(body) + len(chunk) > _PAGE_BYTES:
                    raise ChangeUnavailable(
                        "GitLab response exceeded the download limit."
                    )
                body.extend(chunk)
                if blob and len(body) > MAX_CONTENT:
                    break
            return bytes(body)

    async def json(self, url: str):
        return json.loads(await self.get(url) or b"")


@dataclass(frozen=True, repr=False)
class _Details:
    change: Change
    description: str
    branch: str
    count: int | None


async def _details(
    download: _Download, url: str, project: str, number: int, base: str
) -> _Details:
    data = await download.json(url)
    refs = data["diff_refs"]
    target = data["target_project_id"]
    if (
        type(target) is not int
        or target < 1
        or type(data["iid"]) is not int
        or data["iid"] != number
        or type(data["project_id"]) is not int
        or data["project_id"] != target
        or data["sha"] != refs["head_sha"]
        or (project.isdecimal() and int(project) != target)
    ):
        raise ChangeUnavailable(_INVALID)
    # Never accept an arbitrary web_url as the review destination. For numeric
    # project settings, derive a validated path only under the configured base.
    raw_url = data["web_url"]
    suffix = f"/-/merge_requests/{number}"
    if not raw_url.startswith(base + "/") or not raw_url.endswith(suffix):
        raise ChangeUnavailable(_INVALID)
    path = change_hosts.gitlab_repository(raw_url[len(base) + 1 : -len(suffix)])
    if path.isdecimal() or (not project.isdecimal() and path != project):
        raise ChangeUnavailable(_INVALID)
    state: ChangeState
    closed_at = None
    if data["state"] == "merged":
        state = "merged"
        closed_at = data["merged_at"]
    elif data["state"] == "closed" and not data.get("merged_at"):
        state = "closed"
        closed_at = data["closed_at"]
    elif data["state"] == "opened" and type(data.get("draft")) is bool:
        state = "draft" if data["draft"] else "open"
    else:
        raise ChangeUnavailable(_INVALID)
    source = data.get("source_project_id")
    bot = (data.get("author") or {}).get("bot")
    change = Change(
        provider="gitlab",
        repository=project,
        number=number,
        head_sha=refs["head_sha"],
        base_sha=refs["base_sha"],
        base_branch=data["target_branch"],
        merge_sha=data.get("merge_commit_sha") if state == "merged" else None,
        title=redact_text(data["title"])[:512],
        author_login=(data.get("author") or {}).get("username"),
        account_type="bot" if bot is True else "user" if bot is False else "unknown",
        url=f"{base}/{path}{suffix}",
        state=state,
        closed_at=closed_at,
        is_fork=type(source) is not int or source != target,
    )
    count = str(data.get("changes_count", ""))
    return _Details(
        change,
        redact_text((data.get("description") or "")[:16384]),
        redact_text((data.get("source_branch") or "")[:1024]),
        int(count) if re.fullmatch(r"[0-9]{1,9}", count) else None,
    )


@dataclass
class _Files:
    patterns: tuple[str, ...]
    slots: int = MAX_FILES
    remaining: int = MAX_TOTAL

    async def item(
        self, download: _Download, project_url: str, head: str, data: dict
    ) -> ChangedFile:
        path, old = data["new_path"], data["old_path"]
        for value in (path, old):
            if (
                not value.isprintable()
                or "\\" in value
                or any(piece in {"", ".", ".."} for piece in value.split("/"))
            ):
                raise ChangeUnavailable(_INVALID)
        if excluded_path(path, self.patterns) or excluded_path(old, self.patterns):
            return ChangedFile(path=path, omitted="excluded")
        ignored = ignored_source_path(path) or ignored_source_path(old)
        if ignored:
            return ChangedFile(path=path, omitted=ignored)
        patch = data.get("diff")
        if data.get("too_large") or data.get("collapsed"):
            return ChangedFile(path=path, omitted="limit")
        if (
            not patch
            or not patch.startswith("@@ ")
            or type(data["deleted_file"]) is not bool
        ):
            return ChangedFile(path=path, omitted="unavailable")
        size = len(patch.encode())
        if not self.slots or size > min(MAX_PATCH, self.remaining):
            return ChangedFile(path=path, omitted="limit")
        self.slots -= 1
        content = None
        if not data["deleted_file"]:
            blob = await download.get(
                f"{project_url}/repository/files/{quote(path, safe='')}/raw?ref={head}",
                blob=True,
            )
            if blob is None:
                return ChangedFile(path=path, omitted="unavailable")
            size += len(blob)
            if len(blob) > MAX_CONTENT or size > self.remaining:
                return ChangedFile(path=path, omitted="limit")
            if b"\0" in blob:
                return ChangedFile(path=path, omitted="binary")
            try:
                content = redact_text(blob.decode())
            except UnicodeDecodeError:
                return ChangedFile(path=path, omitted="binary")
        self.remaining -= size
        patch = redact_text(patch)
        return ChangedFile(
            path=path, patch=patch, content=content, digest=file_digest(patch, content)
        )


@dataclass(frozen=True)
class GitLabChangeSource:
    target: change_hosts.GitLabTarget
    excluded_paths: tuple[str, ...] = ()
    excluded_bots: tuple[str, ...] = ()

    async def _root(self, repository: str) -> str:
        if settings.AI_OFFLINE_MODE and not offline_git_origin(
            self.target.base_url, IntegrationScope.GITLAB
        ):
            raise ChangeUnavailable("Offline mode blocks GitLab.")
        if repository != self.target.project_path:
            raise ChangeUnavailable(_DENIED)
        project = change_hosts.gitlab_repository(repository)
        base = change_hosts.https_base(self.target.base_url)
        root = f"{base}/api/v4/projects/{quote(project, safe='')}"
        if await egress_block_reason(
            root, scope=IntegrationScope.GITLAB, **change_hosts.read_options()
        ):
            raise ChangeUnavailable(
                "The configured GitLab host is blocked by outbound policy."
            )
        return root

    async def python_tree(self, repository: str, commit: str) -> dict[str, str]:
        from app.services.pytest_sandbox import read_archive

        if not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", commit):
            raise ChangeUnavailable(_INVALID)
        root = await self._root(repository)
        try:
            async with create_integration_http_client(
                scope=IntegrationScope.GITLAB, timeout=15.0, **change_hosts.read_options()
            ) as client:
                client.headers["PRIVATE-TOKEN"] = self.target.pat
                raw = await _Download(client).get(
                    f"{root}/repository/archive.tar.gz?sha={commit}&include_lfs_blobs=false"
                )
            return read_archive(raw or b"", self.excluded_paths)
        except httpx.HTTPError:
            raise ChangeUnavailable("Unable to reach GitLab.") from None
        except ValueError:
            raise ChangeUnavailable(_INVALID) from None

    async def updates(
        self, repository: str, page: int, since: datetime | None
    ) -> tuple[list[UpdatedPull], bool]:
        """Read open MRs on first sync, then all changed states. Never follow Link headers."""
        if type(page) is not int or page < 1:
            raise ChangeUnavailable(_INVALID)
        try:
            root = await self._root(repository)
            query = dict(
                scope="all",
                state="opened" if since is None else "all",
                order_by="updated_at",
                sort="desc",
                per_page=str(_PAGE),
                page=str(page),
            )
            if since:
                query["updated_after"] = since.isoformat()
            async with create_integration_http_client(
                scope=IntegrationScope.GITLAB,
                timeout=15.0,
                **change_hosts.read_options(),
            ) as client:
                client.headers["PRIVATE-TOKEN"] = self.target.pat
                rows = await _Download(client).json(
                    f"{root}/merge_requests?{urlencode(query)}"
                )
            if not isinstance(rows, list) or len(rows) > _PAGE:
                raise ChangeUnavailable(_INVALID)
            updates = []
            for row in rows:
                iid, head, state = row["iid"], row["sha"], row["state"]
                stamp = datetime.fromisoformat(row["updated_at"])
                if (
                    type(iid) is not int
                    or not 0 < iid < 2**63
                    or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", head)
                    or state not in ("opened", "closed", "merged")
                    or stamp.tzinfo is None
                    or (
                        repository.isdecimal()
                        and int(repository) != row["target_project_id"]
                    )
                ):
                    raise ChangeUnavailable(_INVALID)
                if since is None or stamp >= since:
                    updates.append(
                        UpdatedPull(iid, stamp.astimezone(timezone.utc), head, state)
                    )
            return updates, len(rows) == _PAGE
        except httpx.HTTPError:
            raise ChangeUnavailable("Unable to reach GitLab.") from None
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            RecursionError,
            OverflowError,
        ):
            raise ChangeUnavailable(_INVALID) from None

    async def agent_credit(self, repository: str, head: str) -> bool | None:
        """Inspect only the specified head. Discard commit text immediately."""
        from app.services.pr_authorship import trailer

        if not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", head):
            return None
        root = await self._root(repository)
        async with create_integration_http_client(
            scope=IntegrationScope.GITLAB, timeout=5.0, **change_hosts.read_options()
        ) as client:
            client.headers["PRIVATE-TOKEN"] = self.target.pat
            raw = await _Download(client, 131072).json(f"{root}/repository/commits/{head}")
        return trailer(raw, head, "id")

    async def read(self, repository: str, number: int) -> FetchedChange:
        if (
            repository != self.target.project_path
            or type(number) is not int
            or number < 1
        ):
            raise ChangeUnavailable(_DENIED)
        try:
            project = repository
            root = await self._root(repository)
            base = change_hosts.https_base(self.target.base_url)
            url = f"{root}/merge_requests/{number}"
            async with create_integration_http_client(
                scope=IntegrationScope.GITLAB,
                timeout=15.0,
                **change_hosts.read_options(),
            ) as client:
                client.headers["PRIVATE-TOKEN"] = self.target.pat
                download = _Download(client)
                for _ in range(2):
                    before = await _details(download, url, project, number, base)
                    change = before.change
                    if (
                        change.state != "open"
                        or (change.author_login or "").lower() in self.excluded_bots
                    ):
                        return FetchedChange(
                            change=change,
                            description=before.description,
                            head_branch=before.branch,
                        )
                    if before.count is None:
                        # A capped ("1000+") or unprepared diff has no trustworthy
                        # omission count. Avoid downloading unreviewable source.
                        raise ChangeUnavailable(
                            "GitLab could not confirm the full file count."
                        )
                    budget = _Files(self.excluded_paths)
                    files = []
                    for page in range(1, LIST_LIMIT // _PAGE + 1):
                        rows = await download.json(
                            f"{url}/diffs?per_page={_PAGE}&page={page}"
                        )
                        if not isinstance(rows, list) or len(rows) > _PAGE:
                            raise ChangeUnavailable(_INVALID)
                        for row in rows:
                            files.append(
                                await budget.item(download, root, change.head_sha, row)
                            )
                        if len(rows) < _PAGE:
                            break
                    after = await _details(download, url, project, number, base)
                    if before != after:
                        continue
                    if len({f.path for f in files}) != len(files):
                        raise ChangeUnavailable(_INVALID)
                    if before.count < len(files) or (before.count and not files):
                        raise ChangeUnavailable(
                            "GitLab could not confirm the full file count."
                        )
                    return FetchedChange(
                        change=after.change,
                        description=after.description,
                        head_branch=after.branch,
                        files=tuple(files),
                        unlisted_files=before.count - len(files),
                    )
        except httpx.HTTPError:
            raise ChangeUnavailable("Unable to reach GitLab.") from None
        except ValueError, KeyError, TypeError, AttributeError, RecursionError:
            raise ChangeUnavailable(_INVALID) from None
        raise ChangeUnavailable(
            "The merge request changed repeatedly during the read. Try again later."
        )
