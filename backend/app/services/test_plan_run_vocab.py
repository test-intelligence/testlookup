"""Test plan runs: their flag, words and limits (TM-5). Pure: no session, no I/O."""
from __future__ import annotations

from typing import Iterable, Optional

FLAG = "test_plan_runs"

OPEN, CLOSED = "open", "closed"
STATES: tuple[str, ...] = (OPEN, CLOSED)

#: How a run came to be: a person started it, the first result of a plan that
#: had none opened it, or it holds the results recorded before runs existed.
PERSON, RESULT, IMPORT = "person", "result", "import"
RUN_SOURCES: tuple[str, ...] = (PERSON, RESULT, IMPORT)
RESULT_SOURCES: tuple[str, ...] = (PERSON, IMPORT)

NOT_RUN = "not_run"
PASSED, FAILED, BLOCKED, SKIPPED = "passed", "failed", "blocked", "skipped"
RESULT_STATUSES: tuple[str, ...] = (PASSED, FAILED, BLOCKED, SKIPPED)
ITEM_STATUSES: tuple[str, ...] = (NOT_RUN, *RESULT_STATUSES)

IMPORTED_NAME = "Imported results"
#: Names in ``data_backfills``: the import of older results, and the nightly comparison.
BACKFILL, PARITY = "test_plan_runs", "test_plan_run_parity"
NAME_MAX, BUILD_MAX = 200, 200
NOTES_MAX, STEP_NOTE_MAX = 20_000, 5_000
REASON_MIN, REASON_MAX = 3, 500
#: Steps one result can carry.
STEPS_MAX = 500
PAGE_SIZE_MAX = 200
#: A run item answers at most this many results, newest first.
RESULTS_LIMIT = 100
#: The most cases one run holds.
MAX_ITEMS = 20_000

#: What one assignment covers: chosen cases, one suite of the run, or all of it.
BY_CASES, BY_SUITE, BY_RUN = "cases", "suite", "run"
ASSIGN_SCOPES: tuple[str, ...] = (BY_CASES, BY_SUITE, BY_RUN)
#: The most cases chosen by hand in one assignment.
ASSIGN_MAX = 1_000
#: The run's case filter: mine, or nobody's; anything else is a user id.
MINE, NOBODY = "me", "none"
#: The most failed and blocked cases, and the most suites, a report lists. It gives the full number of each.
REPORT_CASES, REPORT_SUITES = 200, 200
#: The most points of a report's burndown.
BURNDOWN_POINTS = 60

OFF = "Test plan runs are off for this project."
NOT_FOUND = "Run not found"
ITEM_NOT_FOUND = "This test case is not in the run."
PLAN_EMPTY = "This plan has no test cases, so there is nothing to run."
TOO_MANY = "This plan has {count} test cases: a run holds at most 20,000."
RELEASE_NOT_FOUND = "That release is not in this project."
RUN_CLOSED = "\"{name}\" is closed, so its results cannot change. Start a new run, or ask a QA lead to reopen this one."
#: The reason in the audit trail when a result reopens a run while the feature is off.
OPENED_BY_A_RESULT = "A result was recorded while test plan runs were off"
ALREADY_CLOSED = "\"{name}\" is already closed."
NOT_CLOSED = "\"{name}\" is open."
CLOSED_NO_EDIT = "\"{name}\" is closed. Reopen it to change it."
HAS_RESULTS = "\"{name}\" has results, so it cannot be deleted. Close it instead."
PLAN_HAS_RESULTS = "\"{name}\" has recorded results, so it cannot be deleted."
ARCHIVE_INSTEAD = " Archive it instead."
STATUS_INVALID = "status must be one of: " + ", ".join(ITEM_STATUSES)
STEP_UNKNOWN = "Step {number} is not a step of version {version}."
STEP_TWICE = "Step {number} is listed twice."
STEPS_NOT_RECORDED = "The steps of version {version} were not saved, so only the whole test case can take a result."
RESULT_NEEDED = "Choose a result, or record at least one step."
CLOSED_NO_ASSIGN = "\"{name}\" is closed, so nobody can be assigned to it."
CHOOSE_CASES = "Choose at least one test case."
CASES_NOT_IN_RUN = "Some of these test cases are not in the run. Load the run again."
SUITE_NOT_IN_RUN = "The run has no test cases in that suite."
NOT_ASSIGNABLE = "Choose an active member of this project who may record results (a tester or above)."
ASSIGNED_TO_ANOTHER = (
    "This test case is assigned to {name}. Only {name}, a QA engineer or a QA lead can record its result."
)
ASSIGNED_FILTER_INVALID = "assigned_to must be \"me\", \"none\" or a user id."
FAILED_STEP_NEEDS_NOTE = "A step failed. Record the result as failed, or say in the notes why it is not."


def status_from_steps(statuses: Iterable[str]) -> Optional[str]:
    """The result that follows from the steps: failed, then blocked, then passed; None without a step."""
    found = set(statuses)
    for status in (FAILED, BLOCKED, PASSED, SKIPPED):
        if status in found:
            return status
    return None
