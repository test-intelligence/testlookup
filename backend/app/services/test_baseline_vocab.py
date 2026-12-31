"""Test baselines: their flag, words, limits and digest (TM-3 V3). Pure: no session, no I/O."""
from __future__ import annotations

import hashlib
from typing import Any, Iterable

FLAG = "test_baselines"


def content_digest(pairs: Iterable[tuple[Any, int]]) -> str:
    """SHA-256 (hex) over the ``case id:version`` lines, sorted: the same set gives the same digest.

    Here, and not in the service, so that a project import can compute it: the import may load nothing that
    sends (``tests/test_project_import_side_effect_free.py``)."""
    lines = sorted(f"{case_id}:{version}" for case_id, version in pairs)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()

#: What a baseline is taken from: the case list's filters, one suite, or a plan.
FILTER, SUITE, PLAN = "filter", "suite", "plan"
SOURCE_KINDS: tuple[str, ...] = (FILTER, SUITE, PLAN)

#: What became of a frozen case since: the live case is still at the frozen
#: version, has a newer one, is deprecated or archived, or is gone.
UNCHANGED, CHANGED, RETIRED, MISSING = "unchanged", "changed", "retired", "missing"
ITEM_STATES: tuple[str, ...] = (UNCHANGED, CHANGED, RETIRED, MISSING)

#: What happened to a case from one baseline to another.
ADDED, REMOVED = "added", "removed"
COMPARE_CHANGES: tuple[str, ...] = (ADDED, REMOVED, CHANGED, UNCHANGED)

#: The most cases one baseline holds.
MAX_ITEMS = 20_000
NAME_MAX = 200
REASON_MIN, REASON_MAX = 3, 500
PAGE_SIZE_MAX = 200

#: A case from before versions were saved gets its first saved version when it is frozen.
FIRST_VERSION_TYPE = "baseline"
FIRST_VERSION_SUMMARY = "The case as it stood when a baseline first froze it"

OFF = "Baselines are off for this project."
NEEDS_PROJECT = "Choose a project: baselines are per project."
NOT_FOUND = "Baseline not found"
NO_CASES = "No test case matches, so there is nothing to freeze."
PLAN_EMPTY = "This plan has no test cases, so there is nothing to freeze."
TOO_MANY = "{count} test cases match: a baseline holds at most 20,000. Narrow the selection."
NAME_TAKEN = "This project already has a baseline named \"{name}\"."
RELEASE_NOT_FOUND = "That release is not in this project."
PLAN_NOT_FOUND = "That test plan is not in this project."
SUPERSEDED_NOT_FOUND = "The baseline to replace is not in this project."
ALREADY_SUPERSEDED = "\"{name}\" has already been replaced by \"{newer}\"."
COMPARE_OTHER_PROJECT = "Both baselines must be in the same project."
COMPARE_SAME = "Choose two different baselines."
STATE_INVALID = "state must be one of: " + ", ".join(ITEM_STATES)
CHANGE_INVALID = "change must be one of: " + ", ".join(COMPARE_CHANGES)
