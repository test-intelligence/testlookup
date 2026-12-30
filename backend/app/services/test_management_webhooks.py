"""Outbound webhooks for test management (TM-4 A7).

| Event | Raised by |
|---|---|
| ``test_case.approved`` | an approval, from the case, the bulk bar or a review queue |
| ``test_case.status_changed`` | every status change, an approval included |
| ``test_case.imported`` | an import that created or updated at least one case |
| ``test_case.import_undone`` | an undo of an import that retired or restored at least one case |
| ``test_plan.completed`` | a plan whose status becomes Completed |
| ``test_plan_run.closed`` | a test plan run whose results became final |
| ``baseline.created`` | a new baseline |

Each is raised where the change itself is made, not in a route, so a bulk
action and a background job report the same as a person's click.

What a payload says
-------------------
Ids, the title or name, the state, counts, a link and the time: the rule
``defect.promoted`` set. No reasons, notes, steps or file names, and no
people: those are free text or personal data, and a receiver that may see
them can read them through the API with its own access.

Staged in the caller's transaction (:mod:`app.services.webhook_outbox`).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.services.webhook_outbox import stage_event


def _iso(value: Optional[datetime]) -> str:
    value = value or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _word(value: Any) -> Optional[str]:
    word = getattr(value, "value", value)
    return None if word is None else str(word)


def _link(query: str) -> str:
    return f"{str(settings.public_base_url).rstrip('/')}/test-management?{query}"


def case_payload(case: Any, *, previous_status: Any, action: str, changed_at: datetime) -> dict[str, Any]:
    """``data`` of ``test_case.status_changed``. ``test_case.approved`` sends it with ``approved_at`` as well."""
    return {
        "case_id": str(case.id),
        "project_id": str(case.project_id),
        "title": case.title,
        "version": case.version,
        "status": _word(case.status),
        "previous_status": _word(previous_status),
        "action": action,
        "deep_link": _link(f"case={case.id}"),
        "changed_at": _iso(changed_at),
    }


def plan_payload(plan: Any, *, completed_at: datetime) -> dict[str, Any]:
    return {
        "plan_id": str(plan.id),
        "project_id": str(plan.project_id),
        "name": plan.name,
        "version": plan.version,
        "status": _word(plan.status),
        "deep_link": _link("tab=plans"),
        "completed_at": _iso(completed_at),
    }


def plan_run_payload(plan: Any, run: Any, counts: Mapping[str, int]) -> dict[str, Any]:
    return {
        "plan_run_id": str(run.id),
        "project_id": str(run.project_id),
        "plan_id": str(plan.id),
        "plan_name": plan.name,
        "name": run.name,
        "number": run.number,
        "release_id": str(run.release_id) if run.release_id else None,
        "environment": run.environment_name,
        "counts": {key: int(value) for key, value in counts.items()},
        "deep_link": _link(f"tab=plans&planRun={run.id}"),
        "closed_at": _iso(run.closed_at),
    }


def baseline_payload(baseline: Any, *, created_at: datetime) -> dict[str, Any]:
    return {
        "baseline_id": str(baseline.id),
        "project_id": str(baseline.project_id),
        "name": baseline.name,
        "source": baseline.source_kind,
        "item_count": baseline.item_count,
        "content_digest": baseline.content_digest,
        "release_id": str(baseline.release_id) if baseline.release_id else None,
        "supersedes_id": str(baseline.supersedes_id) if baseline.supersedes_id else None,
        "deep_link": _link(f"tab=baselines&baseline={baseline.id}"),
        "created_at": _iso(created_at),
    }


def import_payload(
    project_id: uuid.UUID, import_id: uuid.UUID, counts: Mapping[str, int], *, imported_at: datetime,
) -> dict[str, Any]:
    return {
        "import_id": str(import_id),
        "project_id": str(project_id),
        "created": int(counts.get("created", 0)),
        "updated": int(counts.get("updated", 0)),
        "duplicate": int(counts.get("duplicate", 0)),
        "invalid": int(counts.get("invalid", 0)),
        "deep_link": _link("tab=cases"),
        "imported_at": _iso(imported_at),
    }


def undo_payload(
    project_id: uuid.UUID, import_id: uuid.UUID, counts: Mapping[str, int], *, undone_at: datetime,
) -> dict[str, Any]:
    """``import_id`` is the import that was undone, the one ``test_case.imported`` named."""
    return {
        "import_id": str(import_id),
        "project_id": str(project_id),
        "deprecated": int(counts.get("deprecated", 0)),
        "restored": int(counts.get("restored", 0)),
        "skipped": int(counts.get("skipped", 0)),
        "deep_link": _link("tab=cases"),
        "undone_at": _iso(undone_at),
    }


# ── staging ──────────────────────────────────────────────────────────────────


async def case_status_changed(
    db: AsyncSession, case: Any, *, previous_status: Any, action: str, changed_at: datetime,
) -> None:
    """Called by the single writer of a case's status, after it raised the version."""
    if settings.AI_OFFLINE_MODE:
        return
    payload = case_payload(case, previous_status=previous_status, action=action, changed_at=changed_at)
    # One version is one change, so the version names the occurrence.
    scope = f"test-case:{case.id}:v{case.version}"
    if payload["status"] != payload["previous_status"]:
        await stage_event(
            "test_case.status_changed", db, project_id=case.project_id, payload=payload, scope=scope,
        )
    if action == "approve":
        await stage_event(
            "test_case.approved", db, project_id=case.project_id,
            payload={**payload, "approved_at": payload["changed_at"]}, scope=scope,
        )


async def cases_imported(db: AsyncSession, project_id: uuid.UUID, counts: Mapping[str, int], *,
                         import_id: uuid.UUID) -> None:
    """``import_id`` is the import's own id, the one its page and its report have."""
    if settings.AI_OFFLINE_MODE:
        return
    await stage_event(
        "test_case.imported", db, project_id=project_id, scope=f"test-case-import:{import_id}",
        payload=import_payload(project_id, import_id, counts, imported_at=datetime.now(timezone.utc)),
    )


async def import_undone(db: AsyncSession, project_id: uuid.UUID, counts: Mapping[str, int], *,
                        import_id: uuid.UUID, undo_id: uuid.UUID) -> None:
    """An undo that was cancelled and started again is a new occurrence, with the counts of both."""
    if settings.AI_OFFLINE_MODE:
        return
    await stage_event(
        "test_case.import_undone", db, project_id=project_id, scope=f"test-case-import-undo:{undo_id}",
        payload=undo_payload(project_id, import_id, counts, undone_at=datetime.now(timezone.utc)),
    )


async def plan_completed(db: AsyncSession, plan: Any) -> None:
    if settings.AI_OFFLINE_MODE:
        return
    await stage_event(
        "test_plan.completed", db, project_id=plan.project_id, scope=f"test-plan:{plan.id}:v{plan.version}",
        payload=plan_payload(plan, completed_at=datetime.now(timezone.utc)),
    )


async def plan_run_closed(db: AsyncSession, plan: Any, run: Any, counts: Mapping[str, int]) -> None:
    """A run closed again after it was reopened is a new occurrence: its results may differ."""
    if settings.AI_OFFLINE_MODE:
        return
    await stage_event(
        "test_plan_run.closed", db, project_id=run.project_id,
        payload=plan_run_payload(plan, run, counts), scope=f"test-plan-run:{run.id}:{_iso(run.closed_at)}",
    )


async def baseline_created(db: AsyncSession, baseline: Any) -> None:
    if settings.AI_OFFLINE_MODE:
        return
    await stage_event(
        "baseline.created", db, project_id=baseline.project_id, scope=f"test-baseline:{baseline.id}",
        payload=baseline_payload(baseline, created_at=datetime.now(timezone.utc)),
    )
