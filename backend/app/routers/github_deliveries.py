"""Public GitHub event intake. A delivery can request a refresh, never set PR state."""

import asyncio
import hashlib
import json
import re
import time
from typing import NoReturn
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db
from app.db import redis_client
from app.models.postgres import ChangeDelivery, ChangeRequestSettings, GitHubIntegration
from app.services import (
    change_request_settings as drafts,
    github_auth,
    github_webhook_auth as hooks,
    secret_service,
)

router = APIRouter(prefix="/api/v1/webhooks/github", tags=["GitHub Integration"])
log = structlog.get_logger(__name__)
MAX_BODY = 2 * 1024 * 1024
PER_MINUTE = 120


def _refuse(status: int, reason: str) -> NoReturn:
    log.warning("github_delivery_refused", reason=reason)
    raise HTTPException(
        status, "GitHub delivery refused.", headers={"Retry-After": "60"} if status == 429 else None
    )


async def _read(request: Request) -> bytes:
    return await read_delivery(request, "github", _refuse)


async def read_delivery(request: Request, provider: str, refuse) -> bytes:
    # Use only the transport peer after trusted proxy handling. Bound buckets
    # even if an unauthenticated caller varies the project or delivery ID.
    peer = request.client.host if request.client else "unknown"
    key = f"testlookup:rate:{provider}:{hashlib.sha256(peer.encode()).hexdigest()}:{int(time.time()) // 60}"
    try:
        async with asyncio.timeout(0.5):
            redis = redis_client.get_redis()
            count = await redis.incr(key)
            if count == 1:
                await redis.expire(key, 90)
    except Exception:
        refuse(503, "limiter_unavailable")
    if count > PER_MINUTE:
        refuse(429, "rate_limited")
    length = request.headers.get("content-length")
    if length is not None:
        if not re.fullmatch(r"[0-9]{1,12}", length):
            refuse(400, "invalid_length")
        if int(length) > MAX_BODY:
            refuse(413, "too_large")
    data = bytearray()
    async for part in request.stream():
        if len(part) > MAX_BODY - len(data):
            refuse(413, "too_large")
        data.extend(part)
    return bytes(data)


async def _receive(request: Request, db: AsyncSession, project_id: UUID | None) -> None:
    raw = await _read(request)
    app = project_id is None
    secret = None
    target = None
    if project_id is None:
        secret = await github_auth.app_webhook_secret(db)
    else:
        row = await drafts.settings_row(db, project_id, lock=True)
        if row and row.git_provider == "github" and row.webhook_ciphertext:
            target = row.target_hash
            secret = secret_service.decrypt_value(row.webhook_ciphertext)
    signatures = request.headers.getlist("x-hub-signature-256")
    if len(signatures) != 1 or not hooks.authentic(secret, raw, signatures[0]):
        _refuse(401, "signature")
    event = request.headers.get("x-github-event")
    if event != "pull_request":
        # Ping and unrelated App events have no effect.
        return
    delivery = request.headers.get("x-github-delivery", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", delivery):
        _refuse(400, "delivery_id")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except ValueError, RecursionError:
        _refuse(400, "json")
    if not isinstance(payload, dict) or not isinstance(payload.get("pull_request"), dict):
        _refuse(400, "payload")
    number = payload.get("number")
    if type(number) is not int or not 0 < number < 2**63:
        _refuse(400, "number")
    candidates = (
        select(GitHubIntegration, ChangeRequestSettings)
        .join(ChangeRequestSettings, ChangeRequestSettings.project_id == GitHubIntegration.project_id)
        .where(ChangeRequestSettings.enabled, ChangeRequestSettings.git_provider == "github", GitHubIntegration.enabled)
        .with_for_update(of=ChangeRequestSettings, read=True)
    )
    if app:
        installation = payload.get("installation")
        identifier = installation.get("id") if isinstance(installation, dict) else None
        if type(identifier) is not int or not 0 < identifier < 2**63:
            _refuse(400, "installation")
        candidates = candidates.where(
            GitHubIntegration.auth_kind == "app", GitHubIntegration.installation_id == identifier
        )
    else:
        candidates = candidates.where(
            GitHubIntegration.project_id == project_id, ChangeRequestSettings.target_hash == target
        )
    delivery_hash = hashlib.sha256(delivery.encode()).hexdigest()
    body_hash = hashlib.sha256(raw).hexdigest()
    matched = False
    for integration, options in await db.execute(candidates.order_by(GitHubIntegration.project_id)):
        if not hooks.matches(integration, payload, app=app) or not await drafts.active_for(
            db, integration, options
        ):
            continue
        matched = True
        # The delivery header is unsigned. A changed ID cannot bypass body
        # deduplication. Both uniqueness rules are scoped to this target.
        await db.execute(
            insert(ChangeDelivery)
            .values(
                project_id=integration.project_id,
                number=number,
                target_hash=options.target_hash,
                delivery_hash=delivery_hash,
                body_hash=body_hash,
            )
            .on_conflict_do_nothing()
        )
    if not matched:
        log.info("github_delivery_ignored", reason="no_enabled_target")
    # get_db commits before the response. Only committed rows are visible to
    # the scheduled worker. This request never contacts GitHub or the broker.


async def require_project_webhook_signature(
    project_id: UUID, request: Request, db: AsyncSession = Depends(get_db)
) -> None:
    await _receive(request, db, project_id)


# activity: none - a transport receipt requests a read and makes no user-visible PR change.
@router.post(
    "/projects/{project_id}", status_code=202, dependencies=[Depends(require_project_webhook_signature)]
)
async def github_project_delivery() -> None:
    """Accept a repository webhook signed with this project's secret."""


# activity: none - the shared App receipt makes no user-visible PR change.
@router.post("/app", status_code=202)
async def github_app_delivery(request: Request, db: AsyncSession = Depends(get_db)) -> None:
    """Refresh each matching project using the configured App installation."""
    await _receive(request, db, None)
