"""Pin authoring to a sponsored project and a specific set of accepted cases.

The caller provides ChangeSource material. No code runs here. The writer sees
neither a host client nor a database session. Only checked files can be reviewed.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.postgres import ChangeRequest
from app.services import (
    change_snapshots,
    generated_test_files,
    pr_draft_author,
    pr_draft_material,
    pytest_author as writer,
)
from app.services.change_source import FetchedChange, ignored_source_path


@dataclass(frozen=True, slots=True)
class Authored:
    ids: tuple[UUID, ...]
    notes: str = field(repr=False)


def source_samples(
    fetched: FetchedChange,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Select only whole, bounded Python hunks and test conventions from this head."""
    changes: list[tuple[str, str]] = []
    examples: list[tuple[str, str]] = []
    for item in fetched.files:
        if (
            item.omitted
            or ignored_source_path(item.path)
            or not item.path.endswith(".py")
        ):
            continue
        parts = item.path.split("/")
        if (
            "tests" in parts
            or parts[-1].startswith("test_")
            or parts[-1] == "conftest.py"
        ):
            text = item.content or item.patch
            if text and len(text.encode()) <= 4096 and len(examples) < 3:
                examples.append((item.path, text))
        elif item.patch and len(item.patch.encode()) <= 8192 and len(changes) < 4:
            changes.append((item.path, item.patch))
    return changes, examples


async def prepare(
    db: AsyncSession,
    project: UUID,
    snapshot: UUID,
    case_ids: tuple[UUID, ...],
    fetched: FetchedChange,
) -> tuple[writer.AuthorInput, tuple[object, ...]]:
    if not 1 <= len(case_ids) <= writer.MAX_CASES or len(set(case_ids)) != len(
        case_ids
    ):
        raise ValueError("Choose one to four distinct cases.")
    sponsor, agent = await pr_draft_author.check_authority(db, project)
    if not agent:
        raise change_snapshots.StaleSnapshot
    policy = await pr_draft_material.check_binding(db, project, fetched)
    identity = (
        sponsor.id,
        agent.id,
        policy.target_hash,
        tuple(policy.excluded_paths),
        tuple(policy.excluded_bots),
    )
    cases = []
    for case_id in sorted(case_ids):
        case, row = await generated_test_files.current_case(
            db, project, case_id, snapshot
        )
        if case.author_id != agent.id:
            raise change_snapshots.StaleSnapshot
        description = json.dumps(
            {
                "title": case.title,
                "objective": case.objective,
                "preconditions": case.preconditions,
                "expected_result": case.expected_result,
                "steps": case.steps,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        if len(description.encode()) > 8192:
            raise ValueError("The accepted case is too large for the test author.")
        cases.append(writer.AcceptedCase(case_id, case.version, description))
    request = await db.get(ChangeRequest, row.change_request_id)
    if not request:
        raise change_snapshots.StaleSnapshot
    change_snapshots.verify_material(request, row, fetched)
    changes, examples = source_samples(fetched)
    return writer.AuthorInput(
        project,
        snapshot,
        row.head_sha,
        row.base_sha,
        tuple(cases),
        tuple(changes),
        tuple(examples),
    ), identity


async def write_for_cases(
    sessions: async_sessionmaker[AsyncSession],
    project: UUID,
    snapshot: UUID,
    case_ids: tuple[UUID, ...],
    fetched: FetchedChange,
    author: writer.TestAuthor,
) -> Authored:
    async with sessions.begin() as db:
        request, identity = await prepare(db, project, snapshot, case_ids, fetched)
    async with asyncio.timeout(writer.TIME_LIMIT):
        answer = await author.write(writer.sanitized(request))
    # Re-parse even a replacement author's answer and bind labels ourselves.
    result = writer.parse(answer.model_dump_json(), request)
    ids = []
    async with sessions.begin() as db:
        if await prepare(db, project, snapshot, case_ids, fetched) != (
            request,
            identity,
        ):
            raise change_snapshots.StaleSnapshot
        for item in result.files:
            case = request.cases[int(item.case[1:]) - 1]
            if any(f.path.casefold() == item.path.casefold() for f in fetched.files):
                raise writer.InvalidProposal(
                    "Test path already present in this change."
                )
            row = await generated_test_files.propose(
                db,
                project,
                case.id,
                snapshot,
                case_version=case.version,
                head_sha=request.head,
                base_sha=request.base,
                path=item.path,
                content=item.content,
            )
            ids.append(row.id)
    return Authored(tuple(ids), result.notes)
