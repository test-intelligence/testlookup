"""Unregistered dependency for the separate assistant listener only.

No JWT decoding or header-derived identity. The future bridge adapter verifies
the internal credential, pinned mTLS peer and current upstream grant locally.
It must reject any unverified input and return only the typed result below.
Nothing here accepts an external token on a business route, reads a cookie,
or authorizes returning data before the separate durable audit requirement.
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import time
from uuid import UUID

from app.core import credential_context
from app.services import assistant_audit
from app.services.assistant_grants import READ, Binding, Denied, require_audit_ready, require_grant
from fastapi import HTTPException, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

ROOT = "/internal/assistant/research/"
RECORD = re.compile(ROOT + r"records/(run|test)/([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})")
BRIDGE = "urn:testlookup:assistant-bridge"
API = "urn:testlookup:assistant-api"


@dataclass(frozen=True, slots=True)
class Policy:
    issuer: str
    resource: str
    clients: frozenset[str]
    workloads: frozenset[str]
    version: int
    enabled: bool = False
    export_enabled: bool = False
    offline: bool = True


@dataclass(frozen=True, slots=True, repr=False)
class VerifiedDelegation:
    """Output of a trusted verifier only. Never construct from request JSON."""

    binding: Binding
    grant_id: UUID
    provider_binding: UUID
    version: int
    jti: UUID
    issuer: str
    audience: str
    token_type: str
    issued: int
    expires: int
    upstream_expires: int
    workload: str
    peer_thumbprint: str
    confirmation: str
    upstream_active: bool
    assurance_current: bool
    source_receipt: bytes | None = None


@dataclass(frozen=True, slots=True, repr=False)
class ReadScope:
    user_id: UUID
    project_id: UUID
    grant_id: UUID
    client_id: str
    policy_version: int
    action: str
    record_kind: str | None = None
    record_id: UUID | None = None


def _operation(request: Request):
    path = request.scope["path"]
    if (
        request.method != "GET"
        or request.scope.get("raw_path") != path.encode()
        or request.scope.get("root_path")
        or request.scope.get("scheme") != "https"
    ):
        raise Denied
    if any(
        k.lower()
        in {
            "cookie",
            "x-api-key",
            "proxy-authorization",
            "x-project-id",
            "x-user-id",
            "x-grant-id",
            "x-client-id",
            "x-forwarded-client-cert",
            "x-http-method-override",
            "transfer-encoding",
        }
        or k.lower().startswith("x-testlookup-")
        for k in request.headers
    ):
        raise Denied
    if request.headers.getlist("content-length") not in ([], ["0"]):
        raise Denied
    auth = request.headers.getlist("authorization")
    if len(auth) != 1 or not re.fullmatch(r"Bearer [A-Za-z0-9._~-]{1,8192}", auth[0]):
        raise Denied
    if path == ROOT + "search":
        items = request.query_params.multi_items()
        if len(items) != 1 or items[0][0] != "q":
            raise Denied
        q = items[0][1]
        if not q.strip() or len(q) > 512 or any(ord(c) < 32 for c in q):
            raise Denied
        return "search", None, None
    match = RECORD.fullmatch(path)
    if not match or request.scope.get("query_string"):
        raise Denied
    return "fetch", match[1], UUID(match[2])


def _check(proof: VerifiedDelegation, policy: Policy, now: int):
    if type(proof) is not VerifiedDelegation or type(proof.binding) is not Binding:
        raise Denied
    b = proof.binding
    if not (
        proof.issuer == BRIDGE
        and proof.audience == API
        and proof.token_type == "assistant_delegation"
        and proof.upstream_active is True
        and proof.assurance_current is True
        and type(policy.workloads) is frozenset
        and type(policy.clients) is frozenset
        and type(proof.workload) is str
        and type(b.client_id) is str
        and type(b.subject) is str
        and proof.workload
        and proof.workload in policy.workloads
        and isinstance(proof.peer_thumbprint, str)
        and re.fullmatch(r"[A-Za-z0-9_-]{43}", proof.peer_thumbprint)
        and proof.confirmation == proof.peer_thumbprint
        and b.scope == READ
        and b.resource == policy.resource
        and b.issuer == policy.issuer
        and b.client_id
        and b.client_id in policy.clients
        and type(proof.version) is int
        and proof.version == 1
        and type(policy.version) is int
        and b.policy_version == policy.version
        and all(
            type(x) is UUID and x.int
            for x in (proof.grant_id, proof.provider_binding, proof.jti, b.project_id, b.user_id, b.link_id)
        )
        and all(type(x) is int for x in (proof.issued, proof.expires, proof.upstream_expires))
        and proof.issued <= now < proof.expires <= proof.upstream_expires
        and proof.expires - proof.issued <= 60
    ):
        raise Denied


def research_dependency(
    *,
    engine: AsyncEngine,
    policy: Callable[[], Policy],
    verify: Callable[[Request], Awaitable[VerifiedDelegation]],
):
    """Use on dedicated research routes. Run recheck after work and before audit/egress."""

    async def check(
        request: Request, previous: VerifiedDelegation | None = None, expected=None, request_id=None, size=0
    ):
        try:
            cfg = policy()
            if (
                credential_context.current() is not None
                or type(cfg) is not Policy
                or cfg.enabled is not True
                or cfg.export_enabled is not True
                or cfg.offline is not False
            ):
                raise Denied
            action, kind, record_id = _operation(request)
            if previous is None:
                # Reject bodies even when the transport omitted Content-Length.
                async for chunk in request.stream():
                    if chunk:
                        raise Denied
            proof = await verify(request)
            _check(proof, cfg, int(time()))
            if previous is not None and proof != previous:
                raise Denied
            async with engine.begin() as db:
                project = await require_grant(
                    db,
                    proof.binding,
                    grant_id=proof.grant_id,
                    version=proof.version,
                    provider_binding=proof.provider_binding,
                )
                # A rotation may commit after signature verification. Lock the
                # exact source receipt through the read decision, in user-first order.
                if proof.source_receipt is not None:
                    if (
                        type(proof.source_receipt) is not bytes
                        or len(proof.source_receipt) != 32
                        or not await db.scalar(
                            text("""SELECT 1 FROM assistant_protocol_receipt WHERE kind='access'
                        AND digest=:d AND grant_id=:g AND spent_at IS NULL
                        AND expires_at>clock_timestamp() FOR SHARE"""),
                            dict(d=proof.source_receipt, g=proof.grant_id),
                        )
                    ):
                        raise Denied
                scope = ReadScope(
                    proof.binding.user_id,
                    project,
                    proof.grant_id,
                    proof.binding.client_id,
                    cfg.version,
                    action,
                    kind,
                    record_id,
                )
                if previous is not None:
                    if expected != scope or policy() != cfg:
                        raise Denied
                    _check(proof, cfg, int(time()))
                    # Hold live authority locks until the access decision commits.
                    await assistant_audit.decision(
                        db, scope=scope, request_id=request_id, size=size, outcome="authorized"
                    )
                    await require_audit_ready(db)
                    if policy() != cfg:
                        raise Denied
                    _check(proof, cfg, int(time()))
            # The audit commit can yield while workload pins, provider or verifier
            # keys change. Revalidate the bound credential outside the write
            # transaction, then return without another await before serialization.
            if previous is not None and proof.source_receipt is not None:
                final = await verify(request)
                _check(final, cfg, int(time()))
                if final != proof:
                    raise Denied
            if cfg != policy():
                raise Denied
            _check(proof, cfg, int(time()))
            return proof, scope
        except Denied:
            raise HTTPException(403, "Access denied") from None
        except (SQLAlchemyError, OSError, TimeoutError):
            raise HTTPException(503, "Authority unavailable") from None

    async def authorize(request: Request):
        proof, scope = await check(request)

        async def recheck(*, request_id: UUID, size: int):
            await check(request, proof, scope, request_id, size)

        return scope, recheck

    return authorize
