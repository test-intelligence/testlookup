"""Build-reported change manifests. Never fetch a host URL or enqueue model work."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import ChangeRequestSettings, ChangeSnapshot
from app.services import change_snapshots
from app.services.change_source import (
    Change,
    ChangedFile,
    Commit,
    FetchedChange,
    OmittedReason,
    MAX_CONTENT,
    MAX_FILES,
    MAX_PATCH,
    MAX_TOTAL,
    LIST_LIMIT,
    excluded_path,
    ignored_source_path,
)
from app.services.redaction_service import redact_credential_shapes, redact_text


class BuildFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: str = Field(min_length=1, max_length=1024)
    patch: str | None = Field(default=None, repr=False)
    content: str | None = Field(default=None, repr=False)
    omitted: OmittedReason | None = None

    @field_validator("path")
    @classmethod
    def repo_path(cls, value: str) -> str:
        if (
            not value.isprintable()
            or "\\" in value
            or any(part in {"", ".", "..", ".git"} for part in value.split("/"))
        ):
            raise ValueError("Invalid path")
        return value


class BuildReport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    repository: str = Field(
        min_length=1, max_length=300, pattern=r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)+$"
    )
    number: int = Field(gt=0, lt=2**63)
    base_sha: Commit
    head_sha: Commit
    base_branch: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=512)
    files: list[BuildFile] = Field(max_length=LIST_LIMIT)
    unlisted_files: int = Field(default=0, ge=0, le=2**31 - 1)

    def prepare(self, patterns: tuple[str, ...]) -> FetchedChange:
        if (
            not self.base_branch.isprintable()
            or not self.title.isprintable()
            or any(part in {".", ".."} for part in self.repository.split("/"))
            or redact_credential_shapes(self.repository) != self.repository
            or len(self.base_sha) != len(self.head_sha)
            or len({item.path for item in self.files}) != len(self.files)
        ):
            raise ValueError("Invalid report")
        # A build has no authority over any host's namespace, review URL,
        # identity, closure or comment. Use conservative fork handling.
        change = Change(
            provider="ci",
            repository=self.repository,
            number=self.number,
            title=self.title,
            head_sha=self.head_sha,
            base_sha=self.base_sha,
            base_branch=self.base_branch,
            state="open",
            is_fork=True,
            url="",
        )
        items: list[ChangedFile] = []
        slots, remaining = MAX_FILES, MAX_TOTAL
        for file in self.files:
            reason: OmittedReason | None = (
                "excluded"
                if excluded_path(file.path, patterns)
                else ignored_source_path(file.path) or file.omitted
            )
            if not reason and file.patch:
                patch_size = len(file.patch.encode())
                body = file.content or ""
                size = len(body.encode())
                if "\0" in file.patch or "\0" in body:
                    reason = "binary"
                elif (
                    not slots
                    or patch_size > MAX_PATCH
                    or size > MAX_CONTENT
                    or patch_size + size > remaining
                ):
                    reason = "limit"
                else:
                    slots -= 1
                    remaining -= patch_size + size
                    items.append(
                        ChangedFile(
                            path=file.path,
                            patch=redact_text(file.patch),
                            content=redact_text(body)
                            if file.content is not None
                            else None,
                        )
                    )
                    continue
            items.append(ChangedFile(path=file.path, omitted=reason or "unavailable"))
        return FetchedChange(
            change=change, files=tuple(items), unlisted_files=self.unlisted_files
        )


async def report(db: AsyncSession, project: UUID, data: BuildReport) -> ChangeSnapshot:
    patterns = await db.scalar(
        select(ChangeRequestSettings.excluded_paths).filter_by(project_id=project)
    )
    material = data.prepare(tuple(patterns or ()))
    snapshot = await change_snapshots.observe(db, project, material.change)
    # A retried build may not replace a newer head or silently change a
    # manifest. Rolling back the upload also undoes the observation.
    if snapshot.attempt > 1:
        raise change_snapshots.StaleSnapshot
    if snapshot.state == "ready":
        await change_snapshots.check_context(
            db, project, snapshot.id, snapshot.revision, material
        )
        return snapshot
    await change_snapshots.advance(
        db, project, snapshot.id, snapshot.revision, "fetching"
    )
    return await change_snapshots.advance(
        db,
        project,
        snapshot.id,
        snapshot.revision,
        "ready",
        fetched=material,
    )
