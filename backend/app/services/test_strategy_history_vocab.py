"""Test strategy history: its words and limits (TM-3 V2). Pure: no session, no I/O."""
from __future__ import annotations

#: What a version did. ``approved`` is an approval: the row's author is the
#: person who approved. ``baseline`` is the first row of a strategy that
#: existed before strategy history did.
CREATED, UPDATED, STATUS_CHANGED, APPROVED, RESTORED, BASELINE = (
    "created", "updated", "status_changed", "approved", "restored", "baseline",
)
CHANGE_TYPES: tuple[str, ...] = (CREATED, UPDATED, STATUS_CHANGED, APPROVED, RESTORED, BASELINE)

#: The kind of writer, as on a case version, plus ``system`` for a baseline.
SOURCES: tuple[str, ...] = ("person", "ai", "api", "system")

STATUS_APPROVED = "approved"

#: The document itself: what an approval is of. A change to any of these after
#: an approval means the current text is not the approved one.
CONTENT_FIELDS: tuple[str, ...] = (
    "name", "objective", "scope", "out_of_scope", "test_approach", "risk_assessment", "test_types",
    "entry_criteria", "exit_criteria", "environments", "automation_approach", "defect_management",
)
#: Everything a version holds. The label is a display name and the status says
#: how far the strategy has got; a change to either is a version too.
VERSIONED_FIELDS: tuple[str, ...] = ("version_label", "status", *CONTENT_FIELDS)
#: The fields a restore brings back: the document. The status and the label
#: stay as they are (a case and a plan restore leave the status alone too).
RESTORABLE_FIELDS: tuple[str, ...] = CONTENT_FIELDS
#: Stored as JSON lists; none and an empty list are the same thing.
LIST_FIELDS: frozenset[str] = frozenset({
    "risk_assessment", "test_types", "entry_criteria", "exit_criteria", "environments",
})

#: The history route answers at most this many versions, newest first.
HISTORY_LIMIT = 100
#: Strategies one backfill batch reads and writes in a single transaction.
BACKFILL_BATCH = 500

BASELINE_SUMMARY = "The strategy as it stood when its history began"
STALE_STRATEGY = "Test strategy changed; refresh before saving edits"
VERSION_NOT_FOUND = "Version not found"
