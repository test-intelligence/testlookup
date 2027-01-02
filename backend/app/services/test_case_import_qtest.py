"""A qTest Manager workbook of test cases read as a sheet of test cases (TM-1 I5).

qTest Manager writes test cases as an Excel workbook: Export Test Cases in
Test Design, and the Test Case Detail report. A case is not one row of it. Its
own fields are on the first of its rows, and each of its steps has a row: the
columns ``Test Step #``, ``Test Step Description``, ``Test Step Expected
Result`` and ``Test Step Attachment``. Without "Merge test cases into one
sheet" every module has a sheet of its own, named ``MD-<number> <name>``. The
first row of a sheet names its columns: ``Name``, ``Id`` (``TC-7``),
``Attachments``, ``Status``, ``Type``, ``Description``, ``Precondition`` and,
when they were chosen, ``Requirements``, ``Version``, ``Assigned To`` and
``Priority``. Any other column is a field of the qTest project's own.

That is what Tricentis' documentation of the export and of the import from
Excel says and shows (docs.tricentis.com, "Export test cases" and "Import test
cases from Excel"). No workbook of a real qTest project was there to check
this reader against, so it reads by the names of the columns and keeps every
column it has no rule for.

The reader gives the workbook back as a header row and one row of cells per
case, so the import reads it as it reads a spreadsheet: the steps of a case
become one ``Test Steps`` cell, the sheet's module a ``Module`` cell.
:data:`READS` says what a column is read as when nobody maps it, and
:data:`WORDS` what one of qTest's own words is read as. A sheet is read once,
a row at a time, and one case is held at a time.

Which rows are one case: a row with an ``Id`` starts a case when the ``Id`` is
another one than the case's above it. A row without an ``Id`` starts a case
when it has a ``Name`` that is another one, or the same one without a step
number that goes on. Every other row is a further row of the case above it.

Pure: nothing here reads or writes the database, and no log line is written.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from contextlib import closing
from typing import Any, Callable, Iterable, Iterator, Optional, Sequence

from app.core.case_import_mapping import COLUMN_NAMES, FIELD_PREFIX, MAX_COLUMNS, MAX_TEXT, header_key
from app.core.test_library_vocab import IMPORT_TOOL_NO_STEP_TEXT, IMPORT_TOOL_PICTURE
from app.services import test_case_import_html as html
from app.services.test_case_import_tools import Sheet

TOOL = "qtest"
LABEL = "qTest"
#: The system of the reference each case keeps: ``qtest:TC-7``.
REF_SYSTEM = "qtest"

NAME, ID, MODULE, STEPS = "Name", "Id", "Module", "Test Steps"
VERSION = f"Version ({LABEL})"
STEP_NUMBER, STEP_TEXT, STEP_EXPECTED = "Test Step #", "Test Step Description", "Test Step Expected Result"
STEP_FILES = "Test Step Attachment"
#: The columns of a step (:func:`header_key`) -> what each is.
_STEP_COLUMNS = {
    header_key(STEP_NUMBER): "number", header_key(STEP_TEXT): "text", header_key(STEP_EXPECTED): "expected",
    header_key(STEP_FILES): "files",
}
#: Column -> the names it is read by, the first that the import has (a project can have folders off).
READS: dict[str, tuple[str, ...]] = {
    ID: ("External Ref",),
    NAME: ("Title",),
    MODULE: ("Folder path", "Suite"),
    "Precondition": ("Preconditions",),
    "Requirement Ids": ("Requirements",),
    STEPS: ("Steps JSON",),
}
#: Column -> qTest's own word in it (:func:`header_key`) -> what it is read as when nobody maps it. ``Undecided``
#: is the priority of a case that nobody gave one, which here is the priority of a row without one.
WORDS: dict[str, dict[str, str]] = {"Priority": {"urgent": "critical", "undecided": "medium"}}
#: The fields of a case that qTest has for every project. A column of any other name is a field of the project's own.
_OWN = frozenset(header_key(name) for name in (
    NAME, ID, "Attachments", "Status", "Type", "Description", "Precondition", "Requirements", "Requirement Ids",
    "Version", "Assigned To", "Priority",
))
#: The texts that qTest keeps with their markup.
_RICH = frozenset({"description", "precondition"})
#: The columns that list what a case covers.
_LINKS = frozenset({"requirements", "requirement ids"})
#: One of qTest's own numbers: ``RQ-7``, ``TC-12``.
_NUMBER = re.compile(r"^[A-Z]{2}-\d+$")
_CASE_NUMBER = re.compile(r"^TC-\d+$")
#: The name of a module's sheet: ``MD-2 Homepage``.
_MODULE_SHEET = re.compile(r"^MD-\d+\s+(\S.*)$")
_MANDATORY_MARK = re.compile(r"\s*\*+$")
#: The rows at the start of the first sheet that :func:`is_report` looks at.
_LOOKED_AT = 50
MAX_STEPS = 5_000

#: What a workbook can hold beside its columns, as the report names it.
MORE_COLUMNS = f"Columns after the first {MAX_COLUMNS}"
MORE_STEPS = f"The case has more than {MAX_STEPS:,} steps: the rest were left out."
MORE_ON_A_STEP_ROW = (
    "A further row of the case says something else than its first row in a column that is not a step's: "
    "the first row was kept."
)

#: A sheet's rows from its first one, as texts: a generator, which is closed when it is left early.
Rows = Callable[[], Any]


def no_name_column(sheet: str) -> str:
    return f"Sheet {sheet[:MAX_TEXT]} (its first row has no {NAME} column)"


def column_name(written: str) -> str:
    """A column's name as qTest has it: ``Name *`` of the template for an import is ``Name``."""
    return _MANDATORY_MARK.sub("", " ".join(written.split()))


def module_of(sheet: str) -> str:
    """``Homepage`` for the sheet ``MD-2 Homepage``; nothing for a sheet that is no module's."""
    named = _MODULE_SHEET.match(sheet.strip())
    return " ".join(named[1].split()).replace("/", "-") if named else ""


def links_of(written: str) -> str:
    """``RQ-7, RQ-8`` as the import lists requirements; any other text as it is."""
    parts = [part.strip() for part in written.split(",")]
    return "; ".join(parts) if len(parts) > 1 and all(_NUMBER.match(part) for part in parts) else written


@dataclass
class _Header:
    """The first row of a sheet: where each column is."""

    columns: dict[int, str] = field(default_factory=dict)      # a case's own columns, by where they are
    steps: dict[str, int] = field(default_factory=dict)        # what a step's column is -> where it is
    name: Optional[int] = None
    id: Optional[int] = None

    @property
    def has_steps(self) -> bool:
        return "text" in self.steps or "expected" in self.steps


def _taken() -> frozenset[str]:
    return frozenset(header_key(name) for name in COLUMN_NAMES)


def header_of(cells: Sequence[str]) -> Optional[_Header]:
    """The columns that the row names; ``None`` when it names no ``Name`` column, or a ``Title`` one.

    A column that is neither qTest's own nor one the import has a name for is a field of the qTest project:
    it is given as ``Field: <name>``, which is how a field of the project here is named."""
    found = _Header()
    seen: set[str] = set()
    keeps = _taken()
    for index, raw in enumerate(cells):
        written = column_name(raw or "")
        key = header_key(written)
        if not key or key in seen:
            continue                                       # the first of a repeated column is the column
        seen.add(key)
        if key in _STEP_COLUMNS:
            found.steps[_STEP_COLUMNS[key]] = index
            continue
        if key == header_key(NAME):
            found.name, written = index, NAME
        elif key == header_key(ID):
            found.id, written = index, ID
        elif key == "version":
            written = VERSION
        elif key not in _OWN and key not in keeps and not key.startswith(header_key(FIELD_PREFIX)):
            written = FIELD_PREFIX + written
        found.columns[index] = written
    if found.name is None or "title" in seen:
        return None
    return found


def is_report(sheets: Sequence[tuple[str, Rows]]) -> bool:
    """Whether the workbook is one that qTest wrote, or one written for it.

    Its first sheet names a ``Name`` column and no ``Title`` one, and then it has one of qTest's marks: a
    column of a step, a sheet for each module (every sheet is an ``MD-<number>`` one), or cases numbered
    ``TC-<number>`` in an ``Id`` column."""
    if not sheets:
        return False
    header: Optional[_Header] = None
    with closing(sheets[0][1]()) as rows:
        for number, cells in enumerate(rows):
            if number >= _LOOKED_AT:
                break
            if not any((cell or "").strip() for cell in cells):
                continue
            if header is None:
                header = header_of(cells)
                if header is None:
                    return False
                if header.steps or all(_MODULE_SHEET.match(name.strip()) for name, _rows in sheets):
                    return True
                if header.id is None:
                    return False
                continue
            own = _cell(cells, header.id)
            if own:
                return bool(_CASE_NUMBER.match(own))
    return False


def _cell(cells: Sequence[str], index: Optional[int]) -> str:
    return (cells[index] or "").strip() if index is not None and index < len(cells) else ""


def _step_number(written: str) -> Optional[int]:
    return int(written) if written.isascii() and written.isdigit() else None


@dataclass
class _Case:
    """The rows of one case, folded."""

    row: int                                               # the row of the sheet it starts on
    id: str
    name: str
    cells: dict[str, str]
    steps: list[dict[str, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    last_step: Optional[int] = None


def _rich(written: str, notes: list[str]) -> str:
    text, pictures = html.text_of(written)
    if pictures and IMPORT_TOOL_PICTURE not in notes:
        notes.append(IMPORT_TOOL_PICTURE)
    return text.strip()


def _own_cells(header: _Header, cells: Sequence[str], notes: list[str]) -> dict[str, str]:
    """A row's cells in the case's own columns, by column."""
    found: dict[str, str] = {}
    for index, column in header.columns.items():
        written = cells[index] if index < len(cells) else ""
        if not (written or "").strip():
            continue
        key = header_key(column)
        if index == header.id:
            written = f"{REF_SYSTEM}:{written.strip()}"
        elif key in _RICH:
            written = _rich(written, notes)
        elif key in _LINKS:
            written = links_of(written.strip())
        found[column] = written
    return found


def _add_step(case: _Case, header: _Header, cells: Sequence[str]) -> None:
    text = _rich(_cell(cells, header.steps.get("text")), case.notes)
    expected = _rich(_cell(cells, header.steps.get("expected")), case.notes)
    number = _step_number(_cell(cells, header.steps.get("number")))
    if number is not None:
        case.last_step = number
    if not text:
        if expected and IMPORT_TOOL_NO_STEP_TEXT not in case.notes:
            case.notes.append(IMPORT_TOOL_NO_STEP_TEXT)
        return
    if len(case.steps) >= MAX_STEPS:
        if MORE_STEPS not in case.notes:
            case.notes.append(MORE_STEPS)
        return
    case.steps.append({"action": text, "expected_result": expected})


def _starts_a_case(case: Optional[_Case], own: str, name: str, step: Optional[int]) -> bool:
    if case is None:
        return True
    if own:
        return own != case.id
    if not name:
        return False
    if name != case.name:
        return True
    return not (step is not None and case.last_step is not None and step > case.last_step)


def cases_of(rows: Iterable[list[str]]) -> Iterator[tuple[Optional[_Header], Optional[_Case]]]:
    """The sheet's header, then each of its cases. ``(None, None)`` alone for a sheet whose first row names no
    ``Name`` column, and nothing for a sheet with nothing in it."""
    header: Optional[_Header] = None
    case: Optional[_Case] = None
    for number, cells in enumerate(rows, start=1):
        if not any((cell or "").strip() for cell in cells):
            continue
        if header is None:
            header = header_of(cells)
            yield header, None
            if header is None:
                return
            continue
        own, name = _cell(cells, header.id), " ".join(_cell(cells, header.name).split())
        step = _step_number(_cell(cells, header.steps.get("number")))
        if _starts_a_case(case, f"{REF_SYSTEM}:{own}" if own else "", name, step):
            if case is not None:
                yield header, case
            notes: list[str] = []
            found = _own_cells(header, cells, notes)
            case = _Case(row=number, id=found.get(ID, ""), name=name, cells=found, notes=notes)
        else:
            assert case is not None
            for column, written in _own_cells(header, cells, case.notes).items():
                if column not in case.cells:
                    case.cells[column] = written
                elif case.cells[column] != written and MORE_ON_A_STEP_ROW not in case.notes:
                    case.notes.append(MORE_ON_A_STEP_ROW)
        _add_step(case, header, cells)
    if header is not None and case is not None:
        yield header, case


def _columns(sheets: Sequence[tuple[str, Rows]]) -> tuple[list[str], list[str]]:
    """The columns of the sheet that is given, over every sheet of the workbook; and what the workbook leaves out."""
    columns: dict[str, None] = {}
    left_out: dict[str, None] = {}
    steps = modules = False
    for name, rows in sheets:
        with closing(rows()) as of_sheet:
            first = next(cases_of(of_sheet), None)
        if first is None:
            continue                                       # nothing in the sheet
        header = first[0]
        if header is None:
            left_out.setdefault(no_name_column(name))
            continue
        for column in header.columns.values():
            columns.setdefault(column)
        steps = steps or header.has_steps
        if "files" in header.steps:
            left_out.setdefault(STEP_FILES)
        modules = modules or bool(module_of(name))
    named = list(columns)
    more = [STEPS] * steps + [MODULE] * modules
    if len(named) + len(more) > MAX_COLUMNS:
        named = named[:MAX_COLUMNS - len(more)]
        left_out.setdefault(MORE_COLUMNS)
    return [*named, *more], list(left_out)


def read(sheets: Sequence[tuple[str, Rows]]) -> Optional[Sheet]:
    """The workbook as a sheet of cases; ``None`` for a workbook that is no qTest one.

    ``sheets``: each sheet's name, and a call that gives its rows from the first one, as texts."""
    if not is_report(sheets):
        return None
    header, left_out = _columns(sheets)
    at = {column: index for index, column in enumerate(header)}
    notes: dict[int, list[str]] = {}
    places: dict[int, str] = {}
    sheet = Sheet(tool=TOOL, label=LABEL, reads=READS, words=WORDS, rows=iter(()), left_out=left_out, notes=notes,
                  places=places)

    def rows() -> Iterator[list[str]]:
        yield header
        number = 0
        for name, of_sheet in sheets:
            module = module_of(name)
            with closing(of_sheet()) as its_rows:
                for found, case in cases_of(its_rows):
                    if found is None or case is None:
                        continue
                    number += 1
                    row = [""] * len(header)
                    for column, written in case.cells.items():
                        if column in at:
                            row[at[column]] = written
                    if case.steps:
                        row[at[STEPS]] = json.dumps(case.steps, ensure_ascii=False)
                    if module:
                        row[at[MODULE]] = module
                    if case.notes:
                        notes[number] = case.notes
                    places[number] = f"{name[:MAX_TEXT]}, row {case.row}"
                    yield row

    sheet.rows = rows()
    return sheet
