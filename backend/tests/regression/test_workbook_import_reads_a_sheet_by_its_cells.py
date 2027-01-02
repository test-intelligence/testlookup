"""A sheet of an uploaded workbook is read by the cells it has, not by the size it states (2027-01-01, TM-1 I5).

A sheet's XML can say how large it is (``<dimension ref="A1:XFD20000"/>``). openpyxl believed it: every row,
the ones the file leaves out too, was filled out to the stated width, and the import then looked at every one
of those cells. A workbook of 5 KB with one cell in column ``XFD`` of row 20,000 cost 328 million cells and a
quarter of a minute; at the last row of a sheet it was a quarter of an hour, in the request. A stated size
that was too small did the opposite: the cells outside it were dropped without a word.

What holds now, and is measured here by counting cells and not by the clock:

* a row is as long as to its own last cell, and a row the file leaves out costs nothing but its number;
* a row keeps the number that the program shows, so a report still names the right row;
* no more cells are read than the import's limit of rows allows as full rows, twice; a workbook over that is
  refused with its own sentence, and so is a row after the last one that a sheet can have;
* a stated size that is too small, or missing, drops nothing.
"""
from __future__ import annotations

import dataclasses
import io
import zipfile

import pytest
from fastapi import HTTPException
from openpyxl import Workbook

from app.core import test_library_vocab as v
from app.services import test_case_import_file as reader
from app.worker import test_case_import_runner as runner

pytestmark = pytest.mark.regression

_SHEET = ('<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
          "{dimension}<sheetData>{rows}</sheetData></worksheet>")


def cell(ref: str, text: str) -> str:
    return f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>'


def row(number: int, *cells: tuple[str, str]) -> str:
    return f'<row r="{number}">' + "".join(cell(f"{column}{number}", text) for column, text in cells) + "</row>"


def workbook(*sheets: tuple[str, str | None]) -> bytes:
    """An ``.xlsx`` whose sheets hold exactly this XML: the rows, and the size the sheet states (``None``: none)."""
    book = Workbook()
    for number in range(1, len(sheets)):
        book.create_sheet(f"MD-{number} More")
    book.active.title = "MD-0 First" if len(sheets) > 1 else "Sheet1"
    plain = io.BytesIO()
    book.save(plain)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(plain.getvalue())) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as made:
        at = 0
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename.startswith("xl/worksheets/sheet"):
                rows, stated = sheets[at]
                at += 1
                dimension = f'<dimension ref="{stated}"/>' if stated else ""
                data = _SHEET.format(dimension=dimension, rows=rows).encode()
            made.writestr(info, data)
        assert at == len(sheets)
    return out.getvalue()


@pytest.fixture
def looked_at(monkeypatch) -> list[int]:
    """How many cells the import turned into text: one entry for each."""
    seen: list[int] = []
    real = reader.cell_text
    monkeypatch.setattr(reader, "cell_text", lambda value: (seen.append(1), real(value))[1])
    return seen


def read(content: bytes, limits: reader.Limits = reader.DIRECT) -> list[tuple[int, dict[str, str]]]:
    return list(reader.read_rows(reader.ParsedImport(format="xlsx"), content, limits=limits))


def refusal(content: bytes, limits: reader.Limits = reader.DIRECT) -> object:
    with pytest.raises(HTTPException) as caught:
        read(content, limits)
    assert caught.value.status_code == 422
    return caught.value.detail


TITLES = row(1, ("A", "Title"), ("B", "Priority"))


@pytest.mark.parametrize("stated", ["A1:XFD20000", "A1:B2", None], ids=["the whole width", "too small", "none"])
def test_a_cell_far_to_the_right_and_far_down_costs_its_own_row_and_no_other(stated, looked_at):
    content = workbook((TITLES + row(20_000, ("A", "Pay an order"), ("XFD", "far")), stated))
    assert len(content) < 6_000
    assert read(content) == [(20_000, {"title": "Pay an order"})]
    # The header's two cells, twice (its first look says whose workbook it is), and the one row to its last
    # column. It was 327,680,000 for the stated width.
    assert len(looked_at) == 2 * 2 + reader.XLSX_LAST_COLUMN


def test_a_row_keeps_the_number_the_program_shows(looked_at):
    content = workbook((TITLES + row(5, ("A", "Pay")) + row(1_048_576, ("A", "Last row of a sheet"), ("B", "low")), "A1:B1048576"))
    assert read(content) == [(5, {"title": "Pay"}), (1_048_576, {"title": "Last row of a sheet", "priority": "low"})]
    assert len(looked_at) == 2 * 2 + 1 + 2                   # the rows between cost no cell


@pytest.mark.parametrize("stated", ["A1:A2", "A1", "C7:D9", None])
def test_a_stated_size_that_is_wrong_drops_nothing(stated):
    """On 2027-01-01 ``A1:A2`` gave the first case without its priority and not the second; ``A1`` gave none."""
    content = workbook((TITLES + row(2, ("A", "Pay"), ("B", "high")) + row(3, ("A", "Refund"), ("B", "low")), stated))
    assert read(content) == [(2, {"title": "Pay", "priority": "high"}), (3, {"title": "Refund", "priority": "low"})]


def test_a_row_after_the_last_one_of_a_sheet_is_no_workbook():
    for number in (reader.XLSX_LAST_ROW + 1, 4_000_000_000):
        assert refusal(workbook((TITLES + row(number, ("A", "Pay")), None))) == v.IMPORT_UNREADABLE
    assert len(read(workbook((TITLES + row(reader.XLSX_LAST_ROW, ("A", "Pay")), None)))) == 1


def test_no_more_cells_are_read_than_the_limit_of_rows_allows(looked_at):
    few = dataclasses.replace(reader.DIRECT, rows=5)
    allowed = reader.most_cells(few)
    assert allowed == 2 * 5 * reader.XLSX_LAST_COLUMN
    wide = "".join(row(number, ("XFD", " ")) for number in range(2, 40))        # 38 rows, each a sheet wide, all blank
    assert refusal(workbook((TITLES + wide, None)), few) == v.IMPORT_XLSX_TOO_SPARSE
    assert len(looked_at) <= allowed                       # it stops before the row that is one too many
    # Rows that are a sheet wide and within the limit are read: five cases in the last column, and their header.
    looked_at.clear()
    titles = row(1, ("XFD", "Title"))
    cases = "".join(row(number, ("XFD", f"Case {number}")) for number in range(2, 7))
    assert [found["title"] for _n, found in read(workbook((titles + cases, None)), few)] == [f"Case {n}" for n in range(2, 7)]
    assert len(looked_at) == (1 + 6) * reader.XLSX_LAST_COLUMN                  # the header's first look, then all six


def test_the_rows_that_a_file_leaves_out_count_too():
    """A row costs one cell at the least, so a sheet cannot ask for a million empty rows many times over."""
    few = dataclasses.replace(reader.DIRECT, rows=5)
    far = TITLES + row(reader.most_cells(few) + 2, ("A", "Pay"))
    assert refusal(workbook((far, None)), few) == v.IMPORT_XLSX_TOO_SPARSE
    assert len(read(workbook((TITLES + row(reader.most_cells(few) - 10, ("A", "Pay")), None)), few)) == 1


def test_the_sheets_of_a_tools_workbook_share_the_one_limit():
    """A qTest workbook is read sheet after sheet (TM-1 I5): every sheet spends from what the workbook may cost."""
    few = dataclasses.replace(reader.DIRECT, rows=5)
    names = row(1, ("A", "Name"), ("B", "Id"))
    share = reader.most_cells(few) // 3
    each = names + row(share, ("A", "Pay"), ("B", "TC-1"))
    assert [found["title"] for _n, found in read(workbook((each, None), (each, None)), few)] == ["Pay", "Pay"]
    assert refusal(workbook(*[(each, None)] * 4), few) == v.IMPORT_XLSX_TOO_SPARSE
    # A spreadsheet is its first sheet: what the others hold is never read, and costs nothing.
    own = TITLES + row(share, ("A", "Pay"))
    assert len(read(workbook((own, None), *[(each, None)] * 6), few)) == 1


def test_the_limits_in_use():
    assert reader.most_cells(reader.DIRECT) == 2 * v.IMPORT_MAX_ROWS * 16_384 == 65_536_000
    assert reader.most_cells(runner.LIMITS) == 2 * runner.LIMITS.rows * 16_384
    assert (reader.XLSX_LAST_ROW, reader.XLSX_LAST_COLUMN) == (1_048_576, 16_384)
    assert "rows and columns" in v.IMPORT_XLSX_TOO_SPARSE
