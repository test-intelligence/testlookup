"""The files attached to test cases and to results, in a project export (Include attached files).

An export with them writes each file as one member, ``files/<table>/<source id>.bin``, and the file's row
under ``entities/<table>/``. The member is stored as it is, never compressed, so the import's limit on how
far a member may unpack cannot refuse a file for what it holds.

A row is written only after its file was read whole and found to be what the row says, by size and SHA-256.
A file that is missing, cannot be read or is not the one its row describes is left out together with its
row, and counted in the manifest (``attached_files.skipped``); the import's report repeats the count. Of the files of
test cases only those travel that a test case or a saved version names: an upload whose form was never
saved is the nightly task's to remove, here and in a copy.

One file is held in memory while it is checked. No attached file is larger than
``ATTACHED_FILE_MAX_BYTES``, the most ``EVIDENCE_MAX_FILE_BYTES`` can be set to; a row that says otherwise
is left out unread.

Reads only: the snapshot session for the rows, the object store for the bytes.
"""
from __future__ import annotations

import hashlib
import re
import uuid
from collections import Counter
from dataclasses import dataclass
from typing import Any, AsyncGenerator, Awaitable, Callable, Optional

import structlog
from sqlalchemy import func, select

from app.services import project_export_vocab as vocab
from app.services.project_export_entities import FILE_TABLES
from app.services.test_case_file_vocab import ids_in

_slog = structlog.get_logger(__name__)

#: The manifest's block of an export with the attached files (``files`` is the list of the archive's members).
MANIFEST_KEY = "attached_files"
CASE_FILES = "test_case_files"
RESULT_FILES = "test_plan_run_evidence"
_MEMBER = re.compile(vocab.FILE_MEMBER_RE)
#: Why the export left a file out (``SKIP_REASONS``).
UNREADABLE = "file_unreadable"

#: What a row's companion answers: the member to write before the row, or None to leave the row out.
Companion = Callable[[dict[str, Any]], Awaitable[Optional[tuple[str, Any]]]]
#: Read with a file's row so that its bytes can be found, and taken out of the row before it is written:
#: where a deployment keeps a file is its own, and no archive says it.
KEY_COLUMN = "storage_key"


def member_name(table: str, file_id: object) -> str:
    """The member that holds a file's bytes: its table and its SOURCE id, never where it is stored."""
    return f"files/{table}/{file_id}.bin"


def member_of(name: str) -> Optional[tuple[str, uuid.UUID]]:
    """``(table, source id)`` of a file member; None for any other name."""
    match = _MEMBER.fullmatch(name)
    return (match["table"], uuid.UUID(match["id"])) if match else None


@dataclass(frozen=True)
class FilePlan:
    """What an export with attached files found BEFORE its first member, on the export's snapshot."""

    count: int                    # the files that would travel
    bytes: int                    # what their rows say they hold
    named: frozenset[str]         # the ids of the files that a test case or a saved version names


def _table(name: str) -> Any:
    from app.models.postgres import Base

    return Base.metadata.tables[name]


async def _named_by_cases(db: Any, project_id: uuid.UUID) -> frozenset[str]:
    """Every file that a test case of the project, or a saved version of one, names."""
    cases, versions = _table("managed_test_cases"), _table("test_case_versions")
    of_cases = select(cases.c.file_ids).where(cases.c.project_id == project_id, cases.c.file_ids.is_not(None))
    of_versions = select(versions.c.file_ids).where(
        versions.c.test_case_id.in_(select(cases.c.id).where(cases.c.project_id == project_id)),
        versions.c.file_ids.is_not(None),
    )
    named: set[str] = set()
    for statement in (of_cases, of_versions):
        named |= ids_in((await db.scalars(statement)).all())
    return frozenset(named)


async def plan_files(db: Any, project_id: uuid.UUID, *, plan_runs: bool) -> FilePlan:
    """How many files would travel and how much they hold, from their rows alone; no file is read."""
    named = await _named_by_cases(db, project_id)
    count = size = 0
    files = _table(CASE_FILES)
    held = await db.execute(select(files.c.id, files.c.size_bytes).where(files.c.project_id == project_id))
    for file_id, size_bytes in held.all():
        if str(file_id) in named:
            count += 1
            size += int(size_bytes or 0)
    if plan_runs:
        evidence = _table(RESULT_FILES)
        counted = (await db.execute(
            select(func.count(), func.coalesce(func.sum(evidence.c.size_bytes), 0))
            .where(evidence.c.project_id == project_id)
        )).all()
        if counted:
            count += int(counted[0][0] or 0)
            size += int(counted[0][1] or 0)
    return FilePlan(count=count, bytes=size, named=named)


def precheck(files: FilePlan, *, objects: Any = None) -> None:
    """Before any member: refuse ``files_too_large`` when the files (with the run history's stored objects,
    when the export carries both) pass the member limit or the size limit of an archive. The export never
    builds 2 GB to find out."""
    from app.services.project_export_history import MEMBER_MARGIN
    from app.services.project_export_service import ProjectExportFailed

    members = files.count + (int(objects.count) if objects is not None else 0)
    size = files.bytes + (int(objects.bytes) if objects is not None else 0)
    if members + MEMBER_MARGIN > vocab.HISTORY_MAX_MEMBERS or size > vocab.HISTORY_EXPORT_MAX_BYTES:
        raise ProjectExportFailed("files_too_large")


async def _read(storage: Any, key: str, expected: int) -> Optional[bytes]:
    """The stored bytes, or None when there are more than the row says (reading stops there)."""
    held = bytearray()
    stream = storage.stream_object(key)
    try:
        async for piece in stream:
            held += piece
            if len(held) > expected:
                return None
    finally:
        aclose = getattr(stream, "aclose", None)
        if aclose is not None:
            await aclose()
    return bytes(held)


async def _chunks(content: bytes) -> AsyncGenerator[bytes, None]:
    for start in range(0, len(content), vocab.OBJECT_CHUNK_BYTES):
        yield content[start:start + vocab.OBJECT_CHUNK_BYTES]


def companion(
    storage: Any, table: str, *, named: Optional[frozenset[str]], stats: dict[str, Any],
) -> Companion:
    """The companion of ``table``'s rows: the file of each row as a stored member, read and checked first.

    ``named``: for the files of test cases, the ids a case or a version names; a row outside it is left out
    without a word. A file that cannot be read, or is not what its row says, is left out and counted in
    ``stats["files"]["skipped"]``. Fills ``stats["files"]["count"]`` / ``["bytes"]`` with what was written.
    The row arrives with its ``KEY_COLUMN`` and leaves without it.
    """
    from app.services.compliance_pack_service import StreamedMember

    if table not in FILE_TABLES:
        raise ValueError(f"{table} holds no files")
    block = stats.setdefault("files", {})
    block.setdefault("count", 0)
    block.setdefault("bytes", 0)
    skipped: Counter[tuple[str, str]] = block.setdefault("skipped", Counter())

    async def of_row(raw: dict[str, Any]) -> Optional[tuple[str, Any]]:
        file_id, key = raw["id"], raw.pop(KEY_COLUMN, None)
        if named is not None and str(file_id) not in named:
            return None
        size = int(raw.get("size_bytes") or 0)
        content: Optional[bytes] = None
        if key and 0 < size <= vocab.ATTACHED_FILE_MAX_BYTES:
            try:
                content = await _read(storage, str(key), size)
            except Exception as exc:  # noqa: BLE001 - a file that cannot be read is left out, the export goes on
                _slog.warning("project_export_file_unreadable", table=table, file_id=str(file_id),
                              error_type=type(exc).__name__)
        if content is None or len(content) != size or hashlib.sha256(content).hexdigest() != raw.get("sha256"):
            skipped[(table, UNREADABLE)] += 1
            return None
        block["count"] += 1
        block["bytes"] += size
        return member_name(table, file_id), StreamedMember(chunks=_chunks(content), stored=True)

    return of_row


def files_block(stats: dict[str, Any]) -> dict[str, Any]:
    """The manifest's ``attached_files``: how many files the archive holds, their bytes, and what was left out
    and why."""
    block = stats.get("files") or {}
    skipped: Counter[tuple[str, str]] = block.get("skipped") or Counter()
    return {
        "count": int(block.get("count") or 0),
        "bytes": int(block.get("bytes") or 0),
        "skipped": [
            {"entity": entity, "reason": reason, "count": count}
            for (entity, reason), count in sorted(skipped.items()) if count
        ],
    }
