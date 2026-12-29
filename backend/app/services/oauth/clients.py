"""Which assistants may ask a person to sign in, and where the answer may go.

Two kinds of client, both public (no secret; PKCE protects the exchange):

* one that publishes a **metadata document**. Its ``client_id`` is the HTTPS
  address of the document, so only the owner of that host can speak for it.
  The operator lists the hosts (``MCP_OAUTH_CLIENT_ID_HOSTS``);
* one an administrator **registered** by hand.

There is no dynamic registration: a stranger cannot create a client.

The document is fetched only while a signed-in person has the consent page
open, and never with a database connection held (the route releases it first).
"""
from __future__ import annotations

import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Mapping, Optional
from urllib.parse import unquote, urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import oauth_settings
from app.core.config import settings
from app.core.http_client import ResponseTooLargeError, bounded_request, get_public_http_client
from app.models.postgres import OAuthClient
from app.services.oauth.errors import PageRefusal

KIND_DOCUMENT = "metadata_document"
KIND_REGISTERED = "registered"

MAX_DOCUMENT_BYTES = 64 * 1024
FETCH_TIMEOUT_SECONDS = 5.0
#: However long the host says its document is good for, it is kept at least and at most this long.
MIN_DOCUMENT_AGE = timedelta(minutes=5)
MAX_DOCUMENT_AGE = timedelta(hours=24)

MAX_CLIENT_ID_LENGTH = 500
MAX_REDIRECT_LENGTH = 1000
MAX_REDIRECTS = 50

_MAX_AGE = re.compile(r"(?:^|[,\s])max-age\s*=\s*\"?(\d{1,10})", re.IGNORECASE)

def _unknown_client() -> PageRefusal:
    return PageRefusal(
        "unknown_client",
        "TestLookup does not know the application that asked you to sign in. An administrator can allow it.",
    )


def _bad_document(message: str) -> PageRefusal:
    return PageRefusal("client_document_refused", message)


@dataclass(frozen=True)
class ClientDocument:
    """The checked parts of a client's metadata document."""

    client_id: str
    name: str
    redirect_uris: tuple[str, ...]
    expires_at: datetime


def host_of(client: OAuthClient) -> Optional[str]:
    """The host a client's identity comes from, or ``None`` for one an administrator registered."""
    return urlsplit(client.client_id).hostname if client.kind == KIND_DOCUMENT else None


def is_document_address(client_id: str) -> bool:
    return client_id.lower().startswith(("https://", "http://"))


def document_address_is_allowed(client_id: str) -> bool:
    """``https``, on a host the operator listed, on the default port, with a plain path and nothing else."""
    if len(client_id) > MAX_CLIENT_ID_LENGTH or not client_id.isascii():
        return False
    parts = oauth_settings.split_url(client_id)
    if parts is None or parts.scheme != "https" or parts.port not in (None, 443):
        return False
    if parts.username is not None or parts.password is not None or "?" in client_id or "#" in client_id:
        return False
    if parts.path in ("", "/") or any(unquote(part) in (".", "..") for part in parts.path.split("/")):
        return False
    return (parts.hostname or "").rstrip(".") in oauth_settings.client_id_hosts(settings)


def is_admitted(client: OAuthClient) -> bool:
    """Whether the client may be used now: not disabled, and its host still on the operator's list."""
    if not client.is_active:
        return False
    return client.kind == KIND_REGISTERED or document_address_is_allowed(client.client_id)


# ── The metadata document ─────────────────────────────────────────────────────


def _kept_until(headers: Mapping[str, str], now: datetime) -> datetime:
    """When the document must be fetched again: what its cache headers say, within our limits."""
    control = headers.get("cache-control", "")
    age: Optional[timedelta] = None
    if not re.search(r"no-store|no-cache", control, re.IGNORECASE):
        stated = _MAX_AGE.search(control)
        if stated:
            age = timedelta(seconds=min(int(stated.group(1)), int(MAX_DOCUMENT_AGE.total_seconds())))
        elif headers.get("expires"):
            try:
                age = parsedate_to_datetime(headers["expires"]) - now
            except (TypeError, ValueError):
                age = None
    return now + min(max(age or MIN_DOCUMENT_AGE, MIN_DOCUMENT_AGE), MAX_DOCUMENT_AGE)


def _display_name(value: Any) -> str:
    """One line of printable text. The name is shown to the person who decides."""
    text = "".join(ch if ch.isprintable() else " " for ch in value) if isinstance(value, str) else ""
    return " ".join(text.split())[:200]


def _strings(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def read_document(client_id: str, body: Any, headers: Mapping[str, str], now: datetime) -> ClientDocument:
    """Check a fetched document. Every field that decides something must be there and be right."""
    if not isinstance(body, dict):
        raise _bad_document("The application's description is not a JSON object.")
    if body.get("client_id") != client_id:
        # The rule that makes the address an identity: a document can only describe itself.
        raise _bad_document("The application's description is about another application.")
    name = _display_name(body.get("client_name"))
    if not name:
        raise _bad_document("The application's description has no name.")
    redirects = _strings(body.get("redirect_uris"))
    if not redirects or len(redirects) > MAX_REDIRECTS or any(len(uri) > MAX_REDIRECT_LENGTH for uri in redirects):
        raise _bad_document("The application's description has no usable redirect addresses.")
    # The list says what the client can do; the single value is what it prefers. Neither: nothing is ruled out.
    if "token_endpoint_auth_methods_supported" in body:
        methods = _strings(body["token_endpoint_auth_methods_supported"])
    else:
        methods = [body.get("token_endpoint_auth_method", "none")]
    if "none" not in methods:
        raise _bad_document("The application cannot sign in without a client secret, which TestLookup does not issue.")
    if "grant_types" in body and "authorization_code" not in _strings(body["grant_types"]):
        raise _bad_document("The application's description does not allow the sign-in TestLookup offers.")
    return ClientDocument(client_id, name, tuple(redirects), _kept_until(headers, now))


async def fetch_document(client_id: str, *, now: Optional[datetime] = None) -> ClientDocument:
    """Fetch and check the metadata document at ``client_id``.

    Through the public-only client, which refuses private and loopback
    addresses at the moment it connects; no redirect is followed. Listing the
    host is the operator's written permission, so this also runs while
    ``AI_OFFLINE_MODE`` is on; with no host listed nothing is ever fetched.
    """
    if not document_address_is_allowed(client_id):
        raise _unknown_client()
    try:
        response = await bounded_request(
            get_public_http_client(), "GET", client_id,
            max_bytes=MAX_DOCUMENT_BYTES, refuse_larger=True, total_timeout=FETCH_TIMEOUT_SECONDS,
            timeout=FETCH_TIMEOUT_SECONDS, follow_redirects=False, headers={"Accept": "application/json"},
        )
    except ResponseTooLargeError as exc:
        raise _bad_document("The application's description is too large.") from exc
    except (httpx.HTTPError, TimeoutError, OSError) as exc:
        raise PageRefusal(
            "client_document_unavailable",
            "TestLookup could not read the description of the application that asked you to sign in. Try again.",
            status_code=503,
        ) from exc
    if response.status_code != 200:
        raise _bad_document(f"The application's description could not be read (HTTP {response.status_code}).")
    try:
        body = response.json()
    except ValueError as exc:
        raise _bad_document("The application's description is not JSON.") from exc
    return read_document(client_id, body, response.headers, now or datetime.now(timezone.utc))


# ── Stored clients ────────────────────────────────────────────────────────────


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


async def find(db: AsyncSession, client_id: str) -> Optional[OAuthClient]:
    if not client_id or len(client_id) > MAX_CLIENT_ID_LENGTH:
        return None
    return (await db.execute(select(OAuthClient).where(OAuthClient.client_id == client_id))).scalar_one_or_none()


async def usable_or_none(db: AsyncSession, client_id: str, *, now: Optional[datetime] = None) -> Optional[OAuthClient]:
    """The stored client, or ``None`` when its document must be fetched first. Refuses one that may not be used."""
    client = await find(db, client_id)
    if client is None:
        if document_address_is_allowed(client_id):
            return None
        raise _unknown_client()
    if not is_admitted(client):
        raise _unknown_client()
    if client.kind == KIND_DOCUMENT:
        until = client.document_expires_at
        if until is None or _aware(until) <= (now or datetime.now(timezone.utc)):
            return None
    return client


async def store_document(db: AsyncSession, document: ClientDocument) -> OAuthClient:
    """Save a checked document, new or fetched again. A client an administrator disabled stays disabled."""
    client = await find(db, document.client_id)
    if client is None:
        client = OAuthClient(
            id=uuid.uuid4(), client_id=document.client_id, kind=KIND_DOCUMENT, name=document.name,
            redirect_uris=list(document.redirect_uris), is_active=True, document_expires_at=document.expires_at,
        )
        try:
            async with db.begin_nested():
                db.add(client)
        except IntegrityError:
            # Two people opened the page for a new client at once; the other request saved it.
            client = await find(db, document.client_id)
            if client is None:
                raise
    else:
        client.name = document.name
        client.redirect_uris = list(document.redirect_uris)
        client.document_expires_at = document.expires_at
        await db.flush()
    if not is_admitted(client):
        raise _unknown_client()
    return client


def registered_redirect_refusal(uri: str) -> Optional[str]:
    """Why an administrator may not register ``uri``, or ``None``."""
    parts = oauth_settings.split_url(uri) if len(uri) <= MAX_REDIRECT_LENGTH else None
    if parts is None or "#" in uri or "*" in uri or parts.username is not None:
        return f"{uri!r} is not a usable redirect address"
    if parts.scheme != "https" and not _is_loopback(uri):
        return f"{uri!r} must use https, or http on this machine (localhost)"
    return None


async def register(
    db: AsyncSession, *, name: str, redirect_uris: list[str], created_by_id: uuid.UUID,
) -> OAuthClient:
    client = OAuthClient(
        id=uuid.uuid4(), client_id=f"testlookup-{secrets.token_hex(12)}", kind=KIND_REGISTERED,
        name=_display_name(name), redirect_uris=list(dict.fromkeys(redirect_uris)), is_active=True,
        created_by_id=created_by_id,
    )
    db.add(client)
    await db.flush()
    return client


# ── Redirect addresses ────────────────────────────────────────────────────────


def _is_loopback(uri: str) -> bool:
    parts = oauth_settings.split_url(uri)
    return parts is not None and parts.scheme == "http" and oauth_settings.is_loopback_host(parts.hostname)


def _same_but_for_the_port(one: str, other: str) -> bool:
    """RFC 8252 section 7.3: a command-line client listens on whichever port is free."""
    a, b = urlsplit(one), urlsplit(other)
    return (a.scheme, a.hostname, a.path, a.query) == (b.scheme, b.hostname, b.path, b.query)


def redirect_is_loopback(uri: str) -> bool:
    return _is_loopback(uri)


def redirect_is_allowed(client: OAuthClient, uri: str) -> bool:
    """The client declared this address, and the operator allows it. Both, as exact strings.

    The one exception is a redirect to the person's own machine: it has its
    own switch instead of the list, and its port is not compared.
    """
    parts = oauth_settings.split_url(uri) if len(uri) <= MAX_REDIRECT_LENGTH else None
    if parts is None or "#" in uri or parts.username is not None or parts.password is not None:
        return False
    declared = _strings(client.redirect_uris)
    if _is_loopback(uri):
        return bool(settings.MCP_OAUTH_ALLOW_LOOPBACK_REDIRECTS) and any(
            _is_loopback(entry) and _same_but_for_the_port(entry, uri) for entry in declared
        )
    return parts.scheme == "https" and uri in declared and uri in oauth_settings.redirect_uris(settings)


def refused_redirects(client: OAuthClient) -> list[str]:
    """The addresses the client declares and the operator does not allow. A sign-in that asks for one is refused."""
    return [uri for uri in _strings(client.redirect_uris) if not redirect_is_allowed(client, uri)]
