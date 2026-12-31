"""An uploaded workbook is never unpacked past the import's limit, whatever sizes it states.

The import added up the sizes the archive STATES for its parts and compared
the sum with the limit. openpyxl then read parts with ``ZipFile.read(name)``,
which unpacks all that a part holds and only then cuts the result to the stated
size. A workbook of 35 KB whose ``[Content_Types].xml`` stated 100 bytes and
held 30 MB was refused as unreadable -- after 79 MB had been allocated, and
deflate packs zeros about a thousand to one. A part packed with bzip2, LZMA or
Zstandard that states too little did the same. On Python 3.14.7 and older such
a part did it even when it stated its size honestly, because one bounded read
of it was not bounded; whatever the Python, such a part is not read now.

Each refusal below is asserted twice: the sentence, and the most memory the
call held (``tests/crafted_archives.py``).
"""
from __future__ import annotations

import io
import random
import zipfile
from dataclasses import replace

import pytest
from fastapi import HTTPException
from openpyxl import Workbook

from app.core import test_library_vocab as v
from app.services import test_case_import_file as reader
from app.worker import test_case_import_runner as runner
from tests.crafted_archives import (
    BOUND,
    HELD,
    MB,
    STATED,
    LISTINGS,
    UNBOUNDED_METHODS,
    damaged,
    peak_of,
    restated,
    with_entry,
)

ROWS = [["Title", "Steps"], ["Sign in", "Open the page"], ["Sign out", "Press the button"]]
ZEROS = b"\0" * HELD


def _workbook() -> bytes:
    workbook, buffer = Workbook(), io.BytesIO()
    for row in ROWS:
        workbook.active.append(row)
    workbook.save(buffer)
    return buffer.getvalue()


ORDINARY = _workbook()
#: Every part openpyxl wrote, asked of the file: openpyxl reads some whole and streams others.
PARTS = zipfile.ZipFile(io.BytesIO(ORDINARY)).namelist()


def _direct(content: bytes):
    return lambda: reader.parse_upload("cases.xlsx", content)


def _background(content: bytes, limits: reader.Limits = runner.LIMITS):
    return lambda: list(reader.read_rows(reader.ParsedImport(format="xlsx"), content, limits=limits))


def _refused_within_bound(call, detail) -> None:
    peak, refusal = peak_of(call)
    assert isinstance(refusal, HTTPException), refusal
    assert (refusal.status_code, refusal.detail) == (422, detail)
    assert peak < BOUND, f"{peak / MB:.1f} MB were held to refuse the file"


# ── the premise, and the file that must keep working ─────────────────────────


def test_the_plain_read_of_a_crafted_part_costs_what_it_holds_not_what_it_states():
    """What ``zipfile`` does with such a part, which is why the import may not leave the reading to it.

    Should this fail because ``zipfile`` stopped unpacking past the stated size,
    the crafted files of this module no longer show anything: say so there.
    """
    crafted = with_entry(ORDINARY, "[Content_Types].xml", ZEROS, stated=STATED)
    with zipfile.ZipFile(io.BytesIO(crafted)) as archive:
        assert archive.getinfo("[Content_Types].xml").file_size == STATED
        peak, outcome = peak_of(lambda: archive.read("[Content_Types].xml"))
    assert isinstance(outcome, zipfile.BadZipFile)                  # refused, as the import refused it
    assert peak >= HELD                                             # after all of it was unpacked


def test_an_ordinary_workbook_still_imports():
    parsed = reader.parse_upload("cases.xlsx", ORDINARY)
    assert [row for _number, row in parsed.rows] == [
        {"title": "Sign in", "steps": "Open the page"}, {"title": "Sign out", "steps": "Press the button"},
    ]
    assert [number for number, _row in parsed.rows] == [2, 3]
    assert [row for _number, row in _background(ORDINARY)()] == [row for _number, row in parsed.rows]


def test_reading_an_ordinary_workbook_stays_within_the_bound():
    peak, rows = peak_of(_direct(ORDINARY))
    assert len(rows.rows) == 2
    assert peak < BOUND


# ── a part that holds more than it states ────────────────────────────────────


@pytest.mark.parametrize("part", PARTS)
def test_a_part_that_holds_more_than_it_states_is_refused_before_it_is_unpacked(part):
    """Whichever part it is: openpyxl reads ``[Content_Types].xml`` whole and streams the sheet."""
    crafted = with_entry(ORDINARY, part, ZEROS, stated=STATED)
    assert len(crafted) < 100_000 < v.IMPORT_MAX_BYTES              # far inside the direct import's 5 MB
    _refused_within_bound(_direct(crafted), v.IMPORT_UNREADABLE)
    _refused_within_bound(_background(crafted), v.IMPORT_UNREADABLE)


@pytest.mark.parametrize("covered", [STATED, STATED + 1])
def test_a_checksum_written_for_the_cut_part_does_not_hide_it(covered):
    """The archive can state the CRC-32 of just the bytes a reader will be given.

    ``covered=STATED``: a reader that stops at the stated size finds nothing
    wrong, and ``ZipFile.read`` then unpacks everything. ``STATED + 1``: the
    checksum of the one byte more that the import asks for, so that only the
    count can tell.
    """
    crafted = with_entry(ORDINARY, "[Content_Types].xml", ZEROS, stated=STATED, checksum_of=ZEROS[:covered])
    with zipfile.ZipFile(io.BytesIO(crafted)) as archive, archive.open("[Content_Types].xml") as part:
        if covered == STATED:
            assert part.read(4096) == ZEROS[:STATED]                # a bounded read believes the archive
    _refused_within_bound(_direct(crafted), v.IMPORT_UNREADABLE)
    _refused_within_bound(_background(crafted), v.IMPORT_UNREADABLE)


# ── a part packed with a method other than Deflate ───────────────────────────


def test_there_is_a_method_to_refuse():
    assert {"bzip2", "lzma"} <= set(UNBOUNDED_METHODS)


@pytest.mark.parametrize("method", sorted(UNBOUNDED_METHODS))
@pytest.mark.parametrize("stated", [STATED, None])
def test_a_part_packed_with_another_method_is_refused_unread(method, stated):
    """``stated=None``: the part says honestly that it holds 32 MB, which is under both limits.

    One ``read(n)`` of such a part unpacks all of it on Python 3.14.7 and older, so it is not read at all.
    """
    crafted = with_entry(ORDINARY, "xl/worksheets/sheet1.xml", ZEROS, UNBOUNDED_METHODS[method], stated=stated)
    assert HELD < reader.DIRECT.expanded < runner.LIMITS.expanded
    _refused_within_bound(_direct(crafted), v.IMPORT_UNREADABLE)
    _refused_within_bound(_background(crafted), v.IMPORT_UNREADABLE)


def test_a_stored_part_is_read_like_a_deflated_one():
    stored = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(ORDINARY)) as source, zipfile.ZipFile(stored, "w", zipfile.ZIP_STORED) as target:
        for name in source.namelist():
            target.writestr(name, source.read(name))
    assert len(reader.parse_upload("cases.xlsx", stored.getvalue()).rows) == 2


# ── a workbook that is honestly too large ────────────────────────────────────


def test_a_workbook_that_states_honestly_more_than_the_limit_is_refused_without_being_unpacked():
    large = with_entry(ORDINARY, "xl/worksheets/sheet1.xml", b"\0" * (v.IMPORT_MAX_XLSX_UNCOMPRESSED + 1))
    assert len(large) < v.IMPORT_MAX_BYTES
    _refused_within_bound(_direct(large), reader.too_large(v.IMPORT_XLSX_TOO_BIG))


def test_the_background_import_refuses_past_its_own_limit_in_its_own_words():
    limits = replace(runner.LIMITS, expanded=HELD - 1)
    large = with_entry(ORDINARY, "xl/worksheets/sheet1.xml", ZEROS)
    _refused_within_bound(_background(large, limits), runner.LIMITS.workbook_too_large)
    assert runner.LIMITS.workbook_too_large != reader.DIRECT.workbook_too_large


def test_a_workbook_at_the_limit_is_read():
    """The limit is on what the parts hold together: one byte under it is a workbook like any other."""
    with zipfile.ZipFile(io.BytesIO(ORDINARY)) as archive:
        holds = sum(info.file_size for info in archive.infolist())
    assert len(_background(ORDINARY, replace(runner.LIMITS, expanded=holds))()) == 2
    _refused_within_bound(
        _background(ORDINARY, replace(runner.LIMITS, expanded=holds - 1)), runner.LIMITS.workbook_too_large,
    )


def test_a_part_that_states_more_than_it_holds_counts_as_it_states():
    """Stating more than is held unpacks nothing extra; the stated total is what is compared."""
    overstated = restated(ORDINARY, "docProps/app.xml", reader.DIRECT.expanded + 1)
    _refused_within_bound(_direct(overstated), reader.too_large(v.IMPORT_XLSX_TOO_BIG))


# ── a workbook that only lists parts ─────────────────────────────────────────


@pytest.mark.parametrize("shape", sorted(LISTINGS))
def test_a_workbook_that_lists_parts_by_the_hundred_thousand_is_refused_before_they_are_listed(shape):
    """``zipfile`` builds an object for every part listed: 100,000 of them in 4.5 MB of upload cost 80 MB,
    and a million in the background import's 50 MB cost 700 MB. The parts are counted first, wherever
    in the file ``zipfile`` is going to find their list (``tests/crafted_archives.py``, ``LISTINGS``)."""
    crafted = LISTINGS[shape](100_000)
    assert len(crafted) < v.IMPORT_MAX_BYTES
    for call in (_direct(crafted), _background(crafted)):
        if crafted.startswith(reader.XLSX_MAGIC):
            _refused_within_bound(call, v.IMPORT_UNREADABLE)
            continue
        peak, refusal = peak_of(call)       # a file is taken for a workbook by its first four bytes only
        assert isinstance(refusal, HTTPException), refusal
        assert (refusal.status_code, refusal.detail) == (400, v.IMPORT_NOT_A_FILE)
        assert peak < BOUND


def test_the_most_parts_a_workbook_may_list():
    """A real workbook with empty parts added: read with 10,000 parts in all, refused with one more."""
    def padded(parts: int) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(ORDINARY)) as source, zipfile.ZipFile(buffer, "w") as target:
            for name in source.namelist():
                target.writestr(name, source.read(name), compress_type=zipfile.ZIP_DEFLATED)
            for number in range(parts - len(PARTS)):
                target.writestr(f"customXml/item{number}.xml", b"")
        return buffer.getvalue()

    assert len(PARTS) < 20 and reader.XLSX_MAX_PARTS == 10_000
    assert len(reader.parse_upload("cases.xlsx", padded(reader.XLSX_MAX_PARTS)).rows) == 2
    _refused_within_bound(_direct(padded(reader.XLSX_MAX_PARTS + 1)), v.IMPORT_UNREADABLE)


# ── a damaged workbook is answered with a sentence ───────────────────────────


def test_a_part_whose_header_lies_outside_the_file_is_an_unreadable_workbook():
    """``zipfile`` raises a bare ``ValueError`` for it (a negative seek), which is no refusal of the file."""
    crafted = LISTINGS["a signature inside the end record"](3)
    for call in (_direct(crafted), _background(crafted)):
        _refused_within_bound(call, v.IMPORT_UNREADABLE)


def test_a_damaged_workbook_is_refused_in_a_sentence_or_read():
    """1,500 workbooks with bytes changed at random: rows, or one of the import's own refusals."""
    rng = random.Random(20261230)
    refusals = [
        ("unreadable", 422, v.IMPORT_UNREADABLE),
        ("too large", 422, reader.DIRECT.workbook_too_large),          # a size field changed to a large number
        ("not a workbook", 400, v.IMPORT_NOT_A_FILE),                  # one of the first four bytes changed
    ]
    outcomes = {"read": 0, **{name: 0 for name, _, _ in refusals}}
    for round_ in range(1500):
        crafted = damaged(rng, ORDINARY)
        try:
            list(reader.read_rows(reader.ParsedImport(format="xlsx"), crafted, limits=reader.DIRECT))
            outcome = "read"
        except HTTPException as refusal:
            said = [name for name, status, detail in refusals if (refusal.status_code, refusal.detail) == (status, detail)]
            assert said, f"round {round_}: {refusal.status_code} {refusal.detail!r}"
            outcome = said[0]
        except Exception as other:  # noqa: BLE001
            raise AssertionError(f"round {round_}: {type(other).__name__}: {other}") from other
        outcomes[outcome] += 1
    # both happen in every run (the workbook carries the time it was written, so the counts move a little)
    assert outcomes["read"] > 10 and outcomes["unreadable"] > 100, outcomes
