"""Bounded reads shared by the two Bitbucket protocols. Never follow a provider URL."""

from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from difflib import unified_diff
import json
import re
from typing import Any, AsyncIterator, Literal
from urllib.parse import quote

import httpx

from app.core.config import settings
from app.core.http_client import create_integration_http_client
from app.services import change_hosts
from app.services.change_source import (
    Change,
    ChangedFile,
    ChangeUnavailable,
    FetchedChange,
    UpdatedPull,
    MAX_CONTENT,
    MAX_FILES,
    MAX_PATCH,
    MAX_TOTAL,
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

INVALID = "Bitbucket returned invalid or incomplete pull request data."
DENIED = "Check Bitbucket repository access and permissions."
CLOUD = "https://api.bitbucket.org"
PAGE = 100
Provider = Literal["bitbucket_dc", "bitbucket_cloud"]
SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")


def repository(value: str) -> str:
    if len(value) <= 256 and value.isascii():
        owner, _, slug = value.partition("/")
        if (
            owner
            and slug not in {"", ".", ".."}
            and all(c.isalnum() or c in "_-" for c in owner)
            and all(c.isalnum() or c in "_.-" for c in slug)
        ):
            return value.lower()
    raise ValueError("Expected a project key or workspace and a repository slug.")


def path(value: str) -> str:
    if (
        len(value) > 1024
        or "\\" in value
        or not value.isprintable()
        or any(part in {"", ".", ".."} for part in value.split("/"))
    ):
        raise ChangeUnavailable(INVALID)
    return value


@dataclass(frozen=True)
class Target:
    provider: Provider
    api_base: str
    repo: str
    token: str = field(repr=False)
    comment_author: str | None = None

    def __post_init__(self) -> None:
        if (
            self.provider not in ("bitbucket_dc", "bitbucket_cloud")
            or not self.token.strip()
        ):
            raise ValueError(DENIED)
        if (
            self.repo != repository(self.repo)
            or change_hosts.https_base(self.api_base) != self.api_base
        ):
            raise ValueError(INVALID)
        if self.provider == "bitbucket_cloud" and self.api_base != CLOUD:
            raise ValueError(INVALID)

    @property
    def root(self) -> str:
        if self.provider == "bitbucket_cloud":
            return f"{CLOUD}/2.0/repositories/{self.repo}"
        project, slug = self.repo.split("/")
        return f"{self.api_base}/rest/api/1.0/projects/{project.upper()}/repos/{slug}"

    @property
    def pulls(self) -> str:
        return self.root + (
            "/pullrequests" if self.provider == "bitbucket_cloud" else "/pull-requests"
        )

    def link(self, number: int) -> str:
        if self.provider == "bitbucket_cloud":
            return f"https://bitbucket.org/{self.repo}/pull-requests/{number}"
        return (
            self.root.replace("/rest/api/1.0/projects/", "/projects/")
            + f"/pull-requests/{number}/overview"
        )


@dataclass(frozen=True, repr=False)
class Details:
    change: Change
    branch: str
    description: str
    updated: datetime
    version: int | None = None


@dataclass(frozen=True)
class Paths:
    before: str | None
    after: str | None


@dataclass
class Read:
    client: httpx.AsyncClient
    target: Target
    remaining: int = 32 * 1024 * 1024

    async def get(self, url: str, *, blob: bool = False) -> bytes | None:
        if not url.startswith(self.target.root + "/"):
            raise ChangeUnavailable(DENIED)
        if settings.AI_OFFLINE_MODE and (
            self.target.provider != "bitbucket_dc"
            or not offline_git_origin(url, IntegrationScope.BITBUCKET)
        ):
            raise ChangeUnavailable("Offline mode blocks this Bitbucket repository.")
        async with self.client.stream("GET", url, follow_redirects=False) as response:
            if response.status_code == 429:
                delay = response.headers.get("retry-after", "")
                raise ChangeUnavailable(
                    "Bitbucket rate limit reached. Try again later.",
                    retry_after=int(delay)
                    if re.fullmatch(r"[0-9]{1,8}", delay)
                    else None,
                )
            if blob and response.status_code == 404:
                return None
            if response.status_code in {401, 403, 404}:
                raise ChangeUnavailable(DENIED)
            if response.status_code != 200:
                raise ChangeUnavailable("Bitbucket did not return the requested data.")
            content = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=65536):
                self.remaining -= len(chunk)
                if self.remaining < 0 or len(content) + len(chunk) > 8 * 1024 * 1024:
                    raise ChangeUnavailable(
                        "Bitbucket response exceeded the transfer limit."
                    )
                content.extend(chunk)
                if blob and len(content) > MAX_CONTENT:
                    break
            return bytes(content)

    async def json(self, url: str) -> dict[str, Any]:
        raw = json.loads(await self.get(url) or b"")
        if not isinstance(raw, dict):
            raise ChangeUnavailable(INVALID)
        return raw


@dataclass(frozen=True)
class Source(ABC):
    target: Target
    excluded_paths: tuple[str, ...] = ()
    excluded_bots: tuple[str, ...] = ()

    @asynccontextmanager
    async def session(self, repo: str) -> AsyncIterator[Read]:
        if repo != self.target.repo:
            raise ChangeUnavailable(DENIED)
        try:
            if await egress_block_reason(
                self.target.root,
                scope=IntegrationScope.BITBUCKET,
                **change_hosts.read_options(),
            ):
                raise ChangeUnavailable("Outbound policy blocks this Bitbucket host.")
            async with create_integration_http_client(
                scope=IntegrationScope.BITBUCKET,
                timeout=15.0,
                **change_hosts.read_options(),
            ) as client:
                client.headers["Authorization"] = f"Bearer {self.target.token}"
                yield Read(client, self.target)
        except httpx.HTTPError:
            raise ChangeUnavailable("Unable to reach Bitbucket.") from None
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
            OverflowError,
            OSError,
            RecursionError,
        ):
            raise ChangeUnavailable(INVALID) from None

    @abstractmethod
    def details(self, raw: dict[str, Any]) -> Details: ...

    @abstractmethod
    async def paths(self, io: Read, change: Change) -> tuple[list[Paths], int]: ...

    @abstractmethod
    def raw(self, encoded: str, commit: str) -> str: ...

    @abstractmethod
    async def updates(
        self, repository: str, page: int, since: datetime | None
    ) -> tuple[list[UpdatedPull], bool]: ...

    async def agent_credit(self, repository: str, head: str) -> bool | None:
        from app.services.pr_authorship import trailer

        if not SHA.fullmatch(head):
            return None
        async with self.session(repository) as io:
            cloud = self.target.provider == "bitbucket_cloud"
            endpoint = "commit" if cloud else "commits"
            io.remaining = 131072
            return trailer(
                await io.json(f"{self.target.root}/{endpoint}/{head}"),
                head,
                "hash" if cloud else "id",
            )

    async def read(self, repository: str, number: int) -> FetchedChange:
        if type(number) is not int or not 0 < number < 2**63:
            raise ChangeUnavailable(INVALID)
        url = f"{self.target.pulls}/{number}"
        async with self.session(repository) as io:
            for _ in range(3):
                before = self.details(await io.json(url))
                change = before.change
                if change.number != number:
                    raise ChangeUnavailable(INVALID)
                common = dict(
                    change=change,
                    head_branch=before.branch,
                    description=before.description,
                )
                if (
                    change.state != "open"
                    or (change.author_login or "").lower() in self.excluded_bots
                ):
                    return FetchedChange.model_validate(common)
                pairs, omitted = await self.paths(io, change)
                budget = Budget()
                files = [await budget.item(io, self, change, pair) for pair in pairs]
                if before != self.details(await io.json(url)):
                    continue
                if len({f.path for f in files}) != len(files):
                    raise ChangeUnavailable(INVALID)
                return FetchedChange.model_validate(
                    dict(common, files=tuple(files), unlisted_files=omitted)
                )
        raise ChangeUnavailable(
            "Bitbucket pull request changed during the read. Try again later."
        )


@dataclass
class Budget:
    slots: int = MAX_FILES
    remaining: int = MAX_TOTAL

    async def item(
        self, io: Read, source: Source, change: Change, pair: Paths
    ) -> ChangedFile:
        names = [path(p) for p in (pair.before, pair.after) if p is not None]
        name = names[-1]
        if any(excluded_path(p, source.excluded_paths) for p in names):
            return ChangedFile(path=name, omitted="excluded")
        for candidate in names:
            reason = ignored_source_path(candidate)
            if reason:
                return ChangedFile(path=name, omitted=reason)
        if not self.slots or not self.remaining:
            return ChangedFile(path=name, omitted="limit")
        self.slots -= 1
        texts = []
        for p, commit in (
            (pair.before, change.base_sha),
            (pair.after, change.head_sha),
        ):
            if p is None:
                texts.append("")
                continue
            data = await io.get(source.raw(quote(p, safe="/"), commit), blob=True)
            if data is None:
                return ChangedFile(path=name, omitted="unavailable")
            if len(data) > MAX_CONTENT or data.count(b"\n") > 3000:
                return ChangedFile(path=name, omitted="limit")
            if b"\0" in data:
                return ChangedFile(path=name, omitted="binary")
            try:
                texts.append(redact_text(data.decode()))
            except UnicodeDecodeError:
                return ChangedFile(path=name, omitted="binary")
        # Both blobs are pinned to the commits in the evidence. Do not use
        # provider URLs, paths in a patch header or an unpinned branch tip.
        old, new = texts
        lines = list(unified_diff(old.splitlines(), new.splitlines(), lineterm=""))
        if not lines:
            return ChangedFile(path=name, omitted="unavailable")
        patch = "\n".join(lines[2:]) + "\n"
        size = len(patch.encode()) + len(new.encode())
        if len(patch.encode()) > MAX_PATCH or size > self.remaining:
            return ChangedFile(path=name, omitted="limit")
        self.remaining -= size
        content = new if pair.after else None
        return ChangedFile(
            path=name, patch=patch, content=content, digest=file_digest(patch, content)
        )
