"""Isolated static-client contract. No router, provider login or network calls.

Registration, current browser and upstream status come from trusted adapters.
All secret inputs and results must stay out of logs, tracing and exceptions.
No handle goes to an adapter or to a downstream service. READ COMMITTED only.
"""

import asyncio
import json
import re
from base64 import urlsafe_b64encode
from dataclasses import dataclass
from hashlib import sha256
from html import escape
from secrets import compare_digest, token_urlsafe
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from sqlalchemy import text
from starlette.responses import HTMLResponse, Response

from app.core import assistant_link as link
from app.core.assistant_owner import _HEADERS
from app.services import assistant_consent as consent
from app.services import assistant_grants as g
from app.services.assistant_grants import Denied


@dataclass(frozen=True, slots=True, repr=False)
class Registration:
    enrollment: consent.Enrollment
    issuer: str
    client_digest: bytes


@dataclass(frozen=True, slots=True, repr=False)
class Session:
    flow: link.Flow
    state: str


@dataclass(frozen=True, slots=True, repr=False)
class Pair:
    access: str
    refresh: str


@dataclass(frozen=True, slots=True, repr=False)
class Authority:
    binding: g.Binding
    grant: UUID
    provider: UUID


def _digest(*fields):
    return sha256(json.dumps(fields, separators=(",", ":")).encode()).digest()


def _context(reg, *fields):
    p = reg.enrollment
    return _digest(
        "assistant-v1",
        reg.issuer,
        reg.client_digest.hex(),
        p.issuer,
        p.client_id,
        p.redirect,
        p.resource,
        p.policy_version,
        g.READ,
        *fields,
    )


def _pending(reg, session):
    if (
        type(session) is not Session
        or type(session.flow) is not link.Flow
        or type(session.state) is not str
        or not re.fullmatch("[A-Za-z0-9_-]{32,128}", session.state)
    ):
        raise Denied
    f = session.flow
    if session.state in (f.nonce, f.native.session, f.challenge):
        raise Denied
    return dict(
        d=_digest("pending", f.transaction.hex),
        ctx=_context(reg, "pending", link._bind(f, reg.enrollment, "authorization"), session.state),
    )


def _challenge(verifier):
    if type(verifier) is not str or not re.fullmatch("[A-Za-z0-9._~-]{43,128}", verifier):
        raise Denied
    return urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")


def _secret(raw):
    if type(raw) is not str or not consent._NONCE.fullmatch(raw):
        raise Denied
    return raw


def access_index(digest):
    # MCP's local resolver sees only SHA-256 of a high-entropy opaque handle.
    if type(digest) is not bytes or len(digest) != 32:
        raise Denied
    return _digest("access-index-v1", digest.hex())


def _receipt(kind, raw):
    if kind == "access":
        return access_index(sha256(_secret(raw).encode()).digest())
    return _digest(kind, _secret(raw))


async def _mint(db, reg, grant, kind, challenge=""):
    raw = token_urlsafe(32)
    if not await db.scalar(
        text("""INSERT INTO assistant_protocol_receipt
        (digest,context_digest,kind,grant_id,expires_at)
        SELECT :d,:ctx,:kind,id,least(expires_at,statement_timestamp()+make_interval(secs=>:ttl))
        FROM assistant_oauth_grant WHERE id=:grant AND revoked_at IS NULL AND expires_at>clock_timestamp()
        RETURNING 1"""),
        dict(
            d=_receipt(kind, raw),
            ctx=_context(reg, kind, challenge),
            kind=kind,
            grant=grant,
            ttl={"code": 90, "access": 300, "refresh": 86400}[kind],
        ),
    ):
        raise Denied
    return raw


async def _lookup(db, reg, kind, raw, challenge="", *, writing):
    return await _lookup_receipt(db, reg, kind, _receipt(kind, raw), challenge, writing=writing)


async def _lookup_receipt(db, reg, kind, key, challenge="", *, writing=False):
    # Serialize on the same user as consent, then reload receipts in a new
    # statement so that a racing rotation observes a committed spend.
    params = dict(d=key, ctx=_context(reg, kind, challenge), kind=kind)
    lock = " FOR UPDATE OF u" if writing else " FOR SHARE OF u"
    if not await db.scalar(
        text(
            """SELECT u.id FROM assistant_protocol_receipt r
        JOIN assistant_oauth_grant a ON a.id=r.grant_id JOIN users u ON u.id=a.user_id
        WHERE r.digest=:d AND r.context_digest=:ctx AND r.kind=:kind"""
            + lock
        ),
        params,
    ):
        raise Denied
    r = (
        await db.execute(
            text("""SELECT a.*,l.issuer,l.subject,r.spent_at
        FROM assistant_protocol_receipt r JOIN assistant_oauth_grant a ON a.id=r.grant_id
        JOIN assistant_identity_link l ON l.id=a.link_id AND l.user_id=a.user_id
        WHERE r.digest=:d AND r.context_digest=:ctx AND r.kind=:kind
        AND l.sso_config_id IS NOT NULL AND (r.expires_at>clock_timestamp() OR r.spent_at IS NOT NULL)"""),
            params,
        )
    ).one_or_none()
    p = reg.enrollment
    if not r or (r.issuer, r.client_id, r.resource, r.policy_version, r.scope) != (
        p.issuer,
        p.client_id,
        p.resource,
        p.policy_version,
        g.READ,
    ):
        raise Denied
    b = g.Binding(
        UUID(bytes=r.user_id.bytes),
        UUID(bytes=r.link_id.bytes),
        r.issuer,
        r.subject,
        r.client_id,
        r.resource,
        UUID(bytes=r.project_id.bytes),
        r.policy_version,
        r.scope,
    )
    a = Authority(b, UUID(bytes=r.id.bytes), UUID(bytes=r.provider_binding.bytes))
    await _require(db, a)
    return a, params["d"], r.spent_at is not None


async def _require(db, a):
    await g.require_grant(db, a.binding, grant_id=a.grant, version=1, provider_binding=a.provider)


async def _retire(db, a, reason):
    if not await db.scalar(
        text("""UPDATE assistant_oauth_grant
        SET revoked_at=clock_timestamp(),revoke_reason=:reason
        WHERE id=:grant AND revoked_at IS NULL RETURNING id"""),
        dict(grant=a.grant, reason=reason),
    ):
        raise Denied


class Exchange:
    def __init__(self, *, engine, registration, active, offline=lambda: True):
        self.engine = engine
        self.registration = registration
        self.active = active
        self.offline = offline

    def _current(self, expected=None):
        if self.offline() is not False:
            raise Denied
        r = self.registration()
        if (
            type(r) is not Registration
            or type(r.enrollment) is not consent.Enrollment
            or r.enrollment.enabled is not True
            or type(r.enrollment.policy_version) is not int
            or type(r.issuer) is not str
            or not consent._PATH.fullmatch(r.issuer)
            or len(r.issuer) > 512
            or type(r.client_digest) is not bytes
            or len(r.client_digest) != 32
            or (expected is not None and expected != r)
        ):
            raise Denied
        return r

    def _client(self, client_id, secret):
        reg = self._current()
        if client_id != reg.enrollment.client_id or not compare_digest(
            sha256(_secret(secret).encode()).digest(), reg.client_digest
        ):
            raise Denied
        return reg

    async def begin(self, db, session):
        """After both proofs, before showing the chooser. Caller owns commit."""
        reg = self._current()
        params = _pending(reg, session)
        f = session.flow
        await link._check(db, reg.enrollment, f, True)
        if not await db.scalar(
            text("""INSERT INTO assistant_protocol_receipt
           (digest,context_digest,kind,expires_at) VALUES(:d,:ctx,'pending',to_timestamp(:expiry))
           ON CONFLICT DO NOTHING RETURNING 1"""),
            dict(params, expiry=f.expires),
        ):
            raise Denied
        self._current(reg)

    def browser(self, *, host, load):
        async def app(scope, receive, send):
            # Per request only. The completion is never emitted on failed commit.
            try:
                reg = self._current()
            except Denied:
                return await Response(status_code=404, headers=_HEADERS)(scope, receive, send)
            pinned = None
            location = None

            async def resolve(db, request):
                nonlocal pinned
                session = await load(db, request)
                self._current(reg)
                if pinned is not None and session != pinned:
                    raise Denied
                pinned = session
                if not await db.scalar(
                    text("""SELECT 1 FROM assistant_protocol_receipt
                    WHERE digest=:d AND context_digest=:ctx AND kind='pending'
                    AND spent_at IS NULL AND expires_at>clock_timestamp() FOR UPDATE"""),
                    _pending(reg, session),
                ):
                    raise Denied
                return session.flow

            async def finish(db, tx, grant):
                nonlocal location
                if tx.transaction_id != pinned.flow.transaction or not await db.scalar(
                    text("""
                    UPDATE assistant_protocol_receipt SET spent_at=clock_timestamp()
                    WHERE digest=:d AND context_digest=:ctx AND kind='pending'
                    AND spent_at IS NULL AND expires_at>clock_timestamp() RETURNING 1"""),
                    _pending(reg, pinned),
                ):
                    raise Denied
                args = dict(iss=reg.issuer, state=pinned.state)
                if grant is None:
                    args["error"] = "access_denied"
                else:
                    await _require(db, Authority(tx.binding, grant, tx.provider_binding))
                    args["code"] = await _mint(db, reg, grant, "code", tx.challenge)
                location = reg.enrollment.redirect + "?" + urlencode(args)
                return True

            def complete():
                self._current(reg)
                if not location:
                    raise Denied
                if urlsplit(location).netloc == host:
                    return Response(status_code=303, headers={**_HEADERS, "Location": location})
                # A cross-origin form redirect is blocked by form-action 'self'.
                # Keep that policy. Navigate from a fresh script-free document.
                target = escape(location, quote=True)
                return HTMLResponse(
                    '<!doctype html><html lang="en"><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width, initial-scale=1">'
                    f'<meta http-equiv="refresh" content="0;url={target}">'
                    "<title>Return to client</title><main>"
                    f'<a href="{target}" rel="noreferrer noopener">Return to client</a></main></html>',
                    headers=_HEADERS,
                )

            await link.consent_app(
                engine=self.engine,
                host=host,
                enrollment=lambda: self._current(reg).enrollment,
                resolve=resolve,
                finish=finish,
                offline=self.offline,
                complete=complete,
            )(scope, receive, send)
            return None

        return app

    async def redeem(
        self, *, client_id, secret, resource, scope, code=None, redirect=None, verifier=None, refresh=None
    ):
        reg = self._client(client_id, secret)
        if resource != reg.enrollment.resource or scope != g.READ:
            raise Denied
        if refresh is None and code is not None and redirect == reg.enrollment.redirect:
            kind, raw, challenge = "code", code, _challenge(verifier)
        elif refresh is not None and code is None and redirect is None and verifier is None:
            kind, raw, challenge = "refresh", refresh, ""
        else:
            raise Denied
        pair = None
        async with asyncio.timeout(8), self.engine.begin() as db:
            a, d, spent = await _lookup(db, reg, kind, raw, challenge, writing=True)
            if spent:
                # Commit revocation before reporting failure. No upstream dependency.
                await _retire(db, a, "replay")
            else:
                if await self.active(a) is not True:
                    raise Denied
                if not await db.scalar(
                    text("""UPDATE assistant_protocol_receipt
                    SET spent_at=clock_timestamp() WHERE digest=:d AND spent_at IS NULL
                    AND expires_at>clock_timestamp() RETURNING 1"""),
                    dict(d=d),
                ):
                    raise Denied
                if kind == "refresh":
                    await db.execute(
                        text("""UPDATE assistant_protocol_receipt SET spent_at=clock_timestamp()
                        WHERE grant_id=:gid AND kind='access' AND spent_at IS NULL"""),
                        dict(gid=a.grant),
                    )
                pair = Pair(await _mint(db, reg, a.grant, "access"), await _mint(db, reg, a.grant, "refresh"))
                await _require(db, a)
            self._current(reg)
        if pair is None:
            raise Denied
        self._current(reg)
        return pair

    async def resolve(self, access):
        """Current internal authority only. Reauthorize independently at egress."""
        reg = self._current()
        async with asyncio.timeout(8), self.engine.begin() as db:
            a, d, spent = await _lookup(db, reg, "access", access, writing=False)
            if spent or await self.active(a) is not True:
                raise Denied
            await _require(db, a)
            if not await db.scalar(
                text("""SELECT 1 FROM assistant_protocol_receipt
                WHERE digest=:d AND spent_at IS NULL AND expires_at>clock_timestamp()"""),
                dict(d=d),
            ):
                raise Denied
            self._current(reg)
        self._current(reg)
        return a

    async def disconnect(self, *, client_id, secret, refresh):
        """Local family retirement only. No network calls, no existence response."""
        reg = self._client(client_id, secret)
        try:
            async with asyncio.timeout(8), self.engine.begin() as db:
                a, _, _ = await _lookup(db, reg, "refresh", refresh, writing=True)
                await _retire(db, a, "consumer")
        except Denied:
            return
