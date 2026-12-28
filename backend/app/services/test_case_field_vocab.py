"""Custom fields of a project's test cases: types, limits, sentences and the rules for a value (TM-6 L3). Pure.

A field is known by its ``key``, made from its name once and never changed, so
a renamed field keeps the values it has. A case (and each saved version) holds
``{key: value}``; a field without a value has no key there. The value is

* ``text``: a string of 1 to 2,000 characters;
* ``number``: a JSON number;
* ``date``: ``YYYY-MM-DD``;
* ``single_choice``: one of the field's options;
* ``multi_choice``: a list of them, in the order the field has them;
* ``user``: the id of a person who can be assigned a case of the project.
"""
from __future__ import annotations

import math
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Mapping, Optional, Sequence

FLAG = "test_case_custom_fields"

#: ``entity_type`` in the audit trail.
ENTITY = "test_case_field"
TEMPLATE_ENTITY = "test_case_template"

TEXT, NUMBER, DATE, SINGLE, MULTI, USER = "text", "number", "date", "single_choice", "multi_choice", "user"
TYPES: tuple[str, ...] = (TEXT, NUMBER, DATE, SINGLE, MULTI, USER)
CHOICES = frozenset({SINGLE, MULTI})

#: The most fields one project uses at a time (removed ones do not count).
MAX_FIELDS = 30
#: Removed ones included: a key stays taken while a saved version holds a value under it.
MAX_FIELDS_EVER = 300
NAME_MAX = 100
KEY_MAX = 60
HELP_MAX = 300
OPTION_MAX = 100
MAX_OPTIONS = 100
TEXT_MAX = 2_000
NUMBER_MAX = 1e15
#: Between two values of a multiple choice in one spreadsheet cell, which is why an option cannot hold one.
LIST_SEPARATOR = ";"

MAX_TEMPLATES = 50

#: The list filter ``custom_field=<key>:<value>``: how many of them one request takes.
FILTER_MAX = 20
FILTER_VALUE_MAX = 200
RANGE = ".."

#: A field's column in the exports, and one the import reads back.
HEADER_PREFIX = "Field: "

OFF = "Custom fields and templates are off for this project."
NEEDS_PROJECT = "Choose a project: custom fields are per project."
NOT_FOUND = "Field not found"
UNKNOWN = "This project has no field \"{key}\"."
NAME_EMPTY = "Give the field a name."
NAME_TOO_LONG = "A field's name is at most 100 characters."
NAME_LINE = "A field's name is one line of text."
TAKEN = "There is already a field named \"{name}\"."
TAKEN_REMOVED = "\"{name}\" is a removed field of this project: bring it back instead."
TYPE_INVALID = "Choose a field type: text, number, date, single choice, multiple choice or person."
TYPE_FIXED = "A field's type cannot be changed. Remove the field and add another."
OPTIONS_NEEDED = "Add at least one option."
OPTIONS_NOT_USED = "Only a choice field has options."
OPTION_EMPTY = "An option cannot be empty."
OPTION_TOO_LONG = "An option is at most 100 characters."
OPTION_SEPARATOR = "An option cannot hold a semicolon (;)."
OPTION_LINE = "An option is one line of text."
OPTION_TWICE = "\"{option}\" is in the list twice."
TOO_MANY_OPTIONS = "A field has at most 100 options."
HELP_TOO_LONG = "The help text is at most 300 characters."
TOO_MANY = "A project has at most 30 fields. Remove one first."
TOO_MANY_EVER = "This project has 300 fields, removed ones included: bring one back instead of adding another."
ORDER_INVALID = "The order must name every field of the project once."
REMOVED = "\"{name}\" is a removed field: bring it back to change it."

VALUE_TEXT = "{name} must be text."
VALUE_TEXT_LONG = "{name} is at most 2,000 characters."
VALUE_NUMBER = "{name} must be a number."
VALUE_NUMBER_LARGE = "{name}: this number is too large."
VALUE_DATE = "{name} must be a date, as 2026-03-31."
VALUE_CHOICE = "{name} must be one of: {options}."
VALUE_CHOICES = "{name} must be a list of: {options}."
VALUE_USER = "{name} must be an active member of this project."
VALUE_REQUIRED = "{name} is required."
VALUES_REQUIRED = "These fields are required: {names}."

FILTER_NEEDS_PROJECT = "Choose a project to filter by a custom field."
FILTER_INVALID = "custom_field must be a field's key, a colon and a value, as browser:Chrome."
FILTER_NUMBER = "{name}: filter by a number, or by a range as 1..5."
FILTER_DATE = "{name}: filter by a date, or by a range as 2026-01-01..2026-03-31."
FILTER_USER = "{name}: filter by a person's id."
FILTER_TOO_MANY = "Choose at most 20 custom field values."

TEMPLATE_NOT_FOUND = "Template not found"
TEMPLATE_NAME_EMPTY = "Give the template a name."
TEMPLATE_NAME_LONG = "A template's name is at most 100 characters."
TEMPLATE_TAKEN = "There is already a template named \"{name}\"."
TEMPLATE_TOO_MANY = "A project has at most 50 templates."

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")


class FieldError(ValueError):
    """A definition or a value the rules refuse; its text is the sentence to show."""


@dataclass(frozen=True, slots=True)
class Field:
    """What the rules need of a definition, detached from its row."""

    key: str
    name: str
    type: str
    options: tuple[str, ...] = ()
    required: bool = False
    archived: bool = False


# ── a definition ─────────────────────────────────────────────────────────────


def _one_line(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split())


def clean_name(value: str) -> str:
    """The name as it is kept: one line, single spaces, 1 to 100 characters."""
    name = _one_line(value)
    if not name:
        raise FieldError(NAME_EMPTY)
    if not name.isprintable():
        raise FieldError(NAME_LINE)
    if len(name) > NAME_MAX:
        raise FieldError(NAME_TOO_LONG)
    return name


def name_key(name: str) -> str:
    """A name for comparisons: two that differ only in capitals are the same field."""
    return name.lower()


def clean_help(value: Optional[str]) -> Optional[str]:
    text = _CONTROL.sub("", value or "").strip()
    if len(text) > HELP_MAX:
        raise FieldError(HELP_TOO_LONG)
    return text or None


def clean_options(type_: str, options: Optional[Sequence[str]]) -> Optional[list[str]]:
    """A choice field's options in the order given, each once; ``None`` for the other types."""
    if type_ not in CHOICES:
        if options:
            raise FieldError(OPTIONS_NOT_USED)
        return None
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in options or ():
        option = _one_line(raw)
        if not option:
            raise FieldError(OPTION_EMPTY)
        if not option.isprintable():
            raise FieldError(OPTION_LINE)
        if LIST_SEPARATOR in option:
            raise FieldError(OPTION_SEPARATOR)
        if len(option) > OPTION_MAX:
            raise FieldError(OPTION_TOO_LONG)
        if option.lower() in seen:
            raise FieldError(OPTION_TWICE.format(option=option))
        seen.add(option.lower())
        cleaned.append(option)
    if not cleaned:
        raise FieldError(OPTIONS_NEEDED)
    if len(cleaned) > MAX_OPTIONS:
        raise FieldError(TOO_MANY_OPTIONS)
    return cleaned


def make_key(name: str, taken: Iterable[str]) -> str:
    """``Browser version`` as ``browser_version``; a name without Latin letters is ``field``. Never one of ``taken``."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "_", plain).strip("_")
    if not slug or not slug[0].isalpha():
        slug = f"field_{slug}".strip("_")
    used = set(taken)
    base, number = slug[:KEY_MAX].rstrip("_"), 1
    key = base
    while key in used:
        number += 1
        suffix = f"_{number}"
        key = base[: KEY_MAX - len(suffix)].rstrip("_") + suffix
    return key


# ── a value ──────────────────────────────────────────────────────────────────


def _options_text(options: Sequence[str]) -> str:
    shown = ", ".join(options[:10])
    return f"{shown} and {len(options) - 10} more" if len(options) > 10 else shown


def _number(value: float | int) -> float | int:
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _iso_date(value: str) -> Optional[str]:
    text = value.strip()
    if not _DATE.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def clean_value(field: Field, value: Any, stored: Any = None) -> Any:
    """The value as it is kept, ``None`` for no value; :class:`FieldError` with one sentence otherwise.

    ``stored`` is what the case has now. A case keeps an option that was taken
    out of the list since: sent back unchanged, or with others, it passes.
    Whether a person can be named is the caller's to check.
    """
    if value is None or (isinstance(value, str) and not value.strip()) or value == []:
        return None
    if field.type == TEXT:
        if not isinstance(value, str):
            raise FieldError(VALUE_TEXT.format(name=field.name))
        text = _CONTROL.sub("", value.replace("\r\n", "\n")).strip()
        if len(text) > TEXT_MAX:
            raise FieldError(VALUE_TEXT_LONG.format(name=field.name))
        return text or None
    if field.type == NUMBER:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (isinstance(value, float) and math.isnan(value)):
            raise FieldError(VALUE_NUMBER.format(name=field.name))
        if abs(value) > NUMBER_MAX:  # an integer of any length can be compared; math.isfinite() cannot take it
            raise FieldError(VALUE_NUMBER_LARGE.format(name=field.name))
        return _number(value)
    if field.type == DATE:
        day = _iso_date(value) if isinstance(value, str) else None
        if day is None:
            raise FieldError(VALUE_DATE.format(name=field.name))
        return day
    if field.type == SINGLE:
        if not isinstance(value, str) or (value not in field.options and value != stored):
            raise FieldError(VALUE_CHOICE.format(name=field.name, options=_options_text(field.options)))
        return value
    if field.type == MULTI:
        kept = [option for option in stored if option not in field.options] if isinstance(stored, list) else []
        allowed = [*field.options, *kept]
        if not isinstance(value, list) or any(option not in allowed for option in value):
            raise FieldError(VALUE_CHOICES.format(name=field.name, options=_options_text(field.options)))
        return [option for option in allowed if option in value]
    try:
        return str(uuid.UUID(value))
    except (AttributeError, TypeError, ValueError):
        raise FieldError(VALUE_USER.format(name=field.name)) from None


def value_from_text(field: Field, text: str, people: Mapping[str, str], stored: Any = None) -> Any:
    """A spreadsheet cell as the value it stands for; ``people``: a lower-case username or email -> an id.

    ``stored``: what the case has now, as for :func:`clean_value`.
    """
    text = text.strip()
    if not text:
        return None
    if field.type == NUMBER:
        if not _NUMBER.fullmatch(text):
            raise FieldError(VALUE_NUMBER.format(name=field.name))
        if abs(float(text)) > NUMBER_MAX:  # before int(), which has a limit on the digits it reads
            raise FieldError(VALUE_NUMBER_LARGE.format(name=field.name))
        return clean_value(field, float(text) if re.search(r"[.eE]", text) else int(text))
    if field.type in CHOICES:
        known = {option.lower(): option for option in field.options}
        for kept in stored if isinstance(stored, list) else [stored] if isinstance(stored, str) else []:
            known.setdefault(kept.lower(), kept)
        written = [part.strip() for part in text.split(LIST_SEPARATOR) if part.strip()] if field.type == MULTI else [text]
        chosen = [known.get(part.lower(), part) for part in written]
        return clean_value(field, chosen if field.type == MULTI else chosen[0], stored)
    if field.type == USER:
        person = people.get(text.lower())
        if person is None:
            raise FieldError(VALUE_USER.format(name=field.name))
        return person
    return clean_value(field, text)


def text_of(field: Optional[Field], value: Any, names: Mapping[str, str]) -> str:
    """A stored value as one cell of text; a person by username, a multiple choice as ``A; B``."""
    if value is None:
        return ""
    if isinstance(value, list):
        return f"{LIST_SEPARATOR} ".join(str(item) for item in value)
    if field is not None and field.type == USER:
        return names.get(str(value), "")
    return str(value)


def required_sentence(names: Sequence[str]) -> str:
    return (VALUE_REQUIRED.format(name=names[0]) if len(names) == 1
            else VALUES_REQUIRED.format(names=", ".join(names)))


def people_in(fields: Iterable[Field], values: Mapping[str, Any]) -> list[str]:
    """The ids that the ``user`` fields of these values name."""
    return [str(values[field.key]) for field in fields if field.type == USER and values.get(field.key) is not None]


# ── the list filter ──────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class FieldTest:
    """One ``custom_field=<key>:<value>``. ``empty``: the cases without a value."""

    field: Field
    raw: str
    empty: bool = False
    value: Any = None
    low: Any = None
    high: Any = None
    shown: str = ""                            # a person's name, for what is kept in words

    @property
    def label(self) -> str:
        return f"{self.field.name}: {self.shown or self.raw or 'no value'}"


def split_filter(text: str) -> tuple[str, str]:
    key, colon, value = text.partition(":")
    if not colon or not key.strip() or len(value) > FILTER_VALUE_MAX:
        raise FieldError(FILTER_INVALID)
    return key.strip(), value.strip()


def _ends(text: str) -> tuple[str, str]:
    """``1..5`` as its two ends, either of which can be open; one value as both."""
    low, dots, high = text.partition(RANGE)
    return (low.strip(), high.strip()) if dots else (text, text)


def parse_filter(field: Field, value: str) -> FieldTest:
    """What the value asks of the field; :class:`FieldError` when the field cannot be asked that."""
    if not value:
        return FieldTest(field, value, empty=True)
    if field.type in (NUMBER, DATE):
        low, high = _ends(value)
        if not low and not high:
            raise FieldError((FILTER_NUMBER if field.type == NUMBER else FILTER_DATE).format(name=field.name))
        if field.type == NUMBER:
            if any(end and not _NUMBER.fullmatch(end) for end in (low, high)):
                raise FieldError(FILTER_NUMBER.format(name=field.name))
            ends: list[Any] = [float(end) if end else None for end in (low, high)]
            if any(end is not None and not math.isfinite(end) for end in ends):
                raise FieldError(FILTER_NUMBER.format(name=field.name))
        else:
            ends = [_iso_date(end) if end else None for end in (low, high)]
            if any(end and day is None for end, day in zip((low, high), ends)):
                raise FieldError(FILTER_DATE.format(name=field.name))
        return FieldTest(field, value, low=ends[0], high=ends[1])
    if field.type == USER:
        try:
            return FieldTest(field, value, value=str(uuid.UUID(value)))
        except ValueError:
            raise FieldError(FILTER_USER.format(name=field.name)) from None
    return FieldTest(field, value, value=value)
