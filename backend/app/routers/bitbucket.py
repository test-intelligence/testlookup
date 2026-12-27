"""Bitbucket repository credentials managed by interactive project leads."""

from collections.abc import Callable, Coroutine
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.requests import Request
from starlette.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    get_db,
    require_project_access,
    require_role,
    holds_role_for_project_write,
    api_key_grant,
)
from app.models.postgres import User, UserRole
from app.services import (
    bitbucket_integration as service,
    change_request_settings as drafts,
)
from app.services.bitbucket_source import Provider


class _CredentialRoute(APIRoute):
    """Validation errors can include the entire request, including the access token."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        endpoint = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await endpoint(request)
            except RequestValidationError:
                raise HTTPException(
                    422, "Check the Bitbucket connection fields."
                ) from None

        return handle


router = APIRouter(
    route_class=_CredentialRoute,
    prefix="/api/v1/projects",
    tags=["Bitbucket Integration"],
)
_PATH = "/{project_id}/bitbucket/{provider}"


@router.get(_PATH)
async def bitbucket_connection(
    project_id: UUID,
    provider: Provider,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
    _: User = Depends(require_project_access()),
) -> service.Connection | None:
    if (
        not drafts.human_sponsor(current_user)
        or api_key_grant(current_user) is not None
        or not await holds_role_for_project_write(
            db, current_user, project_id, UserRole.QA_LEAD
        )
    ):
        raise HTTPException(403, "Project QA lead access required.")
    row = await service.get(db, project_id, provider)
    return service.Connection.model_validate(row) if row else None


@router.put(_PATH)
async def connect_bitbucket(
    project_id: UUID,
    provider: Provider,
    payload: service.Connect,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
    _: User = Depends(require_project_access()),
) -> service.Connection:
    row = await service.manage(
        db, project_id, provider, current_user, payload.expected_id, payload
    )
    return service.Connection.model_validate(row)


@router.delete(_PATH, status_code=204)
async def disconnect_bitbucket(
    project_id: UUID,
    provider: Provider,
    expected_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
    _: User = Depends(require_project_access()),
) -> None:
    await service.manage(db, project_id, provider, current_user, expected_id, None)
