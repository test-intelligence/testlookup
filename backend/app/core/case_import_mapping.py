"""What an import of test cases reads a file's own columns and values as (TM-1 I4).

A file from another tool has its own column names (``Case name``) and its own
words for priority and type (``Must have``). A mapping says what to read them as::

    {"columns": {"Case name": "Title", "Reviewer": null},
     "values": {"Priority": {"Must have": "high"}, "Type": {"Automated check": "regression"}}}

A column is read as if the file had the TestLookup name in its place; ``null``
leaves it out. The same shape is sent with an import, kept on a background one
and saved for the project (a ``saved_views`` row, :data:`MAPPING_KIND`), so all
three are judged by :func:`read_mapping`.

Pure: nothing here reads the database, a file or a setting.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional

from app.core.test_library_vocab import CASE_PRIORITIES, IMPORT_TEMPLATE_HEADERS, PRIORITY_ALIASES

#: ``saved_views.filters.kind`` of a saved mapping. It is on the Test Management page, like a saved case view.
MAPPING_KIND = "case_import_mapping"
MAPPING_KEYS: frozenset[str] = frozenset({"kind", "columns", "values"})

#: Every column an import reads, as the exports and the template write it.
COLUMN_NAMES: tuple[str, ...] = (
    *IMPORT_TEMPLATE_HEADERS, "Status", "Steps JSON", "Parameters JSON", "Owner", "External Ref", "Requirements",
    "Folder path", "ID", "Version",
)
#: = ``test_case_field_vocab.HEADER_PREFIX`` (pinned): one of the project's own fields.
FIELD_PREFIX = "Field: "
#: The columns whose values can be mapped -> the field each fills.
VALUE_COLUMNS: dict[str, str] = {"Priority": "priority", "Type": "test_type"}
TYPE_RE = re.compile(r"^[a-z0-9 _-]{1,50}$")

MAX_COLUMNS = 200
MAX_VALUES = 200                                           # for one column
MAX_TEXT = 200                                             # characters of a column's name or a value

MAPPING_INVALID_CODE = "import_mapping_invalid"
NO_TITLE_COLUMN_CODE = "import_no_title_column"
SHAPE = 'A mapping is an object with "columns" and "values", each of them an object.'
TOO_MANY = f"A mapping has at most {MAX_COLUMNS} columns, and {MAX_VALUES} values for one column."
TOO_LONG = f"A column name or a value in a mapping is 1 to {MAX_TEXT} characters."
UNKNOWN_COLUMN = (
    "'{name}' is not a column of a test case. Use one of: " + ", ".join(COLUMN_NAMES)
    + ", or Field: and the name of a custom field."
)
SAME_COLUMN = "Two columns are read as {name}: {first} and {second}. Choose one of them."
TWICE = "The mapping names '{name}' twice."
VALUE_COLUMN = "Values can be mapped for Priority and Type only, not for {name}."
NOT_A_PRIORITY = "'{value}' is not a priority. Use critical, high, medium or low."
NOT_A_TYPE = "'{value}' is not a type. A type is 1 to 50 letters, digits, spaces, '-' or '_'."
EMPTY = "The mapping is empty: map at least one column or value before you save it."
SAVED_SHAPE = "A saved import mapping holds only columns and values."
SAVED_PAGE = "A saved import mapping belongs to the Test Management page."
SAVED_NEEDS_PROJECT = "Pick a project: an import mapping is saved for one project."


class MappingError(ValueError):
    """The mapping cannot be used; ``str()`` is the sentence for the person."""


def header_key(text: str) -> str:
    """A column's name, or a value, as it is compared: without regard to capitals and repeated spaces."""
    return " ".join(text.split()).lower()


def read_priority(text: str) -> Optional[str]:
    """``P1`` or ``High`` -> ``high``; ``None`` when it is not a priority."""
    written = text.strip().lower()
    written = PRIORITY_ALIASES.get(written, written)
    return written if written in CASE_PRIORITIES else None


def read_type(text: str) -> Optional[str]:
    """A type as it is stored, or ``None`` when it cannot be one."""
    written = text.strip().lower()
    return written if TYPE_RE.match(written) else None


_READERS = {"Priority": (read_priority, NOT_A_PRIORITY), "Type": (read_type, NOT_A_TYPE)}
_NAMES = {header_key(name): name for name in COLUMN_NAMES}


@dataclass(frozen=True)
class ImportMapping:
    """A mapping that passed :func:`read_mapping`: the names and values as the person wrote them, and what they become."""

    columns: dict[str, Optional[str]] = field(default_factory=dict)
    values: dict[str, dict[str, str]] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        return {"columns": dict(self.columns), "values": {column: dict(found) for column, found in self.values.items()}}

    def stored(self) -> Optional[dict[str, Any]]:
        """As an import keeps it: ``None`` when it maps nothing."""
        return self.as_json() if self.columns or self.values else None

    def columns_by_key(self) -> dict[str, Optional[str]]:
        """:func:`header_key` of a column of the file -> the name to read it by (``None``: leave it out)."""
        return {header_key(written): name for written, name in self.columns.items()}

    def values_by_key(self, column: str) -> dict[str, str]:
        """:func:`header_key` of a value of ``Priority`` or ``Type`` -> what it is read as."""
        return {header_key(written): to for written, to in self.values.get(column, {}).items()}


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise MappingError(SHAPE)
    text = " ".join(value.split())
    if not 1 <= len(text) <= MAX_TEXT:
        raise MappingError(TOO_LONG)
    return text


def _once(written: str, seen: set[str]) -> str:
    key = header_key(written)
    if key in seen:
        raise MappingError(TWICE.format(name=written))
    seen.add(key)
    return written


def _object(value: Any, most: int) -> Mapping[Any, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise MappingError(SHAPE)
    if len(value) > most:
        raise MappingError(TOO_MANY)
    return value


def column_name(text: str) -> str:
    """``title`` -> ``Title``: the column's own spelling, or :class:`MappingError`. Whether the project has a custom
    field of that name is not known here: a file's ``Field: …`` column that no field has is an unknown one."""
    found = _NAMES.get(header_key(text))
    if found is not None:
        return found
    prefix, _colon, own = text.partition(":")
    if header_key(prefix + ":") == header_key(FIELD_PREFIX) and own.strip():
        return FIELD_PREFIX + own.strip()
    raise MappingError(UNKNOWN_COLUMN.format(name=text))


def _columns(value: Any) -> dict[str, Optional[str]]:
    columns: dict[str, Optional[str]] = {}
    seen: set[str] = set()
    used: dict[str, str] = {}
    for written, name in _object(value, MAX_COLUMNS).items():
        written = _once(_text(written), seen)
        if name is None:
            columns[written] = None
            continue
        to = column_name(_text(name))
        if header_key(to) in used:
            raise MappingError(SAME_COLUMN.format(name=to, first=used[header_key(to)], second=written))
        used[header_key(to)] = written
        columns[written] = to
    return columns


def _values(value: Any) -> dict[str, dict[str, str]]:
    values: dict[str, dict[str, str]] = {}
    for name, given in _object(value, len(VALUE_COLUMNS)).items():
        column = _NAMES.get(header_key(_text(name)), "")
        if column not in _READERS:
            raise MappingError(VALUE_COLUMN.format(name=_text(name)))
        if column in values:
            raise MappingError(TWICE.format(name=column))
        reader, refusal = _READERS[column]
        seen: set[str] = set()
        found: dict[str, str] = {}
        for written, to in _object(given, MAX_VALUES).items():
            written, to = _once(_text(written), seen), _text(to)
            stored = reader(to)
            if stored is None:
                raise MappingError(refusal.format(value=to))
            found[written] = stored
        if found:
            values[column] = found
    return values


def read_mapping(value: Any) -> ImportMapping:
    """The mapping of a decoded JSON object, checked and in its one spelling; :class:`MappingError` says what is wrong."""
    if not isinstance(value, dict) or set(value) - {"columns", "values"}:
        raise MappingError(SHAPE)
    return ImportMapping(columns=_columns(value.get("columns")), values=_values(value.get("values")))


def read_saved(filters: Mapping[str, Any]) -> dict[str, Any]:
    """``filters`` of a saved mapping, in the shape it is stored in."""
    if set(filters) - MAPPING_KEYS:
        raise MappingError(SAVED_SHAPE)
    mapping = read_mapping({key: value for key, value in filters.items() if key != "kind"})
    if not mapping.columns and not mapping.values:
        raise MappingError(EMPTY)
    return {"kind": MAPPING_KIND, **mapping.as_json()}


def names_for(keys: Iterable[str]) -> list[str]:
    """The columns whose :func:`header_key` is in ``keys``, in the order of :data:`COLUMN_NAMES`."""
    wanted = set(keys)
    return [name for key, name in _NAMES.items() if key in wanted]
