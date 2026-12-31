"""Hardened in-memory ZIP extraction for uploaded report archives (MRU-11/12/10).

Real Allure uploads are a ZIP of a results directory. Untrusted ZIPs are an
attack surface — zip-bombs (huge decompression from tiny input), zip-slip
(``../`` path traversal), symlink entries, and nested archives. This module
extracts a ZIP to an in-memory ``{name: bytes}`` map with strict, enforced
limits and NEVER writes to disk.

Design (from the MRU-11 spike):
  * Stream each entry through ``ZipExtFile.read(chunk)`` with a running byte cap
    — never trust ``ZipInfo.file_size`` (the central-directory value can lie).
    Only a stored or a deflated entry can be read that way (``BOUNDED_METHODS``,
    ``member_chunks``), so an entry packed with another method is refused.
  * Reject absolute / drive / UNC / ``..`` paths and non-regular (symlink)
    entries before reading a single byte.
  * Reject nested archives (a ``.zip`` entry or one whose first bytes are the
    ZIP magic) — no recursive inflation. ``scan_zip`` alone can be told which
    members a caller copies as the bytes they are and never unpacks
    (``may_be_archive``, ``may_exceed_ratio``); every other check applies to them.
  * Each violation raises ``UnsafeZipError(code, message)`` so the upload path
    can record a structured ``error.code`` in the status record.
"""
from __future__ import annotations

import copy
import hashlib
import io
import posixpath
import stat
import struct
import zipfile
import zlib
from contextlib import closing
from dataclasses import dataclass
from typing import IO, Callable, Generator, Optional

# Defaults — the caller (worker) may override from settings. Compressed wire
# size is already capped upstream by _read_upload_bounded (50 MB); these bound
# the *decompressed* footprint.
DEFAULT_MAX_TOTAL_UNCOMPRESSED = 200 * 1024 * 1024   # 200 MB across the archive
DEFAULT_MAX_ENTRIES = 5000
DEFAULT_MAX_ENTRY_UNCOMPRESSED = 50 * 1024 * 1024    # 50 MB per entry
DEFAULT_MAX_RATIO = 100                               # uncompressed/compressed
_READ_CHUNK = 1024 * 1024
_ZIP_MAGIC = b"PK\x03\x04"


class UnsafeZipError(Exception):
    """Raised when an archive violates a safety limit. ``code`` is a stable,
    user-facing slug (e.g. ``zip_bomb``, ``unsafe_path``)."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def looks_like_zip(raw: bytes) -> bool:
    """True if the bytes start with any ZIP local/central/spanned signature."""
    return raw[:4] in (_ZIP_MAGIC, b"PK\x05\x06", b"PK\x07\x08")


def _is_unsafe_path(name: str) -> bool:
    """Reject absolute, drive-letter, UNC, and ``..`` traversal entry names."""
    if not name:
        return True
    if name.startswith("/") or name.startswith("\\"):
        return True
    if len(name) >= 2 and name[1] == ":":  # C:\ drive letter
        return True
    if name.startswith("//") or name.startswith("\\\\"):  # UNC
        return True
    # A backslash is a separator to the tools that write it (older Windows
    # archivers), so ``..\\..\\x`` is traversal as much as ``../../x`` is.
    norm = posixpath.normpath(name.replace("\\", "/"))
    return norm == ".." or norm.startswith("../") or "/../" in norm or norm.startswith("/")


_EOCD_SIGNATURE = b"PK\x05\x06"
_EOCD64_LOCATOR_SIGNATURE = b"PK\x06\x07"
_EOCD64_SIGNATURE = b"PK\x06\x06"
_CENTRAL_ENTRY_SIGNATURE = b"PK\x01\x02"
_EOCD_SIZE = 22
_EOCD64_SIZE = 56
_EOCD64_LOCATOR_SIZE = 20
_CENTRAL_ENTRY_SIZE = 46
_MAX_COMMENT = 0xFFFF


def _refuse_oversized_directory(fileobj: IO[bytes], max_entries: int) -> None:
    """Refuse an archive whose central directory lists more than ``max_entries``.

    ``zipfile.ZipFile()`` builds an object for every entry before a caller can
    count them: an upload of 47 MB that lists a million entries cost several
    seconds and some 450 MB before it was refused. This walks the directory's
    fixed-size headers itself, reads nothing else, and stops one past the limit.

    The count the archive declares is not trusted; the entries are counted. An
    archive this cannot make sense of is left to ``zipfile``, which reads the
    same bytes and reports ``bad_zip``. The position of ``fileobj`` is restored.

    An archive can name its directory in more than one place, and which one
    ``zipfile`` reads depends on its version (``zipfile._EndRecData`` and
    ``_EndRecData64``): the end record at the very end or the last one in the
    tail; the plain record's sizes or those of a ZIP64 record, which is looked
    for where its locator says and directly before the locator. Every directory
    so named is counted, so no order has to match. A count of one of them only
    let through a ZIP64 record further from the end than the tail read here, and
    an end record with a second signature written inside it.
    """
    start = fileobj.tell()
    try:
        size = fileobj.seek(0, io.SEEK_END)
        tail_start = max(0, size - (_EOCD_SIZE + _MAX_COMMENT))
        fileobj.seek(tail_start)
        tail = fileobj.read(size - tail_start)
        for at in sorted({len(tail) - _EOCD_SIZE, tail.rfind(_EOCD_SIGNATURE)}):
            if at < 0 or len(tail) - at < _EOCD_SIZE or tail[at : at + 4] != _EOCD_SIGNATURE:
                continue
            record_at = tail_start + at
            _count_directory(fileobj, record_at, int.from_bytes(tail[at + 12 : at + 16], "little"), max_entries)
            locator_at = record_at - _EOCD64_LOCATOR_SIZE
            if locator_at < 0:
                continue
            fileobj.seek(locator_at)
            locator = fileobj.read(_EOCD64_LOCATOR_SIZE)
            if locator[:4] != _EOCD64_LOCATOR_SIGNATURE:
                continue
            # ZIP64: the real sizes are in a record of its own. It need not be near the end:
            # "extensible data" of any length may sit between it and its locator.
            last_start = locator_at - _EOCD64_SIZE
            for record64_at in sorted({int.from_bytes(locator[8:16], "little"), last_start}):
                if not 0 <= record64_at <= last_start:
                    continue
                fileobj.seek(record64_at)
                record64 = fileobj.read(_EOCD64_SIZE)
                if record64[:4] == _EOCD64_SIGNATURE:
                    _count_directory(fileobj, record64_at, int.from_bytes(record64[40:48], "little"), max_entries)
    except (OSError, ValueError):
        return
    finally:
        fileobj.seek(start)


def _count_directory(fileobj: IO[bytes], directory_end: int, directory_size: int, max_entries: int) -> None:
    """Walk the entry headers of the directory that ends at ``directory_end``; refuse one past the limit."""
    position = directory_end - directory_size
    if position < 0:
        return
    entries = 0
    while position + _CENTRAL_ENTRY_SIZE <= directory_end:
        fileobj.seek(position)
        header = fileobj.read(_CENTRAL_ENTRY_SIZE)
        if len(header) < _CENTRAL_ENTRY_SIZE or header[:4] != _CENTRAL_ENTRY_SIGNATURE:
            return
        entries += 1
        if entries > max_entries:
            raise UnsafeZipError(
                "too_many_entries",
                f"Archive has more than {max_entries} entries; the limit is {max_entries}.",
            )
        position += (
            _CENTRAL_ENTRY_SIZE
            + int.from_bytes(header[28:30], "little")
            + int.from_bytes(header[30:32], "little")
            + int.from_bytes(header[32:34], "little")
        )


#: What reading a damaged or unsupported member raises. Reported as ``bad_zip``:
#: the bare exception reached the uploader as a parse error with a ``ZipInfo`` in it.
#: ``ValueError`` / ``OverflowError`` / ``OSError``: a local header offset that leads out of the file.
_UNREADABLE_MEMBER = (
    zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError,
    ValueError, OverflowError, OSError, struct.error,
)

#: What opening a damaged archive raises. ``NotImplementedError``: a version of
#: the format that ``zipfile`` does not read.
_UNREADABLE_ARCHIVE = (
    zipfile.BadZipFile, OSError, EOFError, ValueError, OverflowError, NotImplementedError, struct.error,
)


#: The packing methods an entry may use. ``ZipExtFile.read(n)`` stops a stored
#: or a deflated entry at ``n`` bytes on every Python. For bzip2, LZMA and
#: Zstandard that depends on the Python: up to 3.14.7 (and 3.11.15, 3.12.13,
#: 3.13.14) it hands everything it has read to a decompressor that has no
#: limit, so one ``read(n)`` of such an entry can return, and allocate,
#: gigabytes from a few kilobytes of upload; from 3.14.8 (and in 3.11.18,
#: 3.12.16, 3.13.18) it stops at ``n``. An LZMA entry also states the size of
#: its own dictionary, up to 4 GB, and its decoder asks for that much at the
#: first read on any Python. The bound here is not to rest on which Python
#: runs, so such an entry is refused before a decoder is made for it.
BOUNDED_METHODS = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})

_UNREADABLE_ENTRY = "An entry of the archive could not be read."
_UNSUPPORTED_METHOD = (
    "An entry of the archive is packed with a method that is not read here (only Deflate is). "
    "Pack the archive again as an ordinary ZIP."
)


def member_chunks(
    zf: zipfile.ZipFile, zi: zipfile.ZipInfo, *, unreadable: str = _UNREADABLE_ENTRY,
) -> Generator[bytes, None, None]:
    """What an entry HOLDS, in pieces of at most ``_READ_CHUNK`` bytes.

    The size an archive states for an entry is only what ``zipfile`` cuts the
    result to. ``ZipFile.read(name)`` unpacks everything the entry holds first:
    one that states 100 bytes and holds 30 MB costs 30 MB. So nothing here goes
    by the stated size. The entry is read in pieces, each of them bounded, and
    it is opened as if it stated ONE BYTE MORE than it does: an entry that
    gives that byte holds more than it states, and is refused before a reader
    that trusts the stated size meets it.

    ``UnsafeZipError``: ``unsupported_compression`` for an entry packed with a
    method outside ``BOUNDED_METHODS``; ``bad_zip``, with the sentence
    ``unreadable``, for one that is encrypted, damaged (its checksum is
    compared when the last piece is read) or holds more than it states.

    Close the iterator when leaving it early (``contextlib.closing``).
    """
    if zi.compress_type not in BOUNDED_METHODS:
        raise UnsafeZipError("unsupported_compression", _UNSUPPORTED_METHOD)
    one_more = copy.copy(zi)
    one_more.file_size = zi.file_size + 1
    held = 0
    try:
        with zf.open(one_more) as src:
            while chunk := src.read(_READ_CHUNK):
                held += len(chunk)
                if held > zi.file_size:
                    raise UnsafeZipError("bad_zip", unreadable)
                yield chunk
    except _UNREADABLE_MEMBER as exc:
        raise UnsafeZipError("bad_zip", unreadable) from exc


def member_bytes(zf: zipfile.ZipFile, zi: zipfile.ZipInfo, limit: int) -> bytes:
    """An entry whole, when it holds at most ``limit`` bytes; never more than that is unpacked.

    ``UnsafeZipError``: ``zip_bomb`` when it states more, and what
    ``member_chunks`` raises (which covers an entry that holds more than it states).
    """
    if zi.file_size > limit:
        raise UnsafeZipError("zip_bomb", f"An entry of the archive exceeds {limit} bytes uncompressed.")
    with closing(member_chunks(zf, zi)) as chunks:
        return b"".join(chunks)


def measure_zip(source: IO[bytes], *, max_total: int, max_entries: int) -> int:
    """How many bytes the archive unpacks to, found by unpacking it once, in pieces that are dropped.

    For a file that another library opens by itself: a workbook, a Word
    document. Such a library reads a part with ``ZipFile.read(name)``, which
    unpacks all that the part holds and only then cuts it to the stated size,
    so adding up the stated sizes bounds nothing. After this returns, every
    entry is stored or deflated and holds no more than it states, and the
    stated sizes add up to at most ``max_total``: whoever opens the same bytes
    next, and however it reads them, unpacks no more than ``max_total``.

    The directory is counted before ``zipfile`` builds an object for each of
    its entries. The stated total is compared first, so an honest archive that
    is too large is refused without being unpacked.

    ``UnsafeZipError``: ``too_many_entries``, ``zip_too_large``,
    ``unsupported_compression``, and ``bad_zip`` for a file that is no ZIP or
    has an entry ``member_chunks`` refuses. The position of ``source`` is not kept.
    """
    _refuse_oversized_directory(source, max_entries)
    try:
        zf = zipfile.ZipFile(source)
    except _UNREADABLE_ARCHIVE as exc:
        raise UnsafeZipError("bad_zip", "The file is not a valid ZIP archive.") from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise UnsafeZipError(
                "too_many_entries", f"Archive has {len(infos)} entries; the limit is {max_entries}.",
            )
        if sum(zi.file_size for zi in infos) > max_total:
            raise UnsafeZipError("zip_too_large", f"Archive exceeds {max_total} bytes uncompressed.")
        held = 0
        for zi in infos:
            with closing(member_chunks(zf, zi)) as chunks:
                held += sum(len(chunk) for chunk in chunks)
    return held


def safe_extract_zip(
    raw: bytes,
    *,
    max_total: int = DEFAULT_MAX_TOTAL_UNCOMPRESSED,
    max_entries: int = DEFAULT_MAX_ENTRIES,
    max_entry: int = DEFAULT_MAX_ENTRY_UNCOMPRESSED,
    max_ratio: int = DEFAULT_MAX_RATIO,
    skip_name: Optional[Callable[[str], bool]] = None,
) -> dict[str, bytes]:
    """Extract a ZIP from ``raw`` bytes to ``{normalized_name: content}``.

    ``skip_name(name)`` (optional) is consulted per entry BEFORE any bytes are
    read — matching entries (e.g. ``__MACOSX``/dotfile noise) are ignored
    entirely, so they don't decompress or count toward the size budget.

    Raises ``UnsafeZipError`` on any limit/safety violation.
    """
    source = io.BytesIO(raw)
    _refuse_oversized_directory(source, max_entries)
    try:
        zf = zipfile.ZipFile(source)
    except _UNREADABLE_ARCHIVE as exc:
        raise UnsafeZipError("bad_zip", "The file is not a valid ZIP archive.") from exc

    infos = zf.infolist()
    if len(infos) > max_entries:
        raise UnsafeZipError(
            "too_many_entries",
            f"Archive has {len(infos)} entries; the limit is {max_entries}.",
        )

    out: dict[str, bytes] = {}
    running_total = 0

    for zi in infos:
        name = zi.filename
        if zi.is_dir():
            continue
        if skip_name is not None and skip_name(name):
            continue  # noise (e.g. __MACOSX/dotfiles) — never read/decompress
        if _is_unsafe_path(name):
            raise UnsafeZipError("unsafe_path", f"Unsafe entry path: {name!r}")

        # Reject symlinks / devices. The unix mode is the high 16 bits of
        # external_attr. Only inspect the file-TYPE bits (S_IFMT): when they're
        # present and not a regular file it's a symlink/device → reject. Entries
        # with no type bits (DOS attrs, e.g. writestr's 0o600) are allowed.
        mode = (zi.external_attr >> 16) & 0xFFFF
        if stat.S_IFMT(mode) and not stat.S_ISREG(mode):
            raise UnsafeZipError("unsafe_path", f"Non-regular (symlink?) entry: {name!r}")

        if zi.flag_bits & 0x1:
            raise UnsafeZipError("bad_zip", "The archive has an encrypted entry.")

        entry_total = 0
        buf = bytearray()
        first = True
        with closing(member_chunks(zf, zi)) as chunks:
            for chunk in chunks:
                if first:
                    if name.lower().endswith(".zip") or chunk[:4] == _ZIP_MAGIC:
                        raise UnsafeZipError("nested_zip", f"Nested archives are not allowed: {name!r}")
                    first = False
                entry_total += len(chunk)
                running_total += len(chunk)
                if entry_total > max_entry:
                    raise UnsafeZipError("zip_bomb", f"Entry exceeds {max_entry} bytes uncompressed: {name!r}")
                if running_total > max_total:
                    raise UnsafeZipError("zip_too_large", f"Archive exceeds {max_total} bytes uncompressed.")
                buf.extend(chunk)

        comp = zi.compress_size or 0
        if comp > 0 and entry_total / comp > max_ratio:
            raise UnsafeZipError(
                "zip_bomb",
                f"Compression ratio {entry_total // comp}x exceeds {max_ratio}x: {name!r}",
            )

        out[posixpath.normpath(name)] = bytes(buf)

    return out


# ── W24 ADM-05: a streaming scan that keeps no member bytes ──────────────────


@dataclass(frozen=True)
class ScannedMember:
    """One regular member of a scanned archive: its RAW entry name (never
    normalised, never used as a filesystem path), its uncompressed size as
    actually read, and the SHA-256 of those bytes."""

    name: str
    size: int
    sha256: str


def scan_zip(
    fileobj: IO[bytes],
    *,
    max_total: int,
    max_entries: int,
    max_entry: int,
    max_ratio: int,
    may_be_archive: Optional[Callable[[str], bool]] = None,
    may_exceed_ratio: Optional[Callable[[str], bool]] = None,
) -> list[ScannedMember]:
    """Scan a seekable ZIP file object with ``safe_extract_zip``'s checks.

    The SAME checks in the SAME order with the SAME ``UnsafeZipError`` codes
    (``bad_zip``, ``too_many_entries``, ``unsafe_path``, ``nested_zip``,
    ``zip_bomb``, ``zip_too_large``, ``unsupported_compression``), but each member is streamed ONCE through
    SHA-256 and its bytes are dropped chunk by chunk — nothing is kept, so a
    50 MiB upload holding 1 GiB of JSONL costs one read chunk of memory.

    Directory entries are skipped like ``safe_extract_zip`` skips them (they
    still count toward ``max_entries``). Two additions a caller can only gain
    from: an encrypted member and a member whose compressed stream is corrupt
    raise ``bad_zip`` instead of a bare ``RuntimeError`` / ``zlib.error``.

    The messages carry entry POSITIONS, never entry names: an archive is
    attacker-controlled, and a name may end up in a job's error sentence.

    Two checks can be left out for members that the caller names, by their RAW
    entry name, and for those only. Both are for a member the caller copies as
    the bytes it is and never unpacks or parses (a file a test run attached):

    * ``may_be_archive(name)`` true: the member may itself be a ZIP. The
      nested-archive rule guards a reader that would unpack what it finds
      inside; a member that is only copied is not unpacked.
    * ``may_exceed_ratio(name)`` true: the member may deflate better than
      ``max_ratio``. A log of one repeated line does, 300 times and more. What
      bounds such a member is its size: ``max_entry`` and ``max_total`` are
      counted on the bytes read, whatever the ratio.

    Every other check applies to such a member as to any other: its path, its
    type, encryption, the packing method, that it holds no more than it states,
    ``max_entry``, ``max_total`` and the entry count. Without the two arguments
    nothing is left out.
    """
    _refuse_oversized_directory(fileobj, max_entries)
    try:
        zf = zipfile.ZipFile(fileobj)
    except _UNREADABLE_ARCHIVE as exc:
        raise UnsafeZipError("bad_zip", "The file is not a valid ZIP archive.") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise UnsafeZipError(
                "too_many_entries",
                f"Archive has {len(infos)} entries; the limit is {max_entries}.",
            )

        scanned: list[ScannedMember] = []
        running_total = 0
        for position, zi in enumerate(infos, start=1):
            name = zi.filename
            if zi.is_dir():
                continue
            if _is_unsafe_path(name):
                raise UnsafeZipError("unsafe_path", f"Entry {position} has an unsafe path.")
            mode = (zi.external_attr >> 16) & 0xFFFF
            if stat.S_IFMT(mode) and not stat.S_ISREG(mode):
                raise UnsafeZipError("unsafe_path", f"Entry {position} is not a regular file (symlink?).")
            if zi.flag_bits & 0x1:
                raise UnsafeZipError("bad_zip", f"Entry {position} is encrypted.")

            digest = hashlib.sha256()
            entry_total = 0
            first = True
            copied_whole = may_be_archive is not None and may_be_archive(name)
            with closing(member_chunks(zf, zi, unreadable=f"Entry {position} could not be read.")) as chunks:
                for chunk in chunks:
                    if first:
                        if not copied_whole and (name.lower().endswith(".zip") or chunk[:4] == _ZIP_MAGIC):
                            raise UnsafeZipError(
                                "nested_zip", f"Entry {position} is a nested archive; nested archives are not allowed."
                            )
                        first = False
                    entry_total += len(chunk)
                    running_total += len(chunk)
                    if entry_total > max_entry:
                        raise UnsafeZipError(
                            "zip_bomb", f"Entry {position} exceeds {max_entry} bytes uncompressed."
                        )
                    if running_total > max_total:
                        raise UnsafeZipError("zip_too_large", f"Archive exceeds {max_total} bytes uncompressed.")
                    digest.update(chunk)

            comp = zi.compress_size or 0
            if comp > 0 and entry_total / comp > max_ratio and not (
                may_exceed_ratio is not None and may_exceed_ratio(name)
            ):
                raise UnsafeZipError(
                    "zip_bomb",
                    f"Entry {position} has a compression ratio of {entry_total // comp}x; the limit is {max_ratio}x.",
                )
            scanned.append(ScannedMember(name=name, size=entry_total, sha256=digest.hexdigest()))

    return scanned


# ── the ratio, from the side of a writer ─────────────────────────────────────

_DEFLATE_PIECE = 256 * 1024


def deflates_past(data: bytes, max_ratio: int) -> bool:
    """True when ``zipfile`` would deflate ``data`` to less than one ``max_ratio``-th of its size.

    For a WRITER whose archive a scan with that ``max_ratio`` has to accept: a
    member that deflates this well is what the scan refuses as a ``zip_bomb``,
    so the writer stores it uncompressed instead (ratio 1). It is the stream
    ``zipfile`` writes for a ``ZIP_DEFLATED`` member at its default level (raw
    Deflate), and the scan's own comparison on the size that stream has, so the
    two agree on every member (pinned by ``tests/test_safe_archive_scan.py``;
    ``tests/test_project_export_service.py`` pins that the project export's
    archive is written with that same packing).

    Ordinary data costs a few per cent of one pass: the count stops as soon as
    the output is already too large for the ratio to be passed.
    """
    size = len(data)
    if size == 0:
        return False
    compressor = zlib.compressobj(zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -zlib.MAX_WBITS)
    view = memoryview(data)
    packed = 0
    for start in range(0, size, _DEFLATE_PIECE):
        packed += len(compressor.compress(view[start : start + _DEFLATE_PIECE]))
        if packed * max_ratio >= size:
            return False
    packed += len(compressor.flush())
    return size > packed * max_ratio
