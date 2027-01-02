"""Read a file of test cases: CSV, Excel, Gherkin or another tool's export to rows of text by column (W13 TCL-04, TM-1 I3, I5, I6).

Imported text is untrusted, so the caps come before the parsing: bytes while
the upload is read, an archive's expanded size before the workbook is opened,
rows while they are read. Cells are kept as typed. Rows are read one at a time
(:func:`read_rows`), so that a background import of 50,000 rows never holds
them all; :func:`parse_upload` reads the small file of a direct import whole. A Gherkin
file has no columns: ``test_case_import_gherkin`` makes a row of each scenario. The XML
export of another tool is read as a sheet: ``test_case_import_tools`` gives its header
and a row for each case, and from there it is read as a spreadsheet is. So is a workbook
that another tool wrote (qTest: a row for each step, a sheet for each module).

A workbook is read by the cells it has (:func:`_sheet_rows`): the size a sheet states is
not believed, and no more cells are read than :func:`most_cells` allows.

Several feature files come as one ``.zip`` (:func:`_archive_scenarios`). Its rows
are numbered 1, 2, 3 ... over all the files, and ``ParsedImport.places`` says
which file and line each is from. A file of it that cannot be read is a row too,
so that the others are still imported and the report names it.

Pure: nothing here reads or writes the database, and no log line is written.
"""

from __future__ import annotations

import csv
import io
import json
import re
import struct
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import partial
from types import MappingProxyType
from typing import Any, Callable, Generator, Mapping, Optional, Sequence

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
    IMPORT_ARCHIVE_DIRECTORY_BYTES,
    IMPORT_ARCHIVE_EMPTY_FILES,
    IMPORT_ARCHIVE_MAX_ENTRIES,
    IMPORT_ARCHIVE_MEMBER,
    IMPORT_ARCHIVE_NO_FEATURE,
    IMPORT_ARCHIVE_UNZIP_FIRST,
    IMPORT_ARCHIVE_NO_SCENARIO,
    IMPORT_ARCHIVE_OTHER_FILES,
    IMPORT_ARCHIVE_TOO_LARGE,
    IMPORT_ARCHIVE_TOO_MANY,
    IMPORT_ARCHIVE_UNREADABLE,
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
    IMPORT_XLS,
    IMPORT_XLSX_TOO_SPARSE,
    IMPORT_REQUIREMENT_HEADERS,
    IMPORT_SOURCE_FILE_CHARS,
    IMPORT_TOO_LARGE,
    IMPORT_TOO_LARGE_CODE,
    IMPORT_TOO_MANY_ROWS,
    IMPORT_UNREADABLE,
    IMPORT_UPSERT_HEADERS,
    IMPORT_V2_HEADERS,
    IMPORT_XLSX_TOO_BIG,
    XML,
)
from app.services.safe_archive import UnsafeZipError, measure_zip
from app.services.test_case_field_vocab import Field
from app.services import test_case_import_gherkin as gherkin
from app.services import test_case_import_tools as tools
from app.services.test_case_import_gherkin import FeatureError, Names, NoScenario, read_feature, size_of

_READ_CHUNK = 64 * 1024
_SNIFFED_CHARS = 8192
_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")      # = test_management_exports._strip_control_chars
_CONTROL_BYTES = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")       # the same in UTF-8, before it is parsed
_FILE_NAME_UNSAFE = re.compile(r"[\x00-\x1f\x7f]")
XLSX_MAGIC = b"PK\x03\x04"
#: The most parts a workbook may list. One with a few hundred pictures has under a thousand; ``zipfile``
#: builds an object for every part that is listed, and a million of them cost a worker 700 MB.
XLSX_MAX_PARTS = 10_000
#: The last row and the last column of a sheet in Excel. No sheet has a cell after them.
XLSX_LAST_ROW, XLSX_LAST_COLUMN = 1_048_576, 16_384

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
    archive_bytes: int                                     # the feature files of a .zip together, unpacked
    archive_too_large: Any


def most_cells(limits: Limits) -> int:
    """How many cells of a workbook are read at most, the empty ones between two cells of a row too."""
    return 2 * limits.rows * XLSX_LAST_COLUMN


#: The import that runs in the request.
DIRECT = Limits(
    rows=IMPORT_MAX_ROWS, expanded=IMPORT_MAX_XLSX_UNCOMPRESSED,
    too_many_rows=too_large(IMPORT_TOO_MANY_ROWS), workbook_too_large=too_large(IMPORT_XLSX_TOO_BIG),
    feature_bytes=IMPORT_MAX_FEATURE_BYTES, feature_text=IMPORT_MAX_BYTES,
    feature_too_large=too_large(IMPORT_FEATURE_TOO_LARGE),
    feature_too_much_text=too_large(IMPORT_FEATURE_TOO_MUCH_TEXT),
    archive_bytes=IMPORT_MAX_FEATURE_BYTES, archive_too_large=too_large(IMPORT_ARCHIVE_TOO_LARGE),
)


@dataclass(frozen=True)
class Place:
    """Where a row is from when its number does not say: the file of an archive and the line its scenario starts
    on (``None``: the whole file), or the sheet and row of a tool's workbook (as one text, and no line)."""

    file: str
    line: Optional[int] = None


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
    #: the file is a ``.zip`` of feature files: its rows are numbered over all of them, not by their lines
    archive: bool = False
    #: of the rows read so far. A batch of a background import shares them with the whole file.
    places: dict[int, Place] = field(default_factory=dict)        # row -> where it is from (an archive)
    notes: dict[int, list[str]] = field(default_factory=dict)     # row -> what the reader has to say about it
    unread: dict[int, str] = field(default_factory=dict)          # row -> why this file of an archive is not imported
    #: TM-1 I5: the tool whose export the file is, as it is called; ``None`` for a file that is no tool's export
    tool: Optional[str] = None

    @property
    def by_reference(self) -> bool:
        """No export of TestLookup wrote the file, so a row has no ``ID`` cell: its case is found by its reference.

        A scenario's reference is made of its names, and a case of another tool's export has that tool's number.
        A workbook is another tool's when its columns say so (:attr:`tool`), which is known once it is being read."""
        return self.format in (GHERKIN, XML) or self.tool is not None

    def headers(self) -> dict[str, list[str]]:
        return {"recognised": self.recognised, "ignored": self.ignored, "unknown": self.unknown}

    def mapping_report(self) -> Optional[dict[str, Any]]:
        """The columns of the file, what they can be read as, and the priorities and types found in the rows read so far.

        ``None`` for a feature file, which has no columns to map. Of another tool's export it also says whose
        (``tool``)."""
        if self.format == GHERKIN:
            return None
        return {
            "columns": self.columns[:MAX_COLUMNS],
            "targets": self.targets,
            "values": [found for one in self.values for found in one.report()],
            **({"tool": self.tool} if self.tool else {}),
        }


class _Values:
    """The different values of the file's Priority or Type column, and what the mapping makes of them."""

    def __init__(self, column: str, mapping: ImportMapping, *, tool: bool = False,
                 words: Mapping[str, str] = MappingProxyType({})) -> None:
        self.column, self.mapped = column, mapping.values_by_key(column)
        self.reads = read_priority if column == "Priority" else read_type
        #: Another tool's name for a type is made into one that can be kept (a priority is not guessed).
        self.like = tools.type_like if tool and column == "Type" else None
        #: What the tool's own words in this column are read as (``Normal`` of Zephyr Scale as ``medium``).
        self.words = words
        self.found: dict[str, list[Any]] = {}              # key -> [as first written, how many rows]

    def _reads(self, text: str) -> Optional[str]:
        return (self.reads(text) or self.words.get(header_key(text))
                or (self.like(text) if self.like is not None else None))

    def read(self, cell: str) -> str:
        """The cell to import in place of this one; the same cell when the mapping does not name its value."""
        text = " ".join(unquote_export_cell(cell)[0].split())
        key = header_key(text)
        if key and len(text) <= MAX_TEXT:
            if key in self.found:
                self.found[key][1] += 1
            elif len(self.found) < MAX_VALUES:
                self.found[key] = [text, 1]
        if key in self.mapped:
            return self.mapped[key]
        if self.reads(text) is not None:
            return cell
        if key in self.words:
            return self.words[key]
        return (self.like(text) if self.like is not None else None) or cell

    def report(self) -> list[dict[str, Any]]:
        return [
            {"column": self.column, "value": text, "rows": count, "mapped": key in self.mapped,
             "reads_as": self.mapped.get(key) or self._reads(text)}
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


def _sheet_rows(sheet: Any, spend: Callable[[int], None]) -> Generator[list[str], None, None]:
    """One sheet's rows from its first one, as texts. A row is as long as to its own last cell.

    What a sheet says of its own size is not believed: it is a line of the file, and openpyxl would fill
    every row out to it (a sheet that claims 16,384 columns for a cell in row 20,000 cost 328 million cells
    to read, a quarter of a minute for a file of 5 KB). A row that the file leaves out is still a row, so
    that a row's number stays the one the program shows. ``spend`` is told how many cells each row has."""
    try:
        sheet.reset_dimensions()
        for number, values in enumerate(sheet.iter_rows(values_only=True), start=1):
            if number > XLSX_LAST_ROW:
                raise HTTPException(status_code=422, detail=IMPORT_UNREADABLE)
            spend(len(values) or 1)
            yield [cell_text(v) for v in values]
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=IMPORT_UNREADABLE) from None


class _Workbook:
    """An uploaded workbook, opened once. Each of its sheets can be read from its first row as often as it is asked.

    Over all that is read of it, it gives no more cells than :func:`most_cells` allows: every row of the
    import's limit as wide as a sheet can be, twice. No file of test cases comes near that, and a file made
    to be slow to read stops there (:data:`IMPORT_XLSX_TOO_SPARSE`)."""

    def __init__(self, content: bytes, limits: Limits) -> None:
        self._cells_left = most_cells(limits)
        if not content.startswith(XLSX_MAGIC):
            raise HTTPException(status_code=400, detail=IMPORT_NOT_A_FILE)
        # openpyxl reads most parts whole, and ``zipfile`` unpacks all that a part holds before it cuts the
        # result to the size the archive states. So the sizes are not taken from the archive: it is unpacked
        # once here, in bounded pieces that are dropped. After that no part holds more than it states, and
        # openpyxl can be given the same bytes (no second copy of the workbook is built).
        try:
            measure_zip(io.BytesIO(content), max_total=limits.expanded, max_entries=XLSX_MAX_PARTS)
        except UnsafeZipError as exc:
            detail = limits.workbook_too_large if exc.code == "zip_too_large" else IMPORT_UNREADABLE
            raise HTTPException(status_code=422, detail=detail) from None
        from openpyxl import load_workbook      # defusedxml is installed: openpyxl parses through it

        try:
            self._book = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
            self._sheets = list(self._book.worksheets)
        except Exception:  # noqa: BLE001 -- any malformed workbook is the one sentence
            raise HTTPException(status_code=422, detail=IMPORT_UNREADABLE) from None

    def _spend(self, cells: int) -> None:
        self._cells_left -= cells
        if self._cells_left < 0:
            raise HTTPException(status_code=422, detail=IMPORT_XLSX_TOO_SPARSE)

    def sheets(self) -> list[tuple[str, Callable[[], Generator[list[str], None, None]]]]:
        """Each sheet's name, and a call that gives its rows."""
        return [(str(sheet.title), partial(_sheet_rows, sheet, self._spend)) for sheet in self._sheets]

    def first_sheet(self) -> Generator[list[str], None, None]:
        """The rows of the first sheet, which is the one a spreadsheet of test cases is read from."""
        if self._sheets:
            yield from _sheet_rows(self._sheets[0], self._spend)

    def close(self) -> None:
        self._book.close()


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
    if lowered.endswith(".feature") or is_archive(lowered):
        return GHERKIN
    if lowered.endswith(".xml"):
        return XML
    raise HTTPException(status_code=400, detail=IMPORT_XLS if lowered.endswith(".xls") else IMPORT_NOT_A_FILE)


def is_archive(file_name: str) -> bool:
    """A ``.zip``: feature files, imported together."""
    return (file_name or "").lower().endswith(".zip")


def starts_as_zip(file_name: str) -> bool:
    """The file has to begin as a zip does: a workbook, or an archive of feature files."""
    return (file_name or "").lower().endswith((".xlsx", ".zip"))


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


def _read_as(reads: Mapping[str, tuple[str, ...]], targets: dict[str, str]) -> dict[str, str]:
    """A tool's column (:func:`header_key`) -> the name it is read by: the first of its names that the import has."""
    return {
        header_key(column): name
        for column, names in reads.items()
        if (name := next((one for one in names if header_key(one) in targets), None)) is not None
    }


def _columns(header: list[str], parsed: ParsedImport, targets: dict[str, str], *, mapping: ImportMapping,
             apply_status: bool = False, reads: Mapping[str, tuple[str, ...]] = MappingProxyType({})) -> dict[int, str]:
    """Column index -> what it fills (:func:`targets_of`); fills the header report. ``parsed.targets`` is filled before.

    A column that ``mapping`` names is read by the name it gives there. It comes
    before a column that has the name itself, and the first of a repeated header wins.

    ``reads``: what the columns of another tool's export are read as when the mapping does not name them."""
    names = {index: " ".join(raw.split()) for index, raw in enumerate(header) if raw.strip()}
    mapped = mapping.columns_by_key()
    known = _read_as(reads, targets)
    read_by = {index: mapped.get(header_key(name), known.get(header_key(name), name)) for index, name in names.items()}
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
    # Another tool's export is a sheet too: its adapter gives the header and a row for each case. An XML file
    # is always one; a workbook is one when its columns say so, and the spreadsheet of its first sheet otherwise.
    book = _Workbook(content, limits) if parsed.format == "xlsx" else None
    columns: Optional[dict[int, str]] = None
    values: dict[str, _Values] = {}
    count = 0
    cells_of: Any = None
    try:
        sheet = (tools.open_sheet(content) if parsed.format == XML
                 else tools.open_workbook(book.sheets()) if book is not None else None)
        parsed.tool = (sheet.label or None) if sheet is not None else None
        cells_of = (sheet.rows if sheet is not None
                    else book.first_sheet() if book is not None else _csv_rows(content))
        # A spreadsheet's rows are numbered as the program shows them, the header being row 1; a tool's cases from 1.
        for number, cells in enumerate(cells_of, start=0 if sheet is not None else 1):
            if not any((c or "").strip() for c in cells):
                continue                                   # a fully empty row is skipped, not counted
            if columns is None:
                targets = targets_of(upsert=upsert, folders=folders, requirements=requirements, custom=custom)
                parsed.targets = names_for(key for key, to in targets.items() if to != "status" or apply_status)
                parsed.targets += [FIELD_PREFIX + own.name for own in custom]
                columns = _columns(cells, parsed, targets, mapping=mapping, apply_status=apply_status,
                                   reads=sheet.reads if sheet is not None else {})
                words = sheet.words if sheet is not None else {}
                values = {fills: _Values(name, mapping, tool=sheet is not None, words=words.get(name, {}))
                          for name, fills in VALUE_COLUMNS.items() if fills in parsed.fields}
                parsed.values = list(values.values())
                if sheet is not None:
                    parsed.ignored += sheet.left_out
                continue
            count += 1
            if count > limits.rows:
                raise HTTPException(status_code=422, detail=limits.too_many_rows)
            row = {target: _XML_INVALID.sub("", cells[index]) for index, target in columns.items()
                   if index < len(cells) and cells[index]}
            for target, column in values.items():
                if target in row:
                    row[target] = column.read(row[target])
            if sheet is not None and number in sheet.notes:
                parsed.notes[number] = sheet.notes.pop(number)
            if sheet is not None and number in sheet.places:
                parsed.places[number] = Place(sheet.places.pop(number))
            yield number, row
    finally:
        if cells_of is not None:
            cells_of.close()
        if book is not None:
            book.close()
    if columns is None:
        raise NoTitleColumn(parsed)
    if sheet is not None and count == 0:
        raise tools.no_case()


def _scenarios(parsed: ParsedImport, content: bytes, limits: Limits) -> Generator[Row, None, None]:
    parsed.fields = set(gherkin.COLUMNS)
    if parsed.archive:
        yield from _archive_scenarios(parsed, content, limits)
        return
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
    parsed.notes.update(feature.notes)
    yield from feature.rows


# ── several feature files in one .zip ────────────────────────────────────────

_END_RECORD = b"PK\x05\x06"
_END_RECORD_BYTES = 22
_END_RECORD_REACH = _END_RECORD_BYTES + 0xFFFF             # the record, and the longest comment after it
_LOCATOR_64 = b"PK\x06\x07"                                # sits before the end record of the 64-bit format
_LOCATOR_64_BYTES = 20
#: ``zipfile`` unpacks these two no further than it is asked to; of the other methods it unpacks all it is given.
_BOUNDED_METHODS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
#: Folders whose feature files are not the project's own: what a package manager or a tool keeps.
_NOT_OWN_FOLDERS = ("node_modules", "__MACOSX")


def _directory_bytes(content: bytes) -> Optional[int]:
    """How long the archive says its list of files is, before ``zipfile`` reads that list; ``None`` for no archive.

    ``zipfile`` makes an object of every name listed, however many there are. The
    64-bit format keeps a second length, which ``zipfile`` believes over this one:
    such an archive is not taken (feature files never need it)."""
    at = content.rfind(_END_RECORD, max(0, len(content) - _END_RECORD_REACH))
    if at < 0 or at + _END_RECORD_BYTES > len(content):
        return None
    if content[max(0, at - _LOCATOR_64_BYTES):at].startswith(_LOCATOR_64):
        return None
    size: int = struct.unpack_from("<L", content, at + 12)[0]
    return size


def _member_bytes(archive: zipfile.ZipFile, member: zipfile.ZipInfo) -> bytes:
    """One file of the archive, unpacked no further than the size it was counted as.

    The size is what the archive says of the file, and the limits were checked on
    it. A file that unpacks to more than it says ends there, and fails its checksum."""
    if member.compress_type not in _BOUNDED_METHODS:
        raise ValueError(member.compress_type)
    with archive.open(member) as packed:
        return packed.read(member.file_size + 1)


def feature_path(name: str) -> Optional[str]:
    """The path of a feature file in an archive as a row shows it; ``None`` for anything that is not imported.

    Not imported: a folder, another kind of file, a file in a folder whose name
    starts with a dot or in ``node_modules``, and the ``._`` copy macOS puts beside a file."""
    parts = [part for part in name.replace("\\", "/").split("/") if part not in ("", ".")]
    if not parts or not parts[-1].lower().endswith(".feature"):
        return None
    if any(part.startswith(".") or part in _NOT_OWN_FOLDERS for part in parts):
        return None
    path = _FILE_NAME_UNSAFE.sub("", "/".join(parts))
    cut = len(path) - IMPORT_SOURCE_FILE_CHARS
    return path if cut <= 0 else "…" + path[cut + 1:]


#: The files that are imported by themselves, never from inside a ``.zip``.
_IMPORTED_BY_ITSELF = (".xlsx", ".xls", ".csv", ".xml")


def _feature_members(content: bytes, limits: Limits) -> tuple[zipfile.ZipFile, list[tuple[str, zipfile.ZipInfo]], int]:
    """The open archive, its feature files by path, and how many other files it has. 400 / 422 for one not taken."""
    if not content.startswith(XLSX_MAGIC):
        raise HTTPException(status_code=400, detail=IMPORT_NOT_A_FILE)
    listed = _directory_bytes(content)
    if listed is None:
        raise HTTPException(status_code=422, detail=IMPORT_ARCHIVE_UNREADABLE)
    if listed > IMPORT_ARCHIVE_DIRECTORY_BYTES:
        raise HTTPException(status_code=422, detail=IMPORT_ARCHIVE_TOO_MANY)
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except (zipfile.BadZipFile, ValueError, OSError, NotImplementedError):
        raise HTTPException(status_code=422, detail=IMPORT_ARCHIVE_UNREADABLE) from None
    files = [member for member in archive.infolist() if not member.is_dir()]
    if len(files) > IMPORT_ARCHIVE_MAX_ENTRIES:
        raise HTTPException(status_code=422, detail=IMPORT_ARCHIVE_TOO_MANY)
    features = [(path, member) for member in files if (path := feature_path(member.filename)) is not None]
    if not features:
        # A tool's export that was downloaded zipped is imported by itself: the refusal says so.
        unzip = any(member.filename.lower().endswith(_IMPORTED_BY_ITSELF) for member in files)
        raise HTTPException(status_code=422, detail=IMPORT_ARCHIVE_UNZIP_FIRST if unzip else IMPORT_ARCHIVE_NO_FEATURE)
    if any(member.file_size > limits.feature_bytes for _path, member in features):
        raise HTTPException(status_code=422, detail=limits.feature_too_large)
    if sum(member.file_size for _path, member in features) > limits.archive_bytes:
        raise HTTPException(status_code=422, detail=limits.archive_too_large)
    # One order whatever wrote the archive: a scenario keeps its row from one import to the next.
    features.sort(key=lambda found: (found[0].lower(), found[0]))
    return archive, features, len(files) - len(features)


_PARTS_READ = (gherkin.FEATURE, gherkin.RULE, gherkin.BACKGROUND, gherkin.SCENARIO, gherkin.STEPS, gherkin.EXAMPLES,
               gherkin.TAGS)
_PARTS_LEFT_OUT = (gherkin.FEATURE_DESCRIPTION, gherkin.COMMENTS)


def _counted(count: int, texts: tuple[str, str]) -> list[str]:
    """``[]`` for none, else the sentence for one or for many."""
    return [] if count == 0 else [texts[0] if count == 1 else texts[1].format(count=f"{count:,}")]


def _archive_scenarios(parsed: ParsedImport, content: bytes, limits: Limits) -> Generator[Row, None, None]:
    """The scenarios of every feature file in the archive, by the files' paths, numbered 1, 2, 3 ... over them all."""
    archive, features, others = _feature_members(content, limits)
    names, read, left_out = Names(), set[str](), set[str]()
    number = text = empty = 0

    def report() -> None:
        parsed.recognised = [part for part in _PARTS_READ if part in read]
        parsed.ignored = [
            *(part for part in _PARTS_LEFT_OUT if part in left_out),
            *_counted(others, IMPORT_ARCHIVE_OTHER_FILES),
            *_counted(empty, IMPORT_ARCHIVE_EMPTY_FILES),
        ]

    def next_row() -> int:
        """The number of the next row. A file that is not read is a row as well, and counts to the limit."""
        if number >= limits.rows:
            raise HTTPException(status_code=422, detail=limits.too_many_rows)
        return number + 1

    with archive:
        report()
        for path, member in features:
            try:
                feature, problem = read_feature(_CONTROL_BYTES.sub(b"", _member_bytes(archive, member)), names), None
            except NoScenario:
                empty += 1
                report()
                continue
            except FeatureError as exc:
                feature, problem = None, str(exc)
            except Exception:  # noqa: BLE001 -- a damaged or password-protected member is this file's row
                feature, problem = None, IMPORT_ARCHIVE_MEMBER
            if feature is None:
                number = next_row()
                parsed.places[number], parsed.unread[number] = Place(path), problem or IMPORT_ARCHIVE_MEMBER
                yield number, {}
                continue
            read.update(feature.read)
            left_out.update(feature.left_out)
            report()
            for line, row in feature.rows:
                number = next_row()
                text += size_of(row)
                if text > limits.feature_text:
                    raise HTTPException(status_code=422, detail=limits.feature_too_much_text)
                parsed.places[number] = Place(path, line)
                if line in feature.notes:
                    parsed.notes[number] = feature.notes[line]
                yield number, row
    if number == 0:
        raise HTTPException(status_code=422, detail=IMPORT_ARCHIVE_NO_SCENARIO)


def parse_upload(file_name: str, content: bytes, *, upsert: bool = False, folders: bool = False,
                 custom: Sequence[Field] = (), requirements: bool = False, apply_status: bool = False,
                 mapping: ImportMapping = ImportMapping()) -> ParsedImport:
    """The format, the header report and every row of a file the direct import takes (at most ``IMPORT_MAX_ROWS``).

    400 not a .csv / .xlsx / .feature / .zip (or an .xlsx or .zip that is no zip); 422 unreadable, a
    workbook expanding past 50 MB, no Title column, no scenario, more than 2,000 rows.
    """
    parsed = ParsedImport(format=format_of(file_name), archive=is_archive(file_name))
    parsed.rows.extend(read_rows(
        parsed, content, upsert=upsert, folders=folders, custom=custom, requirements=requirements,
        apply_status=apply_status, mapping=mapping,
    ))
    return parsed
