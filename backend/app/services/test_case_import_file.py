"""Read a file of test cases: CSV, Excel or Gherkin to rows of text by column (W13 TCL-04, TM-1 I3, I6).

Imported text is untrusted, so the caps come before the parsing: bytes while
the upload is read, an archive's expanded size before the workbook is opened,
rows while they are read. Cells are kept as typed. Rows are read one at a time
(:func:`read_rows`), so that a background import of 50,000 rows never holds
them all; :func:`parse_upload` reads the small file of a direct import whole. A Gherkin
file has no columns: ``test_case_import_gherkin`` makes a row of each scenario.

Pure: nothing here reads or writes the database, and no log line is written.
"""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Generator, Optional, Sequence

from fastapi import HTTPException, UploadFile

from app.core.case_import_mapping import (
    FIELD_PREFIX,
    MAPPING_INVALID_CODE,
    MAX_COLUMNS,
    MAX_TEXT,
    MAX_VALUES,
    NO_TITLE_COLUMN_CODE,
    SHAPE,
    VALUE_COLUMNS,
    ImportMapping,
    MappingError,
    header_key,
    names_for,
    read_mapping,
    read_priority,
    read_type,
)
from app.core.test_library_vocab import (
    FORMULA_PREFIXES,
    GHERKIN,
    IMPORT_FEATURE_TOO_LARGE,
    IMPORT_FEATURE_TOO_MUCH_TEXT,
    IMPORT_FOLDER_HEADERS,
    IMPORT_HEADERS,
    IMPORT_IGNORED_HEADERS,
    IMPORT_MAX_BYTES,
    IMPORT_MAX_FEATURE_BYTES,
    IMPORT_MAX_ROWS,
    IMPORT_MAX_XLSX_UNCOMPRESSED,
    IMPORT_NO_TITLE_COLUMN,
    IMPORT_NOT_A_FILE,
    IMPORT_REQUIREMENT_HEADERS,
    IMPORT_TOO_LARGE,
    IMPORT_TOO_LARGE_CODE,
    IMPORT_TOO_MANY_ROWS,
    IMPORT_UNREADABLE,
    IMPORT_UPSERT_HEADERS,
    IMPORT_V2_HEADERS,
    IMPORT_XLSX_TOO_BIG,
)
from app.services.test_case_field_vocab import Field
from app.services.test_case_import_gherkin import FeatureError, read_feature, size_of

_READ_CHUNK = 64 * 1024
_SNIFFED_CHARS = 8192
_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")      # = test_management_exports._strip_control_chars
_CONTROL_BYTES = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")       # the same in UTF-8, before it is parsed
_FILE_NAME_UNSAFE = re.compile(r"[\x00-\x1f\x7f]")
XLSX_MAGIC = b"PK\x03\x04"

Row = tuple[int, dict[str, str]]


def too_large(message: str) -> dict[str, str]:
    """The refusal of a file that only the background import takes, for a client to act on."""
    return {"code": IMPORT_TOO_LARGE_CODE, "message": message}


@dataclass(frozen=True)
class Limits:
    """How much of a file is read, and what the refusal says when there is more."""

    rows: int
    expanded: int                                          # the sum of a workbook's members, in bytes
    too_many_rows: Any
    workbook_too_large: Any
    feature_bytes: int                                     # a feature file, which is parsed whole
    feature_text: int                                      # and its scenarios, each with the background and the tags
    feature_too_large: Any
    feature_too_much_text: Any


#: The import that runs in the request.
DIRECT = Limits(
    rows=IMPORT_MAX_ROWS, expanded=IMPORT_MAX_XLSX_UNCOMPRESSED,
    too_many_rows=too_large(IMPORT_TOO_MANY_ROWS), workbook_too_large=too_large(IMPORT_XLSX_TOO_BIG),
    feature_bytes=IMPORT_MAX_FEATURE_BYTES, feature_text=IMPORT_MAX_BYTES,
    feature_too_large=too_large(IMPORT_FEATURE_TOO_LARGE),
    feature_too_much_text=too_large(IMPORT_FEATURE_TOO_MUCH_TEXT),
)


@dataclass
class ParsedImport:
    """A parsed upload: the format, the header report, and the data rows by column key."""

    format: str
    recognised: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    #: every field (or ``status`` / ``case_id`` / ``version``) the file has a column for
    fields: set[str] = field(default_factory=set)
    #: (spreadsheet row number, or the line of a scenario; {field or "status": raw cell text})
    rows: list[Row] = field(default_factory=list)
    #: TM-1 I4, what a mapping needs: what became of each column of the file, and the names one can be read by here
    columns: list[dict[str, Any]] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)
    values: "list[_Values]" = field(default_factory=list)

    def headers(self) -> dict[str, list[str]]:
        return {"recognised": self.recognised, "ignored": self.ignored, "unknown": self.unknown}

    def mapping_report(self) -> Optional[dict[str, Any]]:
        """The columns of the file, what they can be read as, and the priorities and types found in the rows read so far.

        ``None`` for a feature file, which has no columns to map."""
        if self.format == GHERKIN:
            return None
        return {
            "columns": self.columns[:MAX_COLUMNS],
            "targets": self.targets,
            "values": [found for one in self.values for found in one.report()],
        }


class _Values:
    """The different values of the file's Priority or Type column, and what the mapping makes of them."""

    def __init__(self, column: str, mapping: ImportMapping) -> None:
        self.column, self.mapped = column, mapping.values_by_key(column)
        self.reads = read_priority if column == "Priority" else read_type
        self.found: dict[str, list[Any]] = {}              # key -> [as first written, how many rows]

    def read(self, cell: str) -> str:
        """The cell to import in place of this one; the same cell when the mapping does not name its value."""
        text = " ".join(unquote_export_cell(cell)[0].split())
        key = header_key(text)
        if key and len(text) <= MAX_TEXT:
            if key in self.found:
                self.found[key][1] += 1
            elif len(self.found) < MAX_VALUES:
                self.found[key] = [text, 1]
        return self.mapped.get(key, cell)

    def report(self) -> list[dict[str, Any]]:
        return [
            {"column": self.column, "value": text, "rows": count, "mapped": key in self.mapped,
             "reads_as": self.mapped.get(key) or self.reads(text)}
            for key, (text, count) in self.found.items()
        ]


class NoTitleColumn(HTTPException):
    """The first row names no Title column. The refusal lists the columns it has, so that one can be chosen."""

    def __init__(self, parsed: ParsedImport) -> None:
        self.report = parsed.mapping_report()
        super().__init__(status_code=422, detail={
            "code": NO_TITLE_COLUMN_CODE, "message": IMPORT_NO_TITLE_COLUMN, "mapping_report": self.report,
        })


def mapping_of(text: Optional[str]) -> ImportMapping:
    """The ``mapping`` of an import request, a JSON object as text; 422 ``import_mapping_invalid`` says what is wrong."""
    if not text or not text.strip():
        return ImportMapping()
    try:
        try:
            value = json.loads(text)
        except (ValueError, RecursionError):
            raise MappingError(SHAPE) from None
        return read_mapping(value)
    except MappingError as exc:
        raise HTTPException(status_code=422, detail={"code": MAPPING_INVALID_CODE, "message": str(exc)}) from None


async def read_bounded(upload: UploadFile, max_bytes: int = IMPORT_MAX_BYTES) -> bytes:
    """The upload's bytes; 413 ``import_too_large`` as soon as it is over the cap (never read past it)."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail=too_large(IMPORT_TOO_LARGE))
        chunks.append(chunk)
    return b"".join(chunks)


def safe_file_name(raw: Optional[str]) -> str:
    """The upload's base name, control characters dropped, at most 200 characters."""
    name = re.split(r"[\\/]", raw or "")[-1]
    name = _FILE_NAME_UNSAFE.sub("", name).strip()
    return (name or "upload")[:200]


def cell_text(value: Any) -> str:
    """One cell as text: a number as its digits, a date as an ISO date, a boolean as Yes / No."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    return str(value)


def _csv_rows(content: bytes) -> Generator[list[str], None, None]:
    stream = io.TextIOWrapper(io.BytesIO(content), encoding="utf-8-sig", newline="")
    try:
        try:
            delimiter = csv.Sniffer().sniff(stream.read(_SNIFFED_CHARS), delimiters=",;\t").delimiter
        except csv.Error:
            delimiter = ","
        stream.seek(0)
        for row in csv.reader(stream, delimiter=delimiter):
            yield list(row)
    except (UnicodeDecodeError, csv.Error):  # no UTF-8, a cell over csv.field_size_limit (untouched), a NUL ...
        raise HTTPException(status_code=422, detail=IMPORT_UNREADABLE) from None


def _xlsx_rows(content: bytes, limits: Limits) -> Generator[list[str], None, None]:
    if not content.startswith(XLSX_MAGIC):
        raise HTTPException(status_code=400, detail=IMPORT_NOT_A_FILE)
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            expanded = sum(member.file_size for member in archive.infolist())
    except (zipfile.BadZipFile, ValueError, OSError):
        raise HTTPException(status_code=422, detail=IMPORT_UNREADABLE) from None
    if expanded > limits.expanded:
        raise HTTPException(status_code=422, detail=limits.workbook_too_large)
    from openpyxl import load_workbook      # defusedxml is installed: openpyxl parses through it

    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
    except Exception:  # noqa: BLE001 -- any malformed workbook is the one sentence
        raise HTTPException(status_code=422, detail=IMPORT_UNREADABLE) from None
    try:
        sheet = workbook.worksheets[0] if workbook.worksheets else None
        if sheet is None:
            return
        for values in sheet.iter_rows(values_only=True):
            yield [cell_text(v) for v in values]
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=IMPORT_UNREADABLE) from None
    finally:
        workbook.close()


def unquote_export_cell(text: str) -> tuple[str, bool]:
    """The exact inverse of ``_excel_text``: ONE leading ``'`` before a formula character is removed."""
    if text.startswith("'") and text[1:].lstrip().startswith(FORMULA_PREFIXES):
        return text[1:], True
    return text, False


def format_of(file_name: str) -> str:
    lowered = (file_name or "").lower()
    if lowered.endswith(".csv"):
        return "csv"
    if lowered.endswith(".xlsx"):
        return "xlsx"
    if lowered.endswith(".feature"):
        return GHERKIN
    raise HTTPException(status_code=400, detail=IMPORT_NOT_A_FILE)


#: A column of one of the project's own fields: this and the field's key.
CUSTOM = "custom:"


def targets_of(*, upsert: bool = False, folders: bool = False, requirements: bool = False,
               custom: Sequence[Field] = ()) -> dict[str, str]:
    """Header (lower case) -> what it fills: a field, ``status``, or what the row does with it.

    ``upsert`` also reads ``ID`` and ``Version`` (ignored otherwise), ``folders``
    ``Folder path`` and ``requirements`` ``Requirements`` (unknown columns while
    the project has them off) and ``custom`` a ``Field: <name>`` column for each
    of these fields."""
    return {
        **{header_key(FIELD_PREFIX + own.name): CUSTOM + own.key for own in custom},
        **(IMPORT_FOLDER_HEADERS if folders else {}),
        **(IMPORT_REQUIREMENT_HEADERS if requirements else {}),
        **(IMPORT_UPSERT_HEADERS if upsert else {}),
        "status": "status",
        **IMPORT_V2_HEADERS,
        **IMPORT_HEADERS,
    }


def _columns(header: list[str], parsed: ParsedImport, targets: dict[str, str], *, mapping: ImportMapping,
             apply_status: bool = False) -> dict[int, str]:
    """Column index -> what it fills (:func:`targets_of`); fills the header report. ``parsed.targets`` is filled before.

    A column that ``mapping`` names is read by the name it gives there. It comes
    before a column that has the name itself, and the first of a repeated header wins."""
    names = {index: " ".join(raw.split()) for index, raw in enumerate(header) if raw.strip()}
    mapped = mapping.columns_by_key()
    read_by = {index: mapped.get(header_key(name), name) for index, name in names.items()}
    filled: dict[int, str] = {}
    for index in sorted(names, key=lambda one: (header_key(names[one]) not in mapped, one)):
        target = targets.get(header_key(read_by[index] or ""))
        if target is not None and target not in filled.values():
            filled[index] = target
    labels = {header_key(name): name for name in parsed.targets}
    for index, written in names.items():
        by = read_by[index]
        if index in filled and (filled[index] != "status" or apply_status):
            state = "mapped" if header_key(written) in mapped else "read"
            parsed.recognised.append(written)
        elif by is None:
            state = "left_out"
            parsed.ignored.append(written)
        elif index in filled or (header_key(by) in IMPORT_IGNORED_HEADERS and header_key(by) not in targets):
            state = "ignored"
            parsed.ignored.append(written)
        else:
            state = "unknown"
            parsed.unknown.append(written)
        parsed.columns.append({
            "name": written[:MAX_TEXT], "state": state,
            "reads_as": labels.get(header_key(by or "")) if state in ("read", "mapped") else None,
        })
    if "title" not in filled.values():
        raise NoTitleColumn(parsed)
    parsed.fields = set(filled.values())
    return filled


def read_rows(parsed: ParsedImport, content: bytes, *, limits: Limits = DIRECT, upsert: bool = False,
              folders: bool = False, custom: Sequence[Field] = (), requirements: bool = False,
              apply_status: bool = False, mapping: ImportMapping = ImportMapping()) -> Generator[Row, None, None]:
    """Every row with something in it, one at a time, in the file's order.

    The header report and the fields of ``parsed`` are filled before the first
    row comes. ``parsed.rows`` is not touched. 422 for a file that is not
    readable, has no Title column, or is over ``limits``. ``mapping``: what the
    file's own columns and values are read as; a row comes with the new values.
    A feature file has none, and nothing else to choose either.
    """
    if parsed.format == GHERKIN:
        yield from _scenarios(parsed, content, limits)
        return
    cells_of = _csv_rows(content) if parsed.format == "csv" else _xlsx_rows(content, limits)
    columns: Optional[dict[int, str]] = None
    values: dict[str, _Values] = {}
    count = 0
    try:
        for number, cells in enumerate(cells_of, start=1):
            if not any((c or "").strip() for c in cells):
                continue                                   # a fully empty row is skipped, not counted
            if columns is None:
                targets = targets_of(upsert=upsert, folders=folders, requirements=requirements, custom=custom)
                parsed.targets = names_for(key for key, to in targets.items() if to != "status" or apply_status)
                parsed.targets += [FIELD_PREFIX + own.name for own in custom]
                columns = _columns(cells, parsed, targets, mapping=mapping, apply_status=apply_status)
                values = {fills: _Values(name, mapping) for name, fills in VALUE_COLUMNS.items()
                          if fills in parsed.fields}
                parsed.values = list(values.values())
                continue
            count += 1
            if count > limits.rows:
                raise HTTPException(status_code=422, detail=limits.too_many_rows)
            row = {target: _XML_INVALID.sub("", cells[index]) for index, target in columns.items()
                   if index < len(cells) and cells[index]}
            for target, column in values.items():
                if target in row:
                    row[target] = column.read(row[target])
            yield number, row
    finally:
        cells_of.close()                                   # the workbook closes with its generator
    if columns is None:
        raise NoTitleColumn(parsed)


def _scenarios(parsed: ParsedImport, content: bytes, limits: Limits) -> Generator[Row, None, None]:
    if len(content) > limits.feature_bytes:
        raise HTTPException(status_code=422, detail=limits.feature_too_large)
    try:
        feature = read_feature(_CONTROL_BYTES.sub(b"", content))
    except FeatureError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if len(feature.rows) > limits.rows:
        raise HTTPException(status_code=422, detail=limits.too_many_rows)
    if sum(size_of(row) for _line, row in feature.rows) > limits.feature_text:
        raise HTTPException(status_code=422, detail=limits.feature_too_much_text)
    parsed.recognised, parsed.ignored = feature.read, feature.left_out
    parsed.fields = {column for _line, row in feature.rows for column in row}
    yield from feature.rows


def parse_upload(file_name: str, content: bytes, *, upsert: bool = False, folders: bool = False,
                 custom: Sequence[Field] = (), requirements: bool = False, apply_status: bool = False,
                 mapping: ImportMapping = ImportMapping()) -> ParsedImport:
    """The format, the header report and every row of a file the direct import takes (at most ``IMPORT_MAX_ROWS``).

    400 not a .csv / .xlsx / .feature (or an .xlsx that is no zip); 422 unreadable, a
    workbook expanding past 50 MB, no Title column, no scenario, more than 2,000 rows.
    """
    parsed = ParsedImport(format=format_of(file_name))
    parsed.rows.extend(read_rows(
        parsed, content, upsert=upsert, folders=folders, custom=custom, requirements=requirements,
        apply_status=apply_status, mapping=mapping,
    ))
    return parsed
