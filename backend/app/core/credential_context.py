"""Which credential authenticated the request being served.

An audit row named the person who acted. It did not say whether they acted in
a signed-in session or through an API key, or through which key. After a key
leaks, "everything this key did" could not be read from the audit log.

The auth dependencies record the credential here when they accept it, and the
four audit tables read it when a row is inserted (``app/models/audit_credential.py``).
A context variable, so every writer is covered without each one passing the
credential along: the row is written in the request's own task. Outside a
request (the worker, a script) nothing is bound and the columns stay empty,
which reads as "the system".
"""
from __future__ import annotations

import contextvars
import uuid
from typing import Optional

KIND_SESSION = "session"
KIND_API_KEY = "api_key"

#: ``(kind, credential id)``; the id is the API key's id, and empty for a session.
REQUEST_CREDENTIAL_CTX: contextvars.ContextVar[Optional[tuple[str, Optional[uuid.UUID]]]] = (
    contextvars.ContextVar("request_credential", default=None)
)


def bind(kind: str, credential_id: Optional[uuid.UUID] = None) -> None:
    """Record the credential that authenticated this request."""
    REQUEST_CREDENTIAL_CTX.set((kind, credential_id))


def current() -> Optional[tuple[str, Optional[uuid.UUID]]]:
    return REQUEST_CREDENTIAL_CTX.get()
