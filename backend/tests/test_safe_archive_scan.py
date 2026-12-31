"""W24 ADM-05 — ``safe_archive.scan_zip``: the streaming scan an import runs.

``scan_zip`` must refuse every crafted archive with the SAME ``UnsafeZipError``
code ``safe_extract_zip`` raises (one set of rules, two shapes), keep no member
bytes (a digest and a size per member), and leave ``safe_extract_zip`` itself
untouched (its own guard is ``tests/regression/test_allure_zip_spike.py``).
"""
from __future__ import annotations

import hashlib
import io
import os
import random
import stat
import tempfile
import tracemalloc
import zipfile
import zlib
from dataclasses import fields
from typing import Callable

import pytest

from app.services import safe_archive
from app.services.safe_archive import (
    ScannedMember,
    UnsafeZipError,
    safe_extract_zip,
    scan_zip,
)
from tests import crafted_archives

_DEFAULTS = {
    "max_total": safe_archive.DEFAULT_MAX_TOTAL_UNCOMPRESSED,
    "max_entries": safe_archive.DEFAULT_MAX_ENTRIES,
    "max_entry": safe_archive.DEFAULT_MAX_ENTRY_UNCOMPRESSED,
    "max_ratio": safe_archive.DEFAULT_MAX_RATIO,
}


def _zip(entries: dict[str, bytes], *, compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _traversal() -> bytes:
    return _zip({"../x": b"x"})


def _traversal_nested() -> bytes:
    return _zip({"entities/../../x": b"x"})


def _absolute() -> bytes:
    return _zip({"/etc/passwd": b"x"})


def _drive_letter() -> bytes:
    return _zip({"C:/evil.txt": b"x"})


def _symlink() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zi = zipfile.ZipInfo("link")
        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(zi, b"/etc/passwd")
    return buf.getvalue()


def _nested_by_name() -> bytes:
    return _zip({"inner.zip": _zip({"a.json": b"{}"})})


def _nested_by_magic() -> bytes:
    return _zip({"entities/x/part-0001.jsonl": _zip({"a.json": b"{}"})})


def _ratio_bomb() -> bytes:
    return _zip({"bomb.json": b"\x00" * (1024 * 1024)})


def _entry_over_cap() -> bytes:
    return _zip({"big.json": b"A" * 5000})


def _total_over_cap() -> bytes:
    return _zip({f"f{i}.json": b"B" * 4000 for i in range(3)})


def _too_many_entries() -> bytes:
    return _zip({f"f{i}.json": b"{}" for i in range(5)})


def _not_a_zip() -> bytes:
    return b"not a zip at all"


# (builder, caps overriding the defaults, the code BOTH functions must raise)
_CRAFTED: list[tuple[Callable[[], bytes], dict[str, int], str]] = [
    (_traversal, {}, "unsafe_path"),
    (_traversal_nested, {}, "unsafe_path"),
    (_absolute, {}, "unsafe_path"),
    (_drive_letter, {}, "unsafe_path"),
    (_symlink, {}, "unsafe_path"),
    (_nested_by_name, {}, "nested_zip"),
    (_nested_by_magic, {}, "nested_zip"),
    (_ratio_bomb, {"max_entry": 10 * 1024 * 1024, "max_ratio": 10}, "zip_bomb"),
    (_entry_over_cap, {"max_entry": 1000, "max_ratio": 10_000}, "zip_bomb"),
    (_total_over_cap, {"max_total": 5000, "max_entry": 10_000, "max_ratio": 100_000}, "zip_too_large"),
    (_too_many_entries, {"max_entries": 3}, "too_many_entries"),
    (_not_a_zip, {}, "bad_zip"),
]


@pytest.mark.parametrize(
    ("builder", "caps", "code"),
    _CRAFTED,
    ids=[b.__name__.lstrip("_") for b, _c, _k in _CRAFTED],
)
def test_scan_raises_the_same_code_as_safe_extract(builder, caps, code):
    raw = builder()
    with pytest.raises(UnsafeZipError) as extracted:
        safe_extract_zip(raw, **caps)
    with pytest.raises(UnsafeZipError) as scanned:
        scan_zip(io.BytesIO(raw), **{**_DEFAULTS, **caps})
    assert extracted.value.code == code
    assert scanned.value.code == extracted.value.code


def test_scan_reports_name_size_and_digest_and_skips_directories():
    part = b'{"id": "a"}\n{"id": "b"}\n'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("entities/", b"")  # a directory entry: counted, never returned
        zf.writestr("entities/test_suites/part-0001.jsonl", part)
        zf.writestr("manifest.json", b"{}")
    buf.seek(0)

    members = scan_zip(buf, **_DEFAULTS)

    assert members == [
        ScannedMember("entities/test_suites/part-0001.jsonl", len(part), hashlib.sha256(part).hexdigest()),
        ScannedMember("manifest.json", 2, hashlib.sha256(b"{}").hexdigest()),
    ]
    # The file object stays usable: the caller opens the archive again afterwards.
    with zipfile.ZipFile(buf) as zf:
        assert zf.read("manifest.json") == b"{}"


def test_a_scanned_member_holds_no_bytes():
    assert [f.name for f in fields(ScannedMember)] == ["name", "size", "sha256"]
    members = scan_zip(io.BytesIO(_zip({"a.jsonl": b"payload-sentinel"})), **_DEFAULTS)
    assert all(not isinstance(getattr(m, f.name), (bytes, bytearray)) for m in members for f in fields(m))


def test_scan_streams_without_holding_the_archive_in_memory(tmp_path):
    # 3 x 4 MiB of incompressible bytes = 12 MiB uncompressed, read from a file on
    # disk. safe_extract_zip would hold all 12 MiB; the scan holds one read chunk.
    path = tmp_path / "big.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as zf:
        for i in range(3):
            zf.writestr(f"entities/t/part-000{i + 1}.jsonl", os.urandom(4 * 1024 * 1024))
    with open(path, "rb") as fh:
        tracemalloc.start()
        try:
            members = scan_zip(fh, **{**_DEFAULTS, "max_ratio": 10})
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
    assert [m.size for m in members] == [4 * 1024 * 1024] * 3
    assert peak < 4 * 1024 * 1024, f"peak {peak} bytes: the scan kept member bytes"


def test_scan_messages_never_carry_an_entry_name():
    crafted_name = "../SENTINELmemberNameXyzzy"
    with pytest.raises(UnsafeZipError) as ei:
        scan_zip(io.BytesIO(_zip({crafted_name: b"x"})), **_DEFAULTS)
    assert ei.value.code == "unsafe_path"
    assert "SENTINEL" not in ei.value.message and "SENTINEL" not in str(ei.value)


def test_scan_refuses_a_corrupt_member_as_bad_zip():
    raw = bytearray(_zip({"a.jsonl": b"row-sentinel-" * 2000}))
    # Flip bytes inside the compressed stream (after the 30-byte local header + name).
    start = 30 + len("a.jsonl") + 10
    for i in range(start, start + 16):
        raw[i] ^= 0xFF
    with pytest.raises(UnsafeZipError) as ei:
        scan_zip(io.BytesIO(bytes(raw)), **_DEFAULTS)
    assert ei.value.code == "bad_zip"


def test_scan_refuses_an_encrypted_member_as_bad_zip():
    # zipfile cannot write an encrypted member: set the "encrypted" flag bit in the
    # local header (offset 6) and the central directory record (offset 8) by hand.
    raw = bytearray(_zip({"a.jsonl": b"x"}, compression=zipfile.ZIP_STORED))
    raw[6] |= 0x1
    central = raw.index(b"PK\x01\x02")
    raw[central + 8] |= 0x1
    with zipfile.ZipFile(io.BytesIO(bytes(raw))) as check:
        assert check.infolist()[0].flag_bits & 0x1  # the crafted flag is what a reader sees
    with pytest.raises(UnsafeZipError) as ei:
        scan_zip(io.BytesIO(bytes(raw)), **_DEFAULTS)
    assert ei.value.code == "bad_zip"


def test_scan_reads_a_spooled_temporary_file():
    raw = _zip({"manifest.json": b'{"format": "x"}'})
    with tempfile.SpooledTemporaryFile(max_size=16) as spool:
        spool.write(raw)
        spool.seek(0)
        members = scan_zip(spool, **_DEFAULTS)
    assert [m.name for m in members] == ["manifest.json"]


# ── members the caller names as copied only: ``may_be_archive`` / ``may_exceed_ratio`` ──
#
# A project import copies a file a test run attached as the bytes it is. Such a
# file may be a ZIP (a browser trace) or pack very well (a log of one line), so
# the import names those members and the scan leaves the nested-archive check
# and the ratio check out for them, and for nothing else.

_MIB = 1024 * 1024
_ATTACHED = "objects/8c1d9e2a-7f0b-4b6e-9a55-0d6c3c1f2a11/000001.bin"
_INNER = _zip({"trace/0-trace.trace": b'{"type": "before"}\n', "resources/page.html": b"<html></html>"})
_LINE = b"2026-12-31T00:00:00Z INFO poll: still waiting for the device\n"
_LOG = _LINE * (4 * _MIB // len(_LINE))                               # 4 MiB that deflate about 340 times
#: A ZIP that also packs very well: both checks would refuse it.
_ARCHIVE_OF_ZEROS = _zip({"core.dump": b"\0" * _MIB}, compression=zipfile.ZIP_STORED)
_ELSEWHERE = [
    "README.txt",
    "entities/test_runs/part-0001.jsonl",
    "documents/run_summaries/part-0001.jsonl",
    "objects/index/part-0001.jsonl",
    _ATTACHED.replace("000001", "000002"),
    _ATTACHED + ".bak",
    "copy/" + _ATTACHED,
]


def _attached(name: str) -> bool:
    return name == _ATTACHED


def _refusal(raw: bytes, caps: dict[str, int] | None = None, **named) -> UnsafeZipError:
    with pytest.raises(UnsafeZipError) as refused:
        scan_zip(io.BytesIO(raw), **{**_DEFAULTS, **(caps or {})}, **named)
    return refused.value


@pytest.mark.parametrize("packing", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED], ids=["stored", "deflated"])
def test_a_member_the_caller_names_may_be_an_archive(packing):
    raw = _zip({"manifest.json": b"{}", _ATTACHED: _INNER}, compression=packing)
    refused = _refusal(raw)                                           # the control: not named, it is refused
    assert refused.code == "nested_zip" and refused.message.startswith("Entry 2 is a nested archive")

    members = scan_zip(io.BytesIO(raw), **_DEFAULTS, may_be_archive=_attached)

    assert members[1] == ScannedMember(_ATTACHED, len(_INNER), hashlib.sha256(_INNER).hexdigest())


def test_a_named_member_may_have_an_archives_name():
    """The check is by name too (``.zip``): both halves are left out for a named member."""
    raw = _zip({"attached/trace.zip": _INNER, "attached/notes.ZIP": b"plain text"})
    assert _refusal(raw).code == "nested_zip"
    assert _refusal(raw, may_be_archive=lambda name: name == "attached/trace.zip").message.startswith("Entry 2 ")
    members = scan_zip(io.BytesIO(raw), **_DEFAULTS, may_be_archive=lambda name: name.startswith("attached/"))
    assert [m.size for m in members] == [len(_INNER), len(b"plain text")]


def test_a_member_the_caller_names_may_pack_better_than_the_ratio():
    raw = _zip({"manifest.json": b"{}", _ATTACHED: _LOG})
    refused = _refusal(raw)                                           # the control: not named, it is refused
    assert refused.code == "zip_bomb" and refused.message.startswith("Entry 2 has a compression ratio of ")
    assert refused.message.endswith(f"the limit is {safe_archive.DEFAULT_MAX_RATIO}x.")

    members = scan_zip(io.BytesIO(raw), **_DEFAULTS, may_exceed_ratio=_attached)

    assert members[1] == ScannedMember(_ATTACHED, len(_LOG), hashlib.sha256(_LOG).hexdigest())


@pytest.mark.parametrize("elsewhere", _ELSEWHERE)
def test_an_archive_in_a_member_the_caller_did_not_name_is_refused(elsewhere):
    raw = _zip({_ATTACHED: _INNER, elsewhere: _INNER})
    refused = _refusal(raw, may_be_archive=_attached, may_exceed_ratio=_attached)
    assert refused.code == "nested_zip" and refused.message.startswith("Entry 2 is a nested archive")


@pytest.mark.parametrize("elsewhere", _ELSEWHERE)
def test_a_member_the_caller_did_not_name_is_held_to_the_ratio(elsewhere):
    raw = _zip({_ATTACHED: _LOG, elsewhere: _LOG})
    refused = _refusal(raw, may_be_archive=_attached, may_exceed_ratio=_attached)
    assert refused.code == "zip_bomb" and refused.message.startswith("Entry 2 has a compression ratio of ")


def test_each_argument_leaves_out_its_own_check_only():
    raw = _zip({_ATTACHED: _ARCHIVE_OF_ZEROS})
    assert _refusal(raw, may_exceed_ratio=_attached).code == "nested_zip"
    only_archive = _refusal(raw, may_be_archive=_attached)
    assert only_archive.code == "zip_bomb" and "compression ratio" in only_archive.message
    members = scan_zip(io.BytesIO(raw), **_DEFAULTS, may_be_archive=_attached, may_exceed_ratio=_attached)
    assert members == [ScannedMember(_ATTACHED, len(_ARCHIVE_OF_ZEROS), hashlib.sha256(_ARCHIVE_OF_ZEROS).hexdigest())]


@pytest.mark.parametrize(
    "payload", [_LOG, _ARCHIVE_OF_ZEROS], ids=["packs very well", "an archive that packs very well"]
)
def test_the_size_limits_bound_a_named_member_whatever_it_holds(payload):
    """What bounds a copied member is its size. The two limits are absolute numbers here, not the defaults."""
    named = {"may_be_archive": _attached, "may_exceed_ratio": _attached}
    one = _zip({_ATTACHED: payload})
    assert len(payload) > 600_000
    assert scan_zip(io.BytesIO(one), **{**_DEFAULTS, "max_entry": len(payload)}, **named)[0].size == len(payload)

    over_entry = _refusal(one, {"max_entry": 600_000}, **named)
    assert (over_entry.code, over_entry.message) == ("zip_bomb", "Entry 1 exceeds 600000 bytes uncompressed.")
    over_total = _refusal(one, {"max_total": 600_000}, **named)
    assert (over_total.code, over_total.message) == ("zip_too_large", "Archive exceeds 600000 bytes uncompressed.")

    everything = {"may_be_archive": lambda name: True, "may_exceed_ratio": lambda name: True}
    two = _zip({_ATTACHED: payload, _ATTACHED.replace("000001", "000002"): payload})
    together = _refusal(two, {"max_total": 2 * len(payload) - 1}, **everything)
    assert together.code == "zip_too_large"
    assert len(scan_zip(io.BytesIO(two), **{**_DEFAULTS, "max_total": 2 * len(payload)}, **everything)) == 2


def _encrypted() -> bytes:
    raw = bytearray(_zip({"a.jsonl": b"x"}, compression=zipfile.ZIP_STORED))
    raw[6] |= 0x1
    raw[raw.index(b"PK\x01\x02") + 8] |= 0x1
    return bytes(raw)


def _corrupt() -> bytes:
    raw = bytearray(_zip({"a.jsonl": b"row-sentinel-" * 2000}))
    start = 30 + len("a.jsonl") + 10
    for i in range(start, start + 16):
        raw[i] ^= 0xFF
    return bytes(raw)


def _holds_more_than_it_states() -> bytes:
    return crafted_archives.with_entry(_zip({"a.json": b"{}"}), "b.bin", b"\0" * 200_000, stated=100)


_LEFT_OUT = (_nested_by_name, _nested_by_magic, _ratio_bomb)
#: Every refusal of this module that is not one of the two checks, with every member named.
_STILL_REFUSED: list[tuple[Callable[[], bytes], dict[str, int], str]] = [
    *[case for case in _CRAFTED if case[0] not in _LEFT_OUT],
    (_encrypted, {}, "bad_zip"),
    (_corrupt, {}, "bad_zip"),
    (_holds_more_than_it_states, {}, "bad_zip"),
    *[
        (lambda method=method: crafted_archives.archive_of({"a.bin": b"attached" * 100}, method), {}, "unsupported_compression")
        for method in crafted_archives.UNBOUNDED_METHODS.values()
    ],
]
_EVERY_MEMBER = {"may_be_archive": lambda name: True, "may_exceed_ratio": lambda name: True}


@pytest.mark.parametrize(
    ("builder", "caps", "code"),
    _STILL_REFUSED,
    ids=[
        *[b.__name__.lstrip("_") for b, _c, _k in _STILL_REFUSED[: -len(crafted_archives.UNBOUNDED_METHODS)]],
        *[f"packed_with_{name}" for name in crafted_archives.UNBOUNDED_METHODS],
    ],
)
def test_every_other_check_applies_to_a_named_member(builder, caps, code):
    raw = builder()
    assert _refusal(raw, caps).code == code                           # as without the arguments
    assert _refusal(raw, caps, **_EVERY_MEMBER).code == code


def test_the_two_checks_are_the_only_ones_left_out():
    """The control of the test above: the three archives it leaves aside are accepted with every member named."""
    assert len(_STILL_REFUSED) == len(_CRAFTED) - len(_LEFT_OUT) + 3 + len(crafted_archives.UNBOUNDED_METHODS)
    assert {"bzip2", "lzma"} <= set(crafted_archives.UNBOUNDED_METHODS)
    for builder, caps, code in _CRAFTED:
        if builder not in _LEFT_OUT:
            continue
        assert code in ("nested_zip", "zip_bomb")
        assert len(scan_zip(io.BytesIO(builder()), **{**_DEFAULTS, **caps}, **_EVERY_MEMBER)) == 1


def test_a_refusal_of_a_named_member_does_not_carry_its_name():
    raw = _zip({_ATTACHED: _LOG})
    refused = _refusal(raw, {"max_entry": 1000}, may_be_archive=_attached, may_exceed_ratio=_attached)
    assert "objects/" not in refused.message and "8c1d9e2a" not in str(refused)


# ── ``deflates_past``: the ratio check, asked by the writer of an archive ─────


def _as_zipfile_packs(data: bytes) -> tuple[int, int]:
    """The size and the packed size ``zipfile`` records for ``data`` as a deflated member."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("documents/x/part-0001.jsonl", data)
        info = zf.getinfo("documents/x/part-0001.jsonl")
    return info.file_size, info.compress_size


_PIECE = safe_archive._DEFLATE_PIECE
_NOISE = random.Random(20261231).randbytes(300_000)
_SAMPLES: dict[str, bytes] = {
    "one line repeated, 4 MiB": _LOG,
    "zeros, 3 MiB": b"\0" * (3 * _MIB),
    "zeros, one piece exactly": b"\0" * _PIECE,
    "zeros, one piece and a byte": b"\0" * (_PIECE + 1),
    "zeros, one byte short of a piece": b"\0" * (_PIECE - 1),
    "a short line repeated, 70 KiB": b"ok\n" * 24_000,
    "rows that differ in a counter": b"".join(b'{"seq": %d, "status": "passed"}\n' % n for n in range(60_000)),
    "identical steps": b'{"steps": [' + b'{"name": "click", "status": "passed"},' * 40_000 + b"]}\n",
    "noise, then zeros": _NOISE[:4096] + b"\0" * (2 * _MIB),
    "zeros, then noise": b"\0" * (2 * _MIB) + _NOISE[:4096],
    "noise": _NOISE,
    "one row": b'{"id": "a"}\n',
    "one byte": b"x",
}


@pytest.mark.parametrize("label", list(_SAMPLES))
def test_deflates_past_says_what_the_scan_will_find(label):
    """For every limit around the ratio ``zipfile`` really gives, on both sides of it."""
    data = _SAMPLES[label]
    size, packed = _as_zipfile_packs(data)
    assert size == len(data) and packed > 0
    printed = size // packed                                          # the number the scan's message gives
    for limit in sorted({1, 2, 10, 100, 200, 1000, 1100, max(printed - 1, 1), max(printed, 1), printed + 1}):
        expected = size / packed > limit                              # the scan's own comparison
        assert safe_archive.deflates_past(data, limit) is expected, (limit, size, packed)

        caps = {**_DEFAULTS, "max_ratio": limit}
        deflated = _zip({"documents/x/part-0001.jsonl": data})
        if expected:
            assert _refusal(deflated, caps).code == "zip_bomb"
            stored = _zip({"documents/x/part-0001.jsonl": data}, compression=zipfile.ZIP_STORED)
            assert scan_zip(io.BytesIO(stored), **caps)[0].size == size
        else:
            assert scan_zip(io.BytesIO(deflated), **caps)[0].size == size


def test_the_samples_fall_on_both_sides_of_the_imports_limit():
    """Not every sample may give the same answer, or the test above proves little."""
    answers = {label: safe_archive.deflates_past(data, 200) for label, data in _SAMPLES.items()}
    assert answers["one line repeated, 4 MiB"] and answers["zeros, 3 MiB"] and answers["identical steps"]
    assert not answers["rows that differ in a counter"] and not answers["noise"] and not answers["one row"]


def test_a_member_packed_exactly_to_the_limit_is_not_past_it():
    """The scan refuses MORE than the limit. The sizes are found by search, so that any Deflate gives some."""
    exact: list[tuple[bytes, int]] = []
    for size in range(2, 6000):
        data = b"\0" * size
        _size, packed = _as_zipfile_packs(data)
        if size % packed == 0 and size // packed >= 2:
            exact.append((data, size // packed))
            if len(exact) == 5:
                break
    assert exact, "no run of zeros under 6000 bytes packs to an exact fraction of its size"
    for data, limit in exact:
        assert safe_archive.deflates_past(data, limit) is False
        assert safe_archive.deflates_past(data, limit - 1) is True
        deflated = _zip({"documents/x/part-0001.jsonl": data})
        assert scan_zip(io.BytesIO(deflated), **{**_DEFAULTS, "max_ratio": limit})[0].size == len(data)
        assert _refusal(deflated, {"max_ratio": limit - 1}).code == "zip_bomb"


def test_nothing_deflates_past_a_limit_when_there_is_nothing():
    assert safe_archive.deflates_past(b"", 1) is False
    assert safe_archive.deflates_past(b"", 200) is False


def test_deflates_past_stops_reading_once_the_answer_is_no(monkeypatch):
    """Counted in bytes handed to the compressor, not timed: 8 MiB of noise are settled by the first piece."""
    fed: list[int] = []
    make = zlib.compressobj

    class Counting:
        def __init__(self, *args: int) -> None:
            self._inner = make(*args)

        def compress(self, piece: bytes) -> bytes:
            fed.append(len(piece))
            return self._inner.compress(piece)

        def flush(self) -> bytes:
            return self._inner.flush()

    monkeypatch.setattr(safe_archive.zlib, "compressobj", Counting)
    noise = random.Random(7).randbytes(8 * _MIB)

    assert safe_archive.deflates_past(noise, 200) is False
    assert fed == [_PIECE]

    fed.clear()
    assert safe_archive.deflates_past(b"\0" * (2 * _MIB), 200) is True       # and all of it when the answer is yes
    assert sum(fed) == 2 * _MIB


# ── may_be_archive: a member kept as the bytes it is (a ZIP somebody attached) ──

def _is_attachment(name: str) -> bool:
    return name.startswith("files/") and name.endswith(".bin")


def test_only_the_members_a_caller_names_may_be_archives():
    inner = _zip({"data.csv": b"id\n1\n"})
    archive = _zip({"files/a.bin": inner, "manifest.json": b"{}"}, compression=zipfile.ZIP_STORED)
    with pytest.raises(UnsafeZipError) as refused:                     # by default no member may
        scan_zip(io.BytesIO(archive), **_DEFAULTS)
    assert refused.value.code == "nested_zip"
    members = scan_zip(io.BytesIO(archive), **_DEFAULTS, may_be_archive=_is_attachment)
    assert [(m.name, m.size) for m in members] == [("files/a.bin", len(inner)), ("manifest.json", 2)]
    assert members[0].sha256 == hashlib.sha256(inner).hexdigest()       # hashed as every member is
    # a member named as an archive is one of them too
    by_name = _zip({"files/a.zip.bin": b"plain", "files/b.ZIP": b"plain"})
    assert len(scan_zip(io.BytesIO(by_name), **_DEFAULTS, may_be_archive=lambda name: name.startswith("files/"))) == 2


@pytest.mark.parametrize("beside", ["entities/x/part-0001.jsonl", "files/a.bin.txt", "other/files/a.bin", "a.zip"])
def test_an_archive_beside_the_named_members_is_still_refused(beside):
    inner = _zip({"data.csv": b"id\n1\n"})
    archive = _zip({"files/a.bin": inner, beside: inner}, compression=zipfile.ZIP_STORED)
    with pytest.raises(UnsafeZipError) as refused:
        scan_zip(io.BytesIO(archive), **_DEFAULTS, may_be_archive=_is_attachment)
    assert refused.value.code == "nested_zip" and "Entry 2" in refused.value.message


@pytest.mark.parametrize(("entries", "caps", "code"), [
    ({"files/a.bin": b"\0" * 200_000}, {"max_ratio": 10}, "zip_bomb"),
    ({"files/a.bin": b"PK\x03\x04" + b"x" * 2000}, {"max_entry": 1000, "max_ratio": 10_000}, "zip_bomb"),
    ({"files/a.bin": b"x" * 3000, "files/b.bin": b"y" * 3000}, {"max_total": 5000, "max_ratio": 10_000}, "zip_too_large"),
    ({"../files/a.bin": b"x"}, {}, "unsafe_path"),
    ({f"files/{n}.bin": b"x" for n in range(4)}, {"max_entries": 3}, "too_many_entries"),
])
def test_every_other_check_still_applies_to_a_named_member(entries, caps, code):
    with pytest.raises(UnsafeZipError) as refused:
        scan_zip(io.BytesIO(_zip(entries)), **{**_DEFAULTS, **caps}, may_be_archive=lambda name: "files/" in name)
    assert refused.value.code == code


def test_nothing_that_unpacks_an_archive_takes_the_exception():
    import inspect

    assert "may_be_archive" not in inspect.signature(safe_extract_zip).parameters
    assert inspect.signature(scan_zip).parameters["may_be_archive"].default is None
