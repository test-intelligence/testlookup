"""Take back what an import did to its test cases (TM-1 I7).

A case the import created is deprecated, not deleted: its history stays. A case
it changed gets back the version it had, and what no version holds (status,
owner, folder, external ref, requirement links). Both go through the paths a
person's own click takes, each case in its own SAVEPOINT with its own audit
row, so the trail reads as it was.

A case that was changed after the import is left alone and reported: an undo
never overwrites somebody's work. Folders and suites the import added stay.

Stage-only: the runner commits after each batch.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Optional, Sequence, cast

import structlog
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import Table, bindparam, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import ManagedTestCase, TestCaseFolder, TestCaseImport, TestCaseImportRow, TestCaseVersion
from app.models.schemas import ManagedTestCaseUpdate
from app.services import test_case_external_ref as external_refs
from app.services import test_case_file_columns as file_columns
from app.services import test_case_folder_service as folder_service
from app.services import test_case_import_job_vocab as vocab
from app.services import test_case_lifecycle_service as lifecycle
from app.services.test_case_editing_service import fields_of_version
from app.services.test_management_audit_service import activity_summarised_elsewhere

logger = structlog.get_logger(__name__)

_ROW = TestCaseImportRow


@dataclass(frozen=True)
class Change:
    """One row of the import that changed a case."""

    row: int
    outcome: str
    case_id: Optional[uuid.UUID]
    version_before: Optional[int]
    version_after: Optional[int]
    facts: dict[str, list[Any]]


class _Left(Exception):
    """The case stays as it is, and why."""


async def next_changes(db: AsyncSession, import_id: uuid.UUID, limit: int) -> list[Change]:
    """The next rows of the import that changed a case and that no undo came to yet."""
    rows = await db.execute(
        select(_ROW.row_number, _ROW.outcome, _ROW.case_id, _ROW.version_before, _ROW.version_after, _ROW.facts)
        .where(_ROW.import_id == import_id, _ROW.outcome.in_(vocab.CHANGED_OUTCOMES), _ROW.undo_outcome.is_(None))
        .order_by(_ROW.row_number).limit(limit)
    )
    return [Change(*row) for row in rows.all()]


@activity_summarised_elsewhere
async def undo_changes(db: AsyncSession, *, import_id: uuid.UUID, project_id: uuid.UUID, file_name: str,
                       changes: Sequence[Change], actor: Any) -> None:
    """Undo each change in its own SAVEPOINT and write what became of it on its row."""
    reason = vocab.UNDO_REASON.format(file=file_name)
    done: list[dict[str, Any]] = []
    for change in changes:
        try:
            async with db.begin_nested():
                outcome, notes = await _undone(db, change, project_id=project_id, reason=reason, actor=actor)
        except _Left as left:
            outcome, notes = vocab.UNDO_SKIPPED, [str(left)]
        except HTTPException as exc:
            outcome, notes = vocab.UNDO_SKIPPED, [_sentence(exc)]
        except Exception as exc:  # noqa: BLE001 -- the case is reported, the others go on
            logger.warning("test_case_import_undo_failed", row=change.row, error_type=type(exc).__name__)
            outcome, notes = vocab.UNDO_SKIPPED, ["The database refused the change."]
        done.append({"b_row": change.row, "b_outcome": outcome, "b_note": " ".join(notes) or None})
    if done:
        table = cast(Table, _ROW.__table__)
        await db.execute(
            update(table).where(table.c.import_id == import_id, table.c.row_number == bindparam("b_row"))
            .values(undo_outcome=bindparam("b_outcome"), undo_note=bindparam("b_note")),
            done,
        )


def _sentence(exc: HTTPException) -> str:
    """One sentence from a refusal, whatever the shape of its detail."""
    detail = exc.detail
    if isinstance(detail, dict):
        detail = detail.get("message") or "The test case could not be changed."
    text = str(detail)
    return text if text.endswith(".") else f"{text}."


async def _undone(db: AsyncSession, change: Change, *, project_id: uuid.UUID, reason: str,
                  actor: Any) -> tuple[str, list[str]]:
    # The folder before the case: the order in which deleting a folder takes them.
    folder, folder_note = await _old_folder(db, change, project_id, actor)
    case = await _locked(db, change, project_id)
    if change.outcome == "created":
        return vocab.UNDO_DEPRECATED, await _retire(db, case, reason, actor)
    return vocab.UNDO_RESTORED, await _restore(db, case, change, folder, folder_note, reason, actor)


async def _locked(db: AsyncSession, change: Change, project_id: uuid.UUID) -> ManagedTestCase:
    case = (
        await db.execute(
            select(ManagedTestCase).where(ManagedTestCase.id == change.case_id).with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if case is None or case.project_id != project_id:
        raise _Left(vocab.UNDO_GONE)
    if change.outcome == "created" and case.status in lifecycle.RETIRED_STATES:
        raise _Left(vocab.UNDO_ALREADY_RETIRED.format(status=case.status))
    if case.version != change.version_after:
        raise _Left(vocab.UNDO_CHANGED.format(current=case.version, left=change.version_after))
    return case


async def _retire(db: AsyncSession, case: ManagedTestCase, reason: str, actor: Any) -> list[str]:
    """Deprecate a case the import created. Its external ref is freed, so the corrected file can be imported."""
    notes: list[str] = []
    if case.external_ref is not None:
        notes.append(vocab.UNDO_REF_NOTE.format(ref=case.external_ref))
        case.external_ref = None
        await db.flush()
    await lifecycle.transition(
        db, case.id, lifecycle.LifecycleAction.DEPRECATE, actor, reason=reason, notes=" ".join(notes) or None,
        changed_fields=["external_ref"] if notes else None, announce=False,
    )
    return notes


def _kept(name: str, why: str) -> str:
    return vocab.UNDO_KEPT_FACT.format(label=vocab.FACT_LABELS[name], why=why)


async def _old_folder(db: AsyncSession, change: Change, project_id: uuid.UUID,
                      actor: Any) -> tuple[Optional[TestCaseFolder], Optional[str]]:
    """The folder the case was in before the import, locked; or why it cannot go back to it."""
    before = (change.facts.get("folder_id") or [None])[0]
    if before is None:
        return None, None
    try:
        await folder_service.require_folders(db, project_id, actor)
        folder = await folder_service.locked_folder(db, uuid.UUID(before))
    except HTTPException as exc:
        return None, _kept("folder_id", _sentence(exc))
    return folder, None


async def _restore(db: AsyncSession, case: ManagedTestCase, change: Change, folder: Optional[TestCaseFolder],
                   folder_note: Optional[str], reason: str, actor: Any) -> list[str]:
    """Put a case the import changed back as it was; answers what could not be put back, and why."""
    from app.services.duplicate_detection_service import compute_dup_fingerprint
    from app.services.test_management_service import update_managed_test_case

    notes: list[str] = []
    facts = change.facts
    # First: an edit of a case that the import retired would be refused.
    if "status" in facts:
        await lifecycle.import_status(db, case, facts["status"][0], actor, reason=reason, announce=True)
    if "requirement_links" in facts:
        notes += await _links_back(db, case, *facts["requirement_links"], actor=actor)
    fields: dict[str, Any] = {}
    if change.version_before != change.version_after:
        snapshot = (
            await db.execute(select(TestCaseVersion).where(
                TestCaseVersion.test_case_id == case.id, TestCaseVersion.version == change.version_before,
            ))
        ).scalar_one_or_none()
        if snapshot is None:
            raise _Left(vocab.UNDO_NO_VERSION.format(version=change.version_before))
        fields.update(fields_of_version(snapshot, case))
    if "assignee_id" in facts:
        notes += await _owner_back(db, case, facts["assignee_id"][0], fields)
    if "external_ref" in facts:
        notes += await _ref_back(db, case, facts["external_ref"][0], fields)
    if folder_note is not None:
        notes.append(folder_note)
    elif "folder_id" in facts:
        if str(case.folder_id or "") != str(facts["folder_id"][1] or ""):
            notes.append(_kept("folder_id", vocab.UNDO_FACT_CHANGED))
        else:
            fields["folder_id"] = folder.id if folder is not None else None
    if fields:
        try:
            payload = ManagedTestCaseUpdate.model_validate(
                {"expected_version": case.version, "change_summary": reason, **fields})
        except ValidationError as exc:
            raise _Left(f"Version {change.version_before} cannot be put back: {exc.errors()[0]['msg']}.") from None
        case = await update_managed_test_case(db, case.id, payload, actor, change_type="restored")
    case.dup_fingerprint = compute_dup_fingerprint(case)
    await db.flush()
    return notes


async def _links_back(db: AsyncSession, case: ManagedTestCase, before: list[dict], after: list[dict], *,
                      actor: Any) -> list[str]:
    if not file_columns.same_links(await lifecycle.requirement_links_of(db, case.id), after):
        return [_kept("requirement_links", vocab.UNDO_FACT_CHANGED)]
    try:
        async with db.begin_nested():
            await file_columns.set_requirements(db, case, before, actor)
            await db.flush()
    except HTTPException as exc:                           # a requirement retired since takes no new link
        return [_kept("requirement_links", _sentence(exc))]
    return []


async def _owner_back(db: AsyncSession, case: ManagedTestCase, before: Optional[str],
                      fields: dict[str, Any]) -> list[str]:
    from app.services.test_management_service import require_assignable

    try:
        if before is not None:
            await require_assignable(db, case.project_id, uuid.UUID(before))
    except HTTPException as exc:                           # left the project, or the account is off
        return [_kept("assignee_id", _sentence(exc))]
    fields["assignee_id"] = before
    return []


async def _ref_back(db: AsyncSession, case: ManagedTestCase, before: Optional[str],
                    fields: dict[str, Any]) -> list[str]:
    try:
        await external_refs.require_free(db, case.project_id, before)
    except HTTPException as exc:                           # another case took it meanwhile
        return [_kept("external_ref", _sentence(exc))]
    fields["external_ref"] = before
    return []


async def announce(db: AsyncSession, job: TestCaseImport, actor: Any) -> None:
    """ONE row in the feed and one webhook for an undo that changed a case (``job.counts``: by undo outcome)."""
    from app.services import test_management_webhooks as webhooks
    from app.services.activity.service import ActorRef, record as record_activity

    counts = {outcome: int(job.counts.get(outcome, 0)) for outcome in vocab.UNDO_OUTCOMES}
    assert job.undoes_id is not None
    await record_activity(
        db, project_id=job.project_id, event_type="test_case.import_undone", actor=ActorRef.from_user(actor),
        entity_id=job.project_id, entity_type="test_library", entity_label=job.file_name[:200],
        context={"count": counts["deprecated"] + counts["restored"], **counts},
    )
    await webhooks.import_undone(db, job.project_id, counts, import_id=job.undoes_id, undo_id=job.id)
