"""OAuth sign-in for assistants: the authorization server's routes.

Two routers. ``public_router`` is what an assistant's servers call without a
TestLookup sign-in: the metadata, and the token, revocation and introspection
endpoints, where the credential is the code, the token or the MCP server's
proof. ``router`` is what the consent page and the account pages call, for a
signed-in person only.

Every route answers 404 unless ``MCP_OAUTH_ENABLED`` is on. See
``docs/architecture/mcp-oauth-design.md``.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

import structlog
from fastapi import APIRouter, Depends, Form, Header, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import oauth_settings
from app.core.config import settings
from app.core.deps import CREDENTIAL_KIND_JWT, credential_kind, require_role, resolve_project_scope
from app.db.postgres import get_db
from app.models.postgres import IdentityEvent, IdentityEventType, OAuthClient, OAuthGrant, User, UserRole
from app.services.mcp_write_approval_service import ApprovalRefused, require_fresh_factor
from app.services.oauth import authorization, clients, connections
from app.services.oauth.errors import OAuthError, PageRefusal
from app.services.oauth.proof import PROOF_HEADER, RESOURCE_HEADER

logger = structlog.get_logger(__name__)

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
#: Longer than any code, verifier or token; a longer form value is refused before it is hashed or looked up.
_MAX_FORM_VALUE = 2048


async def _oauth_is_on() -> None:
    """404 while the feature is off. A demo shares one account between everyone, so it never has it."""
    if not settings.MCP_OAUTH_ENABLED or settings.DEMO_MODE:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


public_router = APIRouter(tags=["OAuth"], dependencies=[Depends(_oauth_is_on)])
router = APIRouter(prefix="/api/v1/oauth", tags=["OAuth"], dependencies=[Depends(_oauth_is_on)])


# ── Who may decide ────────────────────────────────────────────────────────────

SESSION_REQUIRED = {
    "code": "session_required",
    "message": "Sign in to TestLookup in a browser for this. An API key or an assistant's connection cannot do it.",
}


async def signed_in_person(current_user: User = Depends(require_role(UserRole.VIEWER))) -> User:
    """Anyone who signed in themselves. An API key and an OAuth token are refused, whatever their scopes.

    ``== CREDENTIAL_KIND_JWT``, so an unknown credential is refused too. A
    session that must change its password first is already refused by the
    dependency underneath, and an AI agent holds no session.
    """
    if credential_kind(current_user) != CREDENTIAL_KIND_JWT:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=SESSION_REQUIRED)
    return current_user


_administrator = require_role(UserRole.ADMIN)


async def signed_in_administrator(current_user: User = Depends(_administrator)) -> User:
    if credential_kind(current_user) != CREDENTIAL_KIND_JWT:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=SESSION_REQUIRED)
    return current_user


# ── What an assistant's servers call ──────────────────────────────────────────


@public_router.get("/.well-known/oauth-authorization-server")
async def authorization_server_metadata() -> dict[str, Any]:
    """Where an MCP client signs a person in (RFC 8414)."""
    issuer = oauth_settings.issuer(settings)
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/oauth/authorize",
        "token_endpoint": f"{issuer}/api/v1/oauth/token",
        "revocation_endpoint": f"{issuer}/api/v1/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": list(oauth_settings.offered_scopes(settings)),
        "client_id_metadata_document_supported": bool(oauth_settings.client_id_hosts(settings)),
        "authorization_response_iss_parameter_supported": True,
    }


class OAuthTokenOut(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int
    refresh_token: str
    scope: str


def _oauth_error(exc: OAuthError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code, content={"error": exc.error, "error_description": exc.description},
        headers=_NO_STORE,
    )


def _within_length(*values: Optional[str]) -> None:
    if any(value is not None and len(value) > _MAX_FORM_VALUE for value in values):
        raise OAuthError("invalid_request", "A parameter is too long")


@public_router.post("/api/v1/oauth/token", response_model=OAuthTokenOut, operation_id="oauth_token")
async def issue_tokens(
    grant_type: Optional[str] = Form(None),
    code: Optional[str] = Form(None),
    redirect_uri: Optional[str] = Form(None),
    client_id: Optional[str] = Form(None),
    code_verifier: Optional[str] = Form(None),
    refresh_token: Optional[str] = Form(None),
    scope: Optional[str] = Form(None),
    resource: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """Exchange an authorization code, or a refresh token, for a new pair of tokens."""
    try:
        _within_length(code, redirect_uri, client_id, code_verifier, refresh_token, scope, resource)
        if grant_type == "authorization_code":
            issued = await connections.exchange_code(
                db, code=code, client_id=client_id, redirect_uri=redirect_uri, verifier=code_verifier,
                resource=resource,
            )
        elif grant_type == "refresh_token":
            issued = await connections.refresh(
                db, refresh_token=refresh_token, client_id=client_id, scope=scope, resource=resource,
            )
        else:
            raise OAuthError("unsupported_grant_type", "Use authorization_code or refresh_token")
    except OAuthError as exc:
        # A replay ends the connection before it is refused: that must be kept, not rolled back.
        await db.commit()
        logger.info("oauth_token_refused", error=exc.error, grant_type=(grant_type or "")[:40])
        return _oauth_error(exc)
    await db.commit()
    body = OAuthTokenOut(
        access_token=issued.access_token, expires_in=issued.expires_in, refresh_token=issued.refresh_token,
        scope=" ".join(issued.scopes),
    )
    return JSONResponse(content=body.model_dump(), headers=_NO_STORE)


@public_router.post("/api/v1/oauth/revoke", operation_id="oauth_revoke")
async def revoke_token(
    token: Optional[str] = Form(None),
    client_id: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """The client disconnects (RFC 7009). Either token ends the whole connection."""
    try:
        _within_length(token, client_id)
        await connections.end_by_token(db, token, client_id=client_id)
    except OAuthError as exc:
        return _oauth_error(exc)
    await db.commit()
    return JSONResponse(content={}, headers=_NO_STORE)


@public_router.post("/api/v1/oauth/introspect", operation_id="oauth_introspect")
async def introspect_token(
    token: Optional[str] = Form(None),
    x_mcp_resource: Optional[str] = Header(None, alias=RESOURCE_HEADER),
    x_mcp_resource_proof: Optional[str] = Header(None, alias=PROOF_HEADER),
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """What an access token is worth right now (RFC 7662). For the MCP server, which proves itself in the headers."""
    presented = token or ""
    if len(presented) > _MAX_FORM_VALUE or not connections.proof_accepted(
        presented, resource=x_mcp_resource, proof=x_mcp_resource_proof
    ):
        logger.warning("oauth_introspection_without_proof")
        return _oauth_error(OAuthError(
            "invalid_client", "This is not a configured MCP server, or its shared secret or clock is wrong",
            status_code=401,
        ))
    try:
        found = await connections.accept(db, presented, resource=x_mcp_resource, proof=x_mcp_resource_proof)
    except connections.TokenRefused as exc:
        logger.info("oauth_token_inactive", why=exc.why)
        return JSONResponse(content={"active": False}, headers=_NO_STORE)
    await connections.record_use(db, found.grant)
    await db.commit()
    return JSONResponse(
        headers=_NO_STORE,
        content={
            "active": True,
            "token_type": "Bearer",
            "iss": oauth_settings.issuer(settings),
            "aud": found.grant.resource,
            "sub": str(found.user.id),
            "username": found.user.username,
            "role": str(getattr(found.user.role, "value", found.user.role)),
            "client_id": found.client.client_id,
            "client_name": found.client.name,
            "scope": " ".join(found.scopes),
            "iat": int(found.issued_at.timestamp()),
            "exp": int(found.expires_at.timestamp()),
            "connection_id": str(found.grant.id),
            "project_id": str(found.grant.project_id),
        },
    )


# ── The consent page ──────────────────────────────────────────────────────────


class ReviewIn(BaseModel):
    """The query of ``/oauth/authorize``, passed on by the page as it arrived."""

    client_id: str = Field(min_length=1, max_length=clients.MAX_CLIENT_ID_LENGTH)
    redirect_uri: str = Field(min_length=1, max_length=clients.MAX_REDIRECT_LENGTH)
    response_type: Optional[str] = Field(default=None, max_length=100)
    code_challenge: Optional[str] = Field(default=None, max_length=200)
    code_challenge_method: Optional[str] = Field(default=None, max_length=20)
    scope: Optional[str] = Field(default=None, max_length=1000)
    resource: Optional[str] = Field(default=None, max_length=500)
    state: Optional[str] = Field(default=None, max_length=4096)

    def as_request(self) -> authorization.AuthorizationRequest:
        return authorization.AuthorizationRequest(**self.model_dump(include=set(ReviewIn.model_fields)))


class ConsentDecisionIn(ReviewIn):
    decision: Literal["approved", "refused"]
    project_id: Optional[uuid.UUID] = None
    scopes: list[str] = Field(default_factory=list, max_length=10)
    mfa_code: Optional[str] = Field(default=None, max_length=12)
    recovery_code: Optional[str] = Field(default=None, max_length=64)


class ConsentProject(BaseModel):
    id: uuid.UUID
    name: str


class ConsentDetails(BaseModel):
    client_name: str
    #: The host the client's identity comes from; empty for one an administrator registered.
    client_host: Optional[str] = None
    redirect_host: str
    redirect_is_loopback: bool
    resource: str
    account: str
    account_name: Optional[str] = None
    projects: list[ConsentProject]
    scopes: list[str]
    access_ends_after_days: int
    mfa_required: bool


class ReviewOut(BaseModel):
    """What to show, or where to send the browser when the request itself is wrong. Exactly one is set."""

    consent: Optional[ConsentDetails] = None
    redirect_to: Optional[str] = None


class ConsentDecisionOut(BaseModel):
    redirect_to: str


def _shown(exc: PageRefusal) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})


async def _client_for(db: AsyncSession, client_id: str) -> OAuthClient:
    client = await clients.usable_or_none(db, client_id)
    if client is not None:
        return client
    # Give the database connection back first: the pool is small, and a slow host may take seconds to answer.
    await db.commit()
    document = await clients.fetch_document(client_id)
    client = await clients.store_document(db, document)
    await db.commit()
    return client


async def _checked(db: AsyncSession, body: ReviewIn) -> tuple[OAuthClient, authorization.AuthorizationRequest]:
    """The checks whose failure is shown on the page. Past them the redirect address may receive an answer."""
    request = body.as_request()
    try:
        client = await _client_for(db, request.client_id)
        authorization.require_redirect(client, request.redirect_uri)
    except PageRefusal as exc:
        logger.info("oauth_request_refused", code=exc.code)
        raise _shown(exc) from None
    return client, request


def _error_address(request: authorization.AuthorizationRequest, exc: OAuthError) -> str:
    return authorization.answer_address(
        request.redirect_uri, state=request.state, error=exc.error, error_description=exc.description
    )


@router.post("/authorize/review", response_model=ReviewOut)
async def review_authorization(
    body: ReviewIn, db: AsyncSession = Depends(get_db), current_user: User = Depends(signed_in_person),
) -> ReviewOut:
    """Check an assistant's sign-in request and say what the person is being asked."""
    client, request = await _checked(db, body)
    try:
        checked = authorization.check(client, request)
    except OAuthError as exc:
        return ReviewOut(redirect_to=_error_address(request, exc))
    projects = await connections.projects_for(db, current_user)
    return ReviewOut(consent=ConsentDetails(
        client_name=client.name,
        client_host=clients.host_of(client),
        redirect_host=checked.redirect_host,
        redirect_is_loopback=checked.redirect_is_loopback,
        resource=checked.resource,
        account=current_user.email or current_user.username,
        account_name=current_user.full_name,
        projects=[ConsentProject(id=project.id, name=project.name) for project in projects],
        scopes=list(checked.scopes),
        access_ends_after_days=settings.MCP_OAUTH_GRANT_MAX_DAYS,
        mfa_required=bool(current_user.mfa_enabled),
    ))


_FACTOR_MESSAGES = {
    "approval_factor_required": "Enter one code from your authenticator app, or one recovery code.",
    "approval_factor_invalid": "That code is wrong or was already used.",
    "approval_factor_locked": "Your account is locked for a while after too many wrong codes.",
    "approval_factor_unavailable": "Your authenticator could not be checked. Contact an administrator.",
    "approval_mfa_required": "Your two-factor authentication changed while this page was open. Reload the page.",
}


async def _require_second_factor(db: AsyncSession, user: User, body: ConsentDecisionIn) -> None:
    """An account with MFA enters a fresh code to connect an assistant.

    A script running in the page holds the person's session. It does not hold
    their authenticator, so it cannot approve a connection by itself.
    """
    if not user.mfa_enabled:
        return
    try:
        await require_fresh_factor(
            db, user, code=body.mfa_code, recovery_code=body.recovery_code,
            ip_address=connections.request_address(), reason="oauth_consent",
        )
    except ApprovalRefused as exc:
        answered = exc.status_code
        if exc.code == "approval_factor_invalid":
            await db.commit()  # keep the failed-attempt count that leads to the lock-out
            # Not 401: to the web app that means an expired session, and it would refresh the session and
            # send the same wrong code again, so one typing mistake would count twice towards the lock-out.
            answered = status.HTTP_422_UNPROCESSABLE_ENTITY
        raise HTTPException(
            status_code=answered,
            detail={"code": exc.code, "message": _FACTOR_MESSAGES.get(exc.code, "The code was not accepted.")},
        ) from None


async def _require_own_project(db: AsyncSession, user: User, project_id: Optional[uuid.UUID]) -> uuid.UUID:
    """The project must be one the page offered: the person's own, and active."""
    if project_id is not None:
        await resolve_project_scope(db, user, str(project_id))
        if project_id in {project.id for project in await connections.projects_for(db, user)}:
            return project_id
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={"code": "project_required", "message": "Choose one of your projects."},
    )


@router.post("/authorize/decision", response_model=ConsentDecisionOut)
async def decide_authorization(
    body: ConsentDecisionIn, db: AsyncSession = Depends(get_db), current_user: User = Depends(signed_in_person),
) -> ConsentDecisionOut:
    """Record the person's answer and say where to send the browser."""
    client, request = await _checked(db, body)
    try:
        checked = authorization.check(client, request)
        if body.decision == "refused":
            connections.record_refusal(db, user=current_user, request=checked)
            await db.commit()
            raise OAuthError("access_denied", "The person refused the connection")
        project_id = await _require_own_project(db, current_user, body.project_id)
        await _require_second_factor(db, current_user, body)
        code = await connections.approve(
            db, user=current_user, request=checked, project_id=project_id, scopes=body.scopes,
        )
    except OAuthError as exc:
        return ConsentDecisionOut(redirect_to=_error_address(request, exc))
    await db.commit()
    return ConsentDecisionOut(redirect_to=authorization.answer_address(request.redirect_uri, state=request.state, code=code))


# ── Connections ───────────────────────────────────────────────────────────────


class ConnectionOut(BaseModel):
    id: uuid.UUID
    client_name: str
    client_host: Optional[str] = None
    project_id: uuid.UUID
    project_name: str
    scopes: list[str]
    resource: str
    resource_host: str
    approved_at: datetime
    expires_at: datetime
    last_used_at: Optional[datetime] = None
    client_address: Optional[str] = None
    user_agent: Optional[str] = None


class ConnectionsOut(BaseModel):
    connections: list[ConnectionOut]


class PersonsConnectionOut(ConnectionOut):
    user_id: uuid.UUID
    username: str
    full_name: Optional[str] = None
    #: False when the operator's settings no longer admit it: its requests are refused, although it has not ended.
    is_allowed: bool


class EveryonesConnectionsOut(BaseModel):
    connections: list[PersonsConnectionOut]
    #: How many match, across every page.
    total: int


@router.get("/grants", response_model=ConnectionsOut)
async def list_connections(
    user_id: Optional[uuid.UUID] = Query(None, description="Whose connections; only an administrator may name someone else"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(signed_in_person),
) -> ConnectionsOut:
    """The assistants connected as you; for an administrator, as anyone."""
    whose = user_id or current_user.id
    if whose != current_user.id and not connections.is_administrator(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can list only your own connections")
    return ConnectionsOut(connections=[ConnectionOut(**row) for row in await connections.live_connections(db, whose)])


class ConnectDetailsOut(BaseModel):
    #: The public address of each MCP server a connection may be made to: what a person pastes into an assistant.
    server_addresses: list[str]
    #: What a connection may be given here; reading is always among them.
    scopes: list[str]
    #: A connection ends this long after it was approved, however much it is used.
    ends_after_days: int
    #: A connection that is not used for this long ends too.
    ends_after_unused_days: int


@router.get("/connect-details", response_model=ConnectDetailsOut)
async def connect_details(_current_user: User = Depends(signed_in_person)) -> ConnectDetailsOut:
    """What a person needs to connect their own assistant: the address to paste, and what a connection gets.

    The addresses are the operator's ``MCP_OAUTH_RESOURCES``, the same list a token is checked against, so the
    page never shows an address a sign-in would be refused for. Like every route here it is a 404 while signing
    in from an assistant is off. Any signed-in person may read it; an API key or an assistant's token may not.
    """
    # activity: none -- reads four settings; nothing is stored or changed
    return ConnectDetailsOut(
        server_addresses=oauth_settings.resources(settings),
        scopes=list(oauth_settings.offered_scopes(settings)),
        ends_after_days=settings.MCP_OAUTH_GRANT_MAX_DAYS,
        ends_after_unused_days=settings.MCP_OAUTH_REFRESH_TOKEN_DAYS,
    )


@router.get("/connections", response_model=EveryonesConnectionsOut)
async def list_everyones_connections(
    q: Optional[str] = Query(
        None, max_length=100, description="Case-insensitive part of the person's, the project's or the assistant's name",
    ),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(signed_in_administrator),
) -> EveryonesConnectionsOut:
    """Every assistant connected as anybody, latest first. ``DELETE /grants/{id}`` ends one. Requires ADMIN."""
    rows, total = await connections.everyones_live_connections(db, q=q, page=page, page_size=page_size)
    return EveryonesConnectionsOut(connections=[PersonsConnectionOut(**row) for row in rows], total=total)


@router.delete("/grants/{grant_id}", status_code=204)
async def end_connection(
    grant_id: uuid.UUID, db: AsyncSession = Depends(get_db), current_user: User = Depends(signed_in_person),
) -> None:
    """Disconnect an assistant. Its next request is refused."""
    owner = (await db.execute(select(OAuthGrant.user_id).where(OAuthGrant.id == grant_id))).scalar_one_or_none()
    own = owner == current_user.id
    if owner is None or not (own or connections.is_administrator(current_user)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Connection not found")
    await connections.end_connection(
        db, grant_id, ended_by=current_user.id,
        reason=connections.ENDED_BY_PERSON if own else connections.ENDED_BY_ADMINISTRATOR,
    )
    await db.commit()


# ── Clients (administrators) ──────────────────────────────────────────────────


class ClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    redirect_uris: list[str] = Field(min_length=1, max_length=20)

    @field_validator("name")
    @classmethod
    def _named(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("name must not be blank")
        return value

    @field_validator("redirect_uris")
    @classmethod
    def _usable(cls, value: list[str]) -> list[str]:
        refusals = [refusal for uri in value if (refusal := clients.registered_redirect_refusal(uri))]
        if refusals:
            raise ValueError("; ".join(refusals))
        return value


class ClientOut(BaseModel):
    id: uuid.UUID
    client_id: str
    kind: str
    #: The host its identity comes from; null for one an administrator registered.
    host: Optional[str] = None
    name: str
    redirect_uris: list[str]
    #: Those of ``redirect_uris`` the operator's settings do not allow; a sign-in cannot return there.
    refused_redirect_uris: list[str]
    is_active: bool
    #: False when the operator's lists no longer admit it, whatever ``is_active`` says.
    is_allowed: bool
    connections: int = 0
    created_at: Optional[datetime] = None


class ClientsOut(BaseModel):
    clients: list[ClientOut]


def _client_out(client: OAuthClient, live: int = 0) -> ClientOut:
    return ClientOut(
        id=client.id, client_id=client.client_id, kind=client.kind, host=clients.host_of(client), name=client.name,
        redirect_uris=list(client.redirect_uris or []), refused_redirect_uris=clients.refused_redirects(client),
        is_active=client.is_active,
        is_allowed=clients.is_admitted(client), connections=live, created_at=client.created_at,
    )


def _client_event(db: AsyncSession, kind: IdentityEventType, client: OAuthClient, actor: User, **detail: Any) -> None:
    db.add(IdentityEvent(
        event_type=kind, user_id=None, actor_id=actor.id, success=True, ip_address=connections.request_address(),
        detail={"client": str(client.id), "client_id": client.client_id, "client_name": client.name, **detail},
    ))


async def _client_or_404(db: AsyncSession, client_pk: uuid.UUID) -> OAuthClient:
    client = (await db.execute(
        select(OAuthClient).where(OAuthClient.id == client_pk).with_for_update().execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if client is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client not found")
    return client


@router.get("/clients", response_model=ClientsOut)
async def list_clients(
    db: AsyncSession = Depends(get_db), _admin: User = Depends(signed_in_administrator),
) -> ClientsOut:
    """The assistants that have asked to sign someone in, and the ones registered by hand. Requires ADMIN."""
    live = await connections.live_connection_counts(db)
    rows = (await db.execute(select(OAuthClient).order_by(OAuthClient.name, OAuthClient.id).limit(500))).scalars().all()
    return ClientsOut(clients=[_client_out(client, live.get(client.id, 0)) for client in rows])


@router.post("/clients", response_model=ClientOut, status_code=201, dependencies=[Depends(_administrator)])
async def register_client(
    body: ClientIn, db: AsyncSession = Depends(get_db), admin: User = Depends(signed_in_administrator),
) -> ClientOut:
    """Register an assistant by hand and get the client ID to type into it. Requires ADMIN.

    There is no client secret. Its redirect addresses must also be on the
    operator's list (``MCP_OAUTH_REDIRECT_URIS``) before a sign-in can use them.
    """
    client = await clients.register(db, name=body.name, redirect_uris=body.redirect_uris, created_by_id=admin.id)
    _client_event(db, IdentityEventType.OAUTH_CLIENT_REGISTERED, client, admin, redirect_uris=client.redirect_uris)
    await db.commit()
    await db.refresh(client)
    return _client_out(client)


@router.delete("/clients/{client_pk}", status_code=204, dependencies=[Depends(_administrator)])
async def disable_client(
    client_pk: uuid.UUID, db: AsyncSession = Depends(get_db), admin: User = Depends(signed_in_administrator),
) -> None:
    """Stop an assistant from signing anyone in, and end every connection made through it. Requires ADMIN."""
    client = await _client_or_404(db, client_pk)
    if client.is_active:
        client.is_active = False
        ended = await connections.end_connections_of_client(db, client, ended_by=admin.id)
        _client_event(db, IdentityEventType.OAUTH_CLIENT_DISABLED, client, admin, connections_ended=ended)
        await db.commit()


@router.post("/clients/{client_pk}/enable", response_model=ClientOut, dependencies=[Depends(_administrator)])
async def enable_client(
    client_pk: uuid.UUID, db: AsyncSession = Depends(get_db), admin: User = Depends(signed_in_administrator),
) -> ClientOut:
    """Allow a disabled assistant again. The connections that ended stay ended. Requires ADMIN."""
    client = await _client_or_404(db, client_pk)
    if not client.is_active:
        client.is_active = True
        _client_event(db, IdentityEventType.OAUTH_CLIENT_ENABLED, client, admin)
        await db.commit()
        await db.refresh(client)
    return _client_out(client)
