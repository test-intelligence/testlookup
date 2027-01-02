"""Test-library vocabularies and sentences (W13: TCL-07, TCL-01, TCL-03, TCL-04, TCL-05, TCL-06).

One place for every word and sentence the test-library routes, services,
schemas and tests share, so a refusal the API sends and the sentence a test
asserts cannot drift apart. Pure: imports nothing from ``app`` (``schemas.py``,
the services, the routers and the tests import it).

Enum-like request / response fields are plain ``str`` everywhere; each
vocabulary below is the ONE definition of its values. Where a vocabulary
already lives elsewhere it is MIRRORED here and ``tests/test_test_library_vocab.py``
pins the two equal: ``LIFECYCLE_STATES`` (``TestCaseLifecycleState``),
``CASE_PRIORITIES`` (``test_case_editing_service.PRIORITIES``),
``RETIRED_STATES`` / ``RUNNABLE_STATES`` (``test_case_lifecycle_service``),
``FLAKY_SCORE_FLOOR`` / ``FLAKY_WEAK_CONFIDENCES``
(``failure_attribution_service``: one "flaky" bar in the product),
``FORMULA_PREFIXES`` (``test_management_exports._excel_text``),
``IMPORT_MAX_CELL_CHARS`` (``schemas.MAX_LONG_TEXT``) and
``HEALTH_TAGS`` / ``HEALTH_TAG_THRESHOLDS`` (``core.score_scale``: one set of
bands for every health score).

Nothing here logs; no function takes or returns anything but the text it is
given to render.
"""
from __future__ import annotations

import re
from typing import Any, Optional

# ── Mirrored vocabularies (pinned equal to their sources) ────────────────────

#: = ``TestCaseLifecycleState`` values, in the enum's order.
LIFECYCLE_STATES: tuple[str, ...] = (
    "draft", "review_requested", "under_review", "approved", "active", "rejected", "needs_update",
    "deprecated", "archived",
)
#: = ``test_case_editing_service.PRIORITIES``.
CASE_PRIORITIES: tuple[str, ...] = ("critical", "high", "medium", "low")
#: = ``test_case_lifecycle_service.RETIRED_STATES`` / ``RUNNABLE_STATES``.
RETIRED_STATES: tuple[str, ...] = ("deprecated", "archived")
RUNNABLE_STATES: tuple[str, ...] = ("approved", "active")
#: The review states (the review queue): requested or claimed.
REVIEW_STATES: tuple[str, ...] = ("review_requested", "under_review")
#: = ``failure_attribution_service.FLAKY_SCORE_FLOOR`` / ``WEAK_CONFIDENCES``.
FLAKY_SCORE_FLOOR = 0.5
FLAKY_WEAK_CONFIDENCES: frozenset[str] = frozenset({"none", "low"})

# ── TCL-01: the case list ────────────────────────────────────────────────────

OWNER_ME = "me"
#: ``is_automated IS TRUE`` / ``coalesce(is_automated, false) = false``.
CASE_AUTOMATION_FILTERS: tuple[str, ...] = ("automated", "not_automated")
CASE_FILTER_MAX_VALUES = 20
TEST_CASE_VIEW_KIND = "test_case_view"
TEST_CASE_VIEW_PAGE = "test_management"
#: The ``folder`` filter's word for the cases that are in no folder (TM-6 L1).
NO_FOLDER = "none"
CASE_VIEW_KEYS: frozenset[str] = frozenset({
    "kind", "statuses", "priorities", "types", "owner", "automation", "suite", "q", "ai_generated",
    "requirement", "folder", "subfolders", "custom_field",
})
#: TM-6 L3: one ``custom_field`` filter is ``<field key>:<value>``; a key is at most 60 characters, a value 200.
CUSTOM_FIELD_FILTER_MAX = 261
#: The most field values one request may carry: every field a project can ever have had.
MAX_CUSTOM_FIELDS = 300
#: A saved case view's string bounds (characters).
CASE_VIEW_TYPE_MAX = 50
CASE_VIEW_SUITE_MAX = 500
CASE_VIEW_REQUIREMENT_MAX = 200
CASE_VIEW_Q_MAX = 200
#: The Views chips; the frontend mirrors them in ``caseFilterState.ts``
#: (``tests/test_case_presets_frontend_parity.py`` pins both).
CASE_PRESETS: dict[str, dict[str, Any]] = {
    "my_drafts": {"owner": "me", "statuses": ["draft"]},
    "my_p0_p1": {"owner": "me", "priorities": ["critical", "high"]},
    "unautomated": {"automation": "not_automated"},
    "ai_drafts": {"statuses": ["draft"], "ai_generated": True},
}
CASE_PRESET_LABELS: dict[str, str] = {
    "my_drafts": "My drafts", "my_p0_p1": "My P0/P1", "unautomated": "Unautomated", "ai_drafts": "AI drafts",
}
OWNER_INVALID_SENTENCE = "owner must be me or a user id."
OWNER_NEEDS_PROJECT_SENTENCE = "Choose a project to filter by another person."
OWNER_NOT_MEMBER_SENTENCE = "The owner filter names someone who is not an active member of this project."
AUTOMATION_INVALID_SENTENCE = "automation must be automated or not_automated."
#: The case list / export QUERY filters (W13 G-B, after the local demo): a
#: priority is one of ``CASE_PRIORITIES`` or a ``PRIORITY_ALIASES`` key (any
#: case); a status one of ``LIFECYCLE_STATES``; a type free text up to the
#: column's 50 characters (cases carry types beyond the chip's nine).
PRIORITY_INVALID_SENTENCE = "priority must be critical, high, medium or low (or P0 to P3)."
STATUS_INVALID_SENTENCE = (
    "status must be draft, review_requested, under_review, approved, active, rejected, needs_update, "
    "deprecated or archived."
)
TYPE_INVALID_SENTENCE = "test_type values are 1 to 50 characters."
TOO_MANY_VALUES_SENTENCE = "Choose at most 20 values per filter."
CASE_VIEW_KEYS_SENTENCE = (
    "A saved case view holds only statuses, priorities, types, owner, automation, suite, q, ai_generated, "
    "requirement, folder, subfolders and custom_field."
)
CASE_VIEW_VALUE_SENTENCE = "The saved view's {key} is not valid."
CASE_VIEW_PAGE_SENTENCE = "A saved case view belongs to the Test Management page."
CASE_VIEW_SHARE_NEEDS_PROJECT = "Pick a project to share this view with its members."
AUTOMATION_ROWS_EXCLUDED_TEXT = "Authored cases only: automation-ingested tests are left out under these filters."

# ── TCL-03: library health ───────────────────────────────────────────────────

HEALTH_COMPONENTS: tuple[str, ...] = ("automation", "stale_drafts", "review_freshness", "retired_in_open_plans")
HEALTH_COMPONENT_LABELS: dict[str, str] = {
    "automation": "Automated", "stale_drafts": "Stale drafts", "review_freshness": "Review freshness",
    "retired_in_open_plans": "Retired cases in open plans",
}
#: Today's weights (the page's old synthesis, TestManagementPage.tsx:1312-1324).
#: D-65: the automation component is progress to the project's target,
#: ``min(100, share / target * 100)``, not the raw share.
HEALTH_WEIGHTS: dict[str, float] = {
    "automation": 0.35, "stale_drafts": 0.20, "review_freshness": 0.20, "retired_in_open_plans": 0.25,
}
#: Issue 992: the bands and the words of every health score (``core/score_scale``), best band
#: first: score >= 66 "Healthy" / >= 33 "At risk" / else "Blocked". Library health had its
#: own edges (85 / 70) and its own words ("Needs attention", and "At risk" for the LOW band,
#: which is the middle band's name on every other page).
#: MIRRORED from ``core.score_scale`` (this module imports nothing from ``app``); the vocab test pins them equal.
HEALTH_TAGS: tuple[str, ...] = ("Healthy", "At risk", "Blocked")
HEALTH_TAG_THRESHOLDS: tuple[int, ...] = (66, 33)
#: D-65: below this many non-retired cases the library is too small to rate:
#: the score is kept, the tag is this fourth state instead of a verdict.
HEALTH_MIN_CASES = 10
HEALTH_TAG_GETTING_STARTED = "Getting started"
HEALTH_GETTING_STARTED_SENTENCE = "Not enough cases to rate yet."
STALE_DRAFT_DAYS = 30
#: The "Aging reviews over SLA" gap: the oldest review waits >= 7 days.
REVIEW_SLA_DAYS = 7
#: review score = max(0, 100 - oldest / 14 * 100).
REVIEW_FRESHNESS_DAYS = 14
OLD_CASE_DAYS = 180
AUTOMATION_TARGET_DEFAULT = 60
OPEN_PLAN_EXCLUDED_STATUSES: tuple[str, ...] = ("completed", "archived")
HEALTH_LIST_PREVIEW = 5
SUITE_NAMES_CAP = 500
EVIDENCE_GAP_KINDS: tuple[str, ...] = ("never_executed", "automation_vanished", "flaky_active", "no_owner")
EVIDENCE_GAP_KIND_PATTERN = "^(never_executed|automation_vanished|flaky_active|no_owner)$"
#: Listed in this order, each only when its count > 0.
STRATEGY_GAP_KINDS: tuple[str, ...] = (
    "retired_in_open_plans", "aging_reviews", "automation_below_target", "stale_drafts", "flaky_active", "no_owner",
)
STRATEGY_GAP_TITLES: dict[str, str] = {
    "retired_in_open_plans": "Deprecated cases in active plans", "aging_reviews": "Aging reviews over SLA",
    "automation_below_target": "Automation below target", "stale_drafts": "Stale drafts ≥ 30d",
    "flaky_active": "Flaky and active", "no_owner": "No owner",
}
HEALTH_NEEDS_PROJECT_SENTENCE = "Choose a project: library health is per project."
FLAKY_UNMEASURED_NO_SCORES = "No flaky scores have been computed for this project yet."
FLAKY_UNMEASURED_NO_LINKS = "No approved or active case is linked to an automated test yet."
LIBRARY_EMPTY_SENTENCE = "No authored test cases yet."

# ── TCL-04: import ───────────────────────────────────────────────────────────

#: TM-1 I6: the format of a Cucumber ``.feature`` file, whose rows are its scenarios.
GHERKIN = "gherkin"
#: TM-1 I5: the XML export of another test management tool. Which tool is read from the file itself.
XML = "xml"
IMPORT_FORMATS: tuple[str, ...] = ("csv", "xlsx", GHERKIN, XML)
IMPORT_MAX_BYTES = 5 * 1024 * 1024
IMPORT_MAX_ROWS = 2000
#: A feature file is parsed whole, so the direct import takes less of it: of one file, and of the
#: feature files of a ``.zip`` together.
IMPORT_MAX_FEATURE_BYTES = 1024 * 1024
#: The file names in a ``.zip`` of feature files, read before any of them is opened: its directory can
#: take this many bytes, and it can list this many files.
IMPORT_ARCHIVE_DIRECTORY_BYTES = 4 * 1024 * 1024
IMPORT_ARCHIVE_MAX_ENTRIES = 20_000
#: How much of a file's path in the archive a row shows.
IMPORT_SOURCE_FILE_CHARS = 200
#: The sum of the archive members' sizes, checked before parsing.
IMPORT_MAX_XLSX_UNCOMPRESSED = 50 * 1024 * 1024
#: = ``schemas.MAX_LONG_TEXT``.
IMPORT_MAX_CELL_CHARS = 50_000
IMPORT_OUTCOMES: tuple[str, ...] = ("create", "duplicate", "invalid", "created")
#: TM-1 I1: ``mode=upsert`` also updates the case a row's ``ID`` names. ``create`` (the default)
#: is the import as it always was: ``ID`` and ``Version`` are ignored and every row is a new Draft.
IMPORT_MODES: tuple[str, ...] = ("create", "upsert")
IMPORT_MODE_INVALID = "mode must be create or upsert."
#: Outcomes only ``mode=upsert`` answers: ``update`` / ``unchanged`` / ``conflict`` (dry run and apply), ``updated`` (apply).
IMPORT_UPSERT_OUTCOMES: tuple[str, ...] = ("update", "unchanged", "conflict", "updated")
#: header -> the key the upsert reads (never a ``ManagedTestCaseCreate`` field).
IMPORT_UPSERT_HEADERS: dict[str, str] = {"id": "case_id", "version": "version"}
IMPORT_ROW_ID = "ID must be the ID of a test case of this project."
IMPORT_ROW_ID_REPEATED = "ID is also in row {row}: a case is updated once per file."
IMPORT_ROW_VERSION = (
    "Version is required to update a case (a whole number, as exported): export the cases again and edit that file."
)
IMPORT_ROW_RETIRED = "A {status} test case cannot be edited."
IMPORT_ROW_CONFLICT = (
    "The case is at version {current} and the file has version {expected}: it changed after the export. "
    "Export it again and reapply the edit."
)
#: The same, when who saved that version is known.
IMPORT_ROW_CONFLICT_BY = (
    "{name} changed the case after the export: it is at version {current} and the file has version {expected}. "
    "Export it again and reapply the edit."
)
IMPORT_WARN_STATUS_UPDATE = "Status '{value}' is not applied: the case keeps the status it has."
#: TM-1 I1 (decision D1): ``apply_status`` also gives each case the status in the file, for a move from another tool.
IMPORT_STATUS_ADMIN = "Only an administrator can import the status of test cases."
IMPORT_STATUS_REASON = "Status set from {file} (row {row})"
IMPORT_WARN_STATUS_UNKNOWN = "Status '{value}' is not a status of TestLookup, so it is not applied."
IMPORT_WARN_STATUS_REVIEW = "Status '{value}' is not applied: a review is requested in TestLookup, not in a file."
IMPORT_WARN_STATUS_IN_REVIEW = "A review decides the status of this case, so it stays as it is."
IMPORT_WARN_STATUS_SIGNATURE = "Status '{value}' is not applied: this project asks for a signature on it."
#: TM-2 E1: the owner, the other system's ID and the requirements of a case in its file.
IMPORT_WARN_OWNER = "Owner '{value}' is not somebody who can own a test case of this project: the owner is not set."
IMPORT_ROW_REQUIREMENTS = "Requirements must be requirement keys separated by ;, each 1 to 200 characters."
IMPORT_DUPLICATE_REF = "External Ref {ref} is already on an existing case."
IMPORT_DUPLICATE_REF_ROW = "External Ref {ref} is also in row {row}."
IMPORT_WARN_SHARED_STEPS = (
    "Its shared steps became the test case's own steps: this project has none that read the same."
)
IMPORT_WARN_STEPS_V1 = (
    "Steps is not applied to an existing case, because it holds no expected results: use Steps JSON."
)
#: header (case-insensitive, trimmed, spaces collapsed) -> ManagedTestCaseCreate field.
IMPORT_HEADERS: dict[str, str] = {
    "title": "title", "type": "test_type", "priority": "priority", "severity": "severity",
    "feature area": "feature_area", "objective": "objective", "preconditions": "preconditions", "steps": "steps",
    "expected result": "expected_result", "automated": "is_automated", "automation status": "automation_status",
    "tags": "tags", "suite": "suite_name", "description": "description", "test data": "test_data",
}
IMPORT_IGNORED_HEADERS: tuple[str, ...] = (
    "status", "ai generated", "ai quality score", "last execution status", "version", "created at", "id",
)
#: TM-2 E1 / TM-1 I2: the lossless ("v2") columns an export may add and the import reads back.
#: Kept apart from ``IMPORT_HEADERS`` because the CSV template (pinned to it) does not offer them.
IMPORT_V2_HEADERS: dict[str, str] = {
    "steps json": "steps_json", "parameters json": "parameters_json", "owner": "owner", "external ref": "external_ref",
}
#: Appended after column 21 by the v2 formats (``GET /cases/export/v2``); never part of the v1 workbook.
EXPORT_V2_APPENDED_HEADERS: tuple[str, ...] = ("Test Data", "Steps JSON", "Parameters JSON", "Owner", "External Ref")
#: TM-2 E1: after them, and one the import reads back, while requirement links are on for the project.
REQUIREMENTS_HEADER = "Requirements"
IMPORT_REQUIREMENT_HEADERS: dict[str, str] = {"requirements": "requirements"}
#: The second sheet of the workbook: the steps one per row, to read. The import reads ``Steps JSON``.
STEPS_SHEET = "Steps (to read)"
STEPS_SHEET_HEADERS: tuple[str, ...] = ("Case ID", "Title", "Step", "Action", "Expected Result")
#: TM-6 L1: the last column of the v2 formats, and one the import reads back, while a project has folders on.
FOLDER_HEADER = "Folder path"
IMPORT_FOLDER_HEADERS: dict[str, str] = {"folder path": "folder_path"}
IMPORT_ROW_FOLDER = "Folder path: {detail}"
EXPORT_V2_FORMATS: tuple[str, ...] = ("xlsx-v2", "csv", "json")
EXPORT_V2_FORMAT_INVALID = "format must be one of xlsx-v2, csv or json."
#: Excel's own limit for one cell.
EXCEL_MAX_CELL_CHARS = 32_767
EXPORT_V2_CELL_TOO_LONG = (
    "A test case has text that is longer than one Excel cell holds (32,767 characters): export as csv or json instead."
)
#: The ``schema_version`` of the JSON export (``contracts/test-management/test-cases-export.v1.schema.json``).
EXPORT_JSON_SCHEMA_VERSION = 1
IMPORT_ROW_STEPS_JSON = (
    "Steps JSON must be a JSON list of steps, each an object with an action (text) "
    "and an optional expected_result."
)
IMPORT_ROW_PARAMETERS_JSON = (
    "Parameters JSON must be a JSON list of parameters, each an object with a name "
    "and an optional value, mode and masked."
)
#: Columns 19-21 of the Excel export (W13 §0.13: appended, never prepended).
EXPORT_APPENDED_HEADERS: tuple[str, ...] = ("ID", "Suite", "Description")
PRIORITY_ALIASES: dict[str, str] = {"p0": "critical", "p1": "high", "p2": "medium", "p3": "low"}
CASE_SEVERITIES: tuple[str, ...] = ("blocker", "critical", "major", "minor", "trivial")
AUTOMATION_STATUSES: tuple[str, ...] = ("not_automated", "in_progress", "automated", "broken")
#: = ``test_management_exports._excel_text``'s prefixes (pinned).
FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")
#: TM-1 I5: the tools whose XML export of test cases the import reads, as a sentence names them.
IMPORT_XML_TOOLS: tuple[str, ...] = ("TestRail", "Zephyr Scale", "Xray")
#: And the tools whose workbook of test cases it reads: the file is an ``.xlsx`` like any other.
IMPORT_WORKBOOK_TOOLS: tuple[str, ...] = ("qTest",)
IMPORT_NOT_A_FILE = (
    "Upload a .csv, .xlsx or .feature file, an .xml export of TestRail, Zephyr Scale or Xray, or a .zip of "
    "feature files."
)
#: An old Excel workbook, which qTest's export can be: said by itself, because the way on is short.
IMPORT_XLS = (
    "An .xls workbook is not read. Open it in a spreadsheet program, save it as an Excel workbook (.xlsx) and "
    "upload that file."
)
#: TM-1 I3: the refusal of a file that only the background import takes: ``{"code": ..., "message": ...}``.
IMPORT_TOO_LARGE_CODE = "import_too_large"
IMPORT_IN_BACKGROUND = (
    "Import it in the background (Import on the Test cases page, or testlookup cases import --background)."
)
IMPORT_TOO_LARGE = f"The file is larger than 5 MB. {IMPORT_IN_BACKGROUND}"
IMPORT_TOO_MANY_ROWS = f"The file has more than 2,000 rows. {IMPORT_IN_BACKGROUND}"
IMPORT_FEATURE_TOO_LARGE = f"The feature file is larger than 1 MB. {IMPORT_IN_BACKGROUND}"
IMPORT_FEATURE_TOO_MUCH_TEXT = (
    f"With its background and tags in each scenario, the file comes to more than 5 MB of text. {IMPORT_IN_BACKGROUND}"
)
IMPORT_ARCHIVE_TOO_LARGE = f"The feature files come to more than 1 MB together. {IMPORT_IN_BACKGROUND}"
IMPORT_ARCHIVE_UNREADABLE = "The .zip file could not be read."
IMPORT_ARCHIVE_TOO_MANY = "The .zip file has more than 20,000 files. Zip only the folder with the feature files."
IMPORT_ARCHIVE_NO_FEATURE = "The .zip file has no .feature file."
#: TM-1 I5: some tools download an export zipped (qTest does). A ``.zip`` is read only for its feature files.
IMPORT_ARCHIVE_UNZIP_FIRST = (
    "The .zip file has no .feature file. To import the spreadsheet or the export that is in it, unzip it and upload that file."
)
IMPORT_ARCHIVE_NO_SCENARIO = "None of the feature files has a scenario."
#: What a row says of a feature file in a ``.zip`` that could not be read from it.
IMPORT_ARCHIVE_MEMBER = "The file could not be read from the .zip file."
#: What the header report of a ``.zip`` says it left out, beside the parts of a feature file.
IMPORT_ARCHIVE_OTHER_FILES = ("1 other file", "{count} other files")
IMPORT_ARCHIVE_EMPTY_FILES = ("1 feature file without a scenario", "{count} feature files without a scenario")
IMPORT_NO_TITLE_COLUMN = "The first row must name the columns, and one of them must be Title."
IMPORT_UNREADABLE = "The file could not be read as CSV (UTF-8) or as an Excel workbook."
IMPORT_XLSX_TOO_BIG = f"The workbook expands to more than 50 MB. {IMPORT_IN_BACKGROUND}"
#: A sheet whose cells are a long way from one another costs its whole width and height to read.
IMPORT_XLSX_TOO_SPARSE = (
    "The workbook has far more cells than its test cases fill: some are a long way below or beside them. "
    "Delete the unused rows and columns, save the workbook and upload it again."
)
#: TM-1 I5: an ``.xml`` file is the export of another tool.
IMPORT_XML_UNREADABLE = "The file could not be read as XML."
IMPORT_XML_UNKNOWN = (
    "This XML file is not an export of test cases that the import reads. Of XML files, it reads the ones that "
    "Export to XML writes in TestRail and in Zephyr Scale, and the one that Jira's XML export writes of Xray's tests."
)
IMPORT_XML_NO_CASE = "The file has no test case."
IMPORT_TOOL_NO_STEP_TEXT = "A step with an expected result and no text of its own was left out."
IMPORT_TOOL_STEPS_TWICE = "The case has its steps as separate steps and as one text: the text was left out."
IMPORT_TOOL_PICTURE = "A picture in the text of the case was left out: the file has only its address."
#: Mirrored in ``frontend/src/pages/test-management/importCasesModel.ts`` (G-E),
#: pinned by ``tests/test_import_template_parity.py``.
IMPORT_TEMPLATE_HEADERS: tuple[str, ...] = (
    "Title", "Type", "Priority", "Severity", "Feature Area", "Objective", "Preconditions", "Steps",
    "Expected Result", "Automated", "Automation Status", "Tags", "Suite", "Description", "Test Data",
)
IMPORT_ROW_TITLE = "Title is required (3 to 500 characters)."
IMPORT_ROW_SCENARIO_NAME = "The scenario needs a name (3 to 500 characters)."
IMPORT_ROW_PRIORITY = "Priority must be critical, high, medium or low (or P0 to P3)."
IMPORT_ROW_AUTOMATED = "Automated must be Yes or No."
IMPORT_ROW_AUTOMATION_STATUS = "Automation Status must be not_automated, in_progress, automated or broken."
IMPORT_ROW_TYPE = "Type must be 1 to 50 letters, digits, spaces, '-' or '_'."
IMPORT_ROW_CELL_TOO_LONG = "{column} is longer than 50,000 characters."
IMPORT_ROW_TAGS = "Tags must be at most 20, each 1 to 100 characters."
IMPORT_DUPLICATE_EXISTING = "Same title, objective, steps and expected result as an existing case."
IMPORT_DUPLICATE_ROW = "Same title, objective, steps and expected result as row {row}."
IMPORT_DUPLICATE_LINE = "Same title, objective, steps and expected result as the scenario in line {row}."
#: TM-1 I6: a scenario that an earlier import made a case of, in an import that only adds cases.
IMPORT_DUPLICATE_SCENARIO = (
    "This scenario has a test case already, and the two differ. To update the test case, import with "
    "Update existing cases (--update on the command line)."
)
#: TM-1 I5: a case of another tool's export that an earlier import made a case of, in an import that only adds cases.
IMPORT_DUPLICATE_TOOL_CASE = (
    "This case was imported before, and its test case differs from the file. To update the test case, import with "
    "Update existing cases (--update on the command line)."
)
IMPORT_WARN_STATUS = "Status '{value}' is ignored: imported cases start as Draft."
IMPORT_WARN_SEVERITY = "Severity '{value}' is not one of blocker, critical, major, minor, trivial: stored as '{normalized}'."
IMPORT_WARN_QUOTE = "{column}: the leading ' an export adds before a formula character was removed."
IMPORT_SAVE_FAILED = "This row could not be saved: {detail}"

# ── TCL-05: timeline ─────────────────────────────────────────────────────────

#: ALSO the kind tiebreak order (ASC) at an equal ``occurred_at``.
TIMELINE_KINDS: tuple[str, ...] = (
    "version", "review_requested", "review_decided", "comment", "plan_execution", "automated_execution",
    "defect", "requirement",
)
TIMELINE_PRESETS: dict[str, tuple[str, ...]] = {
    "changes": ("version", "requirement"), "reviews": ("review_requested", "review_decided"),
    "comments": ("comment",), "executions": ("plan_execution", "automated_execution"), "defects": ("defect",),
}
TIMELINE_LINK_TYPES: tuple[str, ...] = ("run_result", "run", "plan", "defect")
TIMELINE_LIMIT_DEFAULT = 50
TIMELINE_LIMIT_MAX = 100
TIMELINE_DETAIL_CHARS = 300
TIMELINE_CURSOR_INVALID = "This timeline cursor is not valid for this test case."
TIMELINE_KIND_INVALID = (
    "kinds takes version, review_requested, review_decided, comment, plan_execution, automated_execution, "
    "defect or requirement."
)
#: ``test_case_versions.change_type`` -> the version row's title. Any other
#: change type (a lifecycle action: ``approve``, ``deprecate`` ...) reads
#: ``Moved to <status>`` when the row's status is known.
TIMELINE_VERSION_TITLES: dict[str, str] = {
    "created": "Created as v{version}", "promoted": "Created as v{version}", "updated": "Saved as v{version}",
    "bulk_updated": "Bulk edit", "imported": "Imported as v{version}", "restored": "Restored from v{restored_from}",
}
#: ``test_case_reviews.status`` of a decided review -> its title.
TIMELINE_REVIEW_DECISION_TITLES: dict[str, str] = {
    "approved": "Approved", "changes_requested": "Changes requested", "rejected": "Rejected",
}
#: ``test_case_comments.comment_type`` -> its title (``general`` and anything else: "Comment").
TIMELINE_COMMENT_TITLES: dict[str, str] = {
    "review": "Review comment", "suggestion": "Suggestion", "question": "Question",
}


def _status_words(status: str) -> str:
    return status.replace("_", " ")


def _version_title(facts: dict[str, Any]) -> str:
    change_type = facts.get("change_type") or "updated"
    version = facts.get("version")
    if change_type == "restored" and not facts.get("restored_from"):
        title = f"Restored as v{version}" if version is not None else "Restored"
    elif change_type in TIMELINE_VERSION_TITLES:
        template = TIMELINE_VERSION_TITLES[change_type]
        if "{version}" in template and version is None:
            title = template.split(" as ")[0] if " as " in template else template
        else:
            title = template.format(version=version, restored_from=facts.get("restored_from"))
    elif facts.get("status"):
        title = f"Moved to {_status_words(str(facts['status']))}"
    else:
        title = f"Saved as v{version}" if version is not None else "Saved"
    source = facts.get("source")
    return f"{title} ({source})" if source else title


def timeline_title(kind: str, **facts: Any) -> str:
    """The one server-rendered sentence of a timeline entry (``TimelineEntry.title``).

    Facts by kind (each optional unless said):
      version              change_type, version, status, restored_from, source (appended "(person)")
      review_requested     none
      review_decided       status (``approved`` | ``changes_requested`` | ``rejected``)
      comment              comment_type (``review`` | ``suggestion`` | ``question`` | ``general``)
      plan_execution       plan_name (required), run_name, status, version
      automated_execution  status
      defect               jira_key
      requirement          requirement_key (required), link_type, linked (default True)

    "Saved as v4 (person)", "Review requested", "Approved", "Comment",
    "Executed in plan Sprint 42 · PASSED (v3)", "Automated run · FAILED",
    "Defect PAY-123 opened", "Linked REQ-PAY-07 (verifies)", "Unlinked REQ-PAY-07".
    An unknown kind is a programming error (ValueError).
    """
    if kind == "version":
        return _version_title(facts)
    if kind == "review_requested":
        return "Review requested"
    if kind == "review_decided":
        return TIMELINE_REVIEW_DECISION_TITLES.get(str(facts.get("status") or ""), "Review completed")
    if kind == "comment":
        return TIMELINE_COMMENT_TITLES.get(str(facts.get("comment_type") or ""), "Comment")
    if kind == "plan_execution":
        title = f"Executed in plan {facts.get('plan_name') or 'a test plan'}"
        if facts.get("run_name"):
            title += f", {facts['run_name']}"
        if facts.get("status"):
            title += f" · {str(facts['status']).upper()}"
        if facts.get("version") is not None:
            title += f" (v{facts['version']})"
        return title
    if kind == "automated_execution":
        return f"Automated run · {str(facts['status']).upper()}" if facts.get("status") else "Automated run"
    if kind == "defect":
        return f"Defect {facts['jira_key']} opened" if facts.get("jira_key") else "Defect opened"
    if kind == "requirement":
        key = facts.get("requirement_key") or ""
        if facts.get("linked", True) is False:
            return f"Unlinked {key}"
        return f"Linked {key} ({facts['link_type']})" if facts.get("link_type") else f"Linked {key}"
    raise ValueError(f"unknown timeline kind: {kind}")


# ── TCL-06: requirement traceability ─────────────────────────────────────────

TRACEABILITY_FLAG = "test_case_requirement_traceability"
REQUIREMENT_LINK_TYPES: tuple[str, ...] = ("verifies", "partially_verifies", "related")
REQUIREMENT_GAP_REASONS: tuple[str, ...] = ("no_link", "related_only", "partly_verified")
#: What names a key: ``record`` is a requirement someone added or changed (TM-7).
REQUIREMENT_KEY_SOURCES: tuple[str, ...] = ("record", "link", "generation_batch", "knowledge_source")
REQUIREMENT_KEY_MAX = 200
REQUIREMENT_TITLE_MAX = 500
#: Per source, distinct normalised keys.
KNOWN_KEYS_CAP = 5000
#: A control character anywhere in a typed key (C0, DEL) makes it invalid.
REQUIREMENT_KEY_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
REQUIREMENT_KEY_INVALID = "A requirement key is 1 to 200 characters with no control characters."
REQUIREMENT_LINK_TYPE_INVALID = "link_type must be verifies, partially_verifies or related."
REQUIREMENT_ALREADY_LINKED = "This case already links {key}."
REQUIREMENT_LINK_NOT_FOUND = "Requirement link not found"
#: W28's sentence for a retired case under a metadata change.
REQUIREMENT_CASE_RETIRED = "Reinstate it to edit it"
TRACEABILITY_OFF = "Requirement traceability is off for this project."
TRACEABILITY_NEEDS_PROJECT = "Choose a project: traceability is per project."
REQUIREMENT_GAP_TEXT: dict[str, str] = {
    "no_link": "No case links it.", "related_only": "Only \"related\" links: no case verifies it.",
    "partly_verified": "Only partly covered.",
}
REQUIREMENTS_UNMEASURED_SENTENCE = "No requirement keys are known to this project yet: add one to a test case."

_SURROUNDING_PAIRS: tuple[tuple[str, str], ...] = (("[", "]"), ("(", ")"))


def normalize_requirement_key(raw: str) -> str:
    """The ONE form every requirement-key comparison uses.

    Strip; drop ONE pair of surrounding ``[]`` or ``()`` (``[REQ-12]`` from a
    knowledge chunk equals a typed ``req-12``); collapse any whitespace run to
    one space; upper-case. ``""`` when nothing is left. Control characters are
    NOT removed here: a typed key holding one is refused by the service
    (``REQUIREMENT_KEY_CONTROL_RE``) before it is normalised.
    """
    text = raw.strip()
    for opening, closing in _SURROUNDING_PAIRS:
        if len(text) >= 2 and text.startswith(opening) and text.endswith(closing):
            text = text[1:-1]
            break
    return " ".join(text.split()).upper()


# ── TM-2 E1: what a case is called in another system ─────────────────────────

#: = ``managed_test_cases.external_ref``
EXTERNAL_REF_MAX = 255
_EXTERNAL_REF_RE = re.compile(r"([a-z0-9][a-z0-9 ._-]{0,49}):\s*(\S.*)", re.IGNORECASE)
EXTERNAL_REF_INVALID = (
    "External ref must be the other system and the ID there, for example testrail:C1234 (at most 255 characters)."
)
EXTERNAL_REF_TAKEN = "External ref {ref} is already on the test case '{title}'."
EXTERNAL_REF_TAKEN_RACE = "External ref {ref} is already on another test case."


def normalize_external_ref(raw: object) -> Optional[str]:
    """``<system>:<id>`` as it is stored, the system in lower case; ``None`` for an empty one.

    ``ValueError`` (:data:`EXTERNAL_REF_INVALID`) for anything else.
    """
    text = "" if raw is None else str(raw).strip()
    if not text:
        return None
    match = _EXTERNAL_REF_RE.fullmatch(text)
    ref = f"{match[1].strip().lower()}:{match[2]}" if match else ""
    if not ref or len(ref) > EXTERNAL_REF_MAX or not ref.isprintable():
        raise ValueError(EXTERNAL_REF_INVALID)
    return ref
