"""Unregistered native browser flow. No issuer, login or token handling.

resolve must independently verify and bind both logins, PKCE request, immutable
AS transaction and server nonce to this browser. It must never hydrate a Flow
from browser fields. finish must consume that AS transaction in this same DB
transaction, with no network effects. No code may be released before commit.
"""

import asyncio
import json
import re
from base64 import b64encode, urlsafe_b64encode
from dataclasses import dataclass, replace
from hashlib import sha256
from html import escape
from secrets import compare_digest
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response

from app.core.assistant_owner import _HEADERS
from app.core.permissions import permits_delegated_project_read
from app.services import assistant_consent as consent
from app.services import assistant_grants as grants
from app.services.assistant_grants import Denied

PATH = "/settings/assistant-consent"


@dataclass(frozen=True, slots=True, repr=False)
class Flow:
    native: consent.NativeProof
    native_jti: str
    mapping: grants.Federation
    issuer: str
    subject: str
    evidence: UUID
    transaction: UUID
    provider: UUID
    client_id: str
    resource: str
    scope: str
    redirect: str
    method: str
    challenge: str
    expires: int
    nonce: str


def _bind(flow, policy, purpose):
    # Independent selection CSRF and session commitments. Never expose the latter.
    parts = [
        purpose,
        flow.native.session,
        str(flow.native.user_id),
        flow.native_jti,
        str(flow.native.assurance_id),
        flow.native.authenticated_at,
        flow.native.expires_at,
        str(flow.mapping.config_id),
        str(flow.mapping.identity_id),
        flow.mapping.login_client,
        flow.issuer,
        flow.subject,
        str(flow.evidence),
        str(flow.transaction),
        str(flow.provider),
        flow.client_id,
        flow.resource,
        flow.scope,
        flow.redirect,
        flow.method,
        flow.challenge,
        flow.expires,
        policy.policy_version,
        flow.nonce,
    ]
    digest = sha256(json.dumps(parts, separators=(",", ":")).encode()).digest()
    return urlsafe_b64encode(digest).decode().rstrip("=")


async def _check(db, policy, f, writing):
    if (
        type(f) is not Flow
        or type(policy) is not consent.Enrollment
        or policy.enabled is not True
        or type(f.native) is not consent.NativeProof
        or type(f.mapping) is not grants.Federation
        or any(type(v) is not UUID or not v.int for v in (f.evidence, f.transaction, f.provider))
        or any(
            type(v) is not str
            for v in (
                f.native_jti,
                f.subject,
                f.nonce,
                f.client_id,
                f.challenge,
                f.issuer,
                f.redirect,
                f.resource,
                f.method,
                f.scope,
                policy.issuer,
                policy.redirect,
                policy.resource,
                policy.client_id,
            )
        )
        or type(policy.policy_version) is not int
        or not 1 <= policy.policy_version <= 2147483647
        or type(f.expires) is not int
        or f.method != "S256"
        or f.scope != grants.READ
        or not re.fullmatch(r"[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]", f.challenge)
        or not re.fullmatch(r"[a-f0-9]{32}", f.native_jti)
        or not re.fullmatch(r"[!-~]{1,255}", f.subject)
        or not re.fullmatch(r"[A-Za-z0-9._~-]{1,128}", f.client_id)
        or any(not consent._PATH.fullmatch(v) or len(v) > 512 for v in (f.redirect, f.resource, f.issuer))
        or not consent._NONCE.fullmatch(f.nonce)
        or f.nonce == f.native.session
        or (f.issuer, f.client_id, f.resource, f.redirect)
        != (policy.issuer, policy.client_id, policy.resource, policy.redirect)
    ):
        raise Denied
    await grants.require_storage(db)
    await grants.require_audit_ready(db)
    now = await consent.require_native(db, f.native, writing=writing)
    if not now < f.expires <= f.native.authenticated_at + 300 or await db.scalar(
        text("SELECT 1 FROM auth_token_revocations WHERE jti=:jti"), {"jti": f.native_jti}
    ):
        raise Denied
    await grants.require_federation(
        db, user_id=f.native.user_id, issuer=f.issuer, subject=f.subject, source=f.mapping
    )


async def _projects(db, uid):
    # Only explicit memberships are offered, even to administrators.
    user = (await db.execute(text("SELECT role,additional_roles FROM users WHERE id=:u"), {"u": uid})).one()
    rows = await db.execute(
        text("""SELECT p.id,p.name,m.role,m.additional_roles
        FROM project_members m JOIN projects p ON p.id=m.project_id
        WHERE m.user_id=:u AND p.is_active AND p.archived_at IS NULL
        ORDER BY p.id LIMIT 101 FOR SHARE OF p,m"""),
        {"u": uid},
    )
    rows = rows.all()
    if len(rows) > 100:
        raise Denied
    options = {UUID(bytes=r.id.bytes): r.name for r in rows if permits_delegated_project_read(user, r)}
    if len(options) > 100 or not options:
        raise Denied
    return options


async def _link(db, f, allow):
    row = (
        await db.execute(
            text("""SELECT id,user_id,sso_config_id,federated_id,login_client
        FROM assistant_identity_link WHERE issuer=:i AND subject=:s AND revoked_at IS NULL FOR SHARE"""),
            {"i": f.issuer, "s": f.subject},
        )
    ).one_or_none()
    if row:
        if (row.user_id, row.sso_config_id, row.federated_id, row.login_client) != (
            f.native.user_id,
            f.mapping.config_id,
            f.mapping.identity_id,
            f.mapping.login_client,
        ):
            raise Denied
        return UUID(bytes=row.id.bytes)
    if not allow:
        raise Denied
    return await grants.link_verified(
        db,
        user_id=f.native.user_id,
        issuer=f.issuer,
        subject=f.subject,
        evidence_id=f.evidence,
        source=f.mapping,
    )


_STYLE = """*{box-sizing:border-box}body{margin:0;background:#f3f6fa;color:#182d46;font:1rem/1.55 system-ui}
main{max-width:38rem;margin:6vh auto;padding:clamp(1rem,5vw,2.5rem);background:white;border:1px solid #c4cfdb;border-radius:16px;overflow-wrap:anywhere}
header{font-size:.875rem;font-weight:700;color:#165b53}h1{font-size:1.65rem;line-height:1.2}
select,button{font:inherit;padding:.7rem;border:1px solid #556d87;border-radius:7px;color:inherit;background:white;max-width:100%}
select{display:block;width:100%;margin-top:.35rem}button{cursor:pointer;margin-top:.5rem;font-weight:600}
button:last-child{color:white;background:#125d54;border-color:#125d54}
:focus-visible{outline:3px solid #995000;outline-offset:3px}input{accent-color:#125d54}"""
_STYLE_HASH = b64encode(sha256(_STYLE.encode()).digest()).decode()


def _page(title, body):
    return HTMLResponse(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title><style>{_STYLE}</style><main><header>TestLookup · Assistant connections</header><h1>{title}</h1>{body}</main></html>",
        headers={
            **_HEADERS,
            "Referrer-Policy": "same-origin",
            "Content-Security-Policy": _HEADERS["Content-Security-Policy"]
            + f"; style-src 'sha256-{_STYLE_HASH}'",
        },
    )


async def _step(db, f, policy, form):
    options = await _projects(db, f.native.user_id)
    summary = (
        f"<p>Client <strong>{escape(f.client_id)}</strong> requests read-only access to one project "
        f"at {escape(f.resource)}.</p><p>Scope <code>{grants.READ}</code>. "
        "The client can retain information it receives.</p>"
    )
    if form is None:
        choices = "".join(f'<option value="{k}">{escape(v)} ({k})</option>' for k, v in options.items())
        return _page(
            "Choose a project",
            summary
            + f'<form method="post"><input type="hidden" name="start" value="{_bind(f, policy, "selection")}">'
            '<label>Project <select required name="project"><option value="">Select one</option>'
            f'{choices}</select></label><p><label><input required type="checkbox" name="link" value="yes">'
            f"Link my verified account from {escape(f.issuer)} to this TestLookup account. "
            "The link remains if I decline access on the next screen.</label></p>"
            '<button type="submit">Link and review</button></form>',
        )
    selection = set(form) == {"start", "project", "link"}
    if selection:
        if form["link"] != "yes" or not compare_digest(form["start"], _bind(f, policy, "selection")):
            raise Denied
        project = UUID(form["project"])
        if str(project) != form["project"]:
            raise Denied
    else:
        if set(form) != {"handle", "csrf", "decision"} or form["decision"] not in ("approve", "decline"):
            raise Denied
        pid = await db.scalar(
            text("""SELECT project_id FROM assistant_consent
            WHERE handle_digest=:handle AND transaction_digest=:tx AND user_id=:uid"""),
            {
                "handle": grants._digest(form["handle"]),
                "tx": grants._digest(f.transaction.hex),
                "uid": f.native.user_id,
            },
        )
        if not pid:
            raise Denied
        project = UUID(bytes=pid.bytes)
    if project not in options:
        raise Denied
    link = await _link(db, f, selection)
    b = grants.Binding(
        f.native.user_id, link, f.issuer, f.subject, f.client_id, f.resource, project, policy.policy_version
    )
    tx = consent.VerifiedTransaction(
        b, f.transaction, f.provider, f.redirect, f.challenge, f.method, f.expires
    )
    native = replace(f.native, session=_bind(f, policy, "session"))
    if selection:
        prompt = await consent.prepare(db, policy, tx, native)
        return _page(
            "Review access",
            summary + f"<p>Project <strong>{escape(options[project])}</strong> <code>{project}</code></p>"
            "<p>Approval replaces any prior project for this client and resource. "
            "Access lasts at most 30 days. Disconnect in Assistant connections.</p>"
            f'<form method="post"><input type="hidden" name="handle" value="{prompt.handle}">'
            f'<input type="hidden" name="csrf" value="{prompt.csrf}">'
            '<button name="decision" value="decline">Decline</button> '
            '<button name="decision" value="approve">Allow read-only access</button></form>',
        )
    approved = form["decision"] == "approve"
    grant = await consent.submit(
        db, policy, tx, native, handle=form["handle"], csrf=form["csrf"], approve=approved
    )
    return (
        tx,
        grant,
        _page("Access approved" if approved else "Access declined", "<p>You can close this page.</p>"),
    )


async def _form(request, origin):
    h = request.headers
    if request.method == "POST":
        length = h.getlist("content-length")
        if (
            h.getlist("origin") != [origin]
            or h.getlist("content-type") != ["application/x-www-form-urlencoded"]
            or len(length) != 1
            or not re.fullmatch("[1-9][0-9]{0,2}", length[0])
            or int(length[0]) > 256
        ):
            raise Denied
        size = int(length[0])
    elif request.method == "GET" and h.getlist("content-length") in ([], ["0"]):
        size = 0
    else:
        raise Denied
    data = bytearray()
    async for part in request.stream():
        if len(data) + len(part) > size:
            raise Denied
        data.extend(part)
    if len(data) != size:
        raise Denied
    if not size:
        return None
    result = {}
    for pair in data.decode("ascii").split("&"):
        key, _, value = pair.partition("=")
        if key in result or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
            raise Denied
        result[key] = value
    return result


def consent_app(*, engine, host, enrollment, resolve, finish, offline=lambda: True, complete=None):
    if type(host) is not str or not re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)+", host):
        raise ValueError("fixed HTTPS host required")
    origin = "https://" + host

    async def handle(request):
        policy = enrollment()
        if type(policy) is not consent.Enrollment or policy.enabled is not True or offline() is not False:
            return Response(status_code=404, headers=_HEADERS)
        s = request.scope
        h = request.headers
        if (
            s["scheme"] != "https"
            or h.getlist("host") != [host]
            or s.get("query_string")
            or s["path"] != PATH
            or s.get("raw_path") != PATH.encode()
            or s.get("root_path")
            or h.getlist("origin") not in ([], [origin])
            or h.getlist("sec-fetch-site") not in ([], ["same-origin"], ["none"])
            or any(
                k in h
                for k in (
                    "authorization",
                    "proxy-authorization",
                    "x-api-key",
                    "x-http-method-override",
                    "content-encoding",
                    "transfer-encoding",
                )
            )
            or len(h.getlist("cookie")) > 1
        ):
            raise Denied
        form = await _form(request, origin)
        terminal = False
        async with engine.begin() as db:
            f = await resolve(db, request)
            await _check(db, policy, f, form is not None)
            response = await _step(db, f, policy, form)
            if await resolve(db, request) != f or enrollment() != policy or offline() is not False:
                raise Denied
            await _check(db, policy, f, form is not None)
            if isinstance(response, tuple):
                terminal = True
                tx, grant, response = response
                if await finish(db, tx, grant) is not True:
                    raise Denied
                await _check(db, policy, f, True)
                if enrollment() != policy or offline() is not False:
                    raise Denied
        return complete() if terminal and complete is not None else response

    async def app(scope, receive, send):
        if scope["type"] != "http":
            raise RuntimeError("HTTP only")
        try:
            async with asyncio.timeout(8):
                result = await handle(Request(scope, receive))
        except (Denied, ValueError, IntegrityError):
            result = Response(status_code=403, headers=_HEADERS)
        except (OSError, SQLAlchemyError, RuntimeError):
            result = Response(status_code=503, headers=_HEADERS)
        await result(scope, receive, send)

    return app
