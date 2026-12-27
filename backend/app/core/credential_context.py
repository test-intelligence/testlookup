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
from contextlib import contextmanager
import hashlib
import uuid
from typing import Optional

KIND_SESSION = "session"
KIND_API_KEY = "api_key"
#: An assistant a person connected through OAuth sign-in.
KIND_OAUTH_GRANT = "oauth_grant"
#: A private, project-bound research delegation; distinct from native OAuth.
KIND_DELEGATED = "assistant_delegated"

#: ``(kind, credential id)``; the id is the API key's or the connection's, and empty for a session.
REQUEST_CREDENTIAL_CTX: contextvars.ContextVar[Optional[tuple[str, Optional[uuid.UUID]]]] = (
    contextvars.ContextVar("request_credential", default=None)
)

#: A stable, non-secret description of the credential scope for this request.
#: Sessions use their refresh-token family (falling back to the access-token
#: jti for old tokens); API keys use their id, project binding and scopes.  The
#: raw value never enters an approval or audit row -- callers use
#: :func:`scope_digest` instead.
REQUEST_CREDENTIAL_SCOPE_CTX: contextvars.ContextVar[Optional[str]] = (
    contextvars.ContextVar("request_credential_scope", default=None)
)


#: What the access log says about who made the request. The telemetry
#: middleware puts an empty dict here before the request runs and reads it
#: afterwards. A dict, not a value: the endpoint runs in a copy of the
#: middleware's context, so a variable set there is not seen here, but an
#: object both hold is.
REQUEST_PRINCIPAL_CTX: contextvars.ContextVar[Optional[dict[str, str]]] = (
    contextvars.ContextVar("request_principal", default=None)
)


def open_request() -> dict[str, str]:
    """Start a request with nobody identified; returns the holder the auth layer fills."""
    holder: dict[str, str] = {}
    REQUEST_PRINCIPAL_CTX.set(holder)
    return holder


def bind(
    kind: str,
    credential_id: Optional[uuid.UUID] = None,
    user_id: object = None,
    *,
    scope_identity: Optional[str] = None,
) -> None:
    """Record the credential that authenticated this request, and whose it is."""
    REQUEST_CREDENTIAL_CTX.set((kind, credential_id))
    REQUEST_CREDENTIAL_SCOPE_CTX.set(scope_identity)
    holder = REQUEST_PRINCIPAL_CTX.get()
    if holder is None:
        return
    holder.clear()
    holder["credential_kind"] = kind
    if credential_id is not None:
        holder["credential_id"] = str(credential_id)
    if user_id is not None:
        holder["user_id"] = str(user_id)


def current() -> Optional[tuple[str, Optional[uuid.UUID]]]:
    return REQUEST_CREDENTIAL_CTX.get()


def scope_digest() -> Optional[str]:
    """SHA-256 of this request's credential scope, or ``None`` when unbound.

    Approval records compare this digest instead of storing bearer-token,
    session or API-key material.  A missing binding fails closed in the MCP
    approval service.
    """
    identity = REQUEST_CREDENTIAL_SCOPE_CTX.get()
    if not identity:
        return None
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


@contextmanager
def delegated_read(grant_id: uuid.UUID, user_id: uuid.UUID):
    """Isolate the principal holder as well as the stamp. No native approval scope."""
    if current() is not None or not all(type(v) is uuid.UUID and v.int for v in (grant_id, user_id)):
        raise ValueError("invalid delegated context")
    principal = REQUEST_PRINCIPAL_CTX.set({
        "credential_kind": KIND_DELEGATED,
        "credential_id": str(grant_id),
        "user_id": str(user_id),
    })
    credential = REQUEST_CREDENTIAL_CTX.set((KIND_DELEGATED, grant_id))
    scope = REQUEST_CREDENTIAL_SCOPE_CTX.set(None)
    try:
        yield
    finally:
        REQUEST_CREDENTIAL_SCOPE_CTX.reset(scope)
        REQUEST_CREDENTIAL_CTX.reset(credential)
        REQUEST_PRINCIPAL_CTX.reset(principal)
