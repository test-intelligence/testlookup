"""The database's own protection of the audit records and saved versions (TM-4 A6).

Migration 0314 puts a trigger on every table of :data:`PROTECTED_TABLES`, switched
off. This module switches them on and off (:func:`set_enabled`), says whether they
are in force (:func:`read_state`), and lets the application's own removals through
(:func:`removing`): the retention purge, a full project reset and the deletion of a
test plan without results. Everything else the database then refuses, whoever sends
it. The rules themselves are in the migration's trigger function.

What it does not do: it does not stop a person who has the database's own
credentials and means to get past it, because the owner of a table can switch its
triggers off. That is why ``app_settings`` keeps what an administrator chose:
triggers that are off while the setting says on were switched off in the database,
and :func:`report_if_lifted` (the worker, hourly) puts that on record. Signed
checkpoints (``audit_seal``) are what shows a changed or removed row afterwards.

Stage only, except where noted: the route, the script or the task commits.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Literal, Optional

import structlog
from sqlalchemy import bindparam, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import AppSetting, SettingsAuditLog, User
from app.services.subject_rights_vocab import ERASED_DISPLAY

logger = structlog.get_logger(__name__)

#: The ``app_settings`` key, and the ``settings_audit_log.setting_key`` of a change.
SETTING_KEY = "audit_protection"
ROW_TRIGGER = "audit_protection_row"
TRUNCATE_TRIGGER = "audit_protection_truncate"

#: The tables of migration 0314, in its order.
PROTECTED_TABLES: tuple[str, ...] = (
    "settings_audit_log",
    "access_audit_logs",
    "test_case_audit_logs",
    "identity_events",
    "test_signatures",
    "audit_checkpoints",
    "audit_prunings",
    "test_case_versions",
    "test_plan_versions",
    "test_strategy_versions",
)

#: The removals a table can accept, as the trigger's first argument names them.
Removal = Literal["retention", "project_reset", "plan_deleted"]

ACTION_ON = "enabled"
ACTION_OFF = "disabled"
ACTION_LIFTED = "found_off"
#: Who the hourly check writes its record as.
CHECK_ACTOR = "system:audit_protection"

NEEDS_REASON = "Say why the protection is turned off. The reason is kept in the audit log."
BUSY = "The audit tables are in use right now. Nothing was changed. Try again in a moment."
NOT_OWNER = (
    "TestLookup's database user does not own the audit tables, so it cannot change their protection. "
    "Run the change as the owner of the tables."
)
#: Waiting longer than the deadlock check (1 s) could cost an application write instead of this change.
_LOCK_TIMEOUT = "800ms"
_ATTEMPTS = 5
_PAUSE_SECONDS = 0.3
_LOCK_NOT_AVAILABLE = "55P03"
_DEADLOCK = "40P01"
_NOT_PERMITTED = "42501"

Status = Literal["on", "off", "incomplete"]


class ProtectionRefused(Exception):
    """The switch could not be made. ``str()`` is the sentence for the person."""


@dataclass(frozen=True)
class ProtectionState:
    """Whether the protection is in force, and who last changed it here."""

    status: Status
    #: The tables without it, when only some have it.
    unprotected: tuple[str, ...]
    #: An administrator turned it on, and somebody switched it off in the database.
    lifted: bool
    changed_at: Optional[datetime]
    changed_by: Optional[str]
    reason: Optional[str]


@asynccontextmanager
async def removing(db: AsyncSession, purpose: Removal) -> AsyncIterator[None]:
    """Let the deletes inside through where their table accepts ``purpose``, for this transaction only.

    An error inside leaves the setting as it is: the transaction can only be
    rolled back then, and the setting goes with it.
    """
    if db.get_bind().dialect.name != "postgresql":
        yield
        return
    await db.execute(_NAME_PURPOSE, {"purpose": purpose})
    yield
    await db.execute(_NAME_PURPOSE, {"purpose": ""})


_NAME_PURPOSE = text("SELECT set_config('testlookup.audit_change', :purpose, true)")
#: Both triggers fire for ordinary connections ('O' or 'A'); 'D' is off, 'R' fires in a replica only.
_IN_FORCE = text(
    "SELECT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
    "WHERE t.tgrelid IN (SELECT to_regclass(name) FROM unnest(CAST(:tables AS text[])) AS name) "
    "AND t.tgname IN :triggers AND t.tgenabled IN ('O', 'A') "
    "GROUP BY c.relname HAVING count(*) = 2"
).bindparams(bindparam("triggers", expanding=True))


async def _unprotected(db: AsyncSession) -> tuple[str, ...]:
    if db.get_bind().dialect.name != "postgresql":
        return PROTECTED_TABLES
    rows = await db.execute(
        _IN_FORCE, {"tables": list(PROTECTED_TABLES), "triggers": [ROW_TRIGGER, TRUNCATE_TRIGGER]},
    )
    in_force = set(rows.scalars().all())
    return tuple(table for table in PROTECTED_TABLES if table not in in_force)


async def _stored(db: AsyncSession) -> dict[str, Any]:
    value = await db.scalar(select(AppSetting.value).where(AppSetting.key == SETTING_KEY))
    return value if isinstance(value, dict) else {}


async def read_state(db: AsyncSession) -> ProtectionState:
    """What the database enforces right now. Reads only."""
    missing = await _unprotected(db)
    row = (
        await db.execute(
            select(AppSetting.value, AppSetting.updated_by, User.full_name, User.username, User.erased_at)
            .outerjoin(User, User.id == AppSetting.updated_by)
            .where(AppSetting.key == SETTING_KEY)
        )
    ).first()
    stored = row.value if row is not None and isinstance(row.value, dict) else {}
    wanted = stored.get("enabled") is True
    if not missing:
        status: Status = "on"
    elif len(missing) < len(PROTECTED_TABLES):
        status = "incomplete"
    else:
        status = "off"
    changed_by = None
    if row is not None and row.updated_by is not None:
        changed_by = ERASED_DISPLAY if row.erased_at is not None else (row.full_name or row.username)
    changed_at = stored.get("changed_at")
    return ProtectionState(
        status=status,
        unprotected=missing if status == "incomplete" else (),
        lifted=wanted and bool(missing),
        changed_at=datetime.fromisoformat(changed_at) if isinstance(changed_at, str) else None,
        changed_by=changed_by or stored.get("changed_by"),
        reason=stored.get("reason"),
    )


def _sqlstate(error: DBAPIError) -> Optional[str]:
    return getattr(error.orig, "sqlstate", None)


async def _switch(db: AsyncSession, enabled: bool) -> None:
    """Switch every trigger, all or none, and give way to the application's writes.

    The locks are taken in a savepoint: an attempt that has to wait gives all of
    them back before it tries again.
    """
    word = "ENABLE" if enabled else "DISABLE"
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            async with db.begin_nested():
                await db.execute(text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
                for table in PROTECTED_TABLES:
                    await db.execute(text(
                        f"ALTER TABLE {table} {word} TRIGGER {ROW_TRIGGER}, {word} TRIGGER {TRUNCATE_TRIGGER}"
                    ))
                await db.execute(text("SET LOCAL lock_timeout TO DEFAULT"))
            return
        except DBAPIError as exc:
            state = _sqlstate(exc)
            if state == _NOT_PERMITTED:
                raise ProtectionRefused(NOT_OWNER) from exc
            if state not in (_LOCK_NOT_AVAILABLE, _DEADLOCK):
                raise
            if attempt == _ATTEMPTS:
                raise ProtectionRefused(BUSY) from exc
        await asyncio.sleep(_PAUSE_SECONDS)


async def set_enabled(
    db: AsyncSession, enabled: bool, *, reason: Optional[str], actor: Optional[User], actor_name: Optional[str] = None,
) -> bool:
    """Turn the protection on or off for every table, and record who did it and why.

    Returns whether anything changed; the same state again records nothing.
    Turning it off needs a reason. ``actor_name`` names a change made without an
    account (the script). Raises :class:`ProtectionRefused`; never commits.
    """
    reason = (reason or "").strip() or None
    if not enabled and reason is None:
        raise ProtectionRefused(NEEDS_REASON)
    before = await read_state(db)
    if before.status == ("on" if enabled else "off") and not before.lifted:
        return False
    await _switch(db, enabled)
    name = (actor.username if actor is not None else None) or actor_name
    now = datetime.now(timezone.utc)
    # A person is named through ``updated_by``, so an erased account is not named here any more.
    value = {
        "enabled": enabled, "changed_at": now.isoformat(), "changed_by": None if actor else name, "reason": reason,
    }
    # Read behind the locks above, which a second administrator's change waits for.
    row = await db.get(AppSetting, SETTING_KEY, populate_existing=True)
    if row is None:
        db.add(AppSetting(key=SETTING_KEY, value=value, updated_by=actor.id if actor else None))
    else:
        row.value = value
        row.updated_by = actor.id if actor else None
    db.add(SettingsAuditLog(
        setting_key=SETTING_KEY,
        action=ACTION_ON if enabled else ACTION_OFF,
        actor_id=actor.id if actor else None,
        actor_name=name,
        changed_fields=["enabled"],
        reason=reason,
        before_value={"protection": before.status},
        after_value={"protection": "on" if enabled else "off"},
    ))
    await db.flush()
    logger.info("audit_protection_changed", enabled=enabled, before=before.status)
    return True


async def report_if_lifted(db: AsyncSession) -> bool:
    """Put on record, once, that the protection was switched off in the database. True when it is off now."""
    stored = await _stored(db)
    if stored.get("enabled") is not True:
        return False
    missing = await _unprotected(db)
    if not missing:
        if stored.get("found_off_at"):
            await _remember_found(db, None)
        return False
    logger.warning("audit_protection_switched_off_in_database", tables=list(missing))
    if not stored.get("found_off_at"):
        await _remember_found(db, datetime.now(timezone.utc))
        db.add(SettingsAuditLog(
            setting_key=SETTING_KEY,
            action=ACTION_LIFTED,
            actor_id=None,
            actor_name=CHECK_ACTOR,
            changed_fields=["enabled"],
            reason="Switched off in the database, outside TestLookup.",
            before_value={"protection": "on"},
            after_value={
                "protection": "off" if len(missing) == len(PROTECTED_TABLES) else "incomplete", "tables": list(missing),
            },
        ))
        await db.flush()
    return True


async def _remember_found(db: AsyncSession, at: Optional[datetime]) -> None:
    row = (
        await db.execute(select(AppSetting).where(AppSetting.key == SETTING_KEY).with_for_update())
    ).scalar_one()
    row.value = {**(row.value or {}), "found_off_at": at.isoformat() if at else None}
    await db.flush()
