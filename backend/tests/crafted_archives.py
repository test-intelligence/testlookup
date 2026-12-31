"""Archives that state one size for an entry and hold another, and the memory a call takes.

For the tests of everything that opens an uploaded archive. ``zipfile`` cuts an
entry to the size the archive states only AFTER it has unpacked all that the
entry holds, so a crafted archive costs what it holds, not what it states. Such
an archive is refused quickly either way; what differs is how much was unpacked
first. So these tests measure memory (``tracemalloc``), never time.

The sizes are absolute numbers on purpose: an entry here holds ``HELD`` bytes,
and a reader that is bounded stays under ``BOUND`` whatever its own chunk size is.
"""
from __future__ import annotations

import io
import random
import struct
import tracemalloc
import zipfile
import zlib
from typing import Any, Callable, Optional

MB = 1024 * 1024
#: What a crafted entry holds, and the size its archive states for it.
HELD = 32 * MB
STATED = 100
#: The most a reader may hold at once while it refuses (or reads) such an archive: a few read chunks.
#: Before the fix the same calls held between one and three times ``HELD``.
BOUND = 8 * MB

_LOCAL, _CENTRAL, _END = b"PK\x03\x04", b"PK\x01\x02", b"PK\x05\x06"


def packing_methods() -> dict[str, int]:
    """Every packing method this Python's ``zipfile`` can write, by name: asked of the module, not listed here."""
    found: dict[str, int] = {}
    for constant, value in sorted(vars(zipfile).items()):
        if not constant.startswith("ZIP_") or not isinstance(value, int):
            continue
        try:
            with zipfile.ZipFile(io.BytesIO(), "w") as archive:
                archive.writestr(zipfile.ZipInfo("probe"), b"probe", compress_type=value)
        except (NotImplementedError, RuntimeError, ValueError):   # ZIP_FILECOUNT_LIMIT and the like: no method
            continue
        found[constant.removeprefix("ZIP_").lower()] = value
    return found


#: The methods whose entries are not read (``safe_archive.BOUNDED_METHODS`` has the two that are): bzip2 and
#: LZMA, and Zstandard from Python 3.14. One bounded read of such an entry is bounded only on a recent Python.
UNBOUNDED_METHODS = {
    name: method for name, method in packing_methods().items()
    if method not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
}


def archive_of(entries: dict[str, bytes], method: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            archive.writestr(zipfile.ZipInfo(name), data, compress_type=method)
    return buffer.getvalue()


def restated(raw: bytes, name: str, size: int, *, checksum_of: Optional[bytes] = None) -> bytes:
    """``raw`` with ``size`` as the stated (unpacked) size of the entry ``name``.

    The four bytes are overwritten in both places an archive states them: the
    entry's local header (offset 22) and its directory record (offset 24).
    ``checksum_of``: state the CRC-32 of these bytes too, the way a crafted
    archive hides that what it states is not what it holds.
    """
    out = bytearray(raw)
    wanted = name.encode("utf-8")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        local = archive.getinfo(name).header_offset
    assert out[local:local + 4] == _LOCAL
    end = out.rfind(_END)
    size_of_directory, record = struct.unpack_from("<LL", out, end + 12)
    stop, rewritten = record + size_of_directory, 0
    while record < stop:
        assert out[record:record + 4] == _CENTRAL
        name_length, extra_length, comment_length = struct.unpack_from("<HHH", out, record + 28)
        if bytes(out[record + 46:record + 46 + name_length]) == wanted:
            if checksum_of is not None:
                struct.pack_into("<L", out, record + 16, zlib.crc32(checksum_of))
            struct.pack_into("<L", out, record + 24, size)
            rewritten += 1
        record += 46 + name_length + extra_length + comment_length
    assert rewritten == 1, f"{name} is listed {rewritten} times"
    if checksum_of is not None:
        struct.pack_into("<L", out, local + 14, zlib.crc32(checksum_of))
    struct.pack_into("<L", out, local + 22, size)
    with zipfile.ZipFile(io.BytesIO(bytes(out))) as archive:       # the archive now says what was asked
        assert archive.getinfo(name).file_size == size
    return bytes(out)


def with_entry(raw: bytes, name: str, payload: bytes, method: int = zipfile.ZIP_DEFLATED, *,
               stated: Optional[int] = None, checksum_of: Optional[bytes] = None) -> bytes:
    """``raw`` copied entry by entry, with ``name`` holding ``payload`` packed by ``method`` (added when new).

    ``stated`` / ``checksum_of``: what the archive then states for it (:func:`restated`).
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(buffer, "w") as target:
        for info in source.infolist():
            if info.filename != name:
                target.writestr(info.filename, source.read(info), compress_type=zipfile.ZIP_DEFLATED)
        target.writestr(zipfile.ZipInfo(name), payload, compress_type=method)
    out = buffer.getvalue()
    if stated is not None:
        out = restated(out, name, stated, checksum_of=checksum_of)
    return out


def _one_entry_listed(entries: int) -> tuple[bytes, bytes]:
    """A local header for ONE empty entry, and a directory that lists it ``entries`` times (47 bytes each)."""
    name = b"a"
    local = _LOCAL + struct.pack("<HHHHHLLLHH", 20, 0, 0, 0, 0x21, 0, 0, 0, len(name), 0) + name
    record = _CENTRAL + struct.pack("<HHHHHHLLLHHHHHLL", 20, 20, 0, 0, 0, 0x21, 0, 0, 0, len(name), 0, 0, 0, 0, 0, 0) + name
    return local, record * entries


def _end_record(entries: int, directory: int, offset: int, comment: bytes = b"") -> bytes:
    listed = min(entries, 0xFFFF)
    return _END + struct.pack("<HHHHLLH", 0, 0, listed, listed, directory, offset, len(comment)) + comment


def listing(entries: int) -> bytes:
    """An archive of ONE empty entry whose directory lists it ``entries`` times: 47 bytes of upload each."""
    local, directory = _one_entry_listed(entries)
    return local + directory + _end_record(entries, len(directory), len(local))


def _listing_with_a_comment(entries: int) -> bytes:
    local, directory = _one_entry_listed(entries)
    return local + directory + _end_record(entries, len(directory), len(local), b"packed by hand " * 40)


def _listing_behind_other_bytes(entries: int) -> bytes:
    return b"#!/bin/sh\n" * 100 + listing(entries)                   # as a self-extracting archive is laid out


def _listing_zip64(entries: int, sector: int = 0) -> bytes:
    """With a ZIP64 end record, and ``sector`` bytes of its "extensible data" between it and its locator."""
    local, directory = _one_entry_listed(entries)
    record_at = len(local) + len(directory)
    record = b"PK\x06\x06" + struct.pack(
        "<QHHLLQQQQ", 44 + sector, 45, 45, 0, 0, entries, entries, len(directory), len(local))
    locator = b"PK\x06\x07" + struct.pack("<LQL", 0, record_at, 1)
    return local + directory + record + b"\0" * sector + locator + _end_record(0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF)


def _listing_with_a_signature_in_its_end_record(entries: int) -> bytes:
    """The end record states, as the directory's offset, the four bytes that begin an end record."""
    local, directory = _one_entry_listed(entries)
    return local + directory + _end_record(entries, len(directory), struct.unpack("<L", _END)[0])


#: One long directory in every shape ``zipfile`` reads. A count of the entries that is made before
#: ``zipfile`` lists them has to find the directory in each of them, where ``zipfile`` will.
LISTINGS: dict[str, Callable[[int], bytes]] = {
    "plain": listing,
    "with a comment": _listing_with_a_comment,
    "behind other bytes": _listing_behind_other_bytes,
    "zip64": _listing_zip64,
    "zip64, its end record 70 KB from the end": lambda entries: _listing_zip64(entries, sector=70_000),
    "zip64, behind other bytes": lambda entries: b"#!/bin/sh\n" * 100 + _listing_zip64(entries),
    "a signature inside the end record": _listing_with_a_signature_in_its_end_record,
}


_SIGNATURES = (_END, b"PK\x06\x06", b"PK\x06\x07", _CENTRAL)


def damaged(rng: random.Random, raw: bytes) -> bytes:
    """``raw`` with a few bytes changed: anywhere, in its directory, cut short, padded, or a field at an extreme."""
    out = bytearray(raw)
    kind = rng.randrange(4)
    if kind == 0:
        for _ in range(rng.randint(1, 4)):
            out[rng.randrange(len(out))] = rng.randrange(256)
    elif kind == 1:
        for _ in range(rng.randint(1, 4)):
            out[len(out) - 1 - rng.randrange(min(len(out), 400))] = rng.randrange(256)
    elif kind == 2:
        if rng.random() < 0.5:
            out = out[:rng.randrange(len(out))]
        else:
            out = bytearray(rng.randbytes(rng.randrange(40))) + out + bytearray(rng.randbytes(rng.randrange(40)))
    else:
        at = rng.randrange(len(out) - 8)
        out[at:at + rng.choice((2, 4, 8))] = rng.choice((b"\xff", b"\x00", b"\x7f", b"\x80")) * rng.choice((2, 4, 8))
    return bytes(out)


def with_end_records_changed(rng: random.Random, raw: bytes) -> bytes:
    """``raw`` with the records that say where its directory is changed in one to three ways."""
    out = bytearray(raw)
    for _ in range(rng.randint(1, 3)):
        kind = rng.randrange(6)
        at = len(out) - 1 - rng.randrange(min(len(out), rng.choice((22, 42, 98, 200, 70_200))))
        if kind == 0:
            out[at] = rng.randrange(256)
        elif kind == 1:                                # a signature written somewhere in the tail
            out[at:at + 4] = rng.choice(_SIGNATURES)
        elif kind == 2:                                # bytes behind the archive: a comment, or not
            out += rng.randbytes(rng.choice((1, 2, 22, 60)))
        elif kind == 3:                                # a second end record behind the first
            out += _end_record(rng.randrange(4), rng.randrange(200), rng.randrange(200))
        elif kind == 4:                                # a field set to a small or an extreme number
            out[at:at + 4] = struct.pack("<L", rng.choice((0, 1, 20, 47, 76, 14_100, 0xFFFFFFFF, len(out) - at)))
        else:                                          # bytes before the archive
            out[0:0] = rng.randbytes(rng.choice((1, 4, 30)))
    return bytes(out)


def peak_of(call: Callable[[], Any]) -> tuple[int, Any]:
    """The most memory ``call`` held at once, in bytes, and what it returned or the exception it raised."""
    already = tracemalloc.is_tracing()
    if not already:
        tracemalloc.start()
    tracemalloc.reset_peak()
    before = tracemalloc.get_traced_memory()[0]
    try:
        try:
            outcome = call()
        except Exception as exc:  # noqa: BLE001 -- handed back: the tests assert which refusal it is
            outcome = exc
        peak = tracemalloc.get_traced_memory()[1] - before
    finally:
        if not already:
            tracemalloc.stop()
    return peak, outcome
