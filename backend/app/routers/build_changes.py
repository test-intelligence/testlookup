"""Bounded CI ingestion. Only a project-bound key can report an unverified change."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    INGEST_MIN_ROLE,
    INGEST_PROJECT_ROLE_DETAIL,
    ensure_ingest_role,
    get_api_key_context,
    get_db,
    holds_role_for_project_write,
    resolve_project_scope,
)
from app.models.postgres import Project, User
from app.services import (
    build_change,
    change_request_settings,
    change_snapshots,
    feature_flags,
)
from app.services.activity.service import ActorRef, record
from app.services.ingestion_rate_limit import enforce_ingest_rate_limit

router = APIRouter(prefix="/api/v1/projects", tags=["Pull requests"])
MAX_BODY = 4 * 1024 * 1024


class Receipt(BaseModel):
    snapshot_id: UUID
    provenance: Literal["build_reported"] = "build_reported"
    included: int
    omitted: int


async def read_report(request: Request) -> build_change.BuildReport:
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "application/json"
    ):
        raise HTTPException(415, "Send the change as JSON.")
    length = request.headers.get("content-length")
    if length is not None and (
        not length.isdecimal() or len(length) > 10 or int(length) > MAX_BODY
    ):
        raise HTTPException(413, "Change upload exceeds 4 MiB.")
    body = bytearray()
    async for part in request.stream():
        if len(body) + len(part) > MAX_BODY:
            raise HTTPException(413, "Change upload exceeds 4 MiB.")
        body.extend(part)
    try:
        return build_change.BuildReport.model_validate_json(body)
    except ValueError:
        # Never echo repository input in a validation response.
        raise HTTPException(422, "Invalid build change report.") from None


def _report_body() -> dict:
    # Streaming the body keeps the byte cap ahead of JSON parsing. Describe
    # the same input model in OpenAPI without a document-level $defs link.
    schema = build_change.BuildReport.model_json_schema()
    schema["properties"]["files"]["items"] = schema.pop("$defs")["BuildFile"]
    return {"required": True, "content": {"application/json": {"schema": schema}}}


@router.post(
    "/{project_id}/change-requests/upload",
    openapi_extra={"requestBody": _report_body()},
)
async def upload_change(
    project_id: UUID,
    request: Request,
    auth: tuple[User, UUID | None] = Depends(get_api_key_context),
    db: AsyncSession = Depends(get_db),
) -> Receipt:
    """Report a CI snapshot using this project's write key, without contacting a host."""
    user, bound_project = auth
    if bound_project != project_id:
        raise HTTPException(403, "A key bound to this project is required.")
    ensure_ingest_role(user)
    await resolve_project_scope(db, user, str(project_id))
    if not await holds_role_for_project_write(db, user, project_id, INGEST_MIN_ROLE):
        raise HTTPException(403, INGEST_PROJECT_ROLE_DETAIL)
    if not await db.scalar(select(Project.is_active).filter_by(id=project_id)):
        raise HTTPException(404, "Active project not found.")
    if not await feature_flags.is_enabled(
        change_request_settings.FLAG, db=db, project_id=project_id, fresh=True
    ):
        raise HTTPException(403, "Pull request drafts are disabled for this project.")
    await enforce_ingest_rate_limit(str(project_id))
    payload = await read_report(request)
    try:
        snapshot = await build_change.report(db, project_id, payload)
    except change_snapshots.StaleSnapshot:
        raise HTTPException(
            409, "This build conflicts with a previously reported snapshot."
        ) from None
    except ValueError:
        raise HTTPException(422, "Invalid build change report.") from None
    await record(
        db,
        project_id=project_id,
        event_type="test_library.pr_build_reported",
        actor=ActorRef.from_user(user),
        entity_id=project_id,
        entity_label=f"PR #{payload.number}",
        strict=True,
    )
    return Receipt(
        snapshot_id=snapshot.id,
        included=len(snapshot.files),
        omitted=sum(item.get("count", 1) for item in snapshot.omitted_files),
    )
