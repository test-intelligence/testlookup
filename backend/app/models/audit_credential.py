"""Stamp each new audit row with the credential that made the request.

Imported for its side effect by ``app.models`` users through
``app.models.postgres``: it registers one ``before_insert`` listener on each
audit model. A writer that set the columns itself is left alone. A row written
outside a request (the worker, a script) keeps them empty.

It covers rows added through the ORM, which is how every audit writer adds
one. A Core ``insert()`` would bypass it, as it bypasses every mapper event.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import event

from app.core import credential_context

AUDITED_MODEL_NAMES = ("SettingsAuditLog", "AccessAuditLog", "TestCaseAuditLog", "IdentityEvent")


def _stamp(_mapper: Any, _connection: Any, target: Any) -> None:
    if getattr(target, "actor_credential_kind", None) is not None:
        return
    bound = credential_context.current()
    if bound is None:
        return
    target.actor_credential_kind, target.actor_credential_id = bound


def register(models: Any) -> None:
    """Attach the listener to each audit model (idempotent)."""
    for name in AUDITED_MODEL_NAMES:
        model = getattr(models, name)
        if not event.contains(model, "before_insert", _stamp):
            event.listen(model, "before_insert", _stamp)
