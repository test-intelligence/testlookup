"""Generated test proposals. The author and reviewer cannot issue passing results."""

from __future__ import annotations

import hashlib
import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.core.deps import api_key_grant
from app.core.test_library_vocab import RETIRED_STATES
from app.models.postgres import (
    ChangeRequest,
    ChangeSnapshot,
    GeneratedTestFile as File,
    GenerationBatch,
    ManagedTestCase as Case,
    User,
)
from app.models.schemas import ManagedTestCaseUpdate
from app.services import (
    case_automation_identity,
    pr_draft_decisions,
    pytest_bug_reports as bugs,
)
from app.services.activity.service import ActorRef, record
from app.services.change_request_settings import human_sponsor
from app.services.ingestion import make_test_fingerprint
from app.services.redaction_service import redact_credential_shapes, redact_text
from app.services.test_management_service import update_managed_test_case

MAX_FILES = 8
Result = Literal["not_checked", "passed", "failed"]
Fault = Annotated[str, Field(pattern=r"^M[0-9]{1,6}$")]
STALE = "The case, file or source revision changed. Reload before reviewing."
NOT_READY = "All four checks must pass for this revision."


class CheckResults(BaseModel):
    """Only bounded outcomes and opaque fault IDs, never tool output."""

    model_config = ConfigDict(extra="forbid", strict=True)
    bug: bugs.Report | None = None
    discovery: Result = "not_checked"
    stability: Result = "not_checked"
    mutation: Result = "not_checked"
    added_value: Result = "not_checked"
    caught: list[Fault] = Field(default_factory=list, max_length=200)
    missed: list[Fault] = Field(default_factory=list, max_length=200)
    additional: list[Fault] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def coherent(self) -> CheckResults:
        if (
            (
                self.bug
                and (
                    self.discovery != "passed"
                    or self.stability != "failed"
                    or self.mutation != "not_checked"
                    or self.added_value != "not_checked"
                    or self.caught
                    or self.missed
                    or self.additional
                )
            )
            or set(self.caught).intersection(self.missed)
            or not set(self.additional).issubset(self.caught)
            or (self.mutation == "passed" and not self.caught)
            or (self.added_value == "passed" and not self.additional)
        ):
            raise ValueError("Conflicting mutation results.")
        return self

    def passed(self) -> bool:
        return all(
            result == "passed"
            for result in (
                self.discovery,
                self.stability,
                self.mutation,
                self.added_value,
            )
        )


class FileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    case_id: UUID
    path: str
    content: str = Field(repr=False)
    language: str
    framework: str
    revision: int
    state: str
    checks: CheckResults
    head_sha: str
    can_review: bool = False
    base_sha: str
    intent: bugs.Intent | None = None


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal[
        "edit", "reject", "accept", "confirm_bug", "confirm_with_defect", "dismiss_bug"
    ]
    revision: int = Field(ge=1)
    content: str | None = Field(default=None, repr=False, max_length=65536)

    @model_validator(mode="after")
    def only_edit_has_code(self) -> Review:
        if (self.action == "edit") != (self.content is not None):
            raise ValueError("Supply code only for an edit.")
        return self


def validate_source(path: str, content: str) -> str:
    """No writes to disk, imports or execution in this service."""
    if len(path) > 512 or not re.fullmatch(
        r"tests/(?:[A-Za-z0-9_][A-Za-z0-9_-]{0,80}/)*test_[a-zA-Z0-9_]{1,120}\.py", path
    ):
        raise ValueError("Use a test_*.py file under tests/.")
    if (
        not content.strip()
        or len(content.encode("utf-8")) > 65536
        or "\x00" in content
        or redact_text(content) != content
        or redact_credential_shapes(path) != path
        or redact_credential_shapes(content) != content
        or any(
            ch in content
            for ch in ("\u202e", "\u202d", "\u2066", "\u2067", "\u2068", "\u2069")
        )
    ):
        raise ValueError(
            "Use nonempty Python source within 64 KiB and remove sensitive values."
        )
    return hashlib.sha256(path.encode() + b"\0" + content.encode()).hexdigest()


async def current_case(
    db: AsyncSession,
    project_id: UUID,
    case_id: UUID,
    snapshot_id: UUID,
) -> tuple[Case, ChangeSnapshot]:
    # Same request -> snapshot -> case order as draft replacement.
    request = await db.scalar(
        select(ChangeRequest)
        .join(ChangeSnapshot)
        .where(ChangeRequest.project_id == project_id, ChangeSnapshot.id == snapshot_id)
        .with_for_update(of=ChangeRequest)
        .execution_options(populate_existing=True)
    )
    snapshot = await db.get(
        ChangeSnapshot, snapshot_id, with_for_update=True, populate_existing=True
    )
    if (
        not request
        or not snapshot
        or request.provider not in ("github", "gitlab")
        or request.state not in ("open", "merged")
        or snapshot.head_sha != request.head_sha
        or snapshot.state != "drafted"
    ):
        raise HTTPException(409, STALE)
    case = await db.scalar(
        select(Case)
        .join(GenerationBatch, GenerationBatch.id == Case.generation_batch_id)
        .where(
            Case.project_id == project_id,
            Case.id == case_id,
            Case.pr_draft_decision == "accepted",
            Case.status.not_in(RETIRED_STATES),
            GenerationBatch.project_id == project_id,
            GenerationBatch.change_snapshot_id == snapshot.id,
            GenerationBatch.change_attempt == snapshot.attempt,
            GenerationBatch.generation_mode == "pull_request",
        )
        .with_for_update(of=Case)
        .execution_options(populate_existing=True)
    )
    if not case:
        raise HTTPException(409, STALE)
    return case, snapshot


async def propose(
    db: AsyncSession,
    project_id: UUID,
    case_id: UUID,
    snapshot_id: UUID,
    *,
    case_version: int,
    head_sha: str,
    base_sha: str,
    path: str,
    content: str,
) -> File:
    """Private author entrypoint. Never import a verdict from generated output."""
    digest = validate_source(path, content)
    case, snapshot = await current_case(db, project_id, case_id, snapshot_id)
    if (case.version, snapshot.head_sha, snapshot.base_sha) != (
        case_version,
        head_sha,
        base_sha,
    ):
        raise HTTPException(409, STALE)
    # The case lock serializes proposals, including after acceptance detaches
    # the snapshot. Keep the amount of code returned per case bounded.
    existing = (
        await db.scalars(
            select(File)
            .filter_by(case_id=case_id, project_id=project_id)
            .where(File.state != "erased")
        )
    ).all()
    for prior in existing:
        if prior.path != path:
            continue
        if (prior.digest, prior.case_version, prior.snapshot_id, prior.attempt) != (
            digest,
            case_version,
            snapshot_id,
            snapshot.attempt,
        ):
            raise HTTPException(409, STALE)
        return prior
    if len(existing) >= MAX_FILES:
        raise HTTPException(409, "This case has reached the generated file limit.")
    row = File(
        project_id=project_id,
        case_id=case_id,
        snapshot_id=snapshot_id,
        case_version=case.version,
        attempt=snapshot.attempt,
        head_sha=head_sha,
        base_sha=base_sha,
        path=path,
        content=content,
        digest=digest,
    )
    db.add(row)
    await db.flush()
    return row


async def locked_file(
    db: AsyncSession,
    project_id: UUID,
    case_id: UUID,
    file_id: UUID,
    revision: int,
    *,
    visible: bool,
) -> tuple[Case, File]:
    query = select(File).filter_by(project_id=project_id, case_id=case_id, id=file_id)
    if visible:
        query = query.where(File.review_visible)
    initial = await db.scalar(query.execution_options(populate_existing=True))
    if not initial or initial.state == "erased":
        raise HTTPException(404, "Test file not found.")
    if not initial.snapshot_id:
        raise HTTPException(409, STALE)
    case, snapshot = await current_case(db, project_id, case_id, initial.snapshot_id)
    row = await db.scalar(
        query.with_for_update()
        .options(undefer(File.content))
        .execution_options(populate_existing=True)
    )
    if (
        not row
        or row.state in {"accepted", "rejected", "erased"}
        or row.revision != revision
        or row.case_version != case.version
        or row.snapshot_id != snapshot.id
        or row.attempt != snapshot.attempt
        or row.head_sha != snapshot.head_sha
        or row.base_sha != snapshot.base_sha
        or not row.path
        or not row.content
    ):
        raise HTTPException(409, STALE)
    try:
        digest = validate_source(row.path, row.content)
    except ValueError:
        raise HTTPException(409, STALE) from None
    if row.digest != digest:
        raise HTTPException(409, STALE)
    return case, row


async def record_checks(
    db: AsyncSession,
    project_id: UUID,
    case_id: UUID,
    file_id: UUID,
    *,
    revision: int,
    digest: str,
    results: CheckResults,
    test_name: str = "",
    class_name: str = "",
) -> None:
    """Worker only. Bind the actual discovered test identity and verdict to one revision."""
    case, row = await locked_file(
        db, project_id, case_id, file_id, revision, visible=False
    )
    if row.state != "pending" or row.digest != digest:
        raise HTTPException(409, STALE)
    passed = results.passed()
    if passed and (
        not re.fullmatch(r"test_[a-zA-Z0-9_]{1,180}", test_name)
        or len(class_name) > 512
        or not class_name.isprintable()
    ):
        raise ValueError("Missing or ambiguous pytest identity.")
    row.checks = results.model_dump(mode="json")
    row.test_fingerprint = (
        make_test_fingerprint(test_name, class_name) if passed else None
    )
    row.checked_digest = digest
    row.state = "possible_bug" if results.bug else "ready" if passed else "failed"
    row.review_visible = row.review_visible or passed or bool(results.bug)
    row.revision += 1
    await db.flush()
    if results.mutation in {"passed", "failed"} and (results.caught or results.missed):
        from app.services.pr_draft_trust import FAULT_EVENT

        # Count failed and filtered proposals too. Discard all source and output.
        await record(
            db,
            project_id=case.project_id,
            event_type=FAULT_EVENT,
            actor=ActorRef.system("pytest_worker"),
            entity_id=case.id,
            entity_label=str(case.id),
            source_table="generated_test_files",
            source_id=row.id,
            context={
                "tested": len(set(results.caught + results.missed)),
                "caught": len(set(results.caught)),
            },
            strict=True,
        )
    await _refresh_hidden_counts(db, case, row.snapshot_id)


async def _refresh_hidden_counts(
    db: AsyncSession, case: Case, snapshot_id: UUID | None
) -> None:
    if case.hidden_from_agents and snapshot_id:
        from app.services import pr_draft_comment_queue

        snap = await db.get(ChangeSnapshot, snapshot_id)
        if snap:
            await pr_draft_comment_queue.schedule(db, snap, case.project_id)


def require_reader(user: User) -> None:
    if not human_sponsor(user) or api_key_grant(user) is not None:
        raise HTTPException(403, "Test files require an interactive human account.")


async def _read(db: AsyncSession, row: File, permitted: bool) -> FileRead:
    try:
        data = FileRead.model_validate(row)
        if row.digest != validate_source(data.path, data.content):
            raise ValueError
    except ValueError:
        raise HTTPException(409, STALE) from None
    data.can_review = permitted and row.state in {"ready", "failed", "pending"}
    if row.state == "possible_bug" and data.checks.bug:
        report = data.checks.bug
        source = await bugs.intent(db, row.case_id, row.head_sha, report.citation)
        if source:
            data.intent = bugs.Intent.model_validate(source, from_attributes=True)
            data.can_review = permitted and not report.decision
    return data


async def for_case(db: AsyncSession, case: Case, user: User) -> list[FileRead]:
    require_reader(user)
    rows = await db.scalars(
        select(File)
        .filter_by(case_id=case.id, project_id=case.project_id, review_visible=True)
        .where(File.state != "erased")
        .options(undefer(File.content))
        .order_by(File.created_at, File.id)
        .limit(MAX_FILES)
    )
    permitted = await pr_draft_decisions.can_decide(db, user, case.project_id)
    return [await _read(db, row, permitted) for row in rows]


async def _accept(db: AsyncSession, case: Case, row: File, user: User) -> None:
    if (
        row.state != "ready"
        or row.checked_digest != row.digest
        or not row.test_fingerprint
        or not (await _read(db, row, True)).checks.passed()
    ):
        raise HTTPException(409, NOT_READY)
    # A sandbox-only file must never bind an unrelated product CI result.
    if case.hidden_from_agents:
        row.case_version = case.version
        row.snapshot_id = None
        row.state = "accepted"
        return
    current = await case_automation_identity.automation_fingerprint(db, case)
    if (
        (not current and (case.is_automated or case.automation_status == "automated"))
        or (current and current != row.test_fingerprint)
        or (case.test_fingerprint and case.test_fingerprint != row.test_fingerprint)
        or await db.scalar(
            select(
                exists().where(
                    Case.id != case.id,
                    Case.project_id == case.project_id,
                    case_automation_identity.automation_fingerprint_expr()
                    == row.test_fingerprint,
                )
            )
        )
    ):
        raise HTTPException(
            409, "This case or test already has a different automation link."
        )
    # Record a link for ingestion. A reviewed proposal is not yet a deployed test.
    if not current:
        await update_managed_test_case(
            db,
            case.id,
            ManagedTestCaseUpdate.model_validate(
                {
                    "expected_version": case.version,
                    "automation_status": "in_progress",
                    "change_summary": "Linked a reviewed pytest file",
                }
            ),
            user,
            reviewed_fingerprint=row.test_fingerprint,
        )
    row.case_version = case.version
    row.snapshot_id = None
    row.state = "accepted"


async def review(
    db: AsyncSession,
    case: Case,
    file_id: UUID,
    payload: Review,
    user: User,
) -> FileRead:
    require_reader(user)
    if not await pr_draft_decisions.can_decide(db, user, case.project_id):
        raise HTTPException(403, "Review requires QA engineer access to this project.")
    case, row = await locked_file(
        db, case.project_id, case.id, file_id, payload.revision, visible=True
    )
    decision = {"edit": "edited", "accept": "accepted", "reject": "rejected"}.get(
        payload.action
    )
    if row.state == "possible_bug":
        checks = CheckResults.model_validate(row.checks)
        if decision or not checks.bug:
            raise HTTPException(409, "Confirm or dismiss the possible bug first.")
        context = await bugs.decide(db, case, row, checks.bug, payload.action)
        row.checks = checks.model_dump(mode="json")
    elif not decision:
        raise HTTPException(409, "This revision has no bug report.")
    else:
        context = {"decision": decision}
    if payload.action == "edit":
        try:
            digest = validate_source(row.path or "", payload.content or "")
        except ValueError:
            raise HTTPException(
                422, "Use a safe, nonempty pytest file within 64 KiB."
            ) from None
        if digest == row.digest:
            raise HTTPException(409, "The test file is unchanged.")
        row.content, row.digest = payload.content, digest
        row.checked_digest = row.test_fingerprint = None
        row.checks = {}
        row.state = "pending"
    elif payload.action == "reject":
        row.state = "rejected"
    elif payload.action == "accept":
        await _accept(db, case, row, user)
    row.revision += 1
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(
            409, "A file or test with this identity was already accepted."
        ) from None
    await record(
        db,
        project_id=case.project_id,
        event_type="test_case.generated_file_reviewed",
        actor=ActorRef.from_user(user),
        entity_id=case.id,
        entity_label=str(case.id),
        context=context,
        source_table="generated_test_files",
        source_id=row.id,
        strict=True,
    )
    if payload.action in {"edit", "reject"}:
        await _refresh_hidden_counts(db, case, row.snapshot_id)
    return await _read(db, row, True)
