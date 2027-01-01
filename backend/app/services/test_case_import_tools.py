"""The exports of other test management tools, read as a sheet of test cases (TM-1 I5).

An adapter reads one tool's export and gives it back as a :class:`Sheet`: a
header row and a row of cells for each case. The import then reads that as it
reads a spreadsheet, so the column report, the mapping of columns and the
mapping of priorities and types are the same for a tool's file as for any
other. An adapter also says what its columns are read as when nobody maps
them (:attr:`Sheet.reads`), and what the file holds that no column does.

A tool's file is told by what it holds, not by its name: an ``.xml`` file is
the export of the tool whose outermost element it has (:data:`ROOTS`). An
adapter refuses a file that has its outermost element and is another
program's (:class:`NotThisTool`). A workbook is a tool's when the columns of
its first sheet say so (:func:`open_workbook`); any other workbook is read as
the spreadsheet it is.

Pure: nothing here reads or writes the database, and no log line is written.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field, replace
from types import ModuleType
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence

from defusedxml import ElementTree
from fastapi import HTTPException

from app.core.test_library_vocab import IMPORT_XML_NO_CASE, IMPORT_XML_UNKNOWN, IMPORT_XML_UNREADABLE

#: The outermost element of an XML file -> the adapter that reads it.
ROOTS: dict[str, str] = {"suite": "testrail", "sections": "testrail", "project": "zephyr_scale", "rss": "xray"}
#: What a parser raises for a file that is no XML, has a document type definition or an entity, or names an
#: encoding nobody knows.
PARSE_ERRORS = (SyntaxError, ValueError, LookupError)
#: How much of an upload's start is read to tell whose export it is.
HEAD_BYTES = 64 * 1024
_CONTROL_BYTES = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")       # = test_case_import_file._CONTROL_BYTES
_NOT_IN_A_TYPE = re.compile(r"[^a-z0-9 _-]+")
TYPE_MAX = 50                                              # = ``case_import_mapping.TYPE_RE``
#: expat's codes for a document that ends before it is over: "no element found" and "unclosed token".
_CUT_SHORT = (3, 5)


class Unreadable(ValueError):
    """The file is no XML, or XML that is not read: nested too deep, or a case with too many parts."""


class NotThisTool(ValueError):
    """The file is not an export of the adapter's tool."""


@dataclass
class Sheet:
    """A tool's file as a sheet: :attr:`rows` gives the header, then a row for each case, numbered from 1."""

    tool: str
    #: Column -> the names it is read by, the first of them that the import has.
    reads: Mapping[str, tuple[str, ...]]
    rows: Iterator[list[str]]
    #: What the file holds and no column does.
    left_out: list[str] = field(default_factory=list)
    #: Case number -> what the reader has to say about it. Filled as the rows are read.
    notes: dict[int, list[str]] = field(default_factory=dict)
    #: What the tool is called, as a report names it.
    label: str = ""
    #: Column -> one of the tool's own words in it (``header_key``) -> what it is read as when nobody maps it.
    words: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    #: Case number -> where in the file it is, when its number does not say (a workbook's sheet and row). Filled
    #: as the rows are read.
    places: dict[int, str] = field(default_factory=dict)


def type_like(text: str) -> Optional[str]:
    """A tool's name for a type as one that can be kept: ``Smoke & Sanity`` as ``smoke and sanity``; ``None`` for no name.

    A type is letters, digits, spaces, ``-`` and ``_``. A tool's own names are not bound by that, and a
    case is not refused for the name its tool gave its type."""
    written = _NOT_IN_A_TYPE.sub(" ", text.lower().replace("&", " and "))
    return " ".join(written.split())[:TYPE_MAX].strip() or None


def cleaned(content: bytes) -> bytes:
    """The file without the control characters that XML has no way to write (a tool exports what was pasted in).

    Only where a byte under 32 is such a character: not in UTF-16 or UTF-32, where every other byte is a zero."""
    if content[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in content[:4]:
        return content
    return _CONTROL_BYTES.sub(b"", content) if _CONTROL_BYTES.search(content) else content


def root_of(head: bytes) -> Optional[str]:
    """The name of the outermost element, read from the start of a file; ``None`` when the start ends before it.

    :class:`Unreadable` for a start that is no XML."""
    try:
        for _event, element in ElementTree.iterparse(io.BytesIO(head), events=("start",), forbid_dtd=True):
            return str(element.tag)
    except PARSE_ERRORS as exc:
        if getattr(exc, "code", None) in _CUT_SHORT:
            return None
        raise Unreadable(str(exc)) from None
    return None


def _adapter(root: Optional[str]) -> Optional[ModuleType]:
    tool = ROOTS.get(root or "")
    if tool == "testrail":
        from app.services import test_case_import_testrail

        return test_case_import_testrail
    if tool == "zephyr_scale":
        from app.services import test_case_import_zephyr_scale

        return test_case_import_zephyr_scale
    if tool == "xray":
        from app.services import test_case_import_xray

        return test_case_import_xray
    return None


def refuse_unknown(head: bytes) -> None:
    """422 when the start of an ``.xml`` upload already shows that no adapter reads it.

    A start that ends before the outermost element says nothing, and is let through. So is one whose outermost
    element an adapter reads: whether the file is that tool's is judged when the whole of it is read."""
    try:
        root = root_of(cleaned(head))
    except Unreadable:
        raise HTTPException(status_code=422, detail=IMPORT_XML_UNREADABLE) from None
    if root is not None and _adapter(root) is None:
        raise HTTPException(status_code=422, detail=IMPORT_XML_UNKNOWN)


def open_sheet(content: bytes) -> Sheet:
    """The file as a sheet, its columns known. 422 for a file that is not read, or that has no case."""
    content = cleaned(content)
    try:
        root = root_of(content)
        if root is None:
            raise Unreadable("no element")
        adapter = _adapter(root)
        if adapter is None:
            raise NotThisTool
        sheet: Sheet = adapter.read(content)
    except Unreadable:
        raise HTTPException(status_code=422, detail=IMPORT_XML_UNREADABLE) from None
    except NotThisTool:
        raise HTTPException(status_code=422, detail=IMPORT_XML_UNKNOWN) from None
    return replace(sheet, rows=_guarded(sheet.rows))


def _guarded(rows: Iterator[list[str]]) -> Iterator[list[str]]:
    """The rows; a file that stops being readable part way is the same refusal as one that never was."""
    try:
        yield from rows
    except Unreadable:
        raise HTTPException(status_code=422, detail=IMPORT_XML_UNREADABLE) from None


def open_workbook(sheets: Sequence[tuple[str, Callable[[], Any]]]) -> Optional[Sheet]:
    """A workbook that a tool wrote as a sheet of its cases; ``None`` for any other workbook, which is read as it is.

    ``sheets``: each sheet's name, and a call that gives its rows from the first one, as texts."""
    from app.services import test_case_import_qtest

    return test_case_import_qtest.read(sheets)


def no_case() -> HTTPException:
    return HTTPException(status_code=422, detail=IMPORT_XML_NO_CASE)
