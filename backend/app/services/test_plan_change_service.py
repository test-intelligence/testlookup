"""Changes to a plan's items in bulk, and restoring a plan version (TM-3 V1, V4).

Each function locks the plan (``lock_plan_for_change``), makes its change,
writes the audit rows and ends with ``record_plan_version``: one request is
one plan version, however many items it touches. Stages only; the route
commits.
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import ManagedTestCase, TestPlanItem, TestPlanVersion, User
from app.services import test_plan_history_vocab as vocab
from app.services.activity.service import ActorRef, record as record_activity
from app.services.test_management_audit_service import audit_event
from app.services.test_management_service import (
    lock_plan_for_change,
    next_plan_order_index,
    pinned_version_of,
    recompute_plan_counts,
    require_assignable,
)
from app.services.test_plan_history_service import record_plan_version, refuse_stale
from app.services.test_plan_run_service import keep_results_of, show_the_current_run


def _unique(ids: list[uuid.UUID]) -> list[uuid.UUID]:
    seen: set[uuid.UUID] = set()
    out: list[uuid.UUID] = []
    for value in ids:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


async def add_test_plan_items(
    db: AsyncSession, plan_id: uuid.UUID, test_case_ids: list[uuid.UUID], actor: User,
) -> dict[str, Any]:
    """Add several cases to a plan as ONE plan version, each pinned to its current version.

    A case already in the plan is left as it is and counted; an id that is not
    a case of the plan's project is counted as not found, never named.
    """
    plan = await lock_plan_for_change(db, plan_id)
    wanted = _unique(list(test_case_ids))[: vocab.BULK_ADD_MAX]
    versions: dict[uuid.UUID, Any] = {
        case_id: version
        for case_id, version in (
            await db.execute(
                select(ManagedTestCase.id, ManagedTestCase.version).where(
                    ManagedTestCase.id.in_(wanted), ManagedTestCase.project_id == plan.project_id,
                )
            )
        ).all()
    } if wanted else {}
    in_plan = set((
        await db.execute(select(TestPlanItem.test_case_id).where(TestPlanItem.plan_id == plan_id))
    ).scalars().all())
    place = await next_plan_order_index(db, plan_id)
    added: list[TestPlanItem] = []
    already = not_found = 0
    for case_id in wanted:
        if case_id not in versions:
            not_found += 1
            continue
        if case_id in in_plan:
            already += 1
            continue
        item = TestPlanItem(
            plan_id=plan_id, test_case_id=case_id, order_index=place + len(added),
            pinned_case_version=pinned_version_of(versions[case_id]),
        )
        db.add(item)
        added.append(item)
    if added:
        await db.flush()
        await recompute_plan_counts(db, plan)
        for item in added:
            await audit_event(
                db, "test_plan_item", item.id, plan.project_id, "added", actor,
                new_values={
                    "plan_id": str(plan.id),
                    "test_case_id": str(item.test_case_id),
                    "pinned_case_version": item.pinned_case_version,
                },
            )
        await record_plan_version(db, plan, actor, vocab.ITEMS_ADDED)
        await show_the_current_run(db, plan, actor)
    return {
        "added": len(added), "already_in_plan": already, "not_found": not_found,
        "plan_version": plan.version,
    }


async def pin_plan_items_to_latest(
    db: AsyncSession, plan_id: uuid.UUID, item_ids: Optional[list[uuid.UUID]], actor: User,
) -> dict[str, Any]:
    """Pin items to their case's current version: the named items, or every item when none is named.

    An item that is already at the current version is left alone; an item
    whose case no longer exists is left alone too. One plan version for the
    whole request, and one audit row per item that moved.
    """
    plan = await lock_plan_for_change(db, plan_id)
    statement = (
        select(TestPlanItem, ManagedTestCase.version)
        .join(ManagedTestCase, ManagedTestCase.id == TestPlanItem.test_case_id)
        .where(TestPlanItem.plan_id == plan_id)
    )
    if item_ids is not None:
        named = _unique(list(item_ids))
        statement = statement.where(TestPlanItem.id.in_(named))
    rows = (await db.execute(statement)).all()
    if item_ids is not None and len(rows) != len(_unique(list(item_ids))):
        raise HTTPException(status_code=404, detail="Item not found")
    updated = current = 0
    for item, case_version in rows:
        latest = pinned_version_of(case_version)
        if latest is None or item.pinned_case_version == latest:
            current += 1
            continue
        before = item.pinned_case_version
        item.pinned_case_version = latest
        updated += 1
        await audit_event(
            db, "test_plan_item", item.id, plan.project_id, "repinned", actor,
            old_values={"pinned_case_version": before},
            new_values={
                "plan_id": str(plan.id),
                "test_case_id": str(item.test_case_id),
                "pinned_case_version": latest,
            },
        )
    if updated:
        await record_plan_version(db, plan, actor, vocab.REPINNED)
    return {"updated": updated, "already_current": current, "plan_version": plan.version}


async def restore_plan_version(
    db: AsyncSession,
    plan_id: uuid.UUID,
    number: int,
    expected_version: int,
    change_summary: Optional[str],
    actor: User,
) -> dict[str, Any]:
    """Bring a plan back to an older version, as a NEW version.

    Restores the plan's own fields (not its status or actual dates, which say
    how far the plan has got) and its item list: which cases, each one's
    pinned version, place and priority. An item the old version did not have
    is removed with its recorded result (a run keeps the results recorded in
    it, and an item put back shows its current run's again); a case the old version had and the
    project no longer has is skipped and counted. An owner who can no longer
    be assigned the plan (left the project, or was deactivated) is not put
    back: the plan keeps the owner it has, and the answer says so. Nothing
    differs: nothing is written.
    """
    plan = await lock_plan_for_change(db, plan_id)
    refuse_stale(plan, expected_version)
    snapshot = (
        await db.execute(
            select(TestPlanVersion).where(TestPlanVersion.plan_id == plan_id, TestPlanVersion.version == number)
        )
    ).scalar_one_or_none()
    if snapshot is None:
        raise HTTPException(status_code=404, detail=vocab.VERSION_NOT_FOUND)

    owner_kept = False
    for field in vocab.RESTORABLE_FIELDS:
        value = getattr(snapshot, field, None)
        if field == "name" and not value:
            continue
        if field == "tags":
            value = list(value or []) or None
        if field == "assigned_to_id" and value is not None and value != plan.assigned_to_id:
            # The rule of create and edit: a plan is owned only by someone who
            # can be assigned it today. The owner of an old version may have
            # left the project since.
            try:
                await require_assignable(db, plan.project_id, value)
            except HTTPException:
                owner_kept = True
                continue
        setattr(plan, field, value)

    wanted: dict[uuid.UUID, dict[str, Any]] = {}
    for entry in snapshot.items or []:
        if not isinstance(entry, dict):
            continue
        try:
            wanted[uuid.UUID(str(entry.get("test_case_id")))] = entry
        except (TypeError, ValueError):
            continue
    existing = {
        item.test_case_id: item
        for item in (
            await db.execute(select(TestPlanItem).where(TestPlanItem.plan_id == plan_id))
        ).scalars().all()
    }
    still_cases = set((
        await db.execute(
            select(ManagedTestCase.id).where(
                ManagedTestCase.id.in_(list(wanted)), ManagedTestCase.project_id == plan.project_id,
            )
        )
    ).scalars().all()) if wanted else set()

    removed = [gone for case_id, gone in existing.items() if case_id not in wanted]
    await keep_results_of(db, plan, removed)
    for gone in removed:
        await db.delete(gone)
    added: list[TestPlanItem] = []
    skipped = 0
    for case_id, entry in wanted.items():
        pinned = entry.get("pinned_case_version")
        pinned = pinned if isinstance(pinned, int) and not isinstance(pinned, bool) else None
        place = entry.get("order_index")
        place = place if isinstance(place, int) and not isinstance(place, bool) else 0
        item = existing.get(case_id)
        if item is None:
            if case_id not in still_cases:
                skipped += 1
                continue
            item = TestPlanItem(plan_id=plan_id, test_case_id=case_id)
            db.add(item)
            added.append(item)
        item.pinned_case_version = pinned
        item.order_index = place
        item.priority_override = entry.get("priority_override")
    await db.flush()
    await recompute_plan_counts(db, plan)

    summary = (change_summary or "").strip() or f"Restored from v{number}"
    from_number = plan.version
    row = await record_plan_version(db, plan, actor, vocab.RESTORED, summary=summary)
    result = {
        "plan": plan, "from_version": number, "restored": row is not None,
        "items_added": len(added), "items_removed": len(removed), "items_skipped": skipped,
        "owner_kept": owner_kept,
    }
    if row is None:
        return result
    if added:
        await show_the_current_run(db, plan, actor)
    for item in removed:
        await audit_event(
            db, "test_plan_item", item.id, plan.project_id, "removed", actor,
            old_values={"plan_id": str(plan.id), "test_case_id": str(item.test_case_id)},
            details=f"Plan restored from v{number}",
        )
    for item in added:
        await audit_event(
            db, "test_plan_item", item.id, plan.project_id, "added", actor,
            new_values={
                "plan_id": str(plan.id),
                "test_case_id": str(item.test_case_id),
                "pinned_case_version": item.pinned_case_version,
            },
            details=f"Plan restored from v{number}",
        )
    await audit_event(
        db, "test_plan", plan.id, plan.project_id, "restored", actor,
        old_values={"version": from_number},
        new_values={"from_version": number, "version": plan.version},
        details=summary,
    )
    await record_activity(
        db,
        project_id=plan.project_id,
        event_type="test_plan.restored",
        actor=ActorRef.from_user(actor),
        entity_id=plan.id,
        entity_label=plan.name,
        context={"from_version": number, "to_version": plan.version},
        changed_fields=sorted(row.changed_fields or []),
    )
    return result

