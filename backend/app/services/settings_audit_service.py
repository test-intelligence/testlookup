"""
Settings Audit Service — logs who changed what configuration and when.
"""
from __future__ import annotations

import logging
from typing import Any, Iterable, Mapping, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import SettingsAuditLog, User

logger = logging.getLogger("services.settings_audit")


SET, NOT_SET = "[set]", "[not set]"
_MAX_VALUE_CHARS = 500


def _recorded(scope: str, field: str, value: Any) -> Any:
    """A value as the audit log may hold it: never a secret, never unbounded."""
    from app.services.redaction_service import is_sensitive_key
    from app.services.secret_service import SECRET_FIELDS

    if field in SECRET_FIELDS.get(scope, set()) or is_sensitive_key(field):
        return SET if value not in (None, "", [], {}) else NOT_SET
    if isinstance(value, str) and len(value) > _MAX_VALUE_CHARS:
        return value[:_MAX_VALUE_CHARS] + "…"
    if isinstance(value, (dict, list)):
        text = str(value)
        return value if len(text) <= _MAX_VALUE_CHARS else text[:_MAX_VALUE_CHARS] + "…"
    return value


def changed_values(
    scope: str, before: Optional[Mapping[str, Any]], after: Optional[Mapping[str, Any]],
    fields: Optional[Iterable[str]] = None,
) -> tuple[Optional[dict], Optional[dict]]:
    """``(before, after)`` holding only the fields whose value differs.

    ``fields`` limits the comparison to what the request sent. A field that
    did not change is left out of both sides, so a form that posts every
    value back records only what moved.
    """
    old, new = dict(before or {}), dict(after or {})
    names = list(fields) if fields is not None else sorted(set(old) | set(new))
    was: dict[str, Any] = {}
    now: dict[str, Any] = {}
    for name in names:
        if old.get(name) == new.get(name):
            continue
        was[name] = _recorded(scope, name, old.get(name))
        now[name] = _recorded(scope, name, new.get(name))
    return (was or None), (now or None)


async def log_settings_change(
    db: AsyncSession,
    setting_key: str,
    action: str,
    actor: Optional[User],
    changed_fields: Optional[list[str]] = None,
    *,
    before: Optional[Mapping[str, Any]] = None,
    after: Optional[Mapping[str, Any]] = None,
) -> None:
    """Log a settings change event.

    With ``before`` and ``after`` (the stored, secret-free configuration on
    each side of the change) the row also records what the changed fields
    were and became; see :func:`changed_values`.
    """
    was, now = (None, None)
    if before is not None or after is not None:
        was, now = changed_values(setting_key, before, after, changed_fields)
    entry = SettingsAuditLog(
        setting_key=setting_key,
        action=action,
        actor_id=actor.id if actor else None,
        actor_name=getattr(actor, "username", None) or getattr(actor, "full_name", None) if actor else None,
        changed_fields=changed_fields,
        before_value=was,
        after_value=now,
    )
    db.add(entry)
    # Don't commit — caller manages the transaction


async def get_settings_audit_log(
    db: AsyncSession,
    setting_key: Optional[str] = None,
    limit: int = 50,
    *,
    include_values: bool = False,
) -> list[dict]:
    """Retrieve recent audit entries, optionally filtered by setting key.

    ``include_values`` adds each row's before and after values. They are
    configuration (host names, addresses, models), which the settings pages
    show to an administrator only, so the caller decides who may read them.
    """
    stmt = (
        select(SettingsAuditLog)
        .order_by(SettingsAuditLog.created_at.desc())
        .limit(limit)
    )
    if setting_key:
        stmt = stmt.where(SettingsAuditLog.setting_key == setting_key)

    result = await db.execute(stmt)
    entries = result.scalars().all()

    return [
        {
            "id": str(e.id),
            "setting_key": e.setting_key,
            "action": e.action,
            "actor_id": str(e.actor_id) if e.actor_id else None,
            "actor_name": e.actor_name,
            "changed_fields": e.changed_fields,
            "created_at": e.created_at.isoformat() if e.created_at else None,
            **({"before": e.before_value, "after": e.after_value} if include_values else {}),
        }
        for e in entries
    ]
