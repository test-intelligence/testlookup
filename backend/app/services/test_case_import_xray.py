"""Jira's XML export of issues read as a sheet of test cases: the tests of Xray, and of Zephyr Squad (TM-1 I5).

Xray for Jira Server and Data Center keeps a test as a Jira issue, so its
tests leave Jira the way issues do: Export, XML on a list of issues writes an
``<rss>`` with a ``<channel>`` and an ``<item>`` for each issue. An item has
its ``<key>``, ``<summary>``, ``<description>``, ``<type>``, ``<priority>``,
``<status>``, ``<labels>``, ``<component>``, ``<issuelinks>`` and its
``<customfields>``. Xray's steps are the custom field whose key is
:data:`XRAY_STEPS`: ``<steps>`` with a ``<step>`` for each, which has an
``<index>`` and then ``<step>``, ``<data>`` and ``<result>`` (or ``<Action>``,
``<Data>`` and ``<Expected_Result>``). Zephyr Squad (Zephyr for Jira) keeps
its steps the same way under :data:`SQUAD_STEPS`, with an ``<orderId>``.

Those elements are the ones that SmartBear's converter of these files reads
(github.com/SmartBear/zephyr-scale-file-converter). The names of Xray's other
fields (Test Type, Cucumber Scenario, Test Repository Path) are from Xray's
documentation of its custom fields. No export of a real project was there to
check this reader against. So what an item holds beside them becomes a column
of its own, and nothing a file holds is dropped unseen.

Xray writes the text of a step as it is kept, which is not always XML: a
``<br>`` that is never closed, or an ``&`` alone. A file that cannot be read
for that is read once more with the texts of Xray's steps taken as they are
written (:func:`as_written`).

Which issues are test cases: one whose type is ``Test``, and one that has
steps or Xray's Test Type. Any other issue of the file is left out and the
report says so. Xray for Jira Cloud keeps its steps outside Jira's issues, so
a file from there has none; its cases are read without steps.

The reader gives the file back as a header row and one row of cells per case,
so the import reads it as it reads a spreadsheet. :data:`READS` says what a
column is read as when nobody maps it, and :data:`WORDS` what one of Jira's
own words is read as. A column is only there when some case has something in
it. The file is read twice, both times as a stream. Document type definitions
and entities are refused.

Pure: nothing here reads or writes the database, and no log line is written.
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterator, Optional
from xml.etree.ElementTree import tostring  # noqa: S405 -- writes an element this module parsed; it parses nothing

from defusedxml import ElementTree

from app.core.case_import_mapping import COLUMN_NAMES, FIELD_PREFIX, MAX_COLUMNS, header_key
from app.core.test_library_vocab import IMPORT_TOOL_NO_STEP_TEXT, IMPORT_TOOL_PICTURE, IMPORT_TOOL_STEPS_TWICE
from app.services import test_case_import_html as html
from app.services.test_case_import_tools import PARSE_ERRORS, NotThisTool, Sheet, Unreadable

TOOL = "xray"
#: What the file is called in a report: by the add-on whose fields it has, or Jira's own name without one.
XRAY, SQUAD, JIRA = "Xray", "Zephyr Squad", "Jira"
LABEL = XRAY
#: The outermost element of an export.
ROOTS = ("rss",)
CHANNEL, ITEM = "channel", "item"
#: The system of the reference each case keeps: ``jira:CALC-12``. The key is Jira's, whichever add-on has the steps.
REF_SYSTEM = "jira"
#: The keys of the custom fields that hold the steps, and what every key of each add-on starts with.
XRAY_STEPS = "com.xpandit.plugins.xray:manual-test-steps-custom-field"
SQUAD_STEPS = "com.thed.zephyr.je:zephyr-je-customfield-teststep"
_XRAY_KEYS, _SQUAD_KEYS = "com.xpandit.plugins.xray:", "com.thed.zephyr.je:"
#: The type of the issues that are tests, in Xray and in Zephyr Squad.
TEST_TYPE = "test"

KEY, SUMMARY, FOLDER, STEPS, TEST_DATA = "Key", "Summary", "Test Repository Path", "Steps", "Test Data"
ISSUE_TYPE, KIND, LABELS, COVERAGE, LINKS = "Issue Type", "Test Type", "Labels", "Coverage", "Links"
#: Column -> the names it is read by, the first that the import has (a project can have folders off).
READS: dict[str, tuple[str, ...]] = {
    KEY: ("External Ref",),
    SUMMARY: ("Title",),
    FOLDER: ("Folder path", "Suite"),
    KIND: ("Type",),
    "Component": ("Feature Area",),
    LABELS: ("Tags",),
    COVERAGE: ("Requirements",),
    STEPS: ("Steps JSON",),
}
#: Column -> Jira's own word in it (:func:`header_key`) -> what it is read as when nobody maps it. Jira's
#: priorities are Highest to Lowest, and Blocker to Trivial on an older site.
WORDS: dict[str, dict[str, str]] = {"Priority": {
    "highest": "critical", "lowest": "low", "blocker": "critical", "major": "high", "minor": "low", "trivial": "low",
}}
#: The elements of an item that are one line -> their column.
_PLAIN = {
    "link": "Link", "type": ISSUE_TYPE, "priority": "Priority", "status": "Status", "resolution": "Resolution",
    "parent": "Parent", "security": "Security Level", "created": "Created", "updated": "Updated",
    "resolved": "Resolved", "due": "Due",
}
#: The elements of an item that repeat, one for each value -> their column.
_MANY = {"component": "Component", "version": "Affects Version", "fixVersion": "Fix Version"}
#: The elements of an item that are a text, which Jira writes as HTML -> their column.
_RICH = {"description": "Description", "environment": "Environment"}
_PEOPLE = {"assignee": "Assignee", "reporter": "Reporter"}
#: What says the same as another element of the item, or only how Jira draws it.
_SAID_ELSEWHERE = frozenset({"title", "project", "statusCategory"})
#: The elements of an item that no column shows -> what the report calls them.
_NO_COLUMN = {
    "comments": "Comments", "attachments": "Attachments", "subtasks": "Sub-tasks", "votes": "Votes and watchers",
    "watches": "Votes and watchers", "timeoriginalestimate": "Time tracking", "timeestimate": "Time tracking",
    "timespent": "Time tracking", "aggregatetimeoriginalestimate": "Time tracking",
    "aggregatetimeremainingestimate": "Time tracking", "aggregatetimespent": "Time tracking",
}
#: The link that says what a test covers: Xray's ``tests``, as the item of the test has it.
_COVERS = "tests"
#: Xray's custom fields that are read by a rule of their own: the end of the key, or the name -> what it is.
_XRAY_FIELDS = {
    "test-type-custom-field": "kind", "test type": "kind",
    "steps-editor-custom-field": "scenario", "cucumber scenario": "scenario",
    "test-repository-path-custom-field": "folder", "test repository path": "folder",
}
#: The columns in the order they are given; custom fields and what else a case holds follow, as they first come.
_ORDER = (KEY, SUMMARY, FOLDER, ISSUE_TYPE, "Status", "Priority", KIND, "Component", LABELS, COVERAGE, LINKS,
          "Description", STEPS, TEST_DATA, "Environment", "Affects Version", "Fix Version", "Assignee", "Reporter",
          "Resolution", "Parent", "Security Level", "Created", "Updated", "Resolved", "Due", "Link")
#: What the file can hold beside its columns, as the report names it.
NOT_TESTS = "Issues that are not tests"
NO_STEPS = "Test steps (the file has none)"
STEP_ATTACHMENTS = "Attachments of a step"
MORE_FIELDS = f"Fields after the first {MAX_COLUMNS}"
#: The types that :data:`NOT_TESTS` names at most.
_TYPES_NAMED = 5

#: Deeper than any export: a step of a case is eight levels.
MAX_DEPTH = 256
#: The elements of one item. A test with a thousand steps has five thousand.
MAX_CASE_PARTS = 20_000
_WORD_STARTS = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
#: The names an element this reader does not know may not take: the import's own columns, and this reader's.
_TAKEN = frozenset(header_key(name) for name in (*COLUMN_NAMES, *_ORDER))
#: Nobody: Jira writes ``-1`` for the username, or for the account's id, of an issue that is not assigned.
_NOBODY = "-1"

# ── a file whose steps are not XML ────────────────────────────────────────────
# Read with ``find``, a part at a time: each byte of the file is looked at a fixed number of times, whatever it holds.

#: An ``&`` that starts no reference to a character.
_BARE_AMPERSAND = re.compile(rb"&(?!(?:#[0-9]{1,8}|#x[0-9A-Fa-f]{1,8}|amp|lt|gt|quot|apos);)")
_STEPS_KEY = b'key="' + XRAY_STEPS.encode() + b'"'
#: A field's values end where its ``<customfieldvalues>`` does (``</customfield`` also starts the end of a name).
_FIELD, _FIELD_END, _INDEX_END, _STEP_END = b"<customfield", b"</customfieldvalues", b"</index", b"</step"
_TEXT, _TEXT_END = b"<![CDATA[", b"]]>"
_SPACE = b" \t\r\n"
#: The three texts of a step as Xray names them, in the older files and in the newer ones.
_SPELLINGS = ((b"step", b"data", b"result"), (b"Action", b"Data", b"Expected_Result"))


class _Finder:
    """``find`` for a reader that only moves forward: what was found ahead is not looked for again."""

    def __init__(self, content: bytes) -> None:
        self.content = content
        self._found: dict[bytes, int] = {}

    def __call__(self, what: bytes, at: int) -> int:
        found = self._found.get(what)
        if found is None or 0 <= found < at:
            found = self._found[what] = self.content.find(what, at)
        return found


def _after_space(content: bytes, at: int) -> int:
    while at < len(content) and content[at] in _SPACE:
        at += 1
    return at


def _tag_end(content: bytes, at: int, name: bytes) -> tuple[int, bool]:
    """Where the tag ``<name>`` or ``<name/>`` that starts at ``at`` ends, and whether it is empty; ``-1`` for no such tag."""
    if not content.startswith(b"<" + name, at):
        return -1, False
    end = _after_space(content, at + 1 + len(name))
    if content.startswith(b"/>", end):
        return end + 2, True
    return (end + 1, False) if content.startswith(b">", end) else (-1, False)


def _as_text(text: bytes) -> bytes:
    """The text of one part of a step as character data, which says nothing to a parser."""
    if not text.strip() or (text.lstrip().startswith(_TEXT) and text.rstrip().endswith(_TEXT_END)):
        return text
    return _TEXT + text.replace(_TEXT_END, b"]]]]><![CDATA[>") + _TEXT_END


class _TextEnds:
    """Where the text of one part of a step ends, for a reader that only moves forward.

    The step and the text of what to do are both a ``<step>``, so a text ends at the closing tag that what
    follows a text of its kind comes after, which is not always the first closing tag. An end that was found
    ahead, and one that was not found at all, is not looked for again."""

    def __init__(self, content: bytes) -> None:
        self.content = content
        self._found: dict[tuple[bytes, bytes], tuple[int, int]] = {}

    def __call__(self, name: bytes, follows: bytes, at: int) -> tuple[int, int]:
        """``(where the closing tag starts, where its ``>`` is)`` at or after ``at``; ``(-1, -1)`` for none."""
        found = self._found.get((name, follows))
        if found is not None and (found[0] < 0 or found[0] >= at):
            return found
        content, closing = self.content, b"</" + name
        close, closed = content.find(closing, at), -1
        while close >= 0:
            closed = _after_space(content, close + len(closing))
            if content.startswith(b">", closed) and content.startswith(follows, _after_space(content, closed + 1)):
                break
            close, closed = content.find(closing, close + 2), -1
        self._found[(name, follows)] = (close, closed)
        return close, closed


def _step_as_written(content: bytes, at: int, out: list[bytes], ends: _TextEnds) -> int:
    """From after an ``</index>``: the three texts of the step, as text. Where it got to; ``at`` when this is no step."""
    for names in _SPELLINGS:
        here = at
        parts: list[tuple[int, int, int, int]] = []        # a part's start, its text's start and end, its own end
        for place, name in enumerate(names):
            end, empty = _tag_end(content, _after_space(content, here), name)
            if end < 0:
                break
            if empty:
                parts.append((here, end, end, end))
                here = end
                continue
            follows = b"<" + names[place + 1] if place + 1 < len(names) else _STEP_END
            close, closed = ends(name, follows, end)
            if close < 0:
                break
            parts.append((here, end, close, closed + 1))
            here = closed + 1
        else:
            for start, text, text_end, end in parts:
                out += [content[start:text], _as_text(content[text:text_end]), content[text_end:end]]
            return here
    return at


def _steps_as_written(content: bytes) -> bytes:
    """What Xray's field of steps holds, with the texts of every step as text."""
    out: list[bytes] = []
    find, ends = _Finder(content), _TextEnds(content)
    at = 0
    while True:
        index = find(_INDEX_END, at)
        end = find(b">", index) if index >= 0 else -1
        if end < 0:
            break
        out.append(content[at:end + 1])
        at = _step_as_written(content, end + 1, out, ends)
    out.append(content[at:])
    return b"".join(out)


def _ampersands(content: bytes) -> bytes:
    """Every ``&`` that stands alone written as one; not in what is character data already."""
    out: list[bytes] = []
    at = 0
    while True:
        text = content.find(_TEXT, at)
        end = content.find(_TEXT_END, text) if text >= 0 else -1
        if end < 0:
            break
        out += [_BARE_AMPERSAND.sub(b"&amp;", content[at:text]), content[text:end + len(_TEXT_END)]]
        at = end + len(_TEXT_END)
    out.append(_BARE_AMPERSAND.sub(b"&amp;", content[at:]))
    return b"".join(out)


def as_written(content: bytes) -> bytes:
    """The file with the texts of Xray's steps taken as they are written, and every ``&`` that stands alone as one.

    Only for a file that is not XML as it is. Only where a character is one byte or more of its own: not in
    UTF-16 or UTF-32."""
    if content[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in content[:4]:
        return content
    out: list[bytes] = []
    find = _Finder(content)
    at = 0
    while True:
        key = content.find(_STEPS_KEY, at)
        if key < 0:
            break
        field_start = content.rfind(_FIELD, at, key)
        opened = find(b">", key)
        closes = find(_FIELD_END, opened) if opened >= 0 else -1
        if field_start < 0 or closes < 0 or b">" in content[field_start:key]:
            at_next = key + len(_STEPS_KEY)                # the key is not that of a field here: it is only text
            out.append(_ampersands(content[at:at_next]))
            at = at_next
            continue
        out += [_ampersands(content[at:opened + 1]), _steps_as_written(content[opened + 1:closes])]
        at = closes
    out.append(_ampersands(content[at:]))
    return b"".join(out)


# ── what an item says ─────────────────────────────────────────────────────────


@dataclass
class _Found:
    """What the first pass over the file learns."""

    columns: dict[str, None] = field(default_factory=dict)     # every column some case fills, as they first come
    left_out: dict[str, None] = field(default_factory=dict)
    cases: int = 0
    others: dict[str, int] = field(default_factory=dict)       # the issues that are no tests, by their type
    jira: bool = False                                         # the channel says how many issues it has, as Jira's does
    keyed: bool = False                                        # some item has a key, as an issue has
    items: int = 0
    xray: bool = False
    squad: bool = False
    steps: bool = False                                        # some case has steps

    @property
    def label(self) -> str:
        return XRAY if self.xray else SQUAD if self.squad else JIRA


def label_of(tag: str) -> str:
    """``fixVersion`` as a column's name: ``Fix Version``."""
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


def _markup(element: Any) -> str:
    """What an element holds as it was written: its text, and the elements inside it as markup."""
    if not len(element):
        return element.text or ""
    return (element.text or "") + "".join(tostring(inside, encoding="unicode") for inside in element)


def _rich(written: str, notes: list[str]) -> str:
    """A text that Jira writes as HTML, as the text a test case holds. A picture in it is said and left out."""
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


def _put(cells: dict[str, str], column: str, text: str, between: str = "\n") -> None:
    """``text`` into a cell; after what the cell already has, when two elements of a case share a column."""
    if text:
        cells[column] = f"{cells[column]}{between}{text}" if cells.get(column) else text


def _own_column(tag: str) -> str:
    """The column of an element of an item that this reader has no column for: never one that is read by itself."""
    label = label_of(tag) or tag
    return f"{label} ({JIRA})" if header_key(label) in _TAKEN else label


def _person(element: Any) -> str:
    """Who an issue is assigned to or was reported by; nothing for nobody.

    Their username, where the file has one (Jira Server and Data Center): an owner of a test case is found by a
    username or an address, never by a name. Jira Cloud writes only an account's id, which names nobody
    outside Jira, so there the name is what is read.
    """
    username, account = (" ".join((element.get(name) or "").split()) for name in ("username", "accountid"))
    if _NOBODY in (username, account):
        return ""
    return username or _one_line(element) or account


def _links(links: Any, cells: dict[str, str]) -> None:
    """The issues an item is linked to: those it tests as its coverage, the others with how they are linked."""
    for kind in links.iter("issuelinktype"):
        named = kind.find("name")
        for way in kind:
            if way.tag not in ("outwardlinks", "inwardlinks"):
                continue
            how = " ".join((way.get("description") or (_text(named) if named is not None else "")).split())
            keys = [key for key in (_one_line(one) for one in way.iter("issuekey")) if key]
            if how.lower() == _COVERS:
                _put(cells, COVERAGE, "; ".join(keys), "; ")
            else:
                _put(cells, LINKS, "; ".join(f"{how} {key}".strip() for key in keys), "; ")


def _in_order(steps: list[Any]) -> list[Any]:
    """The steps by their number, when every one has one; as the file has them otherwise."""
    numbers: list[int] = []
    for step in steps:
        at = step.find("index")
        at = step.find("orderId") if at is None else at
        written = (at.text or "").strip() if at is not None else ""
        if not written.isascii() or not written.isdigit():
            return steps
        numbers.append(int(written))
    return [step for _number, _place, step in sorted(zip(numbers, range(len(steps)), steps))]


#: The parts of a step -> what each is.
_STEP_PARTS = {
    "step": "action", "action": "action", "data": "data", "result": "expected", "expected_result": "expected",
    "expected result": "expected",
}
_STEP_NUMBERS = frozenset({"index", "orderid", "id"})


def _step(step: Any, notes: list[str], left_out: dict[str, None]) -> tuple[str, str, str]:
    """``(what to do, what to expect, the data)`` of one step."""
    said = {"action": "", "expected": "", "data": ""}
    other: list[tuple[str, str]] = []
    for part in step:
        name = part.tag.lower()
        if name in _STEP_PARTS:
            said[_STEP_PARTS[name]] = _rich(_markup(part), notes)
        elif name == "attachments":
            if len(part) or (part.text or "").strip():
                left_out.setdefault(STEP_ATTACHMENTS)
        elif name not in _STEP_NUMBERS:
            text = _flat(part, notes)
            if text:
                other.append((label_of(part.tag), text))
    if not said["action"]:
        # A step with no text of its own and something else in it: that is its text.
        said["action"] = "\n".join(f"{label}: {text}" for label, text in other)
    else:
        for label, _text_of_it in other:
            left_out.setdefault(f"{label} of a step")
    return said["action"], said["expected"], said["data"]


def _manual_steps(values: Any, cells: dict[str, str], notes: list[str], left_out: dict[str, None]) -> None:
    """The steps of the field into ``cells``, and the data of each step as one text."""
    steps: list[dict[str, str]] = []
    data: list[str] = []
    holder = values.find("steps") if values is not None else None
    for step in _in_order(holder.findall("step")) if holder is not None else []:
        action, expected, of_step = _step(step, notes, left_out)
        if not action:
            if (expected or of_step) and IMPORT_TOOL_NO_STEP_TEXT not in notes:
                notes.append(IMPORT_TOOL_NO_STEP_TEXT)
            continue
        steps.append({"action": action, "expected_result": expected})
        if of_step:
            data.append(f"Step {len(steps)}:{chr(10) if chr(10) in of_step else ' '}{of_step}")
    if steps:
        cells[STEPS] = json.dumps(steps, ensure_ascii=False)
    _put(cells, TEST_DATA, "\n".join(data))


def _value(values: Any, notes: list[str]) -> str:
    """What a custom field says: each of its values, or its labels, or whatever else it holds."""
    if values is None:
        return ""
    own = values.findall("customfieldvalue")
    if own:
        return "; ".join(said for said in (_rich(_markup(value), notes) for value in own) if said)
    labels = values.findall("label")
    if labels:
        return "; ".join(said for said in map(_one_line, labels) if said)
    return _flat(values, notes)


@dataclass
class _Item:
    """One ``<item>`` as its cells, and what tells whether it is a test case."""

    cells: dict[str, str] = field(default_factory=dict)
    type: str = ""
    xray: bool = False                                         # it has a field of Xray's
    squad: bool = False
    test: bool = False                                         # it has steps, or Xray's Test Type
    scenario: str = ""                                         # the Gherkin text of a Cucumber test

    @property
    def is_case(self) -> bool:
        return self.type.lower() == TEST_TYPE or self.test


def _custom(fields: Any, item: _Item, notes: list[str], left_out: dict[str, None]) -> None:
    """The item's custom fields into its cells, each under its name."""
    for own in fields.findall("customfield"):
        key = " ".join((own.get("key") or "").split())
        named = own.find("customfieldname")
        name = " ".join(_text(named).split()) if named is not None else ""
        values = own.find("customfieldvalues")
        item.xray = item.xray or key.startswith(_XRAY_KEYS)
        item.squad = item.squad or key.startswith(_SQUAD_KEYS)
        if key in (XRAY_STEPS, SQUAD_STEPS):
            item.test = True
            _manual_steps(values, item.cells, notes, left_out)
            continue
        is_xrays = key.startswith(_XRAY_KEYS)
        what = _XRAY_FIELDS.get(key[len(_XRAY_KEYS):]) if is_xrays else None
        what = what or (_XRAY_FIELDS.get(name.lower()) if is_xrays or not key else None)
        text = _value(values, notes)
        if what == "kind":
            item.test = True
            item.cells[KIND] = " ".join(text.split())
        elif what == "folder":
            item.cells[FOLDER] = folder_path(text)
        elif what == "scenario":
            item.scenario = text
        else:
            _put(item.cells, FIELD_PREFIX + (name or own.get("id") or label_of(own.tag)), text)


def _lines(text: str) -> list[dict[str, str]]:
    """A scenario written as one text: a step for each line with something on it."""
    return [{"action": line.strip(), "expected_result": ""} for line in text.splitlines() if line.strip()]


def item_of(element: Any, notes: list[str], left_out: dict[str, None]) -> _Item:
    """One ``<item>`` as its cells by column. ``notes`` and ``left_out`` take what the reader has to say."""
    item = _Item()
    cells = item.cells
    key = ""
    for part in element:
        tag = part.tag
        if tag == "key":
            key = _one_line(part)
        elif tag == "summary":
            cells[SUMMARY] = _one_line(part)
        elif tag in _PLAIN:
            cells[_PLAIN[tag]] = _one_line(part)
        elif tag in _MANY:
            _put(cells, _MANY[tag], _one_line(part), ", ")
        elif tag in _RICH:
            cells[_RICH[tag]] = _rich(_text(part), notes)
        elif tag in _PEOPLE:
            cells[_PEOPLE[tag]] = _person(part)
        elif tag == "labels":
            cells[LABELS] = "; ".join(said for said in map(_one_line, part) if said) or _one_line(part)
        elif tag == "issuelinks":
            _links(part, cells)
        elif tag == "customfields":
            _custom(part, item, notes, left_out)
        elif tag in _NO_COLUMN:
            if len(part) or (part.text or "").strip() not in ("", "0"):
                left_out.setdefault(_NO_COLUMN[tag])
        elif tag not in _SAID_ELSEWHERE:
            _put(cells, _own_column(tag), _flat(part, notes))
    item.type = cells.get(ISSUE_TYPE, "")
    if item.scenario:
        if cells.get(STEPS):
            notes.append(IMPORT_TOOL_STEPS_TWICE)
        else:
            steps = _lines(item.scenario)
            if steps:
                cells[STEPS] = json.dumps(steps, ensure_ascii=False)
    if key:
        cells[KEY] = f"{REF_SYSTEM}:{key}"
    item.cells = {column: text for column, text in cells.items() if text}
    return item


# ── the file ──────────────────────────────────────────────────────────────────


def _items(content: bytes, found: Optional[_Found] = None) -> Iterator[Any]:
    """Every ``<item>`` of the file's channel, in its order. ``found`` takes what the channel says of itself.

    An item is dropped from the tree as soon as it has been given, and so is
    everything outside an item when it ends."""
    open_elements: list[Any] = []
    item: Any = None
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
                if item is not None:
                    parts += 1
                    if parts > MAX_CASE_PARTS:
                        raise Unreadable("a case with too many parts")
                elif len(open_elements) == 3 and open_elements[1].tag == CHANNEL:
                    if element.tag == ITEM:
                        item, parts = element, 0
                    elif element.tag == "issue" and found is not None:
                        found.jira = True
                continue
            open_elements.pop()
            if item is not None:
                if element is not item:
                    continue
                yield element
                item = None
            if open_elements:
                open_elements[-1].remove(element)
    except (NotThisTool, Unreadable):
        raise
    except PARSE_ERRORS as exc:
        raise Unreadable(str(exc)) from None


def _scan(content: bytes) -> _Found:
    found = _Found()
    seen: dict[str, None] = {}
    for element in _items(content, found):
        found.items += 1
        found.keyed = found.keyed or element.find("key") is not None
        item = item_of(element, [], found.left_out)
        if not item.is_case:
            found.others[item.type or "no type"] = found.others.get(item.type or "no type", 0) + 1
            continue
        found.cases += 1
        found.xray, found.squad = found.xray or item.xray, found.squad or item.squad
        found.steps = found.steps or STEPS in item.cells
        for column in item.cells:
            seen.setdefault(column)
    if not found.jira and not found.keyed:
        raise NotThisTool("a feed that is not a list of Jira's issues")
    if found.others:
        types = list(found.others)
        named = ", ".join(types[:_TYPES_NAMED]) + (" and others" if len(types) > _TYPES_NAMED else "")
        found.left_out.setdefault(f"{NOT_TESTS}: {sum(found.others.values()):,} ({named})")
    if found.cases and not found.steps:
        found.left_out.setdefault(NO_STEPS)
    seen.setdefault(SUMMARY)
    known = [column for column in _ORDER if column in seen]
    own = [column for column in seen if column not in _ORDER]
    if len(known) + len(own) > MAX_COLUMNS:
        own = own[:MAX_COLUMNS - len(known)]
        found.left_out.setdefault(MORE_FIELDS)
    found.columns = dict.fromkeys([*known, *own])
    return found


def read(content: bytes) -> Sheet:
    """The file as a sheet. :class:`NotThisTool`, or :class:`Unreadable`, before any row is given."""
    try:
        found = _scan(content)
    except Unreadable:
        if XRAY_STEPS.encode() not in content:
            raise
        content = as_written(content)
        found = _scan(content)
    header = list(found.columns)
    at = {column: index for index, column in enumerate(header)}
    notes: dict[int, list[str]] = {}

    def rows() -> Iterator[list[str]]:
        yield header
        number = 0
        for element in _items(content):
            said: list[str] = []
            item = item_of(element, said, {})
            if not item.is_case:
                continue
            number += 1
            row = [""] * len(header)
            for column, text in item.cells.items():
                if column in at:
                    row[at[column]] = text
            if said:
                notes[number] = said
            yield row

    return Sheet(tool=TOOL, label=found.label, reads=READS, words=WORDS, rows=rows(), left_out=list(found.left_out),
                 notes=notes)
