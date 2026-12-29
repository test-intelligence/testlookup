"""What an upgrade left to bring into the newer tables, and whether old and new agree (TM-9 M3, M4). Reads only.

Four kinds of data moved after 0.1.1: the results of test plans went into
runs, plans and strategies got a history, and requirement keys got records of
their own. Each has a backfill that an administrator starts and a comparison
that runs every night. :func:`overview` is what the settings page shows;
:func:`compare` is one comparison. Its ``drift`` is what keeps a later release
from dropping the old columns.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Sequence

from sqlalchemy import String, case, cast, func, or_, select, text
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import (
    DataBackfill,
    ManagedTestCase,
    Requirement,
    TestCaseRequirementLink,
    TestPlan,
    TestPlanItem,
    TestPlanVersion,
    TestStrategy,
    TestStrategyVersion,
)
from app.services import data_backfill_service as backfills
from app.services import data_upgrade_vocab as vocab
from app.services import requirement_service, test_plan_history_service, test_strategy_history_service
from app.services import test_plan_run_import_service as run_imports
from app.services.test_plan_history_vocab import VERSIONED_FIELDS as PLAN_FIELDS
from app.services.test_strategy_history_vocab import LIST_FIELDS as STRATEGY_LISTS
from app.services.test_strategy_history_vocab import VERSIONED_FIELDS as STRATEGY_FIELDS


async def waiting(db: AsyncSession, name: str) -> dict[str, int]:
    """How many records there are, and how many the backfill has not reached."""
    if name == vocab.PLAN_RUNS:
        total = int(await db.scalar(select(func.count()).select_from(TestPlan)) or 0)
        return {"total": total, "waiting": (await run_imports.pending_import(db))["plans_to_import"]}
    if name == vocab.PLAN_HISTORY:
        plans = await test_plan_history_service.plans_without_history(db)
        return {"total": plans["plans"], "waiting": plans["without_history"]}
    if name == vocab.STRATEGY_HISTORY:
        strategies = await test_strategy_history_service.strategies_without_history(db)
        return {"total": strategies["strategies"], "waiting": strategies["without_history"]}
    if name == vocab.REQUIREMENTS:
        links = await requirement_service.links_without_record(db)
        return {"total": links["links"], "waiting": links["without_record"]}
    raise ValueError(f"unknown upgrade data {name!r}")


# ── the comparisons ──────────────────────────────────────────────────────────


def _list(column: Any) -> Any:
    """A JSON list to compare: none, ``null`` and an empty list are the same thing."""
    nothing = text("'null'::jsonb")
    return func.coalesce(func.nullif(cast(column, JSONB), nothing), text("'[]'::jsonb"))


def _plan_items(plan_id: Any) -> Any:
    """A plan's test cases with their pinned versions, as one text."""
    one = func.concat(TestPlanItem.test_case_id, ":", TestPlanItem.pinned_case_version)
    return (
        select(func.coalesce(func.string_agg(one, aggregate_order_by(text("','"), one)), ""))
        .where(TestPlanItem.plan_id == plan_id).correlate(TestPlan).scalar_subquery()
    )


def _version_items() -> Any:
    """The same text from the newest version's stored list."""
    entry = func.jsonb_array_elements(TestPlanVersion.items).table_valued("value", name="entry")
    stored = cast(entry.c.value, JSONB)
    one = func.concat(stored["test_case_id"].astext, ":", stored["pinned_case_version"].astext)
    return (
        select(func.coalesce(func.string_agg(one, aggregate_order_by(text("','"), one)), ""))
        .select_from(entry).correlate(TestPlanVersion).scalar_subquery()
    )


async def _compare_history(
    db: AsyncSession, record: Any, version: Any, owner: Any, fields: Sequence[str], lists: Sequence[str], *more: Any,
) -> dict[str, Any]:
    """Records whose newest version is not the record as it stands: a change that wrote no version."""
    newest = select(owner, func.max(version.version).label("number")).group_by(owner).subquery()
    differs = or_(
        record.version != version.version,
        *(getattr(record, field).is_distinct_from(getattr(version, field)) for field in fields if field not in lists),
        *(_list(getattr(record, field)) != _list(getattr(version, field)) for field in lists),
        *more,
    )
    compared = (
        select(record.id, record.name).select_from(record)
        .join(newest, newest.c[owner.key] == record.id)
        .join(version, (owner == record.id) & (version.version == newest.c.number))
        .where(differs).subquery()
    )
    differ = int(await db.scalar(select(func.count()).select_from(compared)) or 0)
    sample = (
        await db.execute(select(compared.c.id, compared.c.name).order_by(compared.c.id).limit(vocab.SAMPLE))
    ).all() if differ else []
    return {
        "checked": int(await db.scalar(select(func.count()).select_from(newest)) or 0),
        "drift": differ, "sample": [{"id": str(row.id), "name": row.name} for row in sample],
    }


async def _compare_requirements(db: AsyncSession) -> dict[str, Any]:
    """Links whose record belongs to another key or project, so the two ways to count would disagree."""
    link, record = TestCaseRequirementLink, Requirement
    wrong = or_(link.project_id != record.project_id, link.requirement_key_norm != record.key_norm)
    checked, differ = (
        await db.execute(
            select(func.count(), func.coalesce(func.sum(case((wrong, 1), else_=0)), 0))
            .select_from(link).join(record, record.id == link.requirement_id)
        )
    ).one()
    sample = (
        await db.execute(
            select(link.id, link.requirement_key, cast(record.key, String).label("record"), ManagedTestCase.title)
            .join(record, record.id == link.requirement_id)
            .join(ManagedTestCase, ManagedTestCase.id == link.test_case_id)
            .where(wrong).order_by(link.id).limit(vocab.SAMPLE)
        )
    ).all() if differ else []
    return {
        "checked": int(checked), "drift": int(differ),
        "sample": [
            {"id": str(row.id), "name": row.title, "key": row.requirement_key, "record_key": row.record} for row in sample
        ],
    }


async def compare(db: AsyncSession, name: str) -> dict[str, Any]:
    """Compare old and new for one kind. ``drift`` counts what differs; ``waiting`` what was never brought in,
    which is no difference: the old place still has it."""
    if name == vocab.PLAN_RUNS:
        runs = await run_imports.parity_report(db)
        return {**runs, "checked": runs["plans_with_runs"], "waiting": runs["plans_to_import"]}
    if name == vocab.PLAN_HISTORY:
        report = await _compare_history(
            db, TestPlan, TestPlanVersion, TestPlanVersion.plan_id, PLAN_FIELDS, ("tags",),
            _plan_items(TestPlan.id) != _version_items(),
        )
    elif name == vocab.STRATEGY_HISTORY:
        report = await _compare_history(
            db, TestStrategy, TestStrategyVersion, TestStrategyVersion.strategy_id, STRATEGY_FIELDS,
            sorted(STRATEGY_LISTS),
        )
    elif name == vocab.REQUIREMENTS:
        report = await _compare_requirements(db)
    else:
        raise ValueError(f"unknown upgrade data {name!r}")
    return {**report, "waiting": (await waiting(db, name))["waiting"]}


# ── what the settings page shows ─────────────────────────────────────────────


def _stopped(run: DataBackfill, now: datetime) -> bool:
    return run.updated_at < now - timedelta(minutes=vocab.STOPPED_AFTER_MINUTES)


async def _newest(db: AsyncSession, name: str) -> Optional[DataBackfill]:
    return next(iter(await backfills.recent(db, name, limit=1)), None)


async def overview(db: AsyncSession, *, now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """Each kind with what is left to bring in, its newest copy and its newest comparison."""
    at = now or datetime.now(timezone.utc)
    kinds: list[dict[str, Any]] = []
    for name in vocab.NAMES:
        copy = await _newest(db, name)
        unfinished = copy is not None and copy.state == backfills.RUNNING
        kinds.append({
            "name": name, **await waiting(db, name),
            "running": unfinished and copy is not None and not _stopped(copy, at),
            "stopped": unfinished and copy is not None and _stopped(copy, at),
            "last_copy": copy, "last_check": await _newest(db, vocab.CHECKS[name]),
        })
    return kinds


def drift_of(reports: dict[str, dict[str, Any]]) -> dict[str, int]:
    """The kinds whose comparison found a difference, with how many."""
    return {name: int(report["drift"]) for name, report in reports.items() if report.get("drift")}
