"""Test plan history: write a version on every change, read it back, restore one (TM-3 V1, V4).

A plan's definition is its fields and its item list: which cases, in which
order, each at which pinned version. Every write path that changes one of
those calls :func:`record_plan_version` after its change, inside the request's
transaction. The function compares the plan with its newest version and writes
a row only when something differs, so a caller cannot write an empty version
and does not have to work out what changed.

A plan that existed before plan history has no rows. :func:`ensure_plan_baseline`
writes its first one from the plan as it stands, and every write path calls it
BEFORE its change (through ``test_management_service.lock_plan_for_change``),
so the history never starts with the change itself. The backfill task writes
the same row for every plan up front.

Stages only: the caller commits.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import ManagedTestCase, TestPlan, TestPlanItem, TestPlanVersion, User
from app.services import test_plan_history_vocab as vocab


# ── the plan as data ─────────────────────────────────────────────────────────


def _plain(value: Any) -> Any:
    """A field's value in the form two versions are compared in."""
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def _instant(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _same(field: str, left: Any, right: Any) -> bool:
    if field == "tags":
        return list(left or []) == list(right or [])
    if isinstance(left, datetime) and isinstance(right, datetime):
        # Compared as instants, whatever offset each carries. A value with no offset is read as UTC,
        # the zone the column answers in: in Python a naive and an aware datetime are never equal
        # (``==`` answers False, it does not raise), so without this an unchanged date read as a change.
        return _instant(left) == _instant(right)
    return bool(_plain(left) == _plain(right))


def plan_fields(plan: Any) -> dict[str, Any]:
    return {field: getattr(plan, field, None) for field in vocab.VERSIONED_FIELDS}


async def plan_items(db: AsyncSession, plan_id: uuid.UUID) -> list[dict[str, Any]]:
    """The plan's item list as a version stores it, in plan order."""
    rows = (
        await db.execute(
            select(
                TestPlanItem.test_case_id,
                TestPlanItem.pinned_case_version,
                TestPlanItem.order_index,
                TestPlanItem.priority_override,
            )
            .where(TestPlanItem.plan_id == plan_id)
            .order_by(TestPlanItem.order_index, TestPlanItem.created_at, TestPlanItem.id)
        )
    ).all()
    return [
        {
            "test_case_id": str(case_id),
            "pinned_case_version": pinned if isinstance(pinned, int) and not isinstance(pinned, bool) else None,
            "order_index": int(order_index or 0),
            "priority_override": priority_override,
        }
        for case_id, pinned, order_index, priority_override in rows
    ]


def _listed(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return {"count": len(entries), "items": entries[: vocab.ITEM_CHANGE_LIST_MAX]}


def diff_items(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """What changed between two item lists, or None when nothing did.

    ``added`` / ``removed``: ``[{test_case_id, pinned_case_version}]``;
    ``repinned``: ``[{test_case_id, from_version, to_version}]``; ``reordered``: how many cases
    that are in both lists changed their place or their priority override.
    """
    old = {entry["test_case_id"]: entry for entry in before or []}
    new = {entry["test_case_id"]: entry for entry in after or []}
    added = [
        {"test_case_id": case_id, "pinned_case_version": entry.get("pinned_case_version")}
        for case_id, entry in new.items() if case_id not in old
    ]
    removed = [
        {"test_case_id": case_id, "pinned_case_version": entry.get("pinned_case_version")}
        for case_id, entry in old.items() if case_id not in new
    ]
    repinned = [
        {"test_case_id": case_id, "from_version": old[case_id].get("pinned_case_version"),
         "to_version": entry.get("pinned_case_version")}
        for case_id, entry in new.items()
        if case_id in old and old[case_id].get("pinned_case_version") != entry.get("pinned_case_version")
    ]
    reordered = sum(
        1 for case_id, entry in new.items()
        if case_id in old and (
            old[case_id].get("order_index") != entry.get("order_index")
            or old[case_id].get("priority_override") != entry.get("priority_override")
        )
    )
    changes: dict[str, Any] = {}
    if added:
        changes["added"] = _listed(added)
    if removed:
        changes["removed"] = _listed(removed)
    if repinned:
        changes["repinned"] = _listed(repinned)
    if reordered:
        changes["reordered"] = reordered
    return changes or None


# ── writing ──────────────────────────────────────────────────────────────────


async def _newest(db: AsyncSession, plan_id: uuid.UUID) -> Optional[TestPlanVersion]:
    return (
        await db.execute(
            select(TestPlanVersion)
            .where(TestPlanVersion.plan_id == plan_id)
            .order_by(TestPlanVersion.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


def _row(
    plan: Any, number: int, fields: dict[str, Any], items: list[dict[str, Any]], *,
    change_type: str, summary: Optional[str], changed_fields: Optional[list[str]],
    item_changes: Optional[dict[str, Any]], actor_id: Optional[uuid.UUID], source: str,
) -> TestPlanVersion:
    return TestPlanVersion(
        plan_id=plan.id,
        version=number,
        **{**fields, "tags": list(fields.get("tags") or []) or None},
        items=items,
        item_count=len(items),
        change_type=change_type,
        change_summary=(summary or None) and str(summary)[:500],
        changed_fields=changed_fields,
        item_changes=item_changes,
        changed_by_id=actor_id,
        source=source,
    )


def _current_number(plan: Any) -> int:
    number = getattr(plan, "version", None)
    return number if isinstance(number, int) and not isinstance(number, bool) and number >= 1 else 1


async def ensure_plan_baseline(db: AsyncSession, plan: Any) -> bool:
    """Write the plan's first version from the plan as it stands, if it has none.

    Call it with the plan row locked and BEFORE changing the plan. True when a
    row was written. A plan created after plan history never needs it: its
    creation wrote version 1.
    """
    await db.flush()
    if await _newest(db, plan.id) is not None:
        return False
    number = _current_number(plan)
    plan.version = number
    items = await plan_items(db, plan.id)
    db.add(_row(
        plan, number, plan_fields(plan), items,
        change_type=vocab.BASELINE, summary=vocab.BASELINE_SUMMARY,
        changed_fields=None, item_changes=None, actor_id=None, source="system",
    ))
    await db.flush()
    return True


async def record_plan_version(
    db: AsyncSession,
    plan: Any,
    actor: Any,
    change_type: str,
    *,
    summary: Optional[str] = None,
    source: Optional[str] = None,
) -> Optional[TestPlanVersion]:
    """Write the plan's next version if its definition differs from the newest one.

    Returns the new row, or None when nothing differs (an edit that sent the
    stored values, a pin that was already current). Sets ``plan.version``.
    """
    if change_type not in vocab.CHANGE_TYPES:
        raise ValueError(f"unknown plan change type {change_type!r}")
    await db.flush()
    fields = plan_fields(plan)
    items = await plan_items(db, plan.id)
    previous = await _newest(db, plan.id)
    changed_fields: Optional[list[str]] = None
    item_changes: Optional[dict[str, Any]] = None
    if previous is None:
        number = _current_number(plan)
    else:
        changed_fields = [
            field for field in vocab.VERSIONED_FIELDS
            if not _same(field, fields[field], getattr(previous, field, None))
        ]
        item_changes = diff_items(previous.items or [], items)
        if not changed_fields and not item_changes:
            return None
        number = int(previous.version) + 1
    if source is None:
        from app.services.test_case_lifecycle_service import version_source  # noqa: PLC0415

        source = version_source(actor)
    plan.version = number
    row = _row(
        plan, number, fields, items,
        change_type=change_type, summary=summary,
        changed_fields=changed_fields or None, item_changes=item_changes,
        actor_id=getattr(actor, "id", None), source=source,
    )
    db.add(row)
    await db.flush()
    return row


def refuse_stale(plan: Any, expected_version: Optional[int]) -> None:
    """409 when the caller edits a version of the plan that is no longer current."""
    if expected_version is None or expected_version == _current_number(plan):
        return
    raise HTTPException(
        status_code=409,
        detail={
            "current_version": _current_number(plan),
            "expected_version": expected_version,
            "message": vocab.STALE_PLAN,
        },
    )


# ── reading ──────────────────────────────────────────────────────────────────


async def _names(db: AsyncSession, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not user_ids:
        return {}
    rows = (
        await db.execute(select(User.id, User.full_name, User.username).where(User.id.in_(user_ids)))
    ).all()
    return {user_id: (full_name or username or "") for user_id, full_name, username in rows}


async def _case_facts(
    db: AsyncSession, project_id: uuid.UUID, case_ids: set[str],
) -> dict[str, tuple[str, Optional[int]]]:
    """``{case id: (title, current version)}`` for the cases of this project among ``case_ids``."""
    ids: list[uuid.UUID] = []
    for raw in case_ids:
        try:
            ids.append(uuid.UUID(str(raw)))
        except (TypeError, ValueError):
            continue
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(ManagedTestCase.id, ManagedTestCase.title, ManagedTestCase.version)
            .where(ManagedTestCase.id.in_(ids), ManagedTestCase.project_id == project_id)
        )
    ).all()
    return {
        str(case_id): (title, version if isinstance(version, int) and not isinstance(version, bool) else None)
        for case_id, title, version in rows
    }


def _version_fields(row: TestPlanVersion, names: dict[uuid.UUID, str]) -> dict[str, Any]:
    return {
        "id": row.id,
        "plan_id": row.plan_id,
        "version": row.version,
        **{field: getattr(row, field, None) for field in vocab.VERSIONED_FIELDS},
        "tags": list(row.tags or []),
        "assigned_to_name": names.get(row.assigned_to_id) if row.assigned_to_id else None,
        "item_count": int(row.item_count or 0),
        "change_type": row.change_type,
        "change_summary": row.change_summary,
        "changed_fields": list(row.changed_fields or []),
        "changed_by_id": row.changed_by_id,
        "changed_by_name": names.get(row.changed_by_id) if row.changed_by_id else None,
        "source": row.source,
        "created_at": row.created_at,
    }


def _titled_changes(
    changes: Optional[dict[str, Any]], facts: dict[str, tuple[str, Optional[int]]],
) -> Optional[dict[str, Any]]:
    if not isinstance(changes, dict):
        return None
    out: dict[str, Any] = {}
    for kind in ("added", "removed", "repinned"):
        block = changes.get(kind)
        if not isinstance(block, dict):
            continue
        entries = [entry for entry in block.get("items") or [] if isinstance(entry, dict)]
        out[kind] = {
            "count": int(block.get("count") or len(entries)),
            "items": [
                {**entry, "test_case_title": facts.get(str(entry.get("test_case_id")), (None, None))[0]}
                for entry in entries
            ],
        }
    if changes.get("reordered"):
        out["reordered"] = int(changes["reordered"])
    return out or None


async def plan_history(db: AsyncSession, plan: TestPlan, *, limit: int = vocab.HISTORY_LIMIT) -> list[dict[str, Any]]:
    """The plan's newest versions, newest first, at most ``HISTORY_LIMIT``; three statements at most."""
    rows = list((
        await db.execute(
            select(TestPlanVersion)
            .where(TestPlanVersion.plan_id == plan.id)
            .order_by(TestPlanVersion.version.desc())
            .limit(max(1, min(int(limit), vocab.HISTORY_LIMIT)))
        )
    ).scalars().all())
    if not rows:
        return []
    user_ids = {uid for row in rows for uid in (row.changed_by_id, row.assigned_to_id) if uid is not None}
    names = await _names(db, user_ids)
    case_ids = {
        str(entry.get("test_case_id"))
        for row in rows if isinstance(row.item_changes, dict)
        for kind in ("added", "removed", "repinned")
        for entry in ((row.item_changes.get(kind) or {}).get("items") or [])
        if isinstance(entry, dict)
    }
    facts = await _case_facts(db, plan.project_id, case_ids)
    return [
        {**_version_fields(row, names), "item_changes": _titled_changes(row.item_changes, facts)}
        for row in rows
    ]


async def _version_row(db: AsyncSession, plan_id: uuid.UUID, number: int) -> TestPlanVersion:
    row = (
        await db.execute(
            select(TestPlanVersion).where(TestPlanVersion.plan_id == plan_id, TestPlanVersion.version == number)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=vocab.VERSION_NOT_FOUND)
    return row


async def plan_version_detail(db: AsyncSession, plan: TestPlan, number: int) -> dict[str, Any]:
    """One version with its whole item list, each item with its case's title and current version."""
    row = await _version_row(db, plan.id, number)
    names = await _names(db, {uid for uid in (row.changed_by_id, row.assigned_to_id) if uid is not None})
    entries = [entry for entry in (row.items or []) if isinstance(entry, dict)]
    case_ids = {str(entry.get("test_case_id")) for entry in entries}
    if isinstance(row.item_changes, dict):
        case_ids |= {
            str(entry.get("test_case_id"))
            for kind in ("added", "removed", "repinned")
            for entry in ((row.item_changes.get(kind) or {}).get("items") or [])
            if isinstance(entry, dict)
        }
    facts = await _case_facts(db, plan.project_id, case_ids)
    return {
        **_version_fields(row, names),
        "item_changes": _titled_changes(row.item_changes, facts),
        "items": [
            {
                "test_case_id": entry.get("test_case_id"),
                "test_case_title": facts.get(str(entry.get("test_case_id")), (None, None))[0],
                "pinned_case_version": entry.get("pinned_case_version"),
                "case_version": facts.get(str(entry.get("test_case_id")), (None, None))[1],
                "order_index": int(entry.get("order_index") or 0),
                "priority_override": entry.get("priority_override"),
            }
            for entry in entries
        ],
    }


# ── the backfill (TM-9 B2) ───────────────────────────────────────────────────


async def plans_without_history(db: AsyncSession) -> dict[str, int]:
    """How many plans there are and how many have no version row yet. Reads only."""
    total = int(await db.scalar(select(func.count()).select_from(TestPlan)) or 0)
    with_history = int(
        await db.scalar(select(func.count(func.distinct(TestPlanVersion.plan_id)))) or 0
    )
    return {"plans": total, "without_history": max(total - with_history, 0)}


async def backfill_plan_baselines(db: AsyncSession, *, batch_size: int = vocab.BACKFILL_BATCH) -> int:
    """Write the baseline of up to ``batch_size`` plans that have no version. Returns how many.

    The plans it reads are locked, and a plan a request is changing right now
    is skipped (that request writes the baseline itself), so the task and the
    application never write the same first row. Safe to run again: a plan with
    a version is never selected. Stages only; the caller commits each batch.
    """
    has_version = (
        select(TestPlanVersion.id).where(TestPlanVersion.plan_id == TestPlan.id).exists()
    )
    plans = list((
        await db.execute(
            select(TestPlan)
            .where(~has_version)
            .order_by(TestPlan.created_at, TestPlan.id)
            .limit(max(int(batch_size), 1))
            .with_for_update(skip_locked=True, of=TestPlan)
        )
    ).scalars().all())
    written = 0
    for plan in plans:
        if await ensure_plan_baseline(db, plan):
            written += 1
    return written
