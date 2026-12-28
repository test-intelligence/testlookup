"""Test case folders: the tree, and which folder a case is in (TM-6 L1).

A project's folders are read whole (at most ``vocab.MAX_FOLDERS``), so the
rules that look at more than one of them (no cycle, six levels, one name per
place) are plain Python. A write locks the project's folders first, in the
order of their ids: two changes to one tree wait for each other. The unique
path key is the last word, also when a project has no folder to lock yet.

Moving a case is not an edit of the case: it saves no version, so a tidy-up of
the library changes no baseline and no pinned plan item, and a retired case
can be moved too. Every move writes the case's audit row with the folder it
left and the one it went to, and ``updated_at`` stays as it was. A saved
version keeps the folder the case was in (``stage_test_case_snapshot``).

Stages only; the route commits.
"""
from __future__ import annotations

import uuid
from typing import Any, Iterable, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import ManagedTestCase, TestCaseFolder, User
from app.services import test_case_folder_vocab as vocab
from app.services.activity.service import ActorRef, record as record_activity
from app.services.test_case_lifecycle_service import RETIRED_STATES
from app.services.test_management_audit_service import audit_event, audit_events

_F = TestCaseFolder
_C = ManagedTestCase
_ENTITY = vocab.ENTITY
_CHUNK = 1000


async def folders_enabled(db: AsyncSession, *, project_id: Optional[uuid.UUID], user: Any) -> bool:
    """The ``test_case_folders`` flag for this project (``None``: every project) and caller, read on ``db``."""
    from app.services import feature_flags  # noqa: PLC0415

    return bool(await feature_flags.is_enabled(vocab.FLAG, db=db, project_id=project_id, user=user))


async def require_folders(db: AsyncSession, project_id: uuid.UUID, user: Any) -> None:
    if not await folders_enabled(db, project_id=project_id, user=user):
        raise HTTPException(status_code=404, detail=vocab.OFF)


# ── the tree ─────────────────────────────────────────────────────────────────


class Tree:
    """A project's folders, by id and by path."""

    def __init__(self, folders: Iterable[TestCaseFolder]) -> None:
        self.by_id = {folder.id: folder for folder in folders}
        self.by_key = {folder.path_key: folder for folder in self.by_id.values()}

    def add(self, folder: TestCaseFolder) -> None:
        self.by_id[folder.id] = folder
        self.by_key[folder.path_key] = folder

    def below(self, folder: TestCaseFolder) -> list[TestCaseFolder]:
        """Every folder under this one, at any depth."""
        prefix = folder.path_key + vocab.SEPARATOR
        return [other for other in self.by_id.values() if other.path_key.startswith(prefix)]


async def _tree(db: AsyncSession, project_id: uuid.UUID, *, lock: bool = False) -> Tree:
    statement = select(_F).where(_F.project_id == project_id).order_by(_F.id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return Tree((await db.execute(statement)).scalars().all())


def _clean(name: str) -> str:
    try:
        return vocab.clean_name(name)
    except vocab.FolderNameError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


def _placed(tree: Tree, parent: Optional[TestCaseFolder], name: str, *, levels: int = 1,
            besides: Optional[TestCaseFolder] = None) -> tuple[str, str, int]:
    """(path, path key, depth) of ``name`` under ``parent``; 409 / 422 when it cannot be there.

    ``levels``: how many levels the folder itself and what is below it take.
    """
    depth = (parent.depth if parent is not None else 0) + 1
    if depth + levels - 1 > vocab.MAX_DEPTH:
        raise HTTPException(status_code=422, detail=vocab.TOO_DEEP)
    path = vocab.join(parent.path if parent is not None else None, name)
    key = vocab.key_of(path)
    if len(key) > vocab.PATH_KEY_MAX:
        raise HTTPException(status_code=422, detail=vocab.PATH_TOO_LONG)
    taken = tree.by_key.get(key)
    if taken is not None and taken is not besides:
        raise HTTPException(status_code=409, detail=vocab.TAKEN.format(name=taken.name))
    return path, key, depth


def _parent(tree: Tree, parent_id: Optional[uuid.UUID]) -> Optional[TestCaseFolder]:
    if parent_id is None:
        return None
    parent = tree.by_id.get(parent_id)
    if parent is None:
        raise HTTPException(status_code=422, detail=vocab.NOT_IN_PROJECT)
    return parent


async def _flushed(db: AsyncSession, name: str) -> None:
    """Send the staged change; a path that a concurrent request took first is the same 409."""
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(status_code=409, detail=vocab.TAKEN.format(name=name)) from None


async def case_counts(db: AsyncSession, project_id: uuid.UUID) -> dict[Optional[uuid.UUID], int]:
    """Folder id -> its own cases, as the case list counts them: without deprecated and archived ones."""
    rows = await db.execute(
        select(_C.folder_id, func.count())
        .where(_C.project_id == project_id, _C.status.notin_(sorted(RETIRED_STATES)))
        .group_by(_C.folder_id)
    )
    return {folder_id: int(count) for folder_id, count in rows.all()}


def folder_facts(folder: TestCaseFolder, *, cases: int = 0, cases_below: int = 0) -> dict[str, Any]:
    return {
        "id": folder.id, "project_id": folder.project_id, "parent_id": folder.parent_id, "name": folder.name,
        "path": folder.path, "depth": folder.depth, "cases": cases, "cases_below": cases_below,
    }


async def listed(db: AsyncSession, project_id: uuid.UUID) -> dict[str, Any]:
    """Every folder in the order of its path, a parent before what is in it, each with its cases."""
    tree = await _tree(db, project_id)
    counts = await case_counts(db, project_id)
    below: dict[uuid.UUID, int] = {}
    # The deepest first: a folder's total is ready before its parent needs it.
    for folder in sorted(tree.by_id.values(), key=lambda f: -f.depth):
        total = counts.get(folder.id, 0) + below.get(folder.id, 0)
        if folder.parent_id is not None:
            below[folder.parent_id] = below.get(folder.parent_id, 0) + total
    # By the names of the path, so "Pay/Cards" stays under "Pay" and before "Pay later".
    ordered = sorted(tree.by_id.values(), key=lambda f: f.path_key.split(vocab.SEPARATOR))
    return {
        "project_id": project_id,
        "items": [
            folder_facts(f, cases=counts.get(f.id, 0), cases_below=below.get(f.id, 0)) for f in ordered
        ],
        "without_folder": counts.get(None, 0),
        "max_depth": vocab.MAX_DEPTH,
    }


async def create(db: AsyncSession, project_id: uuid.UUID, actor: User, *, name: str,
                 parent_id: Optional[uuid.UUID]) -> TestCaseFolder:
    """Add a folder at the top or in another one."""
    tree = await _tree(db, project_id, lock=True)
    name = _clean(name)
    parent = _parent(tree, parent_id)
    path, key, depth = _placed(tree, parent, name)
    if len(tree.by_id) >= vocab.MAX_FOLDERS:
        raise HTTPException(status_code=422, detail=vocab.TOO_MANY)
    folder = _new(project_id, actor, parent, name, path, key, depth)
    db.add(folder)
    await _flushed(db, name)
    await audit_event(db, _ENTITY, folder.id, project_id, "created", actor, new_values={"path": path})
    return folder


def _new(project_id: uuid.UUID, actor: User, parent: Optional[TestCaseFolder], name: str, path: str, key: str,
         depth: int) -> TestCaseFolder:
    return TestCaseFolder(
        id=uuid.uuid4(), project_id=project_id, parent_id=parent.id if parent is not None else None,
        name=name, path=path, path_key=key, depth=depth, created_by_id=actor.id,
    )


async def change(db: AsyncSession, folder: TestCaseFolder, fields: dict[str, Any], actor: User) -> TestCaseFolder:
    """Rename a folder, move it to another parent (``parent_id`` null: to the top), or both.

    What is below it goes along: only the paths change. The cases stay in their
    folders, so no case has a move of its own.
    """
    tree = await _tree(db, folder.project_id, lock=True)
    folder = tree.by_id.get(folder.id) or folder
    below = tree.below(folder)
    name = _clean(fields["name"]) if fields.get("name") is not None else folder.name
    parent = _parent(tree, fields["parent_id"] if "parent_id" in fields else folder.parent_id)
    if parent is not None and (parent is folder or parent in below):
        raise HTTPException(status_code=409, detail=vocab.INTO_ITSELF)
    levels = 1 + max((other.depth for other in below), default=folder.depth) - folder.depth
    path, key, depth = _placed(tree, parent, name, levels=levels, besides=folder)
    parent_id = parent.id if parent is not None else None
    if (path, parent_id) == (folder.path, folder.parent_id):
        return folder
    was, was_parent, deeper = folder.path, folder.parent_id, depth - folder.depth
    for other in below:
        other.path = path + other.path[len(was):]
        other.path_key = vocab.key_of(other.path)
        other.depth += deeper
        if len(other.path_key) > vocab.PATH_KEY_MAX:
            raise HTTPException(status_code=422, detail=vocab.PATH_TOO_LONG)
    folder.name, folder.parent_id, folder.path, folder.path_key, folder.depth = name, parent_id, path, key, depth
    await _flushed(db, name)
    await audit_event(
        db, _ENTITY, folder.id, folder.project_id, "moved" if parent_id != was_parent else "renamed", actor,
        old_values={"path": was}, new_values={"path": path},
        details=f"{_folders(len(below))} in it moved too" if below else None,
    )
    return folder


def _folders(count: int) -> str:
    return f"{count} folder{'' if count == 1 else 's'}"


async def remove(db: AsyncSession, folder: TestCaseFolder, actor: User) -> dict[str, Any]:
    """Delete a folder and what is below it. No case is lost: they all go to the folder above, or to none."""
    tree = await _tree(db, folder.project_id, lock=True)
    current = tree.by_id.get(folder.id)
    if current is None:
        raise HTTPException(status_code=404, detail=vocab.NOT_FOUND)
    below = tree.below(current)
    gone = [current.id, *(other.id for other in below)]
    above = tree.by_id.get(current.parent_id) if current.parent_id is not None else None
    moved = await _move(db, folder.project_id, _C.folder_id.in_(gone), above, actor, tree)
    await db.execute(delete(_F).where(_F.id.in_(gone)).execution_options(synchronize_session=False))
    await audit_event(
        db, _ENTITY, current.id, current.project_id, "deleted", actor, old_values={"path": current.path},
        new_values={"cases_moved_to": above.path if above is not None else None},
        details=(f"{_folders(len(below))} in it deleted too, " if below else "")
        + f"{len(moved)} test case{'' if len(moved) == 1 else 's'} moved",
    )
    await _feed(db, folder.project_id, actor, above, len(moved))
    return {"deleted": len(gone), "cases_moved": len(moved), "moved_to": above.path if above is not None else None}


# ── which folder a case is in ────────────────────────────────────────────────


async def locked_folder(db: AsyncSession, folder_id: uuid.UUID) -> TestCaseFolder:
    """The folder, kept from being deleted until this change is saved. 422 when there is none.

    Taken BEFORE a case is locked, the order in which :func:`remove` takes
    them, so a move and a deletion wait for each other instead of deadlocking.
    """
    folder = (
        await db.execute(select(_F).where(_F.id == folder_id).with_for_update(read=True))
    ).scalar_one_or_none()
    if folder is None:
        raise HTTPException(status_code=422, detail=vocab.NOT_IN_PROJECT)
    return folder


async def folder_for_cases(db: AsyncSession, project_id: uuid.UUID, folder_id: Optional[uuid.UUID],
                           user: Any) -> Optional[TestCaseFolder]:
    """The folder a request names for cases of ``project_id``: 404 with folders off, 422 when it is another project's.

    ``None`` (out of every folder) is always allowed: with folders off, it is what every case has.
    """
    if folder_id is None:
        return None
    await require_folders(db, project_id, user)
    folder = await locked_folder(db, folder_id)
    if folder.project_id != project_id:
        raise HTTPException(status_code=422, detail=vocab.NOT_IN_PROJECT)
    return folder


async def paths_of(db: AsyncSession, folder_ids: Iterable[Optional[uuid.UUID]]) -> dict[uuid.UUID, str]:
    """Folder id -> path, for the folders that are still there; no statement when no id is given."""
    ids = {folder_id for folder_id in folder_ids if isinstance(folder_id, uuid.UUID)}
    if not ids:
        return {}
    return {row.id: row.path for row in (await db.execute(select(_F.id, _F.path).where(_F.id.in_(ids)))).all()}


async def _move(db: AsyncSession, project_id: uuid.UUID, which: Any, to: Optional[TestCaseFolder], actor: User,
                tree: Optional[Tree] = None) -> list[uuid.UUID]:
    """Put the project's cases that ``which`` selects in ``to``; answers the ids that were somewhere else."""
    target = to.id if to is not None else None
    rows = (
        await db.execute(
            select(_C.id, _C.folder_id).where(_C.project_id == project_id, which).order_by(_C.id).with_for_update()
        )
    ).all()
    left = {row.id: row.folder_id for row in rows if row.folder_id != target}
    if not left:
        return []
    paths = (
        {folder.id: folder.path for folder in tree.by_id.values()} if tree is not None
        else await paths_of(db, left.values())
    )
    ids = list(left)
    for start in range(0, len(ids), _CHUNK):
        chunk = ids[start:start + _CHUNK]
        # Where a case is filed says nothing about when it was last worked on.
        await db.execute(
            update(_C).where(_C.id.in_(chunk)).values(folder_id=target, updated_at=_C.updated_at)
        )
    await audit_events(
        db, "test_case", project_id, "moved", actor,
        [
            (case_id, {"folder": paths.get(folder_id) if folder_id else None},
             {"folder": to.path if to is not None else None})
            for case_id, folder_id in left.items()
        ],
    )
    return ids


async def move_cases(db: AsyncSession, project_id: uuid.UUID, case_ids: Sequence[uuid.UUID],
                     to: Optional[TestCaseFolder], actor: User) -> list[uuid.UUID]:
    """Put cases of the project in a folder (``None``: in no folder); answers the ids that moved."""
    if not case_ids:
        return []
    return await _move(db, project_id, _C.id.in_(list(case_ids)), to, actor)


async def move_case(db: AsyncSession, case: ManagedTestCase, to: Optional[TestCaseFolder], actor: User) -> bool:
    """Put one case in a folder, with its audit row and its row in the feed; False when it is there already."""
    target = to.id if to is not None else None
    if case.folder_id == target:
        return False
    was = (await paths_of(db, [case.folder_id])).get(case.folder_id) if case.folder_id is not None else None
    await db.execute(update(_C).where(_C.id == case.id).values(folder_id=target, updated_at=_C.updated_at))
    await audit_event(
        db, "test_case", case.id, case.project_id, "moved", actor,
        old_values={"folder": was}, new_values={"folder": to.path if to is not None else None},
    )
    return True


async def _feed(db: AsyncSession, project_id: uuid.UUID, actor: User, to: Optional[TestCaseFolder], count: int) -> None:
    """One activity row for the cases a folder change moved, as a bulk edit has."""
    if not count:
        return
    await record_activity(
        db, project_id=project_id, event_type="test_case.bulk_changed", actor=ActorRef.from_user(actor),
        entity_id=project_id, entity_type="test_library", entity_label=f"{count} test cases",
        context={"count": count, "change": moved_label(to), "skipped": 0, "not_found": 0},
        changed_fields=["folder_id"],
    )


def moved_label(to: Optional[TestCaseFolder]) -> str:
    return f"folder → {to.path if to is not None else vocab.NO_FOLDER_LABEL}"


# ── folders by path: an import's column, and the first set-up ────────────────


async def ensure_paths(db: AsyncSession, project_id: uuid.UUID, actor: User,
                       paths: Iterable[Sequence[str]]) -> dict[str, TestCaseFolder]:
    """The folder of each path (its names), by path key; the missing ones, and the ones above them, are added."""
    wanted = [list(names) for names in paths if names]
    if not wanted:
        return {}
    tree = await _tree(db, project_id, lock=True)
    found: dict[str, TestCaseFolder] = {}
    added: list[TestCaseFolder] = []
    for names in wanted:
        parent: Optional[TestCaseFolder] = None
        for name in names:
            path = vocab.join(parent.path if parent is not None else None, name)
            folder = tree.by_key.get(vocab.key_of(path))
            if folder is None:
                if len(tree.by_id) >= vocab.MAX_FOLDERS:
                    raise HTTPException(status_code=422, detail=vocab.TOO_MANY)
                folder = _new(project_id, actor, parent, name, path, vocab.key_of(path),
                              (parent.depth if parent is not None else 0) + 1)
                db.add(folder)
                tree.add(folder)
                added.append(folder)
            parent = folder
        assert parent is not None
        found[vocab.key_of_names(names)] = parent
    if added:
        await _flushed(db, added[0].name)
        await audit_events(
            db, _ENTITY, project_id, "created", actor,
            [(folder.id, None, {"path": folder.path}) for folder in added],
        )
    return found


async def missing_paths(db: AsyncSession, project_id: uuid.UUID, paths: Iterable[Sequence[str]]) -> list[str]:
    """The folders :func:`ensure_paths` would add for these paths, a parent before what is in it."""
    wanted = [list(names) for names in paths if names]
    if not wanted:
        return []
    known = set((await _tree(db, project_id)).by_key)
    missing: list[str] = []
    for names in wanted:
        for path in vocab.ancestors(names):
            if vocab.key_of(path) not in known:
                known.add(vocab.key_of(path))
                missing.append(path)
    if missing and len(known) > vocab.MAX_FOLDERS:
        raise HTTPException(status_code=422, detail=vocab.TOO_MANY)
    return sorted(missing, key=lambda path: vocab.key_of(path).split(vocab.SEPARATOR))


async def set_up(db: AsyncSession, project_id: uuid.UUID, actor: User, *, source: str, dry_run: bool) -> dict[str, Any]:
    """Make folders from the suites or feature areas the library has, and put the cases in them (B6).

    Only cases that are in no folder and not retired are looked at. A slash in
    a name makes levels (``api/payments``). A dry run writes nothing and
    answers the same report, so what is shown is what is done.
    """
    column = _C.suite_name if source == vocab.SUITE else _C.feature_area
    rows = (
        await db.execute(
            select(_C.id, column.label("value"))
            .where(_C.project_id == project_id, _C.folder_id.is_(None), _C.status.notin_(sorted(RETIRED_STATES)))
            .order_by(_C.created_at, _C.id)      # of two spellings, the older case's becomes the folder's name
        )
    ).all()
    if len(rows) > vocab.SETUP_MAX_CASES:
        raise HTTPException(status_code=422, detail=vocab.SETUP_TOO_MANY.format(count=f"{len(rows):,}"))
    groups: dict[str, tuple[list[str], list[uuid.UUID]]] = {}
    left_out: dict[str, dict[str, Any]] = {}
    without = 0
    for case_id, value in rows:
        text = (value or "").strip()
        try:
            names = vocab.split_path(text)
        except vocab.FolderNameError as exc:
            entry = left_out.setdefault(text, {"value": text, "cases": 0, "reason": str(exc)})
            entry["cases"] += 1
            continue
        if not names:
            without += 1
            continue
        groups.setdefault(vocab.key_of_names(names), (names, []))[1].append(case_id)
    paths = [names for names, _ids in groups.values()]
    missing = await missing_paths(db, project_id, paths)
    new = {vocab.key_of(path) for path in missing}
    report = {
        "project_id": project_id, "source": source, "dry_run": dry_run,
        "folders": sorted(
            ({"path": vocab.SEPARATOR.join(names), "cases": len(ids), "new": key in new}
             for key, (names, ids) in groups.items()),
            key=lambda entry: vocab.key_of(str(entry["path"])).split(vocab.SEPARATOR),
        ),
        "folders_new": len(missing),
        "cases": sum(len(ids) for _names, ids in groups.values()),
        "without_value": without,
        "left_out": sorted(left_out.values(), key=lambda entry: entry["value"].lower()),
    }
    if dry_run or not groups:
        return report
    folders = await ensure_paths(db, project_id, actor, paths)
    moved = 0
    for key, (_names, ids) in groups.items():
        moved += len(await move_cases(db, project_id, ids, folders[key], actor))
    await record_activity(
        db, project_id=project_id, event_type="test_case.bulk_changed", actor=ActorRef.from_user(actor),
        entity_id=project_id, entity_type="test_library", entity_label=f"{moved} test cases",
        context={"count": moved, "change": f"put in {len(groups)} folders", "skipped": 0, "not_found": 0},
        changed_fields=["folder_id"],
    )
    return report
