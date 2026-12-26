"""Test strategy history: write a version on every change, read it back, restore one (TM-3 V2).

Every path that changes a strategy ends with :func:`record_strategy_version`,
inside the request's (or the task's) transaction. The function compares the
strategy with its newest version and writes a row only when something differs.
A change to an existing strategy starts with :func:`lock_strategy_for_change`,
which also writes the first version of a strategy from before strategy history,
so a history never begins with the change itself.

An approval is a version too: moving the status to ``approved`` stamps who,
when and which version on the strategy. A later edit keeps that record, and
:func:`strategies_read` says that the text has changed since.

Stages only: the caller commits.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import TestStrategy, TestStrategyVersion, User
from app.services import test_strategy_history_vocab as vocab
from app.services.test_management_audit_service import audit_event


def _same(field: str, left: Any, right: Any) -> bool:
    if field in vocab.LIST_FIELDS:
        return list(left or []) == list(right or [])
    return bool(left == right)


def _differing(left: Any, right: Any, fields: Iterable[str]) -> list[str]:
    return [
        field for field in fields
        if not _same(field, getattr(left, field, None), getattr(right, field, None))
    ]


def _current_number(strategy: Any) -> int:
    number = getattr(strategy, "version", None)
    return number if isinstance(number, int) and not isinstance(number, bool) and number >= 1 else 1


async def _newest(db: AsyncSession, strategy_id: uuid.UUID) -> Optional[TestStrategyVersion]:
    return (
        await db.execute(
            select(TestStrategyVersion)
            .where(TestStrategyVersion.strategy_id == strategy_id)
            .order_by(TestStrategyVersion.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


def _row(
    strategy: Any, number: int, *, change_type: str, summary: Optional[str],
    changed_fields: Optional[list[str]], actor_id: Optional[uuid.UUID], source: str,
) -> TestStrategyVersion:
    fields = {field: getattr(strategy, field, None) for field in vocab.VERSIONED_FIELDS}
    for field in vocab.LIST_FIELDS:
        fields[field] = list(fields[field] or []) or None
    return TestStrategyVersion(
        strategy_id=strategy.id,
        version=number,
        **fields,
        change_type=change_type,
        change_summary=str(summary)[:500] if summary else None,
        changed_fields=changed_fields,
        changed_by_id=actor_id,
        source=source,
    )


# ── writing ──────────────────────────────────────────────────────────────────


async def ensure_strategy_baseline(db: AsyncSession, strategy: Any) -> bool:
    """Write the strategy's first version from the strategy as it stands, if it has none.

    Call it with the row locked and BEFORE changing it. True when a row was written.
    """
    await db.flush()
    if await _newest(db, strategy.id) is not None:
        return False
    number = _current_number(strategy)
    strategy.version = number
    db.add(_row(
        strategy, number, change_type=vocab.BASELINE, summary=vocab.BASELINE_SUMMARY,
        changed_fields=None, actor_id=None, source="system",
    ))
    await db.flush()
    return True


async def lock_strategy_for_change(db: AsyncSession, strategy_id: uuid.UUID) -> TestStrategy:
    """The strategy, locked, as it is now (not as this session read it before), with its baseline written."""
    strategy = (
        await db.execute(
            select(TestStrategy)
            .where(TestStrategy.id == strategy_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if strategy is None:
        raise HTTPException(status_code=404, detail="Strategy not found")
    await ensure_strategy_baseline(db, strategy)
    return strategy


def refuse_stale(strategy: Any, expected_version: Optional[int]) -> None:
    """409 when the caller edits a version of the strategy that is no longer current."""
    if expected_version is None or expected_version == _current_number(strategy):
        return
    raise HTTPException(
        status_code=409,
        detail={
            "current_version": _current_number(strategy),
            "expected_version": expected_version,
            "message": vocab.STALE_STRATEGY,
        },
    )


async def record_strategy_version(
    db: AsyncSession,
    strategy: Any,
    actor: Any,
    change_type: str,
    *,
    summary: Optional[str] = None,
    source: Optional[str] = None,
) -> Optional[TestStrategyVersion]:
    """Write the strategy's next version if it differs from the newest one, and its activity row.

    Returns the new row, or None when nothing differs. Sets ``strategy.version``.
    An ``approved`` change also stamps the approval on the strategy: who, when,
    and this version.
    """
    if change_type not in vocab.CHANGE_TYPES:
        raise ValueError(f"unknown strategy change type {change_type!r}")
    await db.flush()
    changed_fields: Optional[list[str]] = None
    number = _current_number(strategy)
    if change_type != vocab.CREATED:
        previous = await _newest(db, strategy.id)
        if previous is not None:
            changed_fields = _differing(strategy, previous, vocab.VERSIONED_FIELDS)
            if not changed_fields:
                return None
            number = int(previous.version) + 1
    if source is None:
        from app.services.test_case_lifecycle_service import version_source  # noqa: PLC0415

        source = version_source(actor)
    strategy.version = number
    if change_type == vocab.APPROVED:
        strategy.approved_by_id = getattr(actor, "id", None)
        strategy.approved_at = datetime.now(timezone.utc)
        strategy.approved_version = number
    row = _row(
        strategy, number, change_type=change_type, summary=summary, changed_fields=changed_fields,
        actor_id=getattr(actor, "id", None), source=source,
    )
    db.add(row)
    await db.flush()
    if actor is not None:  # a queued generation whose author has gone: the version stays, the feed names no one
        from app.services.activity import service as activity  # noqa: PLC0415

        await activity.record(
            db,
            project_id=strategy.project_id,
            event_type="test_strategy.versioned",
            actor=activity.ActorRef.from_user(actor),
            entity_id=strategy.id,
            entity_label=strategy.name,
            context={"version": number, "change": change_type.replace("_", " ")},
            changed_fields=changed_fields or None,
        )
    return row


async def restore_strategy_version(
    db: AsyncSession, strategy_id: uuid.UUID, number: int, expected_version: int,
    change_summary: Optional[str], actor: User,
) -> tuple[TestStrategy, bool]:
    """Bring the strategy's document back to an older version, as a NEW version.

    The status, the label and the approval record stay as they are: an old
    text brought back is not approved by being old. Returns the strategy and
    whether anything was written.
    """
    strategy = await lock_strategy_for_change(db, strategy_id)
    refuse_stale(strategy, expected_version)
    snapshot = (
        await db.execute(
            select(TestStrategyVersion).where(
                TestStrategyVersion.strategy_id == strategy_id, TestStrategyVersion.version == number,
            )
        )
    ).scalar_one_or_none()
    if snapshot is None:
        raise HTTPException(status_code=404, detail=vocab.VERSION_NOT_FOUND)
    for field in _differing(strategy, snapshot, vocab.RESTORABLE_FIELDS):
        setattr(strategy, field, getattr(snapshot, field))
    summary = (change_summary or "").strip() or f"Restored from v{number}"
    from_number = strategy.version
    row = await record_strategy_version(db, strategy, actor, vocab.RESTORED, summary=summary)
    if row is None:
        return strategy, False
    await audit_event(
        db, "test_strategy", strategy.id, strategy.project_id, "restored", actor,
        old_values={"version": from_number},
        new_values={"from_version": number, "version": strategy.version},
        details=summary,
    )
    return strategy, True


# ── reading ──────────────────────────────────────────────────────────────────


async def _names(db: AsyncSession, user_ids: Iterable[Optional[uuid.UUID]]) -> dict[uuid.UUID, str]:
    wanted = {user_id for user_id in user_ids if user_id is not None}
    if not wanted:
        return {}
    rows = (
        await db.execute(select(User.id, User.full_name, User.username).where(User.id.in_(wanted)))
    ).all()
    return {user_id: (full_name or username or "") for user_id, full_name, username in rows}


async def strategies_read(db: AsyncSession, strategies: list[TestStrategy]) -> dict[uuid.UUID, dict[str, Any]]:
    """Per strategy: who approved it, by name, and whether its text has changed since (two statements at most).

    ``changed_since_approval`` compares the document only: a new status or
    label after an approval leaves the approved text as it was.
    """
    approved = [strategy for strategy in strategies if strategy.approved_version is not None]
    names = await _names(db, (strategy.approved_by_id for strategy in strategies))
    moved = [strategy.id for strategy in approved if strategy.approved_version != strategy.version]
    snapshots: dict[uuid.UUID, TestStrategyVersion] = {}
    if moved:
        rows = (
            await db.execute(
                select(TestStrategyVersion)
                .join(TestStrategy, TestStrategy.id == TestStrategyVersion.strategy_id)
                .where(
                    TestStrategyVersion.strategy_id.in_(moved),
                    TestStrategyVersion.version == TestStrategy.approved_version,
                )
            )
        ).scalars().all()
        snapshots = {row.strategy_id: row for row in rows}
    out: dict[uuid.UUID, dict[str, Any]] = {}
    for strategy in strategies:
        snapshot = snapshots.get(strategy.id)
        out[strategy.id] = {
            "approved_by_name": names.get(strategy.approved_by_id) if strategy.approved_by_id else None,
            "changed_since_approval": bool(
                snapshot is not None and _differing(strategy, snapshot, vocab.CONTENT_FIELDS)
            ),
        }
    return out


def approval_sentence(strategy: TestStrategy, facts: dict[str, Any]) -> str:
    """The approval line of the Word and PDF exports."""
    who = facts.get("approved_by_name") or "a removed user"
    when = f" on {strategy.approved_at:%Y-%m-%d}" if strategy.approved_at else ""
    if strategy.approved_version is None:
        if strategy.approved_at:  # a strategy imported from a project archive, which carries no version numbers
            return f"Approval: approved by {who}{when}; which version was not recorded"
        if strategy.status == vocab.STATUS_APPROVED:
            return "Approval: approved; who approved it and when was not recorded"
        return "Approval: not approved"
    line = f"Approval: version {strategy.approved_version} approved by {who}{when}"
    if facts.get("changed_since_approval"):
        line += f"; the text has changed since, and version {strategy.version} is not approved"
    return line


def version_sentence(strategy: TestStrategy) -> str:
    """The version line of the Word and PDF exports: the number, then the display name."""
    label = (strategy.version_label or "").strip()
    named = f" ({label})" if label else ""
    return f"Version: {strategy.version}{named} | Status: {strategy.status or ''}"


async def strategy_history(
    db: AsyncSession, strategy: TestStrategy, *, limit: int = vocab.HISTORY_LIMIT,
) -> list[dict[str, Any]]:
    """The strategy's newest versions, newest first, at most ``HISTORY_LIMIT``; two statements at most."""
    rows = list((
        await db.execute(
            select(TestStrategyVersion)
            .where(TestStrategyVersion.strategy_id == strategy.id)
            .order_by(TestStrategyVersion.version.desc())
            .limit(max(1, min(int(limit), vocab.HISTORY_LIMIT)))
        )
    ).scalars().all())
    names = await _names(db, (row.changed_by_id for row in rows))
    return [
        {
            "id": row.id,
            "strategy_id": row.strategy_id,
            "version": row.version,
            **{field: getattr(row, field) for field in vocab.VERSIONED_FIELDS},
            "change_type": row.change_type,
            "change_summary": row.change_summary,
            "changed_fields": list(row.changed_fields or []),
            "changed_by_id": row.changed_by_id,
            "changed_by_name": names.get(row.changed_by_id) if row.changed_by_id else None,
            "source": row.source,
            "created_at": row.created_at,
        }
        for row in rows
    ]


# ── the backfill (TM-9 B3) ───────────────────────────────────────────────────


async def strategies_without_history(db: AsyncSession) -> dict[str, int]:
    """How many strategies there are and how many have no version row yet. Reads only."""
    total = int(await db.scalar(select(func.count()).select_from(TestStrategy)) or 0)
    with_history = int(
        await db.scalar(select(func.count(func.distinct(TestStrategyVersion.strategy_id)))) or 0
    )
    return {"strategies": total, "without_history": max(total - with_history, 0)}


async def backfill_strategy_baselines(db: AsyncSession, *, batch_size: int = vocab.BACKFILL_BATCH) -> int:
    """Write the baseline of up to ``batch_size`` strategies that have no version. Returns how many.

    The strategies it reads are locked, and one a request is changing right now
    is skipped (that request writes the baseline itself). Safe to run again: a
    strategy with a version is never selected. The caller commits each batch.
    """
    has_version = (
        select(TestStrategyVersion.id).where(TestStrategyVersion.strategy_id == TestStrategy.id).exists()
    )
    strategies = list((
        await db.execute(
            select(TestStrategy)
            .where(~has_version)
            .order_by(TestStrategy.created_at, TestStrategy.id)
            .limit(max(int(batch_size), 1))
            .with_for_update(skip_locked=True, of=TestStrategy)
        )
    ).scalars().all())
    written = 0
    for strategy in strategies:
        if await ensure_strategy_baseline(db, strategy):
            written += 1
    return written
