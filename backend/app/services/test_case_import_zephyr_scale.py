"""A Zephyr Scale XML export read as a sheet of test cases (TM-1 I5).

Zephyr Scale (SmartBear now calls it Zephyr; it was Test Management for Jira
before) writes, with "Export to XML" on its list of test cases, a ``<project>``
with its ``<testCases>``. A ``<testCase>`` has a ``<name>``, an ``<objective>``
and a ``<precondition>``, its ``<priority>``, ``<status>`` and ``<owner>``, its
``<labels>``, the ``<issues>`` it covers (each with its ``<key>``), and a
``<testScript>``. A script of type ``steps`` has ``<steps>``; a ``<step>`` has a
``<description>``, an ``<expectedResult>`` and ``<testData>``. The long texts
are HTML.

Those elements are the ones in the example file of SmartBear's documentation.
SmartBear's converter of other tools' files (zephyr-scale-file-converter),
which writes this format for Zephyr Scale to import, shows more of it: a
``<modelVersion>`` and an ``<exportDate>`` before the cases, a case's
``<component>``, its ``<customFields>`` (a ``<customField>`` with a ``name``, a
``type`` and a ``<value>``) and a script of type ``plain``, written as one text
in ``<details>``. That converter can write the list of cases once for each
case, and the fields once for each field; every one of them is read. What
neither shows (the project's key and folders, the case's ``key``, its
``<folder>``) is read by the name Zephyr Scale gives it, and any other element
of a case becomes a column of its own, so that nothing a file holds is dropped
unseen.

The reader gives the file back as a header row and one row of cells per case,
so the import reads it as it reads a spreadsheet: the same column report, the
same mapping of columns and of priorities and types. :data:`READS` says what a
column is read as when nobody maps it, and :data:`WORDS` what a word of Zephyr
Scale's own is read as. A column is only there when some case has something in
it.

The file is read twice, both times as a stream: once for the columns, once for
the rows. No case stays in memory after its row is made. Document type
definitions and entities are refused.

Pure: nothing here reads or writes the database, and no log line is written.
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterator, Optional

from defusedxml import ElementTree

from app.core.case_import_mapping import COLUMN_NAMES, FIELD_PREFIX, MAX_COLUMNS, header_key
from app.core.test_library_vocab import IMPORT_TOOL_NO_STEP_TEXT, IMPORT_TOOL_PICTURE, IMPORT_TOOL_STEPS_TWICE
from app.services import test_case_import_html as html
from app.services.test_case_import_tools import PARSE_ERRORS, NotThisTool, Sheet, Unreadable

TOOL = "zephyr_scale"
LABEL = "Zephyr Scale"
#: The outermost element of an export.
ROOTS = ("project",)
#: The element of a ``<project>`` that holds its cases. A ``<project>`` without one is another program's file.
CASES, CASE = "testCases", "testCase"
#: The system of the reference each case keeps: ``zephyr-scale:ACM-T12``.
REF_SYSTEM = "zephyr-scale"

KEY, NAME, FOLDER, STEPS, TEST_DATA = "Key", "Name", "Folder", "Steps", "Test Data"
LABELS, COVERAGE, OWNER = "Labels", "Coverage", f"Owner ({LABEL})"
#: Column -> the names it is read by, the first that the import has (a project can have folders off).
READS: dict[str, tuple[str, ...]] = {
    KEY: ("External Ref",),
    NAME: ("Title",),
    FOLDER: ("Folder path", "Suite"),
    "Component": ("Feature Area",),
    LABELS: ("Tags",),
    COVERAGE: ("Requirements",),
    "Precondition": ("Preconditions",),
    STEPS: ("Steps JSON",),
}
#: Column -> Zephyr Scale's own word in it (:func:`header_key`) -> what it is read as when nobody maps it.
#: Its priorities are High, Normal and Low.
WORDS: dict[str, dict[str, str]] = {"Priority": {"normal": "medium"}}
#: The elements of a case that are one line -> their column.
_PLAIN = {"priority": "Priority", "status": "Status", "component": "Component", "owner": OWNER}
#: The elements of a case that are a text, which Zephyr Scale keeps as HTML -> their column.
_RICH = {"objective": "Objective", "precondition": "Precondition"}
#: The columns in the order they are given; custom fields and what else a case holds follow, as they first come.
_ORDER = (KEY, NAME, FOLDER, "Status", "Priority", "Component", LABELS, COVERAGE, "Objective", "Precondition",
          STEPS, TEST_DATA, OWNER)
#: What the file can hold beside its columns, as the report names it.
EMPTY_FOLDERS = "Folders with no test case"
MORE_FIELDS = f"Fields after the first {MAX_COLUMNS}"
#: What a ``<project>`` says about itself, which is not a case's.
_ABOUT_THE_FILE = frozenset({"modelVersion", "projectId", "projectKey", "exportDate", CASES})

#: Deeper than any export: a step of a case is six levels.
MAX_DEPTH = 256
#: The elements of one case. A case with a thousand steps has five thousand.
MAX_CASE_PARTS = 20_000
_WORD_STARTS = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
#: The names an element this reader does not know may not take: the import's own columns, and this reader's.
_TAKEN = frozenset(header_key(name) for name in (*COLUMN_NAMES, *_ORDER))


@dataclass
class _Found:
    """What the first pass over the file learns."""

    columns: dict[str, None] = field(default_factory=dict)     # every column some case fills, as they first come
    left_out: dict[str, None] = field(default_factory=dict)
    folders: dict[str, None] = field(default_factory=dict)     # the folders the file lists
    cases: int = 0
    listed: bool = False                                       # the file has a list of cases, empty or not

    def outside(self, element: Any, above: list[Any]) -> None:
        """An element that ended outside every case: a folder of the list, or something no case will show."""
        if not above:
            return
        top = above[1] if len(above) > 1 else element
        if top.tag in _ABOUT_THE_FILE:
            return
        if top.tag == "folders":
            if element.tag == "folder":
                named = [one.get("name", "") for one in above[2:] if one.tag == "folder"]
                own = element.get("fullPath") or element.get("path") or "/".join([*named, element.get("name", "")])
                self.folders.setdefault(folder_path(own or element.text or ""))
        elif (element.text or "").strip() or any(value.strip() for value in element.attrib.values()):
            self.left_out.setdefault(label_of(top.tag))


def label_of(tag: str) -> str:
    """``estimatedTime`` as a column's name: ``Estimated Time``."""
    words = re.split(r"[_\s-]+", _WORD_STARTS.sub(" ", tag))
    return " ".join(word[:1].upper() + word[1:] for word in words if word)


def folder_path(written: str) -> str:
    """``/Orders/Refunds`` as the path the import takes: ``Orders/Refunds``."""
    return "/".join(" ".join(level.split()) for level in written.split("/") if level.strip())


def _text(element: Any) -> str:
    """The text of an element, with that of the elements inside it."""
    return "".join(element.itertext()) if len(element) else (element.text or "")


def _one_line(element: Any) -> str:
    return " ".join(_text(element).split())


def _rich(written: str, notes: list[str]) -> str:
    """A text that Zephyr Scale keeps as HTML, as the text a test case holds. A picture in it is said and left out."""
    text, pictures = html.text_of(written)
    if pictures and IMPORT_TOOL_PICTURE not in notes:
        notes.append(IMPORT_TOOL_PICTURE)
    return text.strip()


def _flat(element: Any, notes: list[str]) -> str:
    """All that an element this reader has no rule for says, in one cell: its texts and its attributes."""
    said: list[str] = []
    for one in element.iter():
        said += [f"{name}: {' '.join(value.split())}" for name, value in one.attrib.items() if value.strip()]
        text = _rich(one.text or "", notes)
        if text:
            said.append(text)
    return "; ".join(said)


def _put(cells: dict[str, str], column: str, text: str) -> None:
    """``text`` into a cell; after what the cell already has, when two elements of a case share a column."""
    if text:
        cells[column] = f"{cells[column]}\n{text}" if cells.get(column) else text


def _own_column(tag: str) -> str:
    """The column of an element of a case that this reader has no column for: never one that is read by itself."""
    label = label_of(tag) or tag
    return f"{label} ({LABEL})" if header_key(label) in _TAKEN else label


def _issue_key(issue: Any) -> str:
    key = issue.find("key")
    return _one_line(key) if key is not None else " ".join((issue.get("key") or issue.text or "").split())


def _custom(fields: Any, cells: dict[str, str], notes: list[str]) -> None:
    """The case's custom fields into ``cells``, each under its name."""
    for own in fields:
        named = own.find("name")
        name = " ".join((own.get("name") or (_text(named) if named is not None else "")).split()) or label_of(own.tag)
        values = own.findall("value")
        if values:
            text = "; ".join(said for said in (_rich(_text(value), notes) for value in values) if said)
        else:
            text = "; ".join(said for said in (_rich(_text(part), notes) for part in own if part is not named) if said)
            text = text or _rich(own.text or "", notes)
        _put(cells, FIELD_PREFIX + name, text)


def _step(step: Any, notes: list[str], left_out: dict[str, None]) -> tuple[str, str, str]:
    """``(what to do, what to expect, the data)`` of one ``<step>``."""
    action = expected = data = ""
    other: list[tuple[str, str]] = []
    for part in step:
        if part.tag == "description":
            action = _rich(_text(part), notes)
        elif part.tag == "expectedResult":
            expected = _rich(_text(part), notes)
        elif part.tag == "testData":
            data = _rich(_text(part), notes)
        elif part.tag != "index":
            text = _flat(part, notes)
            if text:
                other.append((label_of(part.tag), text))
    if not action:
        # A step with no text of its own and something else in it (a step that calls another case): that is its text.
        action = "\n".join(f"{label}: {text}" for label, text in other)
    else:
        for label, _text_of_it in other:
            left_out.setdefault(f"{label} of a step")
    return action, expected, data


def _lines(text: str) -> list[dict[str, str]]:
    """A script written as one text: a step for each line with something on it."""
    return [{"action": line.strip(), "expected_result": ""} for line in text.splitlines() if line.strip()]


def _script(script: Any, cells: dict[str, str], notes: list[str], left_out: dict[str, None]) -> None:
    """The case's ``<testScript>`` into ``cells``: its steps, and the data of each step as one text."""
    steps: list[dict[str, str]] = []
    data: list[str] = []
    written = [_rich(script.text or "", notes)]
    for part in script:
        if part.tag != "steps":
            written.append(_rich(_text(part), notes))
            continue
        for step in part.findall("step"):
            action, expected, of_step = _step(step, notes, left_out)
            if not action:
                if (expected or of_step) and IMPORT_TOOL_NO_STEP_TEXT not in notes:
                    notes.append(IMPORT_TOOL_NO_STEP_TEXT)
                continue
            steps.append({"action": action, "expected_result": expected})
            if of_step:
                data.append(f"Step {len(steps)}:{chr(10) if chr(10) in of_step else ' '}{of_step}")
    text = "\n".join(one for one in written if one)
    if steps and text:
        notes.append(IMPORT_TOOL_STEPS_TWICE)
    steps = steps or _lines(text)
    if steps:
        cells[STEPS] = json.dumps(steps, ensure_ascii=False)
    _put(cells, TEST_DATA, "\n".join(data))


def cells_of(case: Any, notes: list[str], left_out: dict[str, None]) -> dict[str, str]:
    """One ``<testCase>`` as its cells by column. ``notes`` and ``left_out`` take what the reader has to say."""
    cells: dict[str, str] = {}
    key = " ".join((case.get("key") or "").split())
    for part in case:
        tag = part.tag
        if tag == "key":
            key = key or _one_line(part)
        elif tag == "name":
            cells[NAME] = _one_line(part)
        elif tag == "folder":
            cells[FOLDER] = folder_path(_text(part))
        elif tag in _PLAIN:
            cells[_PLAIN[tag]] = _one_line(part)
        elif tag in _RICH:
            cells[_RICH[tag]] = _rich(_text(part), notes)
        elif tag == "labels":
            cells[LABELS] = "; ".join(said for said in map(_one_line, part) if said) or _one_line(part)
        elif tag == "issues":
            cells[COVERAGE] = "; ".join(said for said in map(_issue_key, part) if said)
        elif tag == "customFields":
            _custom(part, cells, notes)
        elif tag == "testScript":
            _script(part, cells, notes, left_out)
        else:
            _put(cells, _own_column(tag), _flat(part, notes))
    if key:
        cells[KEY] = f"{REF_SYSTEM}:{key}"
    return {column: text for column, text in cells.items() if text}


def _cases(content: bytes, found: Optional[_Found] = None) -> Iterator[Any]:
    """Every ``<testCase>`` of the file's list of cases, in its order. ``found`` takes what is outside them.

    A case is dropped from the tree as soon as it has been given, and so is
    everything outside a case when it ends."""
    open_elements: list[Any] = []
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
                elif len(open_elements) == 2 and element.tag == CASES and found is not None:
                    found.listed = True
                elif len(open_elements) == 3 and element.tag == CASE and open_elements[1].tag == CASES:
                    case, parts = element, 0
                continue
            open_elements.pop()
            if case is not None:
                if element is not case:
                    continue
                yield element
                case = None
            elif found is not None:
                found.outside(element, open_elements)
            if open_elements:
                open_elements[-1].remove(element)
    except (NotThisTool, Unreadable):
        raise
    except PARSE_ERRORS as exc:
        raise Unreadable(str(exc)) from None


def _scan(content: bytes) -> _Found:
    found = _Found()
    seen: dict[str, None] = {}
    used: set[str] = set()
    for case in _cases(content, found):
        found.cases += 1
        cells = cells_of(case, [], found.left_out)
        for column in cells:
            seen.setdefault(column)
        levels = cells.get(FOLDER, "").split("/")
        used.update("/".join(levels[:count]) for count in range(1, len(levels) + 1))
    if not found.listed:
        raise NotThisTool("a project with no list of test cases")
    if any(folder and folder not in used for folder in found.folders):
        found.left_out.setdefault(EMPTY_FOLDERS)
    seen.setdefault(NAME)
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
        for number, case in enumerate(_cases(content), start=1):
            said: list[str] = []
            row = [""] * len(header)
            for column, text in cells_of(case, said, {}).items():
                if column in at:
                    row[at[column]] = text
            if said:
                notes[number] = said
            yield row

    return Sheet(tool=TOOL, label=LABEL, reads=READS, words=WORDS, rows=rows(), left_out=list(found.left_out),
                 notes=notes)
