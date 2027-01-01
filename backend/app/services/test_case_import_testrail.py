"""A TestRail XML export read as a sheet of test cases (TM-1 I5).

TestRail's "Export to XML" writes a ``<suite>`` with its ``<sections>``; each
``<section>`` has a ``<name>``, its ``<cases>`` and the sections inside it. The
file TestRail's own XML import takes is the same without the ``<suite>`` around
it, so both are read. A ``<case>`` has ``<id>``, ``<title>``, ``<template>``,
``<type>``, ``<priority>``, ``<estimate>``, ``<references>`` and, under
``<custom>``, one element for each of the project's case fields, named by the
field's system name (``preconds``, ``steps``, ``expected``, ``mission``, ...).

What a field holds follows TestRail's field types: plain text; a choice as
``<id>`` and ``<value>``; several choices as ``<item>`` elements; separated steps
as ``<step>`` elements with ``<content>`` and ``<expected>``.

The reader gives the file back as a header row and one row of cells per case,
so the import reads it as it reads a spreadsheet: the same column report, the
same mapping of columns and of priorities and types. :data:`READS` says what a
column is read as when nobody maps it. A column is only there when some case
has something in it, so a field TestRail writes empty everywhere is not taken
to clear what a test case holds.

The file is read twice, both times as a stream: once for the columns, once for
the rows. No case stays in memory after its row is made, and nothing outside a
case is kept at all. Document type definitions and entities are refused.

Pure: nothing here reads or writes the database, and no log line is written.
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterator

from defusedxml import ElementTree

from app.core.case_import_mapping import COLUMN_NAMES, FIELD_PREFIX, MAX_COLUMNS, header_key
from app.core.test_library_vocab import IMPORT_TOOL_NO_STEP_TEXT, IMPORT_TOOL_STEPS_TWICE
from app.services.test_case_import_tools import PARSE_ERRORS, NotThisTool, Sheet, Unreadable

TOOL = "testrail"
LABEL = "TestRail"
#: The outermost element of an export, and of the file TestRail's own import takes.
ROOTS = ("suite", "sections")
#: The system of the reference each case keeps: ``testrail:C3863``.
REF_SYSTEM = "testrail"

ID, TITLE, SECTION, SUITE, STEPS = "TestRail ID", "Title", "Section", "Suite", "Steps"
#: Column -> the names it is read by, the first that the import has (a project can have folders off).
READS: dict[str, tuple[str, ...]] = {
    ID: ("External Ref",),
    SECTION: ("Folder path", "Suite"),
    STEPS: ("Steps JSON",),
    "Mission": ("Objective",),
    "Goals": ("Description",),
    "References": ("Requirements",),
}
#: The elements of a case -> their column.
_CASE_COLUMNS = {
    "title": TITLE, "template": "Template", "type": "Type", "priority": "Priority", "assignedto": "Assigned To",
    "estimate": "Estimate", "milestone": "Milestone", "references": "References",
}
#: The fields every TestRail project starts with, by system name -> their column.
_FIELD_COLUMNS = {
    "preconds": "Preconditions", "expected": "Expected Result", "mission": "Mission", "goals": "Goals",
}
#: The columns in the order they are given; the project's own fields follow, as they first come.
_ORDER = (ID, TITLE, SECTION, SUITE, "Template", "Type", "Priority", "Assigned To", "Estimate", "Milestone",
          "References", "Preconditions", STEPS, "Expected Result", "Mission", "Goals")
#: What the file can hold beside its columns, as the report names it.
SECTION_DESCRIPTIONS = "Section descriptions"
MORE_FIELDS = f"Fields after the first {MAX_COLUMNS}"

#: Deeper than any export: a section in a section is two levels, and a step of a case is six more.
MAX_DEPTH = 256
#: The elements of one case. A case with a thousand steps has four thousand.
MAX_CASE_PARTS = 20_000
_SEPARATORS = re.compile(r"[,\s]+")
#: The names an element this reader does not know may not take: the import's own columns, and this reader's.
_TAKEN = frozenset(header_key(name) for name in (*COLUMN_NAMES, *_ORDER))


@dataclass
class _Found:
    """What the first pass over the file learns."""

    columns: dict[str, None] = field(default_factory=dict)     # every column some case fills, as they first come
    left_out: dict[str, None] = field(default_factory=dict)
    cases: int = 0


def label_of(tag: str) -> str:
    """``automation_type`` as a column's name: ``Automation Type``."""
    return " ".join(part.capitalize() for part in re.split(r"[_\s]+", tag) if part)


def _text(element: Any) -> str:
    """The text of an element, with that of the elements inside it."""
    return "".join(element.itertext()) if len(element) else (element.text or "")


def _one_line(element: Any) -> str:
    return " ".join(_text(element).split())


def _choice(element: Any) -> str:
    """One choice: what it is called, or its number when the file has no name for it."""
    named = element.find("value")
    if named is not None and _one_line(named):
        return _one_line(named)
    number = element.find("id")
    return _one_line(number) if number is not None else _one_line(element)


def field_text(element: Any) -> str:
    """A field of a case as the text of a cell: a choice by its name, several of them with ``;`` between."""
    if element.find("item") is not None:
        return "; ".join(text for text in map(_choice, element.findall("item")) if text)
    if element.find("value") is not None or element.find("id") is not None:
        return _choice(element)
    text = _text(element)
    return text if text.strip() else ""


def _separated(element: Any, notes: list[str], left_out: dict[str, None]) -> list[dict[str, str]]:
    """The ``<step>`` elements of a field: each with its text and its expected result."""
    steps: list[dict[str, str]] = []
    for step in element.findall("step"):
        action, expected = "", ""
        for part in step:
            if part.tag == "content":
                action = _text(part).strip()
            elif part.tag == "expected":
                expected = _text(part).strip()
            elif part.tag != "index" and _text(part).strip():
                left_out.setdefault(f"{label_of(part.tag)} of a step")
        if action:
            steps.append({"action": action, "expected_result": expected})
        elif expected and IMPORT_TOOL_NO_STEP_TEXT not in notes:
            notes.append(IMPORT_TOOL_NO_STEP_TEXT)
    return steps


def _lines(text: str) -> list[dict[str, str]]:
    """Steps written as one text: a step for each line with something on it."""
    return [{"action": line.strip(), "expected_result": ""} for line in text.splitlines() if line.strip()]


def _own_column(tag: str) -> str:
    """The column of an element of a case that this reader has no column for: never one that is read by itself."""
    label = label_of(tag) or tag
    return f"{label} ({LABEL})" if header_key(label) in _TAKEN else label


def _custom(fields: Any, cells: dict[str, str], notes: list[str], left_out: dict[str, None]) -> list[dict[str, str]]:
    """The case's fields into ``cells``; its steps are given back, since two fields can hold them."""
    separated: list[dict[str, str]] = []
    written = ""
    for own in fields:
        if own.find("step") is not None:
            separated += _separated(own, notes, left_out)
        elif own.tag == "steps":
            written = _text(own)
        elif own.tag in _FIELD_COLUMNS:
            cells[_FIELD_COLUMNS[own.tag]] = field_text(own)
        else:
            cells[FIELD_PREFIX + (label_of(own.tag) or own.tag)] = field_text(own)
    if separated and written.strip():
        notes.append(IMPORT_TOOL_STEPS_TWICE)
    return separated or _lines(written)


def cells_of(case: Any, sections: tuple[str, ...], suite: str, notes: list[str],
             left_out: dict[str, None]) -> dict[str, str]:
    """One ``<case>`` as its cells by column. ``notes`` and ``left_out`` take what the reader has to say."""
    cells: dict[str, str] = {SECTION: "/".join(sections), SUITE: suite}
    steps: list[dict[str, str]] = []
    for part in case:
        if part.tag == "id":
            number = _one_line(part)
            cells[ID] = f"{REF_SYSTEM}:{number}" if number else ""
        elif part.tag == "references":
            cells["References"] = "; ".join(key for key in _SEPARATORS.split(_text(part)) if key)
        elif part.tag in _CASE_COLUMNS:
            cells[_CASE_COLUMNS[part.tag]] = _one_line(part)
        elif part.tag == "custom":
            steps += _custom(part, cells, notes, left_out)
        else:
            cells[_own_column(part.tag)] = field_text(part)
    if steps:
        cells[STEPS] = json.dumps(steps, ensure_ascii=False)
    return {column: text for column, text in cells.items() if text}


def _section_name(element: Any) -> str:
    """A section's name as one level of a path: a ``/`` in it would be read as two levels."""
    return " ".join(_text(element).replace("/", "-").split())


def _cases(content: bytes, left_out: dict[str, None]) -> Iterator[tuple[tuple[str, ...], str, Any]]:
    """Every ``<case>`` of the file in its order, with the names of the sections it is in and the suite's name.

    A case is dropped from the tree as soon as it has been given, and so is
    everything outside a case when it ends."""
    open_elements: list[Any] = []
    sections: list[tuple[Any, str]] = []                   # each open section, and its name once it is read
    suite = ""
    case: Any = None
    parts = 0
    try:
        events = ElementTree.iterparse(io.BytesIO(content), events=("start", "end"), forbid_dtd=True)
        for event, element in events:
            if event == "start":
                if not open_elements and element.tag not in ROOTS:
                    raise NotThisTool(element.tag)
                open_elements.append(element)
                if len(open_elements) > MAX_DEPTH:
                    raise Unreadable("nested too deep")
                if case is not None:
                    parts += 1
                    if parts > MAX_CASE_PARTS:
                        raise Unreadable("a case with too many parts")
                elif element.tag == "case":
                    case, parts = element, 0
                elif element.tag == "section":
                    sections.append((element, ""))
                continue
            open_elements.pop()
            parent = open_elements[-1] if open_elements else None
            if case is not None:
                if element is not case:
                    continue
                yield tuple(name for _section, name in sections if name), suite, element
                case = None
            elif element.tag == "section":
                sections.pop()
            elif element.tag == "name" and sections and parent is sections[-1][0]:
                sections[-1] = (parent, _section_name(element))
            elif element.tag == "name" and parent is not None and len(open_elements) == 1 and parent.tag == "suite":
                suite = _one_line(element)
            elif element.tag == "description" and sections and parent is sections[-1][0] and _text(element).strip():
                left_out.setdefault(SECTION_DESCRIPTIONS)
            if parent is not None:
                parent.remove(element)
    except (NotThisTool, Unreadable):
        raise
    except PARSE_ERRORS as exc:
        raise Unreadable(str(exc)) from None


def _scan(content: bytes) -> _Found:
    found = _Found()
    seen: dict[str, None] = {}
    for sections, suite, case in _cases(content, found.left_out):
        found.cases += 1
        for column in cells_of(case, sections, suite, [], found.left_out):
            seen.setdefault(column)
    seen.setdefault(TITLE)
    known = [column for column in _ORDER if column in seen]
    own = [column for column in seen if column not in _ORDER]
    if len(known) + len(own) > MAX_COLUMNS:
        own = own[:MAX_COLUMNS - len(known)]
        found.left_out.setdefault(MORE_FIELDS)
    found.columns = dict.fromkeys([*known, *own])
    return found


def read(content: bytes) -> Sheet:
    """The file as a sheet. :class:`NotThisTool`, or :class:`Unreadable`, before any row is given."""
    found = _scan(content)
    header = list(found.columns)
    at = {column: index for index, column in enumerate(header)}
    notes: dict[int, list[str]] = {}

    def rows() -> Iterator[list[str]]:
        yield header
        for number, (sections, suite, case) in enumerate(_cases(content, {}), start=1):
            said: list[str] = []
            row = [""] * len(header)
            for column, text in cells_of(case, sections, suite, said, {}).items():
                if column in at:
                    row[at[column]] = text
            if said:
                notes[number] = said
            yield row

    return Sheet(tool=TOOL, label=LABEL, reads=READS, rows=rows(), left_out=list(found.left_out), notes=notes)
