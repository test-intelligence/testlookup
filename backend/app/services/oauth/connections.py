"""Connections: what a person's approval turns into, and everything that ends it.

A connection (an ``oauth_grants`` row) is one person, one project, one client,
one MCP server and a set of scopes. Its tokens are random and opaque; only
their hashes are stored, so a token is worth exactly what its rows say at the
moment it is used. Nothing here caches, and nothing here commits.

Lock order, everywhere: the person's row, then the connection's. Creating a
connection takes the person's row first, so a password reset or a deactivation
running at the same moment either sees the new connection or prevents it.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Sequence
from urllib.parse import urlsplit

import structlog
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import oauth_settings
from app.core.agent_principals import is_agent
from app.core.config import settings
from app.core.security import hash_token
from app.models.postgres import (
    IdentityEvent,
    IdentityEventType,
    OAuthAuthorizationCode,
    OAuthClient,
    OAuthGrant,
    OAuthToken,
    Project,
    ProjectMember,
    User,
    UserRole,
)
from app.services.oauth import clients
from app.services.oauth.authorization import CheckedRequest
from app.services.oauth.errors import OAuthError
from app.services.oauth.proof import proof_is_valid
from app.services.sql_utils import escape_like

logger = structlog.get_logger(__name__)

ACCESS_PREFIX = oauth_settings.ACCESS_PREFIX
REFRESH_PREFIX = "tlrt_"
CODE_PREFIX = "tlac_"

KIND_ACCESS = "access"
KIND_REFRESH = "refresh"

CODE_LIFETIME = timedelta(seconds=60)
#: How often ``last_used_at`` moves. It is written by introspection only, in a
#: transaction of its own: written by the API request a tool makes, it would
#: hold the connection's row for as long as that request runs, and a refresh
#: or a disconnect would wait for it.
USE_RECORDED_EVERY = timedelta(minutes=1)

#: RFC 7636 section 4.1.
_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}", re.ASCII)

# Why a connection ended (``oauth_grants.revoked_reason``, and the audit row).
ENDED_BY_PERSON = "disconnected"
ENDED_BY_ADMINISTRATOR = "ended_by_administrator"
ENDED_BY_CLIENT = "ended_by_client"
ENDED_CLIENT_DISABLED = "client_disabled"
ENDED_CODE_REPLAY = "code_used_twice"
ENDED_REFRESH_REPLAY = "refresh_token_used_twice"
ENDED_PASSWORD_CHANGED = "password_changed"
ENDED_SESSIONS_ENDED = "sessions_ended"
ENDED_SIGNED_OUT = "signed_out_everywhere"
ENDED_ACCOUNT_LOCKED = "account_deactivated"
ENDED_ACCOUNT_ERASED = "account_erased"
ENDED_LEFT_PROJECT = "removed_from_project"


class TokenRefused(Exception):
    """An access token that may not be used. ``reason`` is a label of ``auth_failures_total``."""

    def __init__(self, reason: str, why: str) -> None:
        super().__init__(why)
        self.reason = reason
        self.why = why


@dataclass(frozen=True)
class IssuedTokens:
    access_token: str
    refresh_token: str
    expires_in: int
    scopes: tuple[str, ...]


@dataclass(frozen=True)
class AcceptedToken:
    """A live access token: whose it is, and what it may do right now."""

    user: User
    grant: OAuthGrant
    client: OAuthClient
    scopes: tuple[str, ...]
    issued_at: datetime
    expires_at: datetime


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _request_client() -> tuple[Optional[str], Optional[str]]:
    from app.middleware.telemetry import REQUEST_CLIENT_CTX

    address, agent = REQUEST_CLIENT_CTX.get() or (None, None)
    return (address or None) and address[:45], (agent or None) and agent[:300]


def request_address() -> Optional[str]:
    """The proxy-corrected address of the request being served."""
    return _request_client()[0]


def _event(
    db: AsyncSession, kind: IdentityEventType, *, user_id: Optional[uuid.UUID], actor_id: Optional[uuid.UUID],
    detail: dict[str, Any], success: bool = True,
) -> None:
    db.add(IdentityEvent(
        event_type=kind, user_id=user_id, actor_id=actor_id, detail=detail, ip_address=request_address(),
        success=success,
    ))


def _described(grant: OAuthGrant) -> dict[str, Any]:
    return {
        "connection_id": str(grant.id), "client": str(grant.client_pk), "project_id": str(grant.project_id),
        "scopes": list(grant.scopes or []), "resource": grant.resource,
    }


# ── Whose project ─────────────────────────────────────────────────────────────


def is_administrator(user: User) -> bool:
    return str(getattr(user.role, "value", user.role)) == UserRole.ADMIN.value


async def projects_for(db: AsyncSession, user: User) -> list[Project]:
    """The active projects the person may connect an assistant to, by name."""
    query = select(Project).where(Project.is_active.is_(True)).order_by(Project.name, Project.id)
    if not is_administrator(user):
        query = query.where(
            Project.id.in_(select(ProjectMember.project_id).where(ProjectMember.user_id == user.id))
        )
    return list((await db.execute(query)).scalars().all())


async def _may_use_project(db: AsyncSession, user: User, project_id: uuid.UUID) -> bool:
    if is_administrator(user):
        found = select(Project.id).where(Project.id == project_id)
    else:
        found = select(ProjectMember.project_id).where(
            ProjectMember.user_id == user.id, ProjectMember.project_id == project_id
        )
    return (await db.execute(found.limit(1))).first() is not None


async def _person(db: AsyncSession, user_id: uuid.UUID, project_id: uuid.UUID) -> Optional[User]:
    """The person of a connection, when they are active and still have its project."""
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None or not user.is_active or is_agent(user):
        return None
    return user if await _may_use_project(db, user, project_id) else None


# ── Approving ─────────────────────────────────────────────────────────────────


async def approve(
    db: AsyncSession, *, user: User, request: CheckedRequest, project_id: uuid.UUID, scopes: Sequence[str],
) -> str:
    """Record the person's approval; returns the one-use code. The scopes can be fewer than asked, never more."""
    granted = tuple(scope for scope in request.scopes if scope in {*scopes, oauth_settings.BASE_SCOPE})
    if set(scopes) - set(request.scopes) or not granted:
        raise OAuthError("invalid_scope", "The approval names a permission that was not asked for")
    now = _now()
    code = CODE_PREFIX + secrets.token_urlsafe(32)
    address, agent = _request_client()
    db.add(OAuthAuthorizationCode(
        id=uuid.uuid4(), code_hash=hash_token(code), client_pk=request.client.id, user_id=user.id,
        project_id=project_id, scopes=list(granted), resource=request.resource, redirect_uri=request.redirect_uri,
        code_challenge=request.code_challenge, created_at=now, expires_at=now + CODE_LIFETIME,
        client_address=address, client_agent=agent,
    ))
    _event(
        db, IdentityEventType.OAUTH_CONNECTION_APPROVED, user_id=user.id, actor_id=user.id,
        detail={
            "client": str(request.client.id), "client_id": request.client.client_id, "client_name": request.client.name,
            "project_id": str(project_id), "scopes": list(granted), "resource": request.resource,
            "redirect_host": request.redirect_host,
        },
    )
    await db.flush()
    return code


def record_refusal(db: AsyncSession, *, user: User, request: CheckedRequest) -> None:
    _event(
        db, IdentityEventType.OAUTH_CONNECTION_REFUSED, user_id=user.id, actor_id=user.id, success=False,
        detail={
            "client": str(request.client.id), "client_id": request.client.client_id, "client_name": request.client.name,
            "scopes": list(request.scopes), "resource": request.resource, "redirect_host": request.redirect_host,
        },
    )


# ── Issuing ───────────────────────────────────────────────────────────────────


async def _issue(
    db: AsyncSession, grant: OAuthGrant, *, access_scopes: tuple[str, ...], now: datetime,
) -> IssuedTokens:
    """A new pair. Neither token outlives the connection."""
    ends = _aware(grant.expires_at)
    access_until = min(now + timedelta(minutes=settings.MCP_OAUTH_ACCESS_TOKEN_MINUTES), ends)
    refresh_until = min(now + timedelta(days=settings.MCP_OAUTH_REFRESH_TOKEN_DAYS), ends)
    access = ACCESS_PREFIX + secrets.token_urlsafe(32)
    refresh = REFRESH_PREFIX + secrets.token_urlsafe(32)
    db.add(OAuthToken(
        id=uuid.uuid4(), grant_id=grant.id, kind=KIND_ACCESS, token_hash=hash_token(access),
        scopes=list(access_scopes), issued_at=now, expires_at=access_until,
    ))
    # A refresh token always carries what the connection has: a narrower access token narrows itself only.
    db.add(OAuthToken(
        id=uuid.uuid4(), grant_id=grant.id, kind=KIND_REFRESH, token_hash=hash_token(refresh),
        scopes=list(grant.scopes), issued_at=now, expires_at=refresh_until,
    ))
    await db.flush()
    return IssuedTokens(access, refresh, max(0, int((access_until - now).total_seconds())), access_scopes)


def _verifier_matches(verifier: Optional[str], challenge: str) -> bool:
    if not verifier or not _VERIFIER.fullmatch(verifier):
        return False
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return hmac.compare_digest(digest, challenge)


def _check_resource(asked: Optional[str], granted: str) -> None:
    if asked and oauth_settings.canonical_resource(asked) != granted:
        raise OAuthError("invalid_target", "This sign-in was for another resource")
    if granted not in oauth_settings.resources(settings):
        raise OAuthError("invalid_target", "TestLookup no longer issues tokens for this resource")


async def exchange_code(
    db: AsyncSession, *, code: Optional[str], client_id: Optional[str], redirect_uri: Optional[str],
    verifier: Optional[str], resource: Optional[str],
) -> IssuedTokens:
    """An approved code for the first pair of tokens. Works once; a second use ends what the first created."""
    dead = OAuthError("invalid_grant", "The authorization code is not valid")
    if not code or not code.startswith(CODE_PREFIX):
        raise dead
    by_hash = select(OAuthAuthorizationCode, OAuthClient).join(
        OAuthClient, OAuthClient.id == OAuthAuthorizationCode.client_pk
    ).where(OAuthAuthorizationCode.code_hash == hash_token(code))
    found = (await db.execute(by_hash)).first()
    if found is None:
        raise dead
    await _lock_person(db, found[0].user_id)
    found = (await db.execute(by_hash.execution_options(populate_existing=True))).first()
    if found is None:  # the person, the project or the client was removed while this waited
        raise dead
    row, client = found
    now = _now()
    if row.used_at is not None:
        if row.grant_id is not None:
            await _end_for_replay(db, row.grant_id, reason=ENDED_CODE_REPLAY)
        raise dead
    if _aware(row.expires_at) <= now:
        raise dead
    if client.client_id != client_id or not clients.is_admitted(client):
        raise dead
    if redirect_uri != row.redirect_uri or not _verifier_matches(verifier, row.code_challenge):
        raise dead
    _check_resource(resource, row.resource)
    # The check and the mark are one statement: two requests with one code cannot both pass it.
    claimed = await db.execute(
        update(OAuthAuthorizationCode)
        .where(OAuthAuthorizationCode.id == row.id, OAuthAuthorizationCode.used_at.is_(None))
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    )
    if int(getattr(claimed, "rowcount", 0) or 0) != 1:
        raise dead
    if await _person(db, row.user_id, row.project_id) is None:
        raise dead
    grant = OAuthGrant(
        id=uuid.uuid4(), user_id=row.user_id, project_id=row.project_id, client_pk=row.client_pk,
        scopes=list(row.scopes), resource=row.resource, approved_at=row.created_at,
        expires_at=_aware(row.created_at) + timedelta(days=settings.MCP_OAUTH_GRANT_MAX_DAYS), last_used_at=now,
        client_address=row.client_address, client_agent=row.client_agent,
    )
    db.add(grant)
    await db.flush()
    await db.execute(
        update(OAuthAuthorizationCode).where(OAuthAuthorizationCode.id == row.id).values(grant_id=grant.id)
        .execution_options(synchronize_session=False)
    )
    return await _issue(db, grant, access_scopes=tuple(grant.scopes), now=now)


async def refresh(
    db: AsyncSession, *, refresh_token: Optional[str], client_id: Optional[str], scope: Optional[str],
    resource: Optional[str],
) -> IssuedTokens:
    """A refresh token for a new pair. The old one stops working; used again, it ends the connection."""
    dead = OAuthError("invalid_grant", "The refresh token is not valid")
    if not refresh_token or not refresh_token.startswith(REFRESH_PREFIX):
        raise dead
    by_hash = select(OAuthToken).where(
        OAuthToken.token_hash == hash_token(refresh_token), OAuthToken.kind == KIND_REFRESH
    )
    token = (await db.execute(by_hash)).scalar_one_or_none()
    if token is None:
        raise dead
    # Two requests with one token meet here; the second reads the first one's answer below.
    grant = (await db.execute(
        select(OAuthGrant).where(OAuthGrant.id == token.grant_id).with_for_update()
        .execution_options(populate_existing=True)
    )).scalar_one()
    token = (await db.execute(by_hash.execution_options(populate_existing=True))).scalar_one()
    now = _now()
    if token.replaced_at is not None:
        await _end_for_replay(db, grant.id, reason=ENDED_REFRESH_REPLAY)
        raise dead
    if grant.revoked_at is not None or min(_aware(token.expires_at), _aware(grant.expires_at)) <= now:
        raise dead
    client = (await db.execute(select(OAuthClient).where(OAuthClient.id == grant.client_pk))).scalar_one()
    if client.client_id != client_id or not clients.is_admitted(client):
        raise dead
    if await _person(db, grant.user_id, grant.project_id) is None:
        raise dead
    _check_resource(resource, grant.resource)
    held = tuple(grant.scopes)
    wanted = tuple(dict.fromkeys((scope or "").split())) or held
    if set(wanted) - set(held):
        raise OAuthError("invalid_scope", "A refresh cannot add permissions; connect again to change them")
    token.replaced_at = now
    grant.last_used_at = now
    return await _issue(db, grant, access_scopes=wanted, now=now)


# ── Checking a token ──────────────────────────────────────────────────────────


def proof_accepted(presented: str, *, resource: Optional[str], proof: Optional[str]) -> bool:
    """Whether a configured MCP server sent this token just now."""
    if not resource or resource not in oauth_settings.resources(settings):
        return False
    return proof_is_valid(
        proof, keys=oauth_settings.proof_keys(settings), resource=resource, presented=presented
    )


async def accept(
    db: AsyncSession, presented: str, *, resource: Optional[str], proof: Optional[str],
) -> AcceptedToken:
    """The one place that says whether an access token may be used, asked on every request.

    ``resource`` and ``proof`` are the MCP server's headers. Every condition is
    read from the database each time, so whatever changed since the token was
    issued (the connection, the person, their membership, the client, the
    operator's settings) applies to the next request.
    """
    if not settings.MCP_OAUTH_ENABLED:
        raise TokenRefused("invalid_token", "OAuth sign-in is off")
    if not proof_accepted(presented, resource=resource, proof=proof):
        raise TokenRefused("invalid_token", "no valid proof from a configured MCP server")
    found = (await db.execute(
        select(OAuthToken, OAuthGrant, OAuthClient)
        .join(OAuthGrant, OAuthGrant.id == OAuthToken.grant_id)
        .join(OAuthClient, OAuthClient.id == OAuthGrant.client_pk)
        .where(OAuthToken.token_hash == hash_token(presented), OAuthToken.kind == KIND_ACCESS)
    )).first()
    if found is None:
        raise TokenRefused("invalid_token", "unknown token")
    token, grant, client = found
    now = _now()
    if grant.resource != resource:
        raise TokenRefused("invalid_token", "issued for another MCP server")
    if grant.revoked_at is not None:
        raise TokenRefused("invalid_token", "the connection was ended")
    if min(_aware(token.expires_at), _aware(grant.expires_at)) <= now:
        raise TokenRefused("expired_token", "expired")
    if not clients.is_admitted(client):
        raise TokenRefused("invalid_token", "the client is no longer allowed")
    user = await _person(db, grant.user_id, grant.project_id)
    if user is None:
        raise TokenRefused("inactive_user", "the person is inactive or no longer has the project")
    # An empty scope list means full access for a legacy API key, and the same code enforces both.
    # So: never empty, and never more than the operator offers today.
    scopes = tuple(
        name for name in oauth_settings.offered_scopes(settings) if name in token.scopes and name in grant.scopes
    )
    if not scopes:
        raise TokenRefused("invalid_token", "no permission left")
    return AcceptedToken(user, grant, client, scopes, _aware(token.issued_at), _aware(token.expires_at))


async def record_use(db: AsyncSession, grant: OAuthGrant) -> None:
    now = _now()
    if grant.last_used_at is not None and now - _aware(grant.last_used_at) < USE_RECORDED_EVERY:
        return
    await db.execute(
        update(OAuthGrant).where(OAuthGrant.id == grant.id).values(last_used_at=now)
        .execution_options(synchronize_session=False)
    )


# ── Ending ────────────────────────────────────────────────────────────────────


async def _lock_person(db: AsyncSession, user_id: uuid.UUID) -> None:
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())


async def _end(
    db: AsyncSession, grants: Sequence[OAuthGrant], *, reason: str, ended_by: Optional[uuid.UUID],
) -> int:
    now = _now()
    ended = 0
    for grant in grants:
        if grant.revoked_at is not None:
            continue
        grant.revoked_at = now
        grant.revoked_reason = reason
        grant.revoked_by_id = ended_by
        ended += 1
        _event(
            db, IdentityEventType.OAUTH_CONNECTION_ENDED, user_id=grant.user_id, actor_id=ended_by,
            detail={**_described(grant), "reason": reason},
        )
    await db.flush()
    return ended


async def _end_for_replay(db: AsyncSession, grant_id: uuid.UUID, *, reason: str) -> None:
    grant = (await db.execute(
        select(OAuthGrant).where(OAuthGrant.id == grant_id).with_for_update()
        .execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if grant is None or grant.revoked_at is not None:
        return  # already ended: a stranger cannot fill the audit log by repeating it
    _event(
        db, IdentityEventType.OAUTH_REPLAY_DETECTED, user_id=grant.user_id, actor_id=None, success=False,
        detail={**_described(grant), "reason": reason},
    )
    logger.warning("oauth_replay_detected", connection_id=str(grant.id), user_id=str(grant.user_id), reason=reason)
    await _end(db, [grant], reason=reason, ended_by=None)


async def end_connection(
    db: AsyncSession, grant_id: uuid.UUID, *, reason: str, ended_by: Optional[uuid.UUID],
) -> bool:
    grant = (await db.execute(
        select(OAuthGrant).where(OAuthGrant.id == grant_id).with_for_update()
        .execution_options(populate_existing=True)
    )).scalar_one_or_none()
    return grant is not None and await _end(db, [grant], reason=reason, ended_by=ended_by) == 1


async def end_connections_of_person(
    db: AsyncSession, user_id: uuid.UUID, *, reason: str, ended_by: Optional[uuid.UUID] = None,
    project_id: Optional[uuid.UUID] = None,
) -> int:
    """End every connection of a person, or those to one project. Returns how many; the caller commits.

    Approvals still waiting to be exchanged are voided with them: a code is
    good for sixty seconds, and the connection it would open must not come
    after a password reset.
    """
    await _lock_person(db, user_id)
    codes = [OAuthAuthorizationCode.user_id == user_id, OAuthAuthorizationCode.used_at.is_(None)]
    grants = [OAuthGrant.user_id == user_id, OAuthGrant.revoked_at.is_(None)]
    if project_id is not None:
        codes.append(OAuthAuthorizationCode.project_id == project_id)
        grants.append(OAuthGrant.project_id == project_id)
    await db.execute(
        update(OAuthAuthorizationCode).where(*codes).values(used_at=_now())
        .execution_options(synchronize_session=False)
    )
    live = (await db.execute(
        select(OAuthGrant).where(*grants).with_for_update().execution_options(populate_existing=True)
    )).scalars().all()
    return await _end(db, live, reason=reason, ended_by=ended_by)


async def end_connections_of_client(db: AsyncSession, client: OAuthClient, *, ended_by: uuid.UUID) -> int:
    live = (await db.execute(
        select(OAuthGrant).where(OAuthGrant.client_pk == client.id, OAuthGrant.revoked_at.is_(None))
        .with_for_update().execution_options(populate_existing=True)
    )).scalars().all()
    return await _end(db, live, reason=ENDED_CLIENT_DISABLED, ended_by=ended_by)


async def end_by_token(db: AsyncSession, presented: Optional[str], *, client_id: Optional[str]) -> None:
    """RFC 7009: either token ends the whole connection. An unknown token is not an error."""
    if not presented:
        raise OAuthError("invalid_request", "token is missing")
    found = (await db.execute(
        select(OAuthToken.grant_id, OAuthClient.client_id)
        .join(OAuthGrant, OAuthGrant.id == OAuthToken.grant_id)
        .join(OAuthClient, OAuthClient.id == OAuthGrant.client_pk)
        .where(OAuthToken.token_hash == hash_token(presented))
    )).first()
    if found is None:
        return
    if client_id and client_id != found.client_id:
        raise OAuthError("invalid_client", "The token was issued to another client")
    await end_connection(db, found.grant_id, reason=ENDED_BY_CLIENT, ended_by=None)


# ── Listing ───────────────────────────────────────────────────────────────────

MAX_LISTED = 200


def settings_allow(grant: OAuthGrant, client: OAuthClient) -> bool:
    """Whether the operator's settings still let the connection work.

    A setting the operator takes back does not end a connection; :func:`accept`
    refuses its tokens for as long as the setting says so.
    """
    return (
        clients.is_admitted(client)
        and grant.resource in oauth_settings.resources(settings)
        and not set(oauth_settings.offered_scopes(settings)).isdisjoint(grant.scopes or [])
    )


def _listed(grant: OAuthGrant, client: OAuthClient, project_name: str) -> dict[str, Any]:
    return {
        "id": grant.id,
        "client_name": client.name,
        "client_host": clients.host_of(client),
        "project_id": grant.project_id,
        "project_name": project_name,
        "scopes": list(grant.scopes or []),
        "resource": grant.resource,
        "resource_host": urlsplit(grant.resource).hostname or grant.resource,
        "approved_at": _aware(grant.approved_at),
        "expires_at": _aware(grant.expires_at),
        "last_used_at": _aware(grant.last_used_at) if grant.last_used_at else None,
        "client_address": grant.client_address,
        "user_agent": grant.client_agent,
    }


async def live_connections(db: AsyncSession, user_id: uuid.UUID) -> list[dict[str, Any]]:
    """A person's live connections, latest approval first."""
    rows = (await db.execute(
        select(OAuthGrant, OAuthClient, Project.name)
        .join(OAuthClient, OAuthClient.id == OAuthGrant.client_pk)
        .join(Project, Project.id == OAuthGrant.project_id)
        .where(OAuthGrant.user_id == user_id, OAuthGrant.revoked_at.is_(None), OAuthGrant.expires_at > _now())
        .order_by(OAuthGrant.approved_at.desc(), OAuthGrant.id)
        .limit(MAX_LISTED)
    )).all()
    return [_listed(grant, client, project_name) for grant, client, project_name in rows]


async def everyones_live_connections(
    db: AsyncSession, *, q: Optional[str], page: int, page_size: int,
) -> tuple[list[dict[str, Any]], int]:
    """One page of everybody's live connections, latest approval first, and how many match in all.

    ``q`` is looked for in what the list shows: the person, the project, and the assistant's name and address.
    """
    filters = [OAuthGrant.revoked_at.is_(None), OAuthGrant.expires_at > _now()]
    needle = (q or "").strip()
    if needle:
        pattern = f"%{escape_like(needle)}%"
        filters.append(or_(*(
            column.ilike(pattern, escape="\\")
            for column in (User.username, User.full_name, Project.name, OAuthClient.name, OAuthClient.client_id)
        )))

    def joined(*columns: Any) -> Any:
        return (
            select(*columns).select_from(OAuthGrant)
            .join(OAuthClient, OAuthClient.id == OAuthGrant.client_pk)
            .join(Project, Project.id == OAuthGrant.project_id)
            .join(User, User.id == OAuthGrant.user_id)
            .where(*filters)
        )

    total = int((await db.execute(joined(func.count()))).scalar_one())
    rows = (await db.execute(
        joined(OAuthGrant, OAuthClient, Project.name, User.username, User.full_name)
        .order_by(OAuthGrant.approved_at.desc(), OAuthGrant.id)
        .offset((page - 1) * page_size).limit(page_size)
    )).all()
    return [
        {
            **_listed(grant, client, project_name),
            "user_id": grant.user_id, "username": username, "full_name": full_name,
            "is_allowed": settings_allow(grant, client),
        }
        for grant, client, project_name, username, full_name in rows
    ], total


async def live_connection_counts(db: AsyncSession) -> dict[uuid.UUID, int]:
    rows = await db.execute(
        select(OAuthGrant.client_pk, func.count())
        .where(OAuthGrant.revoked_at.is_(None), OAuthGrant.expires_at > _now())
        .group_by(OAuthGrant.client_pk)
    )
    return {client_pk: int(count) for client_pk, count in rows.all()}
