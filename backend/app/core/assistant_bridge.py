"""Offline private delegation contract. No routes are mounted.

Only the trusted MCP resolver may call prepare with the opaque handle digest.
The network boundary accepts a single-use random handoff. It never takes the
original bearer, its digest, caller identity, grant or project. One worker per
in-memory ticket store. Losing affinity fails closed.
"""

import asyncio
import json
import os
import re
from dataclasses import dataclass
from hashlib import sha256
from secrets import token_urlsafe
from time import monotonic, time
from urllib.parse import parse_qsl
from uuid import UUID, uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core import assistant_access as api
from app.core import assistant_exchange as issuer
from app.core import assistant_mtls as tls
from app.services import assistant_grants as grants
from app.services.assistant_grants import Denied


PATH = "/internal/assistant/token-exchange"
FORM = {
    "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
    "subject_token_type": "urn:testlookup:assistant:handoff",
    "resource": api.API,
    "scope": grants.READ,
}
TYPE = "assistant_delegation"
HEADERS = {"Cache-Control": "no-store", "Pragma": "no-cache"}
STREAM = "testlookup.accepted_tls"


@dataclass(frozen=True, slots=True, repr=False)
class Source:
    key: bytes
    authority: issuer.Authority
    issued: int
    expires: int


@dataclass(frozen=True, slots=True, repr=False)
class Signing:
    kid: str
    private: Ed25519PrivateKey


@dataclass(frozen=True, slots=True, repr=False)
class Verification:
    kid: str
    public: Ed25519PublicKey
    start: int
    end: int


def _key(keys, kid):
    if type(kid) is not str or not re.fullmatch("[a-zA-Z0-9_-]{1,64}", kid) or type(keys) is not tuple:
        raise Denied
    matches = [k for k in keys if type(k) is Verification and k.kid == kid]
    if len(matches) != 1:
        raise Denied
    k = matches[0]
    if not (
        isinstance(k.public, Ed25519PublicKey)
        and type(k.start) is type(k.end) is int
        and k.start <= time() < k.end
    ):
        raise Denied
    return k


def _claims(source, workload, jti, issued, expires):
    a = source.authority
    b = a.binding
    return {
        "iss": api.BRIDGE,
        "aud": api.API,
        "typ": TYPE,
        "sub": str(b.user_id),
        "jti": str(jti),
        "grant_id": str(a.grant),
        "grant_version": 1,
        "client_id": b.client_id,
        "project_id": str(b.project_id),
        "policy_version": b.policy_version,
        "scope": grants.READ,
        "iat": issued,
        "nbf": issued,
        "exp": expires,
        "cnf": {"x5t#S256": workload.thumbprint},
        "workload": workload.uri,
        "receipt": source.key.hex(),
    }


def _proof(source, w, jti, issued, expires, cfg):
    a = source.authority
    if not source.issued <= issued or not jti.int or not issued < expires:
        raise Denied
    proof = api.VerifiedDelegation(
        a.binding,
        a.grant,
        a.provider,
        1,
        jti,
        api.BRIDGE,
        api.API,
        TYPE,
        issued,
        expires,
        source.expires,
        w.uri,
        w.thumbprint,
        w.thumbprint,
        True,
        True,
        source.key,
    )
    api._check(proof, cfg, int(time()))
    return proof


def _unique(items):
    data = dict(items)
    if len(data) != len(items):
        raise Denied
    return data


def _decode(token, keys):
    if (
        type(token) is not str
        or len(token) > 4096
        or not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){2}", token)
    ):
        raise Denied
    try:
        header, payload, _ = token.split(".")
        h = json.loads(jwt.utils.base64url_decode(header), object_pairs_hook=_unique)
        k = _key(keys, h["kid"])
        if h != {"kid": k.kid, "alg": "EdDSA", "typ": "tl-assistant+jwt"}:
            raise Denied
        c = jwt.decode(
            token,
            k.public,
            algorithms=["EdDSA"],
            issuer=api.BRIDGE,
            audience=api.API,
            options={"strict_aud": True, "require": ["iss", "aud", "exp", "nbf", "iat", "sub", "jti"]},
        )
        if json.loads(jwt.utils.base64url_decode(payload), object_pairs_hook=_unique) != c:
            raise Denied
        if (
            any(
                type(c[field]) is not int
                for field in ("exp", "nbf", "iat", "policy_version", "grant_version")
            )
            or not k.start <= c["iat"] < c["exp"] <= k.end
            or not re.fullmatch("[0-9a-f]{64}", c["receipt"])
        ):
            raise Denied
        return c, k, UUID(c["jti"])
    except (jwt.PyJWTError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        raise Denied from None


class Boundary:
    def __init__(self, *, exchange, deadline, policy, trust, keys, host):
        self.exchange = exchange
        self.deadline = deadline
        self.policy = policy
        self.trust = trust
        self.keys = keys
        if type(host) is not str or not re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)+", host):
            raise ValueError("private host required")
        self.host = host

    def _policy(self, w):
        p = self.policy()
        trust = self.trust()
        if (
            type(p) is not api.Policy
            or p.enabled is not True
            or p.export_enabled is not True
            or p.offline is not False
            or type(w) is not tls.Workload
            or type(trust) is not tls.Trust
            or trust.enabled is not True
            or trust.offline is not False
            or type(trust.allowed) is not frozenset
            or w not in trust.allowed
            or type(p.workloads) is not frozenset
            or w.uri not in p.workloads
        ):
            raise Denied
        return p

    def _peer(self, request):
        if request.headers.getlist("host") != [self.host] or request.scope.get("scheme") != "https":
            raise Denied
        w = tls.peer(request.scope.get(STREAM), self.trust())
        self._policy(w)
        return w

    async def _source(self, db, key, w):
        cfg = self._policy(w)
        reg = self.exchange._current()
        a, _, spent = await issuer._lookup_receipt(db, reg, "access", key)
        if spent or await self.exchange.active(a) is not True:
            raise Denied
        ceiling = await self.deadline(a)
        if type(ceiling) is not int:
            raise Denied
        r = (
            await db.execute(
                text("""SELECT floor(extract(epoch FROM created_at))::bigint AS start,
              floor(extract(epoch FROM expires_at))::bigint AS finish FROM assistant_protocol_receipt
              WHERE digest=:d AND kind='access' AND grant_id=:grant AND spent_at IS NULL
              AND expires_at>clock_timestamp() FOR SHARE"""),
                dict(d=key, grant=a.grant),
            )
        ).one_or_none()
        self.exchange._current(reg)
        if not r or cfg != self._policy(w):
            raise Denied
        s = Source(key, a, r.start, min(ceiling, r.finish))
        now = int(time())
        _proof(s, w, uuid4(), now, min(now + 60, s.expires), cfg)
        return s

    async def verify(self, request):
        async with asyncio.timeout(5):
            w = self._peer(request)
            auth = request.headers.getlist("authorization")
            if len(auth) != 1 or not auth[0].startswith("Bearer "):
                raise Denied
            reg = self.exchange._current()
            claims, k, jti = _decode(auth[0][7:], self.keys())
            async with self.exchange.engine.begin() as db:
                s = await self._source(db, bytes.fromhex(claims["receipt"]), w)
                issued, expires = claims["iat"], claims["exp"]
                if claims != _claims(s, w, jti, issued, expires):
                    raise Denied
            self.exchange._current(reg)
            if w != self._peer(request) or _key(self.keys(), k.kid) != k:
                raise Denied
            return _proof(s, w, jti, issued, expires, self._policy(w))


async def _audit(db, request_id, outcome, a=None):
    b = a.binding if a else None
    saved = await db.scalar(
        text("""INSERT INTO access_audit_logs
        (id,actor_user_id,project_id,actor_credential_kind,actor_credential_id,action,after_value,created_at)
        VALUES (:id,:uid,:pid,:kind,:gid,'assistant.exchange',
        jsonb_build_object('outcome',cast(:result AS text),'request_id',cast(:request_ref AS text),
        'grant_id',cast(:grant_ref AS text),'client_digest',cast(:client AS text),
        'binding_digest',cast(:binding AS text)),clock_timestamp()) RETURNING id"""),
        dict(
            id=request_id,
            request_ref=str(request_id),
            result=outcome,
            uid=b.user_id if b else None,
            pid=b.project_id if b else None,
            kind="oauth_grant" if a else None,
            gid=a.grant if a else None,
            grant_ref=str(a.grant) if a else None,
            client=sha256(b.client_id.encode()).hexdigest() if b else None,
            binding=sha256(f"{b.user_id}/{b.project_id}".encode()).hexdigest() if b else None,
        ),
    )
    if saved != request_id:
        raise OSError("missing exchange audit receipt")


async def _form(request):
    scope = request.scope
    if (
        request.method != "POST"
        or scope["path"] != PATH
        or scope.get("raw_path") != PATH.encode()
        or scope.get("root_path")
        or scope.get("query_string")
        or any(
            k.lower()
            not in (
                "host",
                "content-type",
                "content-length",
                "accept",
                "accept-encoding",
                "user-agent",
                "connection",
            )
            for k in request.headers
        )
        or request.headers.getlist("content-type") != ["application/x-www-form-urlencoded"]
    ):
        raise Denied
    lengths = request.headers.getlist("content-length")
    if len(lengths) != 1 or not re.fullmatch("[1-9][0-9]{1,3}", lengths[0]) or int(lengths[0]) > 1024:
        raise Denied
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > int(lengths[0]):
            raise Denied
        body.extend(chunk)
    if len(body) != int(lengths[0]):
        raise Denied
    try:
        fields = _unique(
            parse_qsl(
                body.decode("ascii"),
                strict_parsing=True,
                keep_blank_values=True,
                errors="strict",
                max_num_fields=5,
            )
        )
        value = fields.pop("subject_token")
    except (ValueError, KeyError):
        raise Denied from None
    if fields != FORM or not re.fullmatch("[A-Za-z0-9_-]{43}", value):
        raise Denied
    return sha256(value.encode()).digest()


class Unauthenticated(Denied):
    """Missing peer proof or invalid handoff on the private exchange only."""


class Bridge(Boundary):
    """Private test process. A single event loop owns the bounded handoff store."""

    def __init__(self, *, signing, **options):
        super().__init__(**options)
        self.signing = signing
        self._pending = {}
        self._pid = os.getpid()
        self._loop = None

    def _owner(self):
        # Construct a new instance in each worker. An inherited queue must
        # never be consumed even if its original owner has already exited.
        if self._pid != os.getpid():
            raise Denied
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
        if self._loop is not loop:
            raise Denied

    async def prepare(self, digest, w):
        self._owner()
        async with asyncio.timeout(5), self.exchange.engine.begin() as db:
            source = await self._source(db, issuer.access_index(digest), w)
        self._policy(w)
        now = monotonic()
        for key, item in tuple(self._pending.items()):
            if item[0] <= now:
                del self._pending[key]
        if len(self._pending) >= 1024:
            raise Denied
        ticket = token_urlsafe(32)
        self._pending[sha256(ticket.encode()).digest()] = (now + 10, w, source)
        return ticket

    async def _issue(self, request, event):
        self._owner()
        if request.scope.get(STREAM) is None:
            raise Unauthenticated
        w = self._peer(request)
        # Finish reading first. Never bind a queue method across an await.
        key = await _form(request)
        ticket = self._pending.pop(key, None)
        if not ticket or ticket[0] <= monotonic():
            raise Unauthenticated
        if w != ticket[1]:
            raise Denied
        cfg = self._policy(w)
        reg = self.exchange._current()
        async with self.exchange.engine.begin() as db:
            source = await self._source(db, ticket[2].key, w)
            if source != ticket[2]:
                raise Denied
            signing = self.signing()
            if type(signing) is not Signing or not isinstance(signing.private, Ed25519PrivateKey):
                raise Denied
            k = _key(self.keys(), signing.kid)
            if signing.private.public_key() != k.public:
                raise Denied
            now = int(time())
            end = min(now + 60, source.expires, k.end)
            _proof(source, w, event, now, end, cfg)
            encoded = jwt.encode(
                _claims(source, w, event, now, end),
                signing.private,
                algorithm="EdDSA",
                headers={"kid": k.kid, "typ": "tl-assistant+jwt"},
            )
            await _audit(db, event, "authorized", source.authority)
            await issuer._require(db, source.authority)
            self.exchange._current(reg)
            if self._policy(w) != cfg or self._peer(request) != w or ticket[0] <= monotonic():
                raise Denied
        # Commit of the issuance decision may race provider withdrawal.
        # Only release against fresh source authority and live key material.
        self._owner()
        self.exchange._current(reg)
        async with self.exchange.engine.begin() as db:
            if await self._source(db, source.key, w) != source:
                raise Denied
        self.exchange._current(reg)
        remaining = int(end - time())
        if (
            self._peer(request) != w
            or self._policy(w) != cfg
            or self.signing() != signing
            or _key(self.keys(), k.kid) != k
            or remaining < 1
            or ticket[0] <= monotonic()
        ):
            raise Denied
        return JSONResponse(
            {
                "access_token": encoded,
                "token_type": "Bearer",
                "scope": grants.READ,
                "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
                "expires_in": remaining,
            },
            headers=HEADERS,
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            raise RuntimeError("HTTP only")
        event = uuid4()
        try:
            async with asyncio.timeout(6):
                response = await self._issue(Request(scope, receive), event)
        except (Exception, asyncio.CancelledError) as exc:
            code = 401 if isinstance(exc, Unauthenticated) else 403 if isinstance(exc, Denied) else 503
            cancelled = isinstance(exc, asyncio.CancelledError)
            try:
                async with asyncio.timeout(2), self.exchange.engine.begin() as db:
                    await _audit(
                        db,
                        uuid4(),
                        "cancelled" if cancelled else "denied" if code in (401, 403) else "unavailable",
                    )
            except Exception:
                code = 503
            if cancelled:
                raise
            headers = (
                HEADERS if code != 401 else {**HEADERS, "WWW-Authenticate": 'TLS-Handoff realm="assistant"'}
            )
            response = Response(status_code=code, headers=headers)
        await response(scope, receive, send)
