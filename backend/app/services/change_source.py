"""Provider boundary. A fetch runs after releasing the settings transaction."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from fnmatch import fnmatchcase
from typing import Annotated, Literal, Protocol
from urllib.parse import urlsplit

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

MAX_FILES = 40
MAX_PATCH = 64 * 1024
MAX_CONTENT = 128 * 1024
MAX_TOTAL = 1024 * 1024
LIST_LIMIT = 3000

Commit = Annotated[str, StringConstraints(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")]
ChangeState = Literal["open", "draft", "closed", "merged"]
OmittedReason = Literal["excluded", "binary", "limit", "unavailable", "generated", "lockfile"]


def excluded_path(path: str, patterns: tuple[str, ...]) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    return (
        name.startswith(".env")
        or name.endswith((".pem", ".key", ".p12", ".pfx"))
        or name in {"id_rsa", "id_ed25519", ".npmrc", ".netrc"}
        or any(fnmatchcase(path, pattern) for pattern in patterns)
    )


def ignored_source_path(path: str) -> OmittedReason | None:
    """Skip known dependency locks and generated output before reading blobs."""
    parts = path.casefold().split("/")
    name = parts[-1]
    if name.endswith((".lock", ".lockb", ".lock.json")) or name in {
        "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "go.sum",
        "requirements-lock.txt", "requirements-ragas-lock.txt", "gradle.lockfile",
    }:
        return "lockfile"
    if (
        set(parts[:-1]).intersection({"node_modules", "dist", "generated", "__generated__", "vendor"})
        or name.endswith((".map", ".min.js", ".min.css", ".g.dart", ".pb.go", "_pb2.py"))
        or ".generated." in name
    ):
        return "generated"
    return None


def github_repository(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", value) or value.split("/")[1] in {".", ".."}:
        raise ValueError("Expected a GitHub owner/repository")
    return value.lower()


class Change(BaseModel):
    """Current host state or a build report isolated under the ci provider."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: Literal["github", "gitlab", "bitbucket_dc", "bitbucket_cloud", "ci"]
    repository: str = Field(min_length=1, max_length=512)
    number: int = Field(gt=0, lt=2**63, strict=True)
    head_sha: Commit
    merge_sha: Commit | None = None
    base_sha: Commit
    base_branch: str = Field(min_length=1, max_length=255)
    title: str = Field(max_length=512)
    author_login: str | None = Field(default=None, max_length=255)
    account_type: Literal["bot", "user", "unknown"] = Field(default="unknown", exclude=True)
    url: str = Field(max_length=2048)
    is_fork: bool
    state: ChangeState
    closed_at: AwareDatetime | None = None

    @field_validator("title", "author_login", "base_branch", "repository")
    @classmethod
    def storable_text(cls, value: str | None) -> str | None:
        if value is not None and "\x00" in value:
            raise ValueError("Invalid change metadata")
        return value

    @field_validator("repository")
    @classmethod
    def canonical_repository(cls, value: str, info: ValidationInfo) -> str:
        return github_repository(value) if info.data.get("provider") == "github" else value

    @field_validator("url")
    @classmethod
    def public_link(cls, value: str, info: ValidationInfo) -> str:
        if info.data.get("provider") == "ci":
            if value:
                raise ValueError("A build cannot supply a trusted link")
            return ""
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.query
            or parsed.fragment
            or "\\" in value
            or not value.isprintable()
        ):
            raise ValueError("Expected a credential-free HTTPS link")
        return value

    @model_validator(mode="after")
    def consistent_closure(self):
        if self.merge_sha and self.state != "merged":
            raise ValueError("Only a merged request can record a merge commit")
        if (self.state in {"closed", "merged"}) != (self.closed_at is not None):
            raise ValueError("Closed and merged requests require a closure time")
        return self


def file_digest(patch: str, content: str | None) -> str:
    return hashlib.sha256(json.dumps([patch, content], ensure_ascii=False).encode()).hexdigest()


class ChangedFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    path: str = Field(min_length=1, max_length=1024)
    digest: Commit | None = None
    omitted: OmittedReason | None = None
    patch: str | None = Field(default=None, exclude=True, repr=False)
    content: str | None = Field(default=None, exclude=True, repr=False)


DELIVERY_PREFIX = "testlookup/pytest-"


def delivery_branch(branch: str) -> bool:
    return bool(re.fullmatch(DELIVERY_PREFIX + r"[a-f0-9]{32}", branch))


class FetchedChange(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    change: Change
    description: str = Field(default="", exclude=True, repr=False)
    head_branch: str = Field(default="", max_length=1024, exclude=True, repr=False)
    agent_trailer: bool | None = Field(default=None, exclude=True)
    files: tuple[ChangedFile, ...] = Field(default=(), max_length=LIST_LIMIT)
    unlisted_files: int = Field(default=0, ge=0)


@dataclass(frozen=True)
class UpdatedPull:
    number: int
    updated: datetime
    head: str
    state: str


class ChangeUnavailable(Exception):
    """Only safe, user-facing reasons may cross the provider boundary."""

    def __init__(self, reason: str, *, retry_after: int | None = None):
        super().__init__(reason)
        self.retry_after = retry_after


class ChangeSource(Protocol):
    async def read(self, repository: str, number: int) -> FetchedChange:
        """Return one consistent head and base, or fail without a partial result."""
        ...


class PythonChangeSource(ChangeSource, Protocol):
    @property
    def excluded_paths(self) -> tuple[str, ...]: ...

    async def python_tree(self, repository: str, commit: str) -> dict[str, str]:
        """Bounded Python sources only from the configured host at an exact commit."""
        ...
