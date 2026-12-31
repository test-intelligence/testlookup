"""Vocabulary of the recorded test-case imports (TM-1 I3, I7): kinds, statuses, limits, sentences.

One place for every value that the route, the job service, the runner, the
janitor, the undo and the tests share. The CHECK constraints of migrations 0318 and
0320 spell the same lists (``tests/test_test_case_import_job_vocab.py`` pins them
together).
"""
from __future__ import annotations

from app.core.case_import_mapping import NO_TITLE_COLUMN_CODE
from app.core.test_library_vocab import (
    GHERKIN,
    IMPORT_FORMATS,
    IMPORT_MODES,
    IMPORT_NO_TITLE_COLUMN,
    IMPORT_OUTCOMES,
    IMPORT_UPSERT_OUTCOMES,
    XML,
)

#: ``check`` reads the file and writes no case. Applying it turns the same row into an ``import``.
#: ``undo`` takes back what another row (``undoes_id``) imported.
KIND_CHECK, KIND_IMPORT, KIND_UNDO = "check", "import", "undo"
KINDS: tuple[str, ...] = (KIND_CHECK, KIND_IMPORT, KIND_UNDO)

QUEUED, RUNNING, CHECKED = "queued", "running", "checked"
SUCCEEDED, CANCELLED, FAILED = "succeeded", "cancelled", "failed"
STATUSES: tuple[str, ...] = (QUEUED, RUNNING, CHECKED, SUCCEEDED, CANCELLED, FAILED)
#: One of these per project (``uq_tci_one_live``).
LIVE_STATUSES: tuple[str, ...] = (QUEUED, RUNNING)
#: An import in one of these is over: it can be undone when it changed a case.
FINAL_STATUSES: tuple[str, ...] = (SUCCEEDED, CANCELLED, FAILED)

FORMATS: tuple[str, ...] = IMPORT_FORMATS
MODES: tuple[str, ...] = IMPORT_MODES

#: A row the import never came to (it was cancelled, or it stopped).
SKIPPED = "skipped"
ROW_OUTCOMES: tuple[str, ...] = (*IMPORT_OUTCOMES, *IMPORT_UPSERT_OUTCOMES, SKIPPED)
#: The outcomes of a row that changed a case: what an undo takes back.
CHANGED_OUTCOMES: tuple[str, ...] = ("created", "updated")
#: What a check says a row would do: once the import is over, such a row was not reached.
PLANNED_OUTCOMES: tuple[str, ...] = ("create", "update")

UNDO_DEPRECATED, UNDO_RESTORED, UNDO_SKIPPED = "deprecated", "restored", "skipped"
UNDO_OUTCOMES: tuple[str, ...] = (UNDO_DEPRECATED, UNDO_RESTORED, UNDO_SKIPPED)

# ── limits ───────────────────────────────────────────────────────────────────

#: Above the direct import's 5 MB and 2,000 rows a file is imported in the background, up to these.
JOB_MAX_BYTES = 50 * 1024 * 1024
JOB_MAX_ROWS = 50_000
#: The sum of a workbook's members, checked before it is opened.
JOB_MAX_XLSX_UNCOMPRESSED = 200 * 1024 * 1024
#: A feature file is parsed whole: 5 MB of one is more than 20,000 scenarios.
JOB_MAX_FEATURE_BYTES = 5 * 1024 * 1024
#: The feature files of a ``.zip`` together, unpacked. A worker reads about 2 MB of them a second.
JOB_MAX_ARCHIVE_BYTES = 20 * 1024 * 1024

#: Rows per transaction. A cancel is seen after each.
APPLY_BATCH_ROWS = 200
CHECK_BATCH_ROWS = 500
UNDO_BATCH_ROWS = 200
#: The new folders a check names; the rest are counted.
NEW_FOLDERS_LISTED = 200
#: What all rows of one background import show of old and new values together.
JOB_CHANGES_CHARS = 20_000_000

#: One turn of a job in a worker. After it the job goes to the end of the queue, so that others get a turn.
TURN_SECONDS = 600
#: A ``running`` job that has not reported for this long lost its worker.
STALE_MINUTES = 10
#: A job is taken up again this many times without getting any further, and is then failed.
MAX_ATTEMPTS = 3
#: A ``queued`` job that has waited this long is sent to a worker again (its message may be lost).
QUEUED_REDISPATCH_MINUTES = 10
#: A check that nobody applied is removed after this, with its file.
CHECK_TTL_HOURS = 24
SWEEP_LIMIT = 200

#: Where the uploaded files are kept until their job is over (the compliance bucket's key space).
STORAGE_PREFIX = "test-case-imports"
MEDIA_TYPES: dict[str, str] = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    GHERKIN: "text/plain; charset=utf-8",
    XML: "application/xml",
}
#: A ``.zip`` of feature files is stored as what it is.
ARCHIVE_MEDIA_TYPE = "application/zip"

LIST_LIMIT_DEFAULT, LIST_LIMIT_MAX = 20, 100
ROWS_LIMIT_DEFAULT, ROWS_LIMIT_MAX = 100, 500

# ── sentences ────────────────────────────────────────────────────────────────

SENTENCES: dict[str, str] = {
    "file_too_large": "The file is larger than 50 MB. Split it and import each part.",
    "too_many_rows": "The file has more than 50,000 rows. Split it and import each part.",
    "workbook_too_large": "The workbook expands to more than 200 MB. Save it as CSV, or split it.",
    "feature_too_large": "A feature file can be at most 5 MB. Split it and import each part.",
    "feature_too_much_text": "With its background and tags in each scenario, the file comes to more than 50 MB of text. "
                             "Split it and import each part.",
    "archive_too_large": "The feature files come to more than 20 MB together. Import them in parts.",
    "import_running": "An import of this project is in progress. Wait for it to finish, or cancel it.",
    "import_not_found": "Import not found.",
    "import_not_checked": "This import cannot be applied: its check is not finished, or it was applied already.",
    "import_finished": "This import is already finished.",
    "cancel_not_yours": "Only the person who started this import, or a QA lead, can cancel it.",
    "outcome_invalid": "outcome must be one of: " + ", ".join(ROW_OUTCOMES) + ".",
    "undo_not_import": "Only an import can be undone.",
    "undo_not_finished": "This import is still in progress. Cancel it first, or wait for it to finish.",
    "undo_nothing": "This import changed no test case, so there is nothing to undo.",
    "undo_done": "This import was already undone.",
    "undo_admin": "This import also set the status of test cases, so only an administrator can undo it.",
    "file_store": "The file could not be stored. Try again in a moment.",
    # what a job row says when it stops
    "requester_gone": "The account that started this no longer has the access it needs in the project.",
    "file_refused": "{detail}",
    NO_TITLE_COLUMN_CODE: IMPORT_NO_TITLE_COLUMN,          # the job's mapping report lists the columns it has
    "file_unreadable": "The stored file could not be read. Start the import again.",
    "job_error": "It stopped because of an error ({error_type}).",
    "interrupted": "It was interrupted several times and stopped.",
}

#: Added to the sentence of a stopped import when it changed cases before it stopped.
KEPT = "The {count} already imported stay as they are."
#: Why a row that a stopped import did not come to has nothing to show.
ROW_NOT_REACHED: dict[str, str] = {
    CANCELLED: "Not imported: the import was cancelled before this row.",
    FAILED: "Not imported: the import stopped before this row.",
}

#: What an undo says about a case it leaves alone.
UNDO_GONE = "The test case no longer exists in this project."
UNDO_ALREADY_RETIRED = "The test case is already {status}."
UNDO_CHANGED = "The test case was changed after the import (it is at version {current}, the import left version {left})."
UNDO_NO_VERSION = "Version {version} of the test case is not kept, so it cannot be put back."
#: And about one fact of a case that it does not put back.
UNDO_KEPT_FACT = "{label}: not put back. {why}"
UNDO_FACT_CHANGED = "It was changed after the import."
#: The reason on the status change and the version summary of an undo.
UNDO_REASON = "Undo of the import of {file}"
UNDO_REF_NOTE = "External Ref {ref} was removed from it, so that the case can be imported again."

FACT_LABELS: dict[str, str] = {
    "status": "Status", "assignee_id": "Owner", "folder_id": "Folder", "external_ref": "External Ref",
    "requirement_links": "Requirements",
}


def sentence(code: str, **fmt: object) -> str:
    """The sentence of ``code`` with its values filled in."""
    return SENTENCES[code].format(**fmt)


def error_detail(code: str, **fmt: object) -> dict[str, object]:
    """A refusal body: ``code`` for a client, ``message`` for a person."""
    return {"code": code, "message": sentence(code, **fmt)}


def cases_text(count: int) -> str:
    return "1 test case" if count == 1 else f"{count:,} test cases"
