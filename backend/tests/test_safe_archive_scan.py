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
import stat
import tempfile
import tracemalloc
import zipfile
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


# ── a member the caller keeps as bytes: ``may_be_archive`` / ``may_exceed_ratio`` ──────────────────────────────
#
# A project archive with run history carries a run's attachments as they are stored. One that is a ZIP (a
# browser trace) or deflates past the ratio limit (a log of one repeated line) was refused by the scan although
# the export had written it. Each predicate lifts ONE check for the members it names and nothing else.

_ATTACHMENT = "objects/5d0c1b1e-1111-4222-8333-444455556666/000001.bin"
_INNER_ZIP = _zip({"trace.trace": b'{"type": "context-options"}\n', "resources/page.html": b"<html></html>"})
_LOG = b"2026-12-01 10:00:00 INFO waiting for the payment gateway to answer\n" * 5_000     # deflates about 290x
_PART = "entities/test_suites/part-0001.jsonl"


def _is_run_attachment(name: str) -> bool:
    return name == _ATTACHMENT


def _everything(name: str) -> bool:
    return True


def _stored_and_deflated(entries: dict[str, tuple[bytes, int]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, (data, method) in entries.items():
            zf.writestr(name, data, compress_type=method)
    return buf.getvalue()


def _ratio_in(raw: bytes, name: str) -> float:
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        info = zf.getinfo(name)
        return info.file_size / info.compress_size


@pytest.mark.parametrize("method", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED], ids=["stored", "deflated"])
def test_a_member_that_may_be_an_archive_is_scanned_like_any_other(method):
    raw = _stored_and_deflated({"manifest.json": (b"{}", zipfile.ZIP_DEFLATED), _ATTACHMENT: (_INNER_ZIP, method)})
    with pytest.raises(UnsafeZipError) as refused:                       # the control: this IS what the scan refuses
        scan_zip(io.BytesIO(raw), **_DEFAULTS)
    assert refused.value.code == "nested_zip" and "Entry 2 is a nested archive" in refused.value.message

    members = scan_zip(io.BytesIO(raw), **_DEFAULTS, may_be_archive=_is_run_attachment)

    assert members[1] == ScannedMember(_ATTACHMENT, len(_INNER_ZIP), hashlib.sha256(_INNER_ZIP).hexdigest())


def test_a_member_that_may_exceed_the_ratio_is_scanned_like_any_other():
    raw = _zip({"manifest.json": b"{}", _ATTACHMENT: _LOG})
    limit = 200
    assert _ratio_in(raw, _ATTACHMENT) > limit                           # the log does pass the limit under test
    with pytest.raises(UnsafeZipError) as refused:
        scan_zip(io.BytesIO(raw), **{**_DEFAULTS, "max_ratio": limit})
    assert refused.value.code == "zip_bomb" and "compression ratio" in refused.value.message

    members = scan_zip(io.BytesIO(raw), **{**_DEFAULTS, "max_ratio": limit}, may_exceed_ratio=_is_run_attachment)

    assert members[1] == ScannedMember(_ATTACHMENT, len(_LOG), hashlib.sha256(_LOG).hexdigest())


def test_each_exception_lifts_its_own_check_only():
    archive = _zip({_ATTACHMENT: _INNER_ZIP})
    with pytest.raises(UnsafeZipError) as nested:                        # the ratio exception is no archive exception
        scan_zip(io.BytesIO(archive), **_DEFAULTS, may_exceed_ratio=_everything)
    assert nested.value.code == "nested_zip"
    log = _zip({_ATTACHMENT: _LOG})
    with pytest.raises(UnsafeZipError) as ratio:                         # and the other way round
        scan_zip(io.BytesIO(log), **{**_DEFAULTS, "max_ratio": 200}, may_be_archive=_everything)
    assert ratio.value.code == "zip_bomb" and "compression ratio" in ratio.value.message


@pytest.mark.parametrize("elsewhere", [
    _PART,                                                               # a part the import parses
    "objects/index/part-0001.jsonl",                                     # the object index, next to the attachments
    "documents/raw_allure_json/part-0001.jsonl",
    "README.txt",
    _ATTACHMENT + ".zip",                                                # not the attachment's name
    "objects/5d0c1b1e-1111-4222-8333-444455556666/000002.bin",           # an attachment the predicate does not name
    "inner.zip",
])
def test_a_nested_archive_anywhere_else_is_still_refused(elsewhere):
    raw = _zip({_ATTACHMENT: _INNER_ZIP, elsewhere: _INNER_ZIP})         # the excepted one first: it must pass
    with pytest.raises(UnsafeZipError) as ei:
        scan_zip(io.BytesIO(raw), **_DEFAULTS, may_be_archive=_is_run_attachment, may_exceed_ratio=_is_run_attachment)
    assert ei.value.code == "nested_zip" and "Entry 2 is a nested archive" in ei.value.message


def test_another_member_past_the_ratio_is_still_refused():
    raw = _zip({_ATTACHMENT: _LOG, _PART: _LOG})
    with pytest.raises(UnsafeZipError) as ei:
        scan_zip(io.BytesIO(raw), **{**_DEFAULTS, "max_ratio": 200},
                 may_be_archive=_is_run_attachment, may_exceed_ratio=_is_run_attachment)
    assert ei.value.code == "zip_bomb" and "Entry 2 has a compression ratio" in ei.value.message


def test_an_excepted_member_is_still_held_to_the_size_of_one_member():
    raw = _zip({_ATTACHMENT: _LOG})
    caps = {**_DEFAULTS, "max_ratio": 200}
    exact = scan_zip(io.BytesIO(raw), **{**caps, "max_entry": len(_LOG)}, may_exceed_ratio=_everything)
    assert exact[0].size == len(_LOG)                                    # at the limit: accepted
    with pytest.raises(UnsafeZipError) as ei:
        scan_zip(io.BytesIO(raw), **{**caps, "max_entry": len(_LOG) - 1},
                 may_be_archive=_everything, may_exceed_ratio=_everything)
    assert ei.value.code == "zip_bomb" and f"exceeds {len(_LOG) - 1} bytes uncompressed" in ei.value.message


def test_excepted_members_are_still_held_to_the_size_of_the_archive():
    second = _ATTACHMENT.replace("000001", "000002")
    raw = _zip({_ATTACHMENT: _LOG, second: _LOG})
    caps = {**_DEFAULTS, "max_ratio": 200}
    assert len(scan_zip(io.BytesIO(raw), **{**caps, "max_total": 2 * len(_LOG)}, may_exceed_ratio=_everything)) == 2
    with pytest.raises(UnsafeZipError) as ei:
        scan_zip(io.BytesIO(raw), **{**caps, "max_total": 2 * len(_LOG) - 1},
                 may_be_archive=_everything, may_exceed_ratio=_everything)
    assert ei.value.code == "zip_too_large"


def _bzip2() -> bytes:
    return _stored_and_deflated({_ATTACHMENT: (_LOG, zipfile.ZIP_BZIP2)})


def _holds_more_than_it_states() -> bytes:
    """A stored member whose stated size is cut by one byte, in the local header and in the directory."""
    data = b"payload-" * 64
    raw = bytearray(_zip({_ATTACHMENT: data}, compression=zipfile.ZIP_STORED))
    central = raw.index(b"PK\x01\x02")
    for at in (22, central + 24):                                        # the uncompressed size fields
        raw[at:at + 4] = (len(data) - 1).to_bytes(4, "little")
    return bytes(raw)


def _encrypted() -> bytes:
    raw = bytearray(_zip({_ATTACHMENT: b"x"}, compression=zipfile.ZIP_STORED))
    raw[6] |= 0x1
    raw[raw.index(b"PK\x01\x02") + 8] |= 0x1
    return bytes(raw)


# (builder, caps overriding the defaults, code) — the predicates except EVERY member here, the widest they can be
_STILL_REFUSED: list[tuple[Callable[[], bytes], dict[str, int], str]] = [
    (_traversal, {}, "unsafe_path"),
    (_traversal_nested, {}, "unsafe_path"),
    (_absolute, {}, "unsafe_path"),
    (_drive_letter, {}, "unsafe_path"),
    (_symlink, {}, "unsafe_path"),
    (_bzip2, {}, "unsupported_compression"),
    (_encrypted, {}, "bad_zip"),
    (_holds_more_than_it_states, {}, "bad_zip"),
    (_entry_over_cap, {"max_entry": 1000, "max_ratio": 10_000}, "zip_bomb"),
    (_total_over_cap, {"max_total": 5000, "max_entry": 10_000, "max_ratio": 100_000}, "zip_too_large"),
    (_too_many_entries, {"max_entries": 3}, "too_many_entries"),
    (_not_a_zip, {}, "bad_zip"),
]


@pytest.mark.parametrize(
    ("builder", "caps", "code"), _STILL_REFUSED, ids=[b.__name__.lstrip("_") for b, _c, _k in _STILL_REFUSED],
)
def test_an_excepted_member_is_still_held_to_every_other_check(builder, caps, code):
    with pytest.raises(UnsafeZipError) as ei:
        scan_zip(io.BytesIO(builder()), **{**_DEFAULTS, **caps}, may_be_archive=_everything, may_exceed_ratio=_everything)
    assert ei.value.code == code


def test_the_predicates_see_the_raw_member_name_and_the_extracting_reader_has_no_exception():
    seen: list[str] = []
    raw = _zip({"manifest.json": b"{}", _ATTACHMENT: _INNER_ZIP})
    scan_zip(io.BytesIO(raw), **_DEFAULTS, may_be_archive=lambda name: seen.append(name) or name == _ATTACHMENT)
    assert seen == ["manifest.json", _ATTACHMENT]
    with pytest.raises(UnsafeZipError) as ei:                            # a report upload is unpacked: no exception
        safe_extract_zip(raw)
    assert ei.value.code == "nested_zip"
    with pytest.raises(TypeError):
        safe_extract_zip(raw, may_be_archive=_everything)                # type: ignore[call-arg]


def test_scan_reads_a_spooled_temporary_file():
    raw = _zip({"manifest.json": b'{"format": "x"}'})
    with tempfile.SpooledTemporaryFile(max_size=16) as spool:
        spool.write(raw)
        spool.seek(0)
        members = scan_zip(spool, **_DEFAULTS)
    assert [m.name for m in members] == ["manifest.json"]
