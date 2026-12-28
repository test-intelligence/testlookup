"""Shared steps: steps written once and used in many test cases (TM-6 L2).

A block has versions. A test case takes one of them, and keeps it until
somebody updates the case: a change of the block is a new version of the block
and changes no test case. ``POST /cases/bulk`` with ``update_shared_steps``
takes the chosen cases to the block's current version, each as an edit of its
own, so each has a new version, an audit row and, where the project reviews its
cases, the note that it was edited since its approval.

A write that names a block holds it (``FOR SHARE``) until it is saved, and a
removal holds the one it removes. So a block is never deleted under a case that
is being saved with it.

Stages only; the route commits.
"""
from __future__ import annotations

import uuid
from typing import Any, Iterable, Mapping, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import Text, cast, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.test_library_vocab import RETIRED_STATES
from app.models.postgres import (
    ManagedTestCase,
    SharedStepBlock,
    SharedStepVersion,
    TestCaseTemplate,
    TestCaseVersion,
    User,
)
from app.services import shared_step_vocab as vocab
from app.services.shared_step_vocab import Link, SharedStepError
from app.services.test_case_field_service import lock_project
from app.services.test_management_audit_service import audit_event
from app.services.test_plan_run_assignee_service import name_column

_B = SharedStepBlock
_V = SharedStepVersion
_C = ManagedTestCase
_ENTITY = vocab.ENTITY

Steps = list[dict[str, Any]]


async def shared_steps_enabled(db: AsyncSession, *, project_id: Optional[uuid.UUID], user: Any) -> bool:
    """The ``test_case_shared_steps`` flag for this project (``None``: every project) and caller, read on ``db``."""
    from app.services import feature_flags  # noqa: PLC0415

    return bool(await feature_flags.is_enabled(vocab.FLAG, db=db, project_id=project_id, user=user))


async def require_shared_steps(db: AsyncSession, project_id: uuid.UUID, user: Any) -> None:
    if not await shared_steps_enabled(db, project_id=project_id, user=user):
        raise HTTPException(status_code=404, detail=vocab.OFF)


def _refused(exc: SharedStepError) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


# ── the blocks ───────────────────────────────────────────────────────────────


async def _steps_at(db: AsyncSession, block_id: uuid.UUID, version: int) -> Steps:
    found = await db.scalar(select(_V.steps).where(_V.block_id == block_id, _V.version == version))
    return list(found or [])


def _facts(block: SharedStepBlock, steps: Any, updated_by: Optional[str] = None) -> dict[str, Any]:
    return {
        "id": block.id, "project_id": block.project_id, "name": block.name, "description": block.description,
        "version": block.version, "step_count": len(steps or []), "removed": block.archived_at is not None,
        "updated_at": block.updated_at, "updated_by_name": updated_by,
    }


async def _users(db: AsyncSession, project_id: uuid.UUID, block_id: Optional[uuid.UUID] = None) -> list[Any]:
    """The test cases whose steps come from shared blocks, or from this one: id, title, status, version, steps."""
    needle = f"%{block_id or vocab.BLOCK_ID}%"
    rows = await db.execute(
        select(_C.id, _C.title, _C.status, _C.version, _C.steps)
        .where(_C.project_id == project_id, cast(_C.steps, Text).like(needle))
        .order_by(func.lower(_C.title), _C.id)
    )
    return list(rows.all())


def _outdated(case: Any, versions: Sequence[int], current: Optional[int]) -> bool:
    """At an older version, and not deprecated or archived: such a test case is not edited."""
    return list(versions) != [current] and case.status not in RETIRED_STATES


async def listed(db: AsyncSession, project_id: uuid.UUID) -> list[dict[str, Any]]:
    """The project's blocks by name, each with how many test cases use it and how many of those to update."""
    rows = (
        await db.execute(
            select(_B, _V.steps, name_column(User).label("updated_by"))
            .outerjoin(_V, (_V.block_id == _B.id) & (_V.version == _B.version))
            .outerjoin(User, User.id == _B.updated_by_id)
            .where(_B.project_id == project_id, _B.archived_at.is_(None))
            .order_by(_B.name_key)
        )
    ).all()
    if not rows:
        return []
    current = {str(block.id): block.version for block, *_ in rows}
    used: dict[str, int] = {}
    outdated: dict[str, int] = {}
    for case in await _users(db, project_id):
        links = vocab.links_in([case.steps])
        for block_id in {link.block_id for link in links}:
            used[block_id] = used.get(block_id, 0) + 1
            if _outdated(case, vocab.versions_used(case.steps, block_id), current.get(block_id)):
                outdated[block_id] = outdated.get(block_id, 0) + 1
    return [
        {**_facts(block, steps, updated_by), "used_by": used.get(str(block.id), 0),
         "outdated": outdated.get(str(block.id), 0)}
        for block, steps, updated_by in rows
    ]


async def detail(db: AsyncSession, block: SharedStepBlock) -> dict[str, Any]:
    """A block with its current steps and the test cases that use it."""
    steps = await _steps_at(db, block.id, block.version)
    updated_by = await db.scalar(select(name_column(User)).where(User.id == block.updated_by_id))
    cases = [
        {"id": case.id, "title": case.title, "status": case.status, "version": case.version, "uses_versions": versions,
         "outdated": _outdated(case, versions, block.version)}
        for case in await _users(db, block.project_id, block.id)
        if (versions := vocab.versions_used(case.steps, str(block.id)))
    ]
    return {
        **_facts(block, steps, updated_by), "steps": steps, "used_by": len(cases),
        "outdated": sum(1 for case in cases if case["outdated"]),
        "test_cases": cases[:vocab.USES_MAX],
    }


async def versions(db: AsyncSession, block: SharedStepBlock, limit: int) -> list[dict[str, Any]]:
    """The versions of a block, the newest first."""
    rows = await db.execute(
        select(_V, name_column(User).label("changed_by"))
        .outerjoin(User, User.id == _V.changed_by_id)
        .where(_V.block_id == block.id).order_by(_V.version.desc()).limit(limit)
    )
    return [
        {"version": row.version, "steps": row.steps, "change_summary": row.change_summary,
         "changed_by_name": changed_by, "created_at": row.created_at}
        for row, changed_by in rows.all()
    ]


async def _name_free(db: AsyncSession, project_id: uuid.UUID, name: str, besides: Optional[uuid.UUID] = None) -> None:
    taken = (
        await db.execute(
            select(_B.id, _B.name).where(
                _B.project_id == project_id, _B.name_key == vocab.name_key(name), _B.archived_at.is_(None),
            )
        )
    ).first()
    if taken is not None and taken.id != besides:
        raise HTTPException(status_code=409, detail=vocab.TAKEN.format(name=taken.name))


async def _flushed(db: AsyncSession, name: str) -> None:
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(status_code=409, detail=vocab.TAKEN.format(name=name)) from None


def _summary(text: Optional[str]) -> Optional[str]:
    return (text or "").strip() or None


async def create(
    db: AsyncSession, project_id: uuid.UUID, actor: User, *, name: str, description: Optional[str], steps: Any,
) -> SharedStepBlock:
    try:
        kept, content = vocab.clean_name(name), vocab.clean_steps(steps)
    except SharedStepError as exc:
        raise _refused(exc) from exc
    # Two requests cannot both take the last free place.
    await lock_project(db, project_id)
    count = await db.scalar(
        select(func.count()).select_from(_B).where(_B.project_id == project_id, _B.archived_at.is_(None))
    )
    if int(count or 0) >= vocab.MAX_BLOCKS:
        raise HTTPException(status_code=422, detail=vocab.TOO_MANY)
    await _name_free(db, project_id, kept)
    block = _B(
        id=uuid.uuid4(), project_id=project_id, name=kept, name_key=vocab.name_key(kept),
        description=_summary(description), version=1, created_by_id=actor.id, updated_by_id=actor.id,
    )
    db.add(block)
    await _flushed(db, kept)
    db.add(_V(id=uuid.uuid4(), block_id=block.id, version=1, steps=content, changed_by_id=actor.id))
    await audit_event(
        db, _ENTITY, block.id, project_id, "created", actor,
        new_values={"name": kept, "version": 1, "steps": len(content)},
    )
    await db.flush()
    return block


async def _held(db: AsyncSession, block_id: uuid.UUID, *, share: bool = False) -> Optional[SharedStepBlock]:
    """The block as it is stored now, held until this transaction ends; ``None`` when it is gone or removed."""
    return (
        await db.execute(
            select(_B).where(_B.id == block_id, _B.archived_at.is_(None))
            .with_for_update(read=share).execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def change(
    db: AsyncSession, block: SharedStepBlock, sent: Mapping[str, Any], actor: User,
) -> SharedStepBlock:
    """Save what was sent. Other steps are a new version; another name or description is not."""
    current = await _held(db, block.id)
    if current is None:
        raise HTTPException(status_code=404, detail=vocab.GONE)
    if sent["expected_version"] != current.version:
        raise HTTPException(status_code=409, detail=vocab.STALE)
    old: dict[str, Any] = {}
    new: dict[str, Any] = {}
    try:
        if sent.get("name") is not None and (name := vocab.clean_name(sent["name"])) != current.name:
            await _name_free(db, current.project_id, name, besides=current.id)
            old["name"], new["name"] = current.name, name
            current.name, current.name_key = name, vocab.name_key(name)
        if "description" in sent and (description := _summary(sent["description"])) != current.description:
            old["description"], new["description"] = current.description, description
            current.description = description
        if sent.get("steps") is not None:
            steps = vocab.clean_steps(sent["steps"])
            before = await _steps_at(db, current.id, current.version)
            if not vocab.same_text(steps, before):
                old.update(version=current.version, steps=len(before))
                new.update(version=current.version + 1, steps=len(steps))
                current.version += 1
                db.add(_V(
                    id=uuid.uuid4(), block_id=current.id, version=current.version, steps=steps,
                    change_summary=_summary(sent.get("change_summary")), changed_by_id=actor.id,
                ))
    except SharedStepError as exc:
        raise _refused(exc) from exc
    if not new:
        return current
    current.updated_by_id = actor.id
    current.updated_at = func.now()
    await _flushed(db, current.name)
    await audit_event(
        db, _ENTITY, current.id, current.project_id, "updated", actor,
        old_values={"name": current.name, **old}, new_values={"name": current.name, **new},
    )
    await db.refresh(current)
    return current


async def remove(db: AsyncSession, block: SharedStepBlock, actor: User) -> dict[str, Any]:
    """Take a block off the list. The test cases that use it keep the steps.

    A block that a test case, a saved version or a template names is kept as
    removed, so that they can still say its name. Any other is deleted.
    """
    current = await _held(db, block.id)
    if current is None:
        raise HTTPException(status_code=404, detail=vocab.GONE)
    needle = f"%{current.id}%"
    of_project = select(_C.id).where(_C.project_id == current.project_id)
    named = await db.scalar(select(or_(
        exists(select(_C.id).where(_C.project_id == current.project_id, cast(_C.steps, Text).like(needle))),
        exists(select(TestCaseVersion.id).where(
            TestCaseVersion.test_case_id.in_(of_project), cast(TestCaseVersion.steps, Text).like(needle),
        )),
        exists(select(TestCaseTemplate.id).where(
            TestCaseTemplate.project_id == current.project_id, cast(TestCaseTemplate.steps, Text).like(needle),
        )),
    )))
    used = [case for case in await _users(db, current.project_id, current.id)
            if vocab.versions_used(case.steps, str(current.id))]
    await audit_event(
        db, _ENTITY, current.id, current.project_id, "deleted", actor,
        old_values={"name": current.name, "version": current.version, "test_cases": len(used)},
    )
    if named:
        current.archived_at = func.now()
        current.updated_by_id = actor.id
    else:
        await db.delete(current)
    await db.flush()
    return {"id": block.id, "deleted": not named, "test_cases": len(used)}


# ── the steps of a test case ─────────────────────────────────────────────────


async def _contents(
    db: AsyncSession, project_id: uuid.UUID, links: Iterable[Link], *, hold: bool,
) -> tuple[dict[str, SharedStepBlock], dict[Link, Steps]]:
    """The blocks of this project that the links name, and the steps of each version they name."""
    ids: set[uuid.UUID] = set()
    for link in links:
        try:
            ids.add(uuid.UUID(link.block_id))
        except ValueError:
            continue                                      # a file's text: it is no block of this project
    if not ids:
        return {}, {}
    statement = select(_B).where(_B.id.in_(ids), _B.project_id == project_id).order_by(_B.id)
    if hold:
        statement = statement.with_for_update(read=True).execution_options(populate_existing=True)
    blocks = {str(block.id): block for block in (await db.execute(statement)).scalars().all()}
    wanted = {link.version for link in links}
    rows = await db.execute(
        select(_V.block_id, _V.version, _V.steps).where(
            _V.block_id.in_([block.id for block in blocks.values()]), _V.version.in_(wanted),
        )
    )
    return blocks, {Link(str(row.block_id), row.version): list(row.steps or []) for row in rows.all()}


async def checked_steps(
    db: AsyncSession, project_id: uuid.UUID, steps: Any, stored: Any, actor: User,
) -> Optional[Steps]:
    """The steps to save on a test case or a template; ``stored``: the ones it has.

    Reads nothing when no step comes from a shared block. A block that was
    removed, or while shared steps are off, stays where it is used already and
    cannot be added.
    """
    if not isinstance(steps, list):
        return None
    links = vocab.links_in([steps])
    if not links:
        return vocab.checked(steps, {}, {})
    had = {link.block_id for link in vocab.links_in([stored])}
    added = {link.block_id for link in links} - had
    if added:
        await require_shared_steps(db, project_id, actor)
    blocks, contents = await _contents(db, project_id, links, hold=True)
    for link in sorted(links, key=lambda one: (one.block_id, one.version)):
        block = blocks.get(link.block_id)
        if block is None:
            raise HTTPException(status_code=422, detail=vocab.UNKNOWN)
        if link.block_id in added and block.archived_at is not None:
            raise HTTPException(status_code=422, detail=vocab.REMOVED.format(name=block.name))
        if link not in contents:
            raise HTTPException(
                status_code=422, detail=vocab.VERSION_UNKNOWN.format(name=block.name, version=link.version),
            )
    try:
        return vocab.checked(steps, contents, {key: block.name for key, block in blocks.items()})
    except SharedStepError as exc:
        raise _refused(exc) from exc


async def kept_links(
    db: AsyncSession, project_id: uuid.UUID, rows: Sequence[tuple[Any, Any]], *, enabled: bool,
) -> list[Steps]:
    """The steps of an imported file, each with the ones its test case has now.

    A use of a block of this project stays one where it reads as the block
    does. Any other becomes the case's own steps, and so does one the case may
    not start: of a removed block, or while shared steps are off.
    """
    blocks, contents = await _contents(db, project_id, vocab.links_in(steps for steps, _ in rows), hold=False)
    kept: list[Steps] = []
    for steps, stored in rows:
        had = {link.block_id for link in vocab.links_in([stored])}
        usable = {
            link: content for link, content in contents.items()
            if link.block_id in had or (enabled and blocks[link.block_id].archived_at is None)
        }
        kept.append(vocab.checked(steps, usable, {}, refuse=False))
    return kept


async def newest(db: AsyncSession, project_id: uuid.UUID, block_id: Optional[uuid.UUID], actor: User) -> dict[str, Any]:
    """The block a bulk update takes test cases to, held until they are saved."""
    await require_shared_steps(db, project_id, actor)
    block = await _held(db, block_id, share=True) if block_id is not None else None
    if block is None or block.project_id != project_id:
        raise HTTPException(status_code=422, detail=vocab.NOT_FOUND)
    sizes = {
        Link(str(block.id), row.version): len(row.steps or [])
        for row in (await db.execute(select(_V.version, _V.steps).where(_V.block_id == block.id))).all()
    }
    return {
        "id": str(block.id), "name": block.name, "version": block.version, "sizes": sizes,
        "steps": await _steps_at(db, block.id, block.version),
    }


async def named_in(db: AsyncSession, lists: Iterable[Any]) -> dict[Link, dict[str, Any]]:
    """What to show for every block and version these lists of steps name. Reads nothing when they name none."""
    links = vocab.links_in(lists)
    if not links:
        return {}
    rows = await db.execute(
        select(_B.id, _B.name, _B.version, _B.archived_at, _V.version.label("used"), _V.steps)
        .join(_V, _V.block_id == _B.id)
        .where(_B.id.in_({uuid.UUID(link.block_id) for link in links}), _V.version.in_({link.version for link in links}))
    )
    return {
        Link(str(row.id), row.used): {
            "id": row.id, "name": row.name, "version": row.used, "step_count": len(row.steps or []),
            "current_version": row.version, "removed": row.archived_at is not None,
        }
        for row in rows.all()
    }


def named_of(steps: Any, found: Mapping[Link, dict[str, Any]]) -> list[dict[str, Any]]:
    """Those of them that one list of steps names, by name."""
    mine = [found[link] for link in vocab.links_in([steps]) if link in found]
    return sorted(mine, key=lambda one: (vocab.name_key(one["name"]), one["version"]))
