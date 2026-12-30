"""Read a file of test cases: CSV or Excel to rows of text by column (W13 TCL-04, TM-1 I3).

Imported text is untrusted, so the caps come before the parsing: bytes while
the upload is read, an archive's expanded size before the workbook is opened,
rows while they are read. Cells are kept as typed. Rows are read one at a time
(:func:`read_rows`), so that a background import of 50,000 rows never holds
them all; :func:`parse_upload` reads the small file of a direct import whole.

Pure: nothing here reads or writes the database, and no log line is written.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Generator, Optional, Sequence

from fastapi import HTTPException, UploadFile

from app.core.test_library_vocab import (
    FORMULA_PREFIXES,
    IMPORT_FOLDER_HEADERS,
    IMPORT_HEADERS,
    IMPORT_IGNORED_HEADERS,
    IMPORT_MAX_BYTES,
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
from app.services import test_case_field_vocab as field_vocab
from app.services.test_case_field_vocab import Field

_READ_CHUNK = 64 * 1024
_SNIFFED_CHARS = 8192
_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")      # = test_management_exports._strip_control_chars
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


#: The import that runs in the request.
DIRECT = Limits(
    rows=IMPORT_MAX_ROWS, expanded=IMPORT_MAX_XLSX_UNCOMPRESSED,
    too_many_rows=too_large(IMPORT_TOO_MANY_ROWS), workbook_too_large=too_large(IMPORT_XLSX_TOO_BIG),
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
    #: (spreadsheet row number, {field or "status": raw cell text})
    rows: list[Row] = field(default_factory=list)

    def headers(self) -> dict[str, list[str]]:
        return {"recognised": self.recognised, "ignored": self.ignored, "unknown": self.unknown}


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


def header_key(text: str) -> str:
    return " ".join(text.split()).lower()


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
        **{header_key(field_vocab.HEADER_PREFIX + own.name): CUSTOM + own.key for own in custom},
        **(IMPORT_FOLDER_HEADERS if folders else {}),
        **(IMPORT_REQUIREMENT_HEADERS if requirements else {}),
        **(IMPORT_UPSERT_HEADERS if upsert else {}),
        "status": "status",
        **IMPORT_V2_HEADERS,
        **IMPORT_HEADERS,
    }


def _columns(header: list[str], parsed: ParsedImport, targets: dict[str, str], *,
             apply_status: bool = False) -> dict[int, str]:
    """Column index -> what it fills (:func:`targets_of`); fills the header report. The first of a repeated header wins."""
    columns: dict[int, str] = {}
    taken: set[str] = set()
    for index, raw in enumerate(header):
        written = raw.strip()
        if not written:
            continue
        key = header_key(written)
        target = targets.get(key)
        if target is not None and target not in taken:
            columns[index] = target
            taken.add(target)
            (parsed.ignored if target == "status" and not apply_status else parsed.recognised).append(written)
        elif key in IMPORT_IGNORED_HEADERS and target is None:
            parsed.ignored.append(written)
        else:
            parsed.unknown.append(written)
    if "title" not in taken:
        raise HTTPException(status_code=422, detail=IMPORT_NO_TITLE_COLUMN)
    parsed.fields = taken
    return columns


def read_rows(parsed: ParsedImport, content: bytes, *, limits: Limits = DIRECT, upsert: bool = False,
              folders: bool = False, custom: Sequence[Field] = (), requirements: bool = False,
              apply_status: bool = False) -> Generator[Row, None, None]:
    """Every row with something in it, one at a time, in the file's order.

    The header report and the fields of ``parsed`` are filled before the first
    row comes. ``parsed.rows`` is not touched. 422 for a file that is not
    readable, has no Title column, or is over ``limits``.
    """
    cells_of = _csv_rows(content) if parsed.format == "csv" else _xlsx_rows(content, limits)
    columns: Optional[dict[int, str]] = None
    count = 0
    try:
        for number, cells in enumerate(cells_of, start=1):
            if not any((c or "").strip() for c in cells):
                continue                                   # a fully empty row is skipped, not counted
            if columns is None:
                targets = targets_of(upsert=upsert, folders=folders, requirements=requirements, custom=custom)
                columns = _columns(cells, parsed, targets, apply_status=apply_status)
                continue
            count += 1
            if count > limits.rows:
                raise HTTPException(status_code=422, detail=limits.too_many_rows)
            yield number, {target: _XML_INVALID.sub("", cells[index]) for index, target in columns.items()
                           if index < len(cells) and cells[index]}
    finally:
        cells_of.close()                                   # the workbook closes with its generator
    if columns is None:
        raise HTTPException(status_code=422, detail=IMPORT_NO_TITLE_COLUMN)


def parse_upload(file_name: str, content: bytes, *, upsert: bool = False, folders: bool = False,
                 custom: Sequence[Field] = (), requirements: bool = False, apply_status: bool = False) -> ParsedImport:
    """The format, the header report and every row of a file the direct import takes (at most ``IMPORT_MAX_ROWS``).

    400 not a .csv / .xlsx (or an .xlsx that is no zip); 422 unreadable, a
    workbook expanding past 50 MB, no Title column, more than 2,000 rows.
    """
    parsed = ParsedImport(format=format_of(file_name))
    parsed.rows.extend(read_rows(
        parsed, content, upsert=upsert, folders=folders, custom=custom, requirements=requirements,
        apply_status=apply_status,
    ))
    return parsed
