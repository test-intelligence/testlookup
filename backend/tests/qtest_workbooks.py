"""Workbooks as qTest Manager writes test cases, built here so that a test shows what is in them (TM-1 I5).

No workbook of a real qTest project was there. These hold what Tricentis' documentation of "Export test cases"
and "Import test cases from Excel" says and shows (docs.tricentis.com): the columns ``Name``, ``Id``,
``Attachments``, ``Status``, ``Type``, ``Description``, ``Precondition``, ``Test Step #``, ``Test Step
Description``, ``Test Step Expected Result`` and ``Test Step Attachment``, then the ones that can be added
(``Requirements``, ``Version``, ``Assigned To``, ``Priority``); a case's own fields on the first of its rows and
a row for each step; a sheet for each module, named ``MD-<number> <name>``, unless the cases are merged into one.
"""
from __future__ import annotations

import io
from typing import Any, Mapping, Sequence

from openpyxl import Workbook

COLUMNS = [
    "Name", "Id", "Attachments", "Status", "Type", "Description", "Precondition", "Test Step #",
    "Test Step Description", "Test Step Expected Result", "Test Step Attachment", "Requirements", "Version",
    "Assigned To", "Priority", "Browser",
]
#: The number of the column that a step's number is in, from 0.
STEP = COLUMNS.index("Test Step #")


def book(sheets: Mapping[str, Sequence[Sequence[Any]]], merged: Sequence[tuple[str, str]] = ()) -> bytes:
    """An ``.xlsx`` with these sheets, in order. ``merged``: a sheet, and cells of it that are one cell."""
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(name)
        for row in rows:
            sheet.append(list(row))
    for name, cells in merged:
        workbook[name].merge_cells(cells)
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def case(name: str, number: str, steps: Sequence[Sequence[Any]] = (), **own: Any) -> list[list[Any]]:
    """The rows of one case: its own fields on the first one, and a row for each step after the first."""
    first: list[Any] = [None] * len(COLUMNS)
    first[0], first[1] = name, number
    for column, value in own.items():
        first[COLUMNS.index(column.replace("_", " "))] = value
    rows = [first]
    for index, step in enumerate(steps, start=1):
        row = first if index == 1 else [None] * len(COLUMNS)
        row[STEP:STEP + 1 + len(step)] = [index, *step]
        if index > 1:
            rows.append(row)
    return rows


HOMEPAGE = [
    *case("Open the home page", "TC-7", [
        ("Go to the shop", "The home page is shown"),
        ("Choose <b>Sign in</b>", "<p>The sign-in form is shown</p><p>The basket is kept</p>", "form.png"),
        ("", "Nothing more"),
    ], Status="New", Type="Manual", Description="<p>The home page opens.</p><ul><li>signed out</li><li>signed in</li></ul>",
        Precondition="A browser", Requirements="RQ-7, RQ-8", Version="1.0", Assigned_To="mira", Priority="Urgent",
        Browser="Chrome", Attachments="plan.pdf"),
    *case("Search a product", "TC-8", [("Type 'lamp'", "Lamps are listed")], Status="New", Type="Automation",
          Version="2.0", Priority="Undecided"),
]
CHECKOUT = [
    *case("Pay by card", "TC-12", [("Choose Card", "The card form is shown"), ("Pay", "The order is paid")],
          Status="Baselined", Type="Manual", Description='Pay <img src="https://qtest.example.test/a.png"> now',
          Requirements="RQ-9", Version="3.0", Assigned_To="jonas", Priority="Medium", Browser="Firefox"),
    *case("A basket without steps", "TC-13", Status="New", Type="Performance", Priority="Low"),
]
#: A sheet for each module, as the export writes it by default; the cells of a case's own fields are one cell
#: over the rows of its steps.
EXPORT = book(
    {"MD-2 Homepage": [COLUMNS, *HOMEPAGE], "MD-3 Checkout": [COLUMNS, *CHECKOUT],
     "Notes": [["Exported by", "mira"], ["On", "2026-12-01"]]},
    merged=[("MD-2 Homepage", "A2:A4"), ("MD-2 Homepage", "B2:B4"), ("MD-3 Checkout", "A2:A3"),
            ("MD-3 Checkout", "B2:B3")],
)


def repeated(rows: Sequence[Sequence[Any]]) -> list[list[Any]]:
    """The rows with a case's name and number on every one of its rows, as without merged cells."""
    out: list[list[Any]] = []
    for row in rows:
        row = list(row)
        if row[0] is None and out:
            row[0], row[1] = out[-1][0], out[-1][1]
        out.append(row)
    return out


#: "Merge test cases into one sheet" with "No Cell Merging": one sheet, the name and number on every row.
ONE_SHEET = book({"Test Cases": [COLUMNS, *repeated(HOMEPAGE), *repeated(CHECKOUT)]})
