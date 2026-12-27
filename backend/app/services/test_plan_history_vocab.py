"""Test plan history: its words and limits (TM-3 V1 and V4). Pure: no session, no I/O."""
from __future__ import annotations

#: What a version did. ``baseline`` is the first row of a plan that existed
#: before plan history did: the plan as it stood, written by the backfill task
#: or just before the plan's next change.
CREATED, UPDATED, ITEMS_ADDED, ITEMS_REMOVED, REPINNED, RESTORED, BASELINE = (
    "created", "updated", "items_added", "items_removed", "repinned", "restored", "baseline",
)
CHANGE_TYPES: tuple[str, ...] = (CREATED, UPDATED, ITEMS_ADDED, ITEMS_REMOVED, REPINNED, RESTORED, BASELINE)

#: The kind of writer, as on a case version, plus ``system`` for a baseline.
SOURCES: tuple[str, ...] = ("person", "ai", "api", "system")

#: The plan fields a version holds. A change to any of them, or to the item
#: list, is a new version. The counters and the execution results are not here:
#: recording a result changes what happened, not what the plan is.
VERSIONED_FIELDS: tuple[str, ...] = (
    "name", "description", "objective", "status",
    "planned_start_date", "planned_end_date", "actual_start_date", "actual_end_date",
    "assigned_to_id", "tags",
)
#: The plan status that raises ``test_plan.completed`` (one of ``TestPlanUpdate.PLAN_STATUSES``).
STATUS_COMPLETED = "completed"
#: The fields a restore brings back. Status and the actual dates say how far
#: the plan has got, so a restore leaves them as they are (a case restore
#: leaves the case's status alone for the same reason).
RESTORABLE_FIELDS: tuple[str, ...] = (
    "name", "description", "objective", "planned_start_date", "planned_end_date", "assigned_to_id", "tags",
)
#: What an item is, per case, in a version's item list.
ITEM_KEYS: tuple[str, ...] = ("test_case_id", "pinned_case_version", "order_index", "priority_override")

#: The history route answers at most this many versions, newest first.
HISTORY_LIMIT = 100
#: One version's ``item_changes`` names at most this many cases per kind (added,
#: removed, repinned); the count is always exact.
ITEM_CHANGE_LIST_MAX = 200
#: Cases one bulk add takes. Linking a suite sends one request, so the plan
#: gets one version, not one per case.
BULK_ADD_MAX = 500
#: Plans one backfill batch reads and writes in a single transaction.
BACKFILL_BATCH = 500

BASELINE_SUMMARY = "The plan as it stood when its history began"
STALE_PLAN = "Test plan changed; refresh before saving edits"
VERSION_NOT_FOUND = "Version not found"
