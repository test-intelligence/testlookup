"""Authenticate a GitLab delivery and enqueue a refresh of current MR state."""

import hashlib
import json
from typing import NoReturn
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db
from app.models.postgres import ChangeDelivery
from app.routers.github_deliveries import read_delivery
from app.services import (
    change_request_settings as drafts,
    gitlab_integration_service,
    gitlab_webhook_auth,
    secret_service,
)

router = APIRouter(prefix="/api/v1/webhooks/gitlab", tags=["GitLab Integration"])
log = structlog.get_logger(__name__)


def _refuse(status: int, reason: str) -> NoReturn:
    log.warning("gitlab_delivery_refused", reason=reason)
    raise HTTPException(
        status,
        "GitLab delivery refused.",
        headers={"Retry-After": "60"} if status == 429 else None,
    )


async def require_gitlab_delivery_auth(
    project_id: UUID, request: Request, db: AsyncSession = Depends(get_db)
) -> None:
    raw = await read_delivery(request, "gitlab", _refuse)
    policy = await drafts.settings_row(db, project_id, lock=True)
    if not policy or policy.git_provider != "gitlab" or not policy.webhook_ciphertext:
        _refuse(401, "auth")
    secret = secret_service.decrypt_value(policy.webhook_ciphertext)
    delivery_id = gitlab_webhook_auth.verified_id(secret, request.headers, raw)
    if not delivery_id:
        _refuse(401, "auth")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except ValueError, RecursionError:
        _refuse(400, "json")
    if not isinstance(payload, dict):
        _refuse(400, "payload")
    if payload.get("object_kind") != "merge_request":
        return
    integration = await gitlab_integration_service.get_integration(db, project_id)
    if (
        not integration
        or not gitlab_webhook_auth.matches(integration, payload)
        or not await drafts.active_for(db, integration, policy)
    ):
        return
    await db.execute(
        insert(ChangeDelivery)
        .values(
            project_id=project_id,
            number=payload["object_attributes"]["iid"],
            target_hash=policy.target_hash,
            delivery_hash=hashlib.sha256(delivery_id.encode()).hexdigest(),
            body_hash=hashlib.sha256(raw).hexdigest(),
        )
        .on_conflict_do_nothing()
    )


# activity: none - authenticated receipts request a read and make no user-visible change.
@router.post(
    "/projects/{project_id}",
    status_code=202,
    dependencies=[Depends(require_gitlab_delivery_auth)],
)
async def gitlab_project_delivery() -> None:
    """Ask the worker to re-read a merge request from the configured GitLab project."""
