"""Verify the exact bytes before parsing a Bitbucket PR delivery."""

import hashlib
import json
from typing import NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db
from app.models.postgres import ChangeDelivery
from app.routers.github_deliveries import read_delivery
from app.services import (
    bitbucket_integration as bitbucket,
    change_request_settings as drafts,
    github_webhook_auth,
    secret_service,
)
from app.services.bitbucket_source import repository

router = APIRouter(prefix="/api/v1/webhooks", tags=["Bitbucket Integration"])

DC = {
    "pr:opened",
    "pr:modified",
    "pr:from_ref_updated",
    "pr:merged",
    "pr:declined",
    "pr:deleted",
}
CLOUD = {
    "pullrequest:created",
    "pullrequest:updated",
    "pullrequest:fulfilled",
    "pullrequest:rejected",
}


def refuse(status: int, reason: str) -> NoReturn:
    raise HTTPException(
        status,
        "Bitbucket delivery refused.",
        headers={"Retry-After": "60"} if status == 429 else None,
    )


def identify(data: dict, provider: str, event: str, expected: str) -> int | None:
    try:
        if provider == "bitbucket_dc":
            if event not in DC or event != data.get("eventKey"):
                return None
            pr = data["pullRequest"]
            target = pr["toRef"]["repository"]
            name = repository(target["project"]["key"] + "/" + target["slug"])
        else:
            if event not in CLOUD:
                return None
            pr = data["pullrequest"]
            name = repository(pr["destination"]["repository"]["full_name"])
            if repository(data["repository"]["full_name"]) != name:
                return None
        number = pr["id"]
        if name == expected and type(number) is int and 0 < number < 2**63:
            return number
    except KeyError, ValueError, TypeError, AttributeError:
        pass
    return None


async def require_bitbucket_delivery_auth(
    project_id: UUID, request: Request, db: AsyncSession = Depends(get_db)
) -> None:
    provider = (
        "bitbucket_dc"
        if request.scope["endpoint"] is bitbucket_dc
        else "bitbucket_cloud"
        if request.scope["endpoint"] is bitbucket_cloud
        else ""
    )
    if provider not in bitbucket.EDITIONS:
        refuse(401, "auth")
    raw = await read_delivery(request, provider, refuse)
    row = await drafts.settings_row(db, project_id, lock=True)
    if not row or row.git_provider != provider or not row.webhook_ciphertext:
        refuse(401, "auth")
    secret = secret_service.decrypt_value(row.webhook_ciphertext)
    signatures = request.headers.getlist("x-hub-signature")
    if len(signatures) != 1 or not github_webhook_auth.authentic(
        secret, raw, signatures[0]
    ):
        refuse(401, "auth")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except ValueError, RecursionError:
        refuse(400, "json")
    if not isinstance(payload, dict):
        refuse(400, "payload")
    item = await bitbucket.get(db, project_id, provider)
    if not item or not await drafts.active_for(db, item, row):
        return
    number = identify(
        payload, provider, request.headers.get("x-event-key", ""), item.repository
    )
    if number is None:
        return
    # A receipt only schedules a read. Identity and the commit come from
    # that authenticated read. Retries of identical signed bytes coalesce.
    digest = hashlib.sha256(raw).hexdigest()
    await db.execute(
        insert(ChangeDelivery)
        .values(
            project_id=project_id,
            number=number,
            target_hash=row.target_hash,
            delivery_hash=digest,
            body_hash=digest,
        )
        .on_conflict_do_nothing()
    )


# activity: none - a signed receipt only schedules a host refresh.
@router.post(
    "/bitbucket_dc/projects/{project_id}",
    status_code=202,
    dependencies=[Depends(require_bitbucket_delivery_auth)],
)
async def bitbucket_dc() -> None:
    """Schedule a Data Center pull request refresh."""


# activity: none - a signed receipt only schedules a host refresh.
@router.post(
    "/bitbucket_cloud/projects/{project_id}",
    status_code=202,
    dependencies=[Depends(require_bitbucket_delivery_auth)],
)
async def bitbucket_cloud() -> None:
    """Schedule a Cloud pull request refresh."""
