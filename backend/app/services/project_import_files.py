"""The files attached to test cases and to results, in a project import (an archive made with Include
attached files).

Of what an archive says about a file, only the bytes are taken as they are:

1. :func:`note_row` and :func:`validate`, in the preflight, before any write. Every row of a table of files
   has exactly one member, ``files/<table>/<source id>.bin``, and every such member a row. The size and the
   SHA-256 a row states are the ones the manifest lists for its member, which the verifier has compared with
   the bytes. Anything else is ``tampered``.
2. :func:`check`, still before any write. Every file meets THIS deployment's rules for an upload: its size
   limit, the types that can be attached, content that is what the name says, the malware scanner. A file
   that fails one is not imported, and the report counts it. A scanner that does not answer fails the import
   (``scanner_unavailable``): where files are scanned, none comes in unscanned.
3. :func:`own_columns`: what a row of an accepted file gets from here and never from the archive. Where it
   is stored, what the scanner said, its type, its cleaned name.
4. :func:`store`, after every row is in and before the commit: the bytes, under the new project's own
   prefixes. ``project_import_history.cleanup_outside_postgres`` removes them if the import does not commit.

One file is held in memory while it is checked, none while it is stored.
"""
from __future__ import annotations

import asyncio
import dataclasses
import re
import uuid
import zipfile
from collections import Counter
from typing import IO, Any, Callable, Mapping, Optional

import structlog

from app.services import malware_scan
from app.services import project_export_vocab as vocab
from app.services import test_case_file_vocab as case_files
from app.services import test_evidence_vocab as words
from app.services.project_export_files import CASE_FILES, MANIFEST_KEY, RESULT_FILES, member_name, member_of
from app.services.safe_archive import UnsafeZipError, member_bytes

_slog = structlog.get_logger(__name__)

_SHA256 = re.compile(r"[0-9a-f]{64}")
_SKIP_ENTITY = re.compile(r"^[a-z_]{1,63}$")
#: Why this deployment does not take a file (``SKIP_REASONS``).
NOT_ALLOWED, TOO_LARGE, MALWARE = "file_not_allowed", "file_too_large", "file_malware"
#: Why a test case names fewer files in the copy (``SKIP_REASONS``).
NOT_IMPORTED = "file_not_imported"
#: Every key of a file starts with its table's prefix, then the new project: ``<prefix><project>/<file>``.
_PREFIXES: Mapping[str, Callable[[object], str]] = {
    CASE_FILES: case_files.project_prefix,
    RESULT_FILES: words.project_prefix,
}

FileKey = tuple[str, uuid.UUID]          # (table, source id)


class FilesRefused(Exception):
    """The files of an archive cannot be imported: ``code`` is an ``ERROR_SENTENCES`` key, ``fmt`` its values.
    ``project_import_service`` turns it into its own refusal."""

    def __init__(self, code: str, **fmt: Any) -> None:
        self.code, self.fmt = code, fmt
        super().__init__(code)


def _tampered(reason: str) -> FilesRefused:
    return FilesRefused("tampered", reason=reason)


@dataclasses.dataclass(frozen=True)
class ArchivedFile:
    """What a row of the archive says about its file."""

    name: str
    size: int
    sha256: str


@dataclasses.dataclass(frozen=True)
class AcceptedFile:
    """A file this deployment takes, and what its row gets from here."""

    name: str             # cleaned as an upload's is
    media_type: str       # by its extension, never the archive's word
    scan_status: str      # this deployment's scanner
    size: int
    sha256: str


@dataclasses.dataclass
class FilesPreflight:
    """The files of an archive, from its rows and its manifest."""

    rows: dict[FileKey, ArchivedFile] = dataclasses.field(default_factory=dict)
    export_skips: dict[tuple[str, str], int] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class FileVerdicts:
    """What :func:`check` decided, before the first write."""

    accepted: dict[FileKey, AcceptedFile] = dataclasses.field(default_factory=dict)
    refused: dict[FileKey, str] = dataclasses.field(default_factory=dict)

    def refusals(self) -> Counter[tuple[str, str]]:
        return Counter((table, reason) for (table, _source), reason in self.refused.items())


def project_prefixes(project_id: object) -> tuple[str, ...]:
    """Where the files of a project are stored: what a failed import empties again."""
    return tuple(prefix(project_id) for prefix in _PREFIXES.values())


def storage_key(table: str, project_id: uuid.UUID, file_id: uuid.UUID) -> str:
    return f"{_PREFIXES[table](project_id)}{file_id}"


# ── 1. the preflight ─────────────────────────────────────────────────────────

def note_row(found: FilesPreflight, table: str, values: Mapping[str, Any]) -> Optional[str]:
    """Keep what a validated row says about its file. Answers what is wrong with the row, if anything."""
    source_id, name, size, digest = (values.get(c) for c in ("id", "file_name", "size_bytes", "sha256"))
    if not isinstance(source_id, uuid.UUID):
        return "id"
    if (table, source_id) in found.rows:
        return "duplicate id"
    if not isinstance(name, str) or not name:
        return "file_name"
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        return "size_bytes"
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        return "sha256"
    found.rows[(table, source_id)] = ArchivedFile(name=name, size=size, sha256=digest)
    return None


def _listed_count(entry: Any, key: str) -> int:
    value = entry.get(key) if isinstance(entry, Mapping) else None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise _tampered("the attached files block is not valid")
    return value


def _export_skips(block: Mapping[str, Any]) -> dict[tuple[str, str], int]:
    """The manifest's ``attached_files.skipped`` (``[{"entity", "reason", "count"}]``): what the export left
    out. A malformed entry is ``tampered``; a reason this deployment has no sentence for is left out."""
    out: dict[tuple[str, str], int] = {}
    entries = block.get("skipped") or []
    if not isinstance(entries, list):
        raise _tampered("the attached files block is not valid")
    for entry in entries:
        entity, reason = (entry.get(k) for k in ("entity", "reason")) if isinstance(entry, Mapping) else (None, None)
        count = _listed_count(entry, "count")
        if not (isinstance(entity, str) and _SKIP_ENTITY.match(entity) and isinstance(reason, str)):
            raise _tampered("the attached files block is not valid")
        if reason in vocab.SKIP_REASONS and count > 0:
            out[(entity, reason)] = out.get((entity, reason), 0) + count
    return out


def validate(zf: zipfile.ZipFile, manifest: Mapping[str, Any], found: FilesPreflight) -> None:
    """On the verified archive, before any write: one member per row and one row per member, each row's size
    and SHA-256 equal to the SIGNED manifest's entry for its member, and the manifest's own count of them."""
    members = {info.filename for info in zf.infolist() if member_of(info.filename) is not None}
    signed: dict[str, tuple[Any, Any]] = {
        str(f.get("name")): (f.get("bytes"), f.get("sha256"))
        for f in manifest.get("files") or [] if isinstance(f, Mapping) and str(f.get("name")) in members
    }
    for (table, source_id), row in found.rows.items():
        member = member_name(table, source_id)
        if member not in members:
            raise _tampered("an attached file is missing")
        if signed.get(member) != (row.size, row.sha256) or zf.getinfo(member).file_size != row.size:
            raise _tampered("an attached file does not match its row")
    if len(members) != len(found.rows):
        raise _tampered("an unexpected member")
    block = manifest.get(MANIFEST_KEY)
    if not isinstance(block, Mapping):
        raise _tampered("the attached files block is not valid")
    listed = (_listed_count(block, "count"), _listed_count(block, "bytes"))
    if listed != (len(found.rows), sum(row.size for row in found.rows.values())):
        raise _tampered("an attached file count differs from the manifest")
    found.export_skips = _export_skips(block)


# ── 2. this deployment's own check ───────────────────────────────────────────

def _content(zf: zipfile.ZipFile, member: str, size: int) -> Optional[bytes]:
    try:
        return member_bytes(zf, zf.getinfo(member), size)
    except (UnsafeZipError, KeyError, OSError, zipfile.BadZipFile):
        return None


async def check(work: IO[bytes], found: FilesPreflight, *, max_bytes: int) -> FileVerdicts:
    """Every file of the archive by this deployment's rules for an upload, before the first write.

    ``max_bytes``: the limit for one file here (``EVIDENCE_MAX_FILE_BYTES``). Raises
    ``FilesRefused("scanner_unavailable")`` when the malware scanner does not answer: nothing is imported.
    """
    verdicts = FileVerdicts()
    if not found.rows:
        return verdicts
    work.seek(0)
    with zipfile.ZipFile(work) as zf:
        for key in sorted(found.rows, key=lambda k: (k[0], str(k[1]))):
            row = found.rows[key]
            name = words.clean_name(row.name)
            known = words.TYPES.get(words.extension_of(name))
            if known is None:
                verdicts.refused[key] = NOT_ALLOWED
                continue
            if row.size > max_bytes:
                verdicts.refused[key] = TOO_LARGE
                continue
            content = await asyncio.to_thread(_content, zf, member_name(*key), row.size)
            if not content or len(content) != row.size or not known[1](content):
                verdicts.refused[key] = NOT_ALLOWED
                continue
            try:
                scan_status = await malware_scan.scan(content)
            except malware_scan.MalwareFound:
                verdicts.refused[key] = MALWARE
                continue
            except malware_scan.ScannerUnavailable:
                raise FilesRefused("scanner_unavailable") from None
            verdicts.accepted[key] = AcceptedFile(
                name=name, media_type=known[0], scan_status=scan_status, size=row.size, sha256=row.sha256,
            )
    _slog.info("project_import_files_checked", accepted=len(verdicts.accepted), refused=len(verdicts.refused))
    return verdicts


# ── 3. the rows ──────────────────────────────────────────────────────────────

def own_columns(
    verdicts: FileVerdicts, table: str, source_id: Any, *, project_id: uuid.UUID,
    new_id: Callable[[uuid.UUID], Optional[uuid.UUID]],
) -> Optional[dict[str, Any]]:
    """The columns a file's row gets from this deployment; None when the file is not imported."""
    accepted = verdicts.accepted.get((table, source_id)) if isinstance(source_id, uuid.UUID) else None
    copy = new_id(source_id) if accepted is not None else None
    if accepted is None or copy is None:
        return None
    return {
        "file_name": accepted.name, "media_type": accepted.media_type, "scan_status": accepted.scan_status,
        "storage_key": storage_key(table, project_id, copy),
    }


def refusal(verdicts: FileVerdicts, table: str, source_id: Any) -> str:
    """Why a file's row is not imported. A file nobody judged is not taken either."""
    return verdicts.refused.get((table, source_id), NOT_ALLOWED) if isinstance(source_id, uuid.UUID) else NOT_ALLOWED


def kept_ids(
    verdicts: FileVerdicts, value: Any, new_id: Callable[[uuid.UUID], Optional[uuid.UUID]],
) -> tuple[Optional[list[str]], int]:
    """The files a test case or a saved version names, as the copy's ids, in order (None when none is left);
    and how many it named that are not imported (not in the archive, or refused here). Anything but a list
    names no file."""
    if not isinstance(value, list):
        return None, 0
    kept: list[str] = []
    dropped = 0
    for item in case_files.ids_of(value):
        try:
            source = uuid.UUID(item)
        except ValueError:
            dropped += 1
            continue
        copy = new_id(source) if (CASE_FILES, source) in verdicts.accepted else None
        if copy is None:
            dropped += 1
        else:
            kept.append(str(copy))
    return kept or None, dropped


# ── 4. the bytes ─────────────────────────────────────────────────────────────

async def store(
    storage: Any, zf: zipfile.ZipFile, verdicts: FileVerdicts, *, project_id: uuid.UUID,
    new_id: Callable[[uuid.UUID], Optional[uuid.UUID]],
) -> tuple[int, int]:
    """Each accepted file from its member into the object store, under the key its row has; the size and the
    SHA-256 of what was read are checked once more. A storage error or a mismatch raises
    ``FilesRefused("object_unreadable")``. Answers ``(files written, bytes written)``."""
    from app.services.project_import_history import _HashingReader

    written = written_bytes = 0
    for key in sorted(verdicts.accepted, key=lambda k: (k[0], str(k[1]))):
        table, source_id = key
        accepted = verdicts.accepted[key]
        copy = new_id(source_id)
        if copy is None:
            raise FilesRefused("object_unreadable", error_type="NoFileId")
        reader = _HashingReader(zf, member_name(table, source_id))
        try:
            await storage.put_object_stream(
                storage_key(table, project_id, copy), reader, size=accepted.size, content_type=accepted.media_type,
            )
        except Exception as exc:  # noqa: BLE001 - only the error TYPE reaches the job row
            raise FilesRefused("object_unreadable", error_type=type(exc).__name__) from None
        finally:
            reader.close()
        if reader.size != accepted.size or reader.digest.hexdigest() != accepted.sha256:
            raise FilesRefused("object_unreadable", error_type="DigestMismatch")
        written += 1
        written_bytes += reader.size
    _slog.info("project_import_files_written", project_id=str(project_id), files=written, bytes=written_bytes)
    return written, written_bytes
