"""Unregistered owner UI and API. Requires an independent native browser verifier.

The injected verifier reauthenticates the current native session on every call,
including JTI revocation and SSO policy. CSRF is an independent, session-bound
random value. No assistant verification logic is accepted on these routes.
"""

import asyncio
import re
from dataclasses import dataclass
from html import escape
from secrets import compare_digest
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response

from app.services.assistant_consent import NativeProof, require_native
from app.services.assistant_grants import Denied, require_storage, withdraw

API = "/api/v1/assistant-grants"
PAGE = "/settings/assistant-grants"
_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
}


@dataclass(frozen=True, slots=True, repr=False)
class Browser:
    native: NativeProof
    csrf: str


def _page(items, csrf):
    body = [
        '<!doctype html><html lang="en"><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>Assistant connections</title><main><h1>Assistant connections</h1>",
        "<p>Each connection allows read-only access to one project. Disconnecting stops local access. "
        + "It does not delete data the client already received.</p>",
    ]
    if not items:
        body.append("<p>No active connections.</p>")
    for row in items:
        client = escape(row["client_id"])
        project = row["project_id"]
        body.append(
            f"<section><h2>{client}</h2><p>Project <code>{project}</code></p>"
            f"<p>Expires <time>{row['expires_at']}</time></p>"
            f'<form method="post" action="{API}/{row["id"]}/revoke">'
            f'<input type="hidden" name="csrf" value="{csrf}">'
            f'<button type="submit">Disconnect {client} from {project}</button></form></section>'
        )
    return HTMLResponse(
        "".join(body) + "</main></html>", headers={**_HEADERS, "Referrer-Policy": "same-origin"}
    )


async def _list(db, uid):
    rows = await db.execute(
        text("""SELECT id,client_id,project_id,scope,expires_at
        FROM assistant_oauth_grant WHERE user_id=:uid AND revoked_at IS NULL
        AND expires_at>clock_timestamp() ORDER BY created_at DESC, id LIMIT 101"""),
        {"uid": uid},
    )
    items = [
        dict(
            id=str(row.id),
            client_id=row.client_id,
            project_id=str(row.project_id),
            scope=row.scope,
            expires_at=row.expires_at.isoformat(),
        )
        for row in rows
    ]
    if len(items) > 100:
        raise OSError("owner inventory limit")
    return items


def owner_app(*, engine, host, authenticate, enabled=lambda: False):
    """Local administration only. The gate must be independent of remote egress."""
    if type(host) is not str or not re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)+", host):
        raise ValueError("fixed HTTPS host required")
    origin = "https://" + host

    async def handle(request):
        if enabled() is not True:
            return Response(status_code=404, headers=_HEADERS)
        s = request.scope
        path = s["path"]
        h = request.headers
        if (
            s["scheme"] != "https"
            or h.getlist("host") != [host]
            or s.get("query_string")
            or s.get("raw_path") != path.encode()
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
        writing = request.method == "POST"
        gid = None
        if writing:
            match = re.fullmatch(API + r"/([a-f0-9-]{36})/revoke", path)
            if (
                not match
                or h.getlist("origin") != [origin]
                or h.getlist("content-type") != ["application/x-www-form-urlencoded"]
                or h.getlist("content-length") != ["48"]
            ):
                raise Denied
            gid = UUID(match[1])
            if not gid.int or str(gid) != match[1]:
                raise Denied
        elif (
            request.method != "GET"
            or path not in (PAGE, API)
            or h.getlist("content-length") not in ([], ["0"])
        ):
            raise Denied
        body = bytearray()
        async with asyncio.timeout(3):
            async for chunk in request.stream():
                if len(body) + len(chunk) > (48 if writing else 0):
                    raise Denied
                body.extend(chunk)
        browser = await authenticate(request)
        if (
            type(browser) is not Browser
            or type(browser.native) is not NativeProof
            or type(browser.csrf) is not str
            or not re.fullmatch(r"[A-Za-z0-9_-]{43}", browser.csrf)
            or browser.csrf == browser.native.session
        ):
            raise Denied
        if writing and not compare_digest(body, b"csrf=" + browser.csrf.encode("ascii")):
            raise Denied
        proof = browser.native
        async with engine.begin() as db:
            await require_storage(db)
            await require_native(db, proof, writing=writing)
            if writing:
                # Identical result for absent, already retired and non-owner IDs.
                await withdraw(db, owner_id=proof.user_id, grant_id=gid)
                result = Response(status_code=303, headers={**_HEADERS, "Location": PAGE})
            else:
                items = await _list(db, proof.user_id)
                result = _page(items, browser.csrf) if path == PAGE else JSONResponse(items, headers=_HEADERS)
            if enabled() is not True or await authenticate(request) != browser:
                raise Denied
            await require_native(db, proof, writing=writing)
        return result

    async def app(scope, receive, send):
        if scope["type"] != "http":
            raise RuntimeError("HTTP only")
        try:
            async with asyncio.timeout(8):
                result = await handle(Request(scope, receive))
        except (Denied, ValueError):
            result = Response(status_code=403, headers=_HEADERS)
        except (OSError, SQLAlchemyError, TimeoutError, RuntimeError):
            result = Response(status_code=503, headers=_HEADERS)
        await result(scope, receive, send)

    return app
