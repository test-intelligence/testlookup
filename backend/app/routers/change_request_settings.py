"""Project controls for drafting test cases from pull requests."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    get_current_active_user,
    get_db,
    holds_role_for_project_write,
    require_project_access,
    require_role,
)
from app.models.postgres import User, UserRole
from app.services import change_request_settings as drafts, draft_hosts

router = APIRouter(prefix="/api/v1/projects", tags=["GitHub Integration"])
_PATH = "/{project_id}/change-request-settings"


def _human(user: User) -> None:
    if not drafts.human_sponsor(user):
        raise HTTPException(403, "Only a person can manage pull request drafting.")


@router.get(_PATH, response_model=drafts.DraftSettingsRead)
async def get_draft_settings(
    project_id: uuid.UUID,
    git_provider: draft_hosts.Provider = "github",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    _: User = Depends(require_project_access()),
):
    editable = drafts.human_sponsor(
        current_user
    ) and await holds_role_for_project_write(
        db, current_user, project_id, UserRole.QA_LEAD
    )
    return await drafts.describe(
        db, project_id, can_edit=editable, git_provider=git_provider
    )


@router.put(_PATH, response_model=drafts.DraftSettingsRead)
async def update_draft_settings(
    project_id: uuid.UUID,
    payload: drafts.DraftSettingsUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
    _: User = Depends(require_project_access()),
):
    _human(current_user)
    await drafts.save(db, project_id, payload, current_user)
    return await drafts.describe(
        db, project_id, can_edit=True, git_provider=payload.git_provider
    )


@router.post(_PATH + "/webhook-secret", response_model=drafts.DraftWebhookSecret)
async def rotate_draft_webhook_secret(
    project_id: uuid.UUID,
    payload: drafts.DraftWebhookTarget,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
    _: User = Depends(require_project_access()),
):
    """Replace the repository signing secret and return the new value only once."""
    _human(current_user)
    response.headers["Cache-Control"] = "no-store"
    return await drafts.rotate(
        db,
        project_id,
        payload.target,
        current_user,
        git_provider=payload.git_provider,
        mode=payload.mode,
    )


@router.post(_PATH + "/test", response_model=drafts.DraftWebhookTest)
async def send_draft_test_event(
    project_id: uuid.UUID,
    payload: drafts.DraftWebhookTarget,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
    _: User = Depends(require_project_access()),
):
    """Check the webhook secret locally without contacting a Git host or model."""
    _human(current_user)
    return await drafts.test_event(
        db, project_id, payload.target, current_user, git_provider=payload.git_provider
    )
