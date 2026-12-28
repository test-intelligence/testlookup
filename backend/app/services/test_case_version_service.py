"""One saved version of a test case: name it, and compare two of them (TM-3 V6).

A label is the one thing written on a version after it was saved. It is set
once: a second, different label is refused, so "release 2.4" keeps meaning the
version it was given to. Stages only; the route commits.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import ManagedTestCase, TestCaseVersion, User
from app.services.shared_step_service import named_in
from app.services.test_case_field_service import people_in_cases, project_fields
from app.services.test_case_file_service import files_in
from app.services.test_case_version_diff import diff_versions
from app.services.test_management_audit_service import audit_event

VERSION_NOT_FOUND = "Version not found"
ALREADY_LABELLED = "v{version} already has the label \"{label}\". A label is set once."


async def label_version(
    db: AsyncSession, test_case: ManagedTestCase, number: int, label: str, actor: User,
) -> TestCaseVersion:
    """Give version ``number`` its label; 404 no such version, 409 it has another label already.

    Sending the label a version already has changes nothing, so a repeated
    request is not an error.
    """
    version = (
        await db.execute(
            select(TestCaseVersion)
            .where(TestCaseVersion.test_case_id == test_case.id, TestCaseVersion.version == number)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if version is None:
        raise HTTPException(status_code=404, detail=VERSION_NOT_FOUND)
    if version.label == label:
        return version
    if version.label is not None:
        raise HTTPException(
            status_code=409, detail=ALREADY_LABELLED.format(version=number, label=version.label),
        )
    version.label = label
    await db.flush()
    await audit_event(
        db, "test_case", test_case.id, test_case.project_id, "version_labelled", actor,
        new_values={"version": number, "label": label},
        details=f"v{number} labelled \"{label}\"",
    )
    from app.services.activity import service as activity  # noqa: PLC0415

    await activity.record(
        db,
        project_id=test_case.project_id,
        event_type="test_case.version_labelled",
        actor=activity.ActorRef.from_user(actor),
        entity_id=test_case.id,
        entity_label=test_case.title,
        context={"version": number, "label": label},
    )
    return version


async def version_diff(
    db: AsyncSession, test_case: ManagedTestCase, from_version: int, to_version: int,
) -> dict[str, Any]:
    """The field and step differences between two saved versions, in either order; 404 when one is missing."""
    rows = {
        row.version: row
        for row in (
            await db.execute(
                select(TestCaseVersion).where(
                    TestCaseVersion.test_case_id == test_case.id,
                    TestCaseVersion.version.in_({from_version, to_version}),
                )
            )
        ).scalars().all()
    }
    missing = [number for number in (from_version, to_version) if number not in rows]
    if missing:
        raise HTTPException(status_code=404, detail=f"{VERSION_NOT_FOUND}: v{missing[0]}")
    before, after = rows[from_version], rows[to_version]
    names: dict[str, str] = {}
    people: dict[str, str] = {}
    if before.custom_fields or after.custom_fields:
        names = {field.key: field.name for field in await project_fields(db, test_case.project_id)}
        people = await people_in_cases(
            db, ((test_case.project_id, side.custom_fields) for side in (before, after)),
        )
    blocks = await named_in(db, [before.steps, after.steps])
    files = await files_in(db, [before.file_ids, after.file_ids])
    return {
        "test_case_id": test_case.id,
        "from_version": from_version, "from_label": before.label,
        "to_version": to_version, "to_label": after.label,
        "changes": diff_versions(
            before, after, field_names=names, people=people,
            block_names={link.block_id: block["name"] for link, block in blocks.items()},
            file_names={file_id: file["file_name"] for file_id, file in files.items()},
        ),
    }
