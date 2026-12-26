"""Vocabulary of the background test-case exports (TM-2 E4): kinds, formats, limits, the refusal sentences.

One place for every value the route, the job service, the runner, the janitor,
the download ticket, the clients and the tests share. The CHECK constraints of
migration 0283 spell the same lists (``tests/test_test_case_export_job_vocab.py``
pins the two together).
"""
from __future__ import annotations

from app.core.test_library_vocab import EXPORT_V2_FORMATS
from app.services.test_management_data_export import DATA_EXPORT_FORMATS, DATA_EXPORT_MAX_ROWS

KIND_CASES, KIND_HISTORY = "cases", "history"
JOB_KINDS: tuple[str, ...] = (KIND_CASES, KIND_HISTORY)

QUEUED, RUNNING, SUCCEEDED, FAILED, EXPIRED = "queued", "running", "succeeded", "failed", "expired"
JOB_STATUSES: tuple[str, ...] = (QUEUED, RUNNING, SUCCEEDED, FAILED, EXPIRED)
LIVE_STATUSES: tuple[str, ...] = (QUEUED, RUNNING)

#: What each kind writes: the lossless case formats (the import reads them back), the history's three.
JOB_FORMATS: dict[str, tuple[str, ...]] = {
    KIND_CASES: tuple(EXPORT_V2_FORMATS),
    KIND_HISTORY: tuple(DATA_EXPORT_FORMATS),
}
#: Every format a job row may carry (the CHECK's list).
ALL_FORMATS: tuple[str, ...] = tuple(dict.fromkeys(fmt for formats in JOB_FORMATS.values() for fmt in formats))

#: A direct (request-time) export holds at most this many rows; above it the export runs as a job.
DIRECT_MAX_ROWS: dict[str, int] = {KIND_CASES: 10_000, KIND_HISTORY: DATA_EXPORT_MAX_ROWS}
#: A background export holds at most this many rows (it is rendered whole in the worker's memory).
JOB_MAX_ROWS = 100_000

#: A finished export stays downloadable this long; the janitor then removes the file.
EXPORT_TTL_HOURS = 24
#: A browser download ticket lives this long and opens the file once.
DOWNLOAD_TICKET_SECONDS = 60
#: A ``running`` export older than this lost its worker: the janitor reports it ``interrupted``.
JOB_STALE_MINUTES = 60
#: A ``queued`` export older than this lost its message: the janitor sends it again, at most ``REDISPATCH_MAX`` times.
QUEUED_REDISPATCH_MINUTES = 10
REDISPATCH_MAX = 3
#: "My exports" lists this many, newest first.
JOBS_LIST_LIMIT = 10

#: Where the files are kept (the compliance bucket's key space, beside the project exports).
STORAGE_PREFIX = "test-management-exports"

MEDIA_TYPES: dict[str, str] = {
    "xlsx-v2": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv; charset=utf-8",
    "json": "application/json",
}
EXTENSIONS: dict[str, str] = {"xlsx-v2": "xlsx", "xlsx": "xlsx", "csv": "csv", "json": "json"}
FILE_STEMS: dict[str, str] = {KIND_CASES: "test-cases", KIND_HISTORY: "test-case-history"}
#: What a row of each kind is called in a sentence.
ROW_NOUNS: dict[str, str] = {KIND_CASES: "cases", KIND_HISTORY: "versions"}

ERROR_SENTENCES: dict[str, str] = {
    "kind_invalid": "kind must be one of: " + ", ".join(JOB_KINDS) + ".",
    "format_invalid": "A {kind} export is written as one of: {formats}.",
    "project_required": "Choose one project: a background export holds one project's cases.",
    "export_too_large": (
        "{count} {noun} match: a direct export holds at most {limit}. Export them in the background "
        "(Export on the Test cases page, or testlookup cases export --background), or narrow the filters."
    ),
    "job_too_large": (
        "{count} {noun} match: a background export holds at most {limit}. Narrow the filters and export each part."
    ),
    "export_running": "You already have an export of this project in progress. Wait for it to finish.",
    "job_not_found": "Export not found.",
    "export_not_ready": "This export is not finished yet.",
    "export_failed": "This export failed. Start it again.",
    "export_expired": "This export has expired. Start it again.",
    "file_unreadable": "The export's file could not be read. Start the export again.",
    "ticket_unavailable": "A download link cannot be issued right now. Try again in a moment.",
    "requester_gone": "The account that started this export no longer has access to the project.",
    "export_build": "The export could not be built ({error_type}). Start it again.",
    "export_write": "The export could not be stored ({error_type}). Start it again.",
    "interrupted": "The export was interrupted before it finished. Start it again.",
}


def sentence(code: str, **fmt: object) -> str:
    """The sentence of ``code`` with its values filled in."""
    return ERROR_SENTENCES[code].format(**fmt)


def error_detail(code: str, **fmt: object) -> dict[str, object]:
    """A refusal body: ``code`` for a client, ``message`` for a person."""
    return {"code": code, "message": sentence(code, **fmt)}


def too_large(code: str, kind: str, rows: int | None, limit: int) -> dict[str, object]:
    """``export_too_large`` / ``job_too_large``: the count as a person reads it, and ``limit`` (with ``rows``
    when the export counted them) as numbers a client can act on.

    ``rows`` is None where the export stopped reading one row past the limit instead of counting: the
    sentence then says "More than <limit>".
    """
    count = f"{rows:,}" if rows is not None else f"More than {limit:,}"
    detail = error_detail(code, count=count, noun=ROW_NOUNS[kind], limit=f"{limit:,}")
    return {**detail, "limit": limit} | ({"rows": rows} if rows is not None else {})

