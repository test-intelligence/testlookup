"""Isolated research application factory. Never mount on the native API.

The caller supplies a local verifier and two bounded read handlers.
There is no default transport or permissive verifier. Only materialized
responses can cross this boundary. No handler receives a request or credential.
"""

import asyncio
import logging
from time import monotonic
from uuid import uuid4
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, HTTPException, Request, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.assistant_access import ROOT, Policy, ReadScope, VerifiedDelegation, research_dependency
from app.services import assistant_audit
from app.core import credential_context
from app.services.assistant_grants import Denied


_logger = logging.getLogger("testlookup.assistant.decision")


def research_app(
    *,
    engine: AsyncEngine,
    policy: Callable[[], Policy],
    verify: Callable[[Request], Awaitable[VerifiedDelegation]],
    search: Callable[[ReadScope, str], Awaitable[bytes]],
    fetch: Callable[[ReadScope], Awaitable[bytes]],
) -> FastAPI:
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False)
    authorize = research_dependency(engine=engine, policy=policy, verify=verify)

    async def serve(request: Request):
        request_id = uuid4()
        scope = None
        start = monotonic()

        def observe(outcome):
            elapsed = monotonic() - start
            fields = {
                "decision_id": str(request_id),
                "operation": scope.action if scope is not None else "request",
                "decision": outcome,
                "elapsed_bucket": "lt100ms" if elapsed < 0.1 else "lt1s" if elapsed < 1 else "ge1s",
            }
            level = logging.WARNING if outcome in ("unavailable", "audit_unavailable") else logging.INFO
            _logger.log(level, "assistant_read_decision", extra=fields)

        async def failed(outcome):
            try:
                async with engine.begin() as db:
                    await assistant_audit.decision(db, scope=scope, request_id=request_id, outcome=outcome)
            except (OSError, TimeoutError, SQLAlchemyError):
                observe("audit_unavailable")
                return False
            observe(outcome)
            return True

        try:
            scope, recheck = await authorize(request)
            with credential_context.delegated_read(scope.grant_id, scope.user_id):
                if scope.action == "search":
                    data = await search(scope, request.query_params["q"])
                elif scope.action == "fetch":
                    data = await fetch(scope)
                else:
                    raise Denied
            if type(data) is not bytes or not 0 < len(data) <= 32768:
                raise Denied
            await recheck(request_id=request_id, size=len(data))
            observe("authorized")
            return Response(
                content=data, media_type="application/json", headers={"Cache-Control": "no-store"}
            )
        except asyncio.CancelledError:
            await failed("cancelled")
            raise
        except (Denied, HTTPException) as exc:
            unavailable = isinstance(exc, HTTPException) and exc.status_code >= 500
            written = await failed("unavailable" if unavailable else "denied")
            if unavailable or not written:
                raise HTTPException(503, "Authority unavailable") from None
            raise HTTPException(403, "Access denied") from None
        except Exception:
            # No exception text, upstream body or query crosses this listener.
            await failed("unavailable")
            raise HTTPException(503, "Authority unavailable") from None

    app.add_api_route(ROOT + "search", serve, methods=["GET"], name="assistant_search")
    app.add_api_route(ROOT + "records/{kind}/{record_id}", serve, methods=["GET"], name="assistant_fetch")
    return app
