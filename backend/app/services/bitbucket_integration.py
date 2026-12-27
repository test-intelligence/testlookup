"""Project-scoped Bitbucket connections. An edit always requires fresh consent."""

from __future__ import annotations

import hashlib
import json
import re
from typing import cast
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import undefer

from app.core.deps import api_key_grant, holds_role_for_project_write
from app.models.postgres import (
    BitbucketIntegration as Integration,
    Project,
    User,
    UserRole,
)
from app.services import secret_service, github_webhook_auth
from app.services.activity.service import ActorRef, record
from app.services.bitbucket_source import (
    CLOUD,
    DENIED,
    Provider,
    Source,
    Target,
    repository,
)
from app.services.change_hosts import https_base
from app.services.change_source import ChangeUnavailable

EDITIONS = ("bitbucket_dc", "bitbucket_cloud")


class Connect(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    expected_id: UUID | None
    api_base: str = Field(max_length=512)
    repository: str = Field(max_length=256)
    token: SecretStr = Field(repr=False)
    comment_author: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9{}_-]{1,64}$")


class Connection(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    repository: str
    api_base: str
    comment_author: str | None


def binding(item: Integration) -> str:
    values = [
        str(item.id),
        item.provider,
        item.api_base,
        item.repository,
        item.comment_author,
    ]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


async def get(
    db: AsyncSession,
    project: UUID,
    provider: str,
    *,
    lock: bool = False,
    credential: bool = False,
) -> Integration | None:
    stmt = (
        select(Integration)
        .filter_by(project_id=project, provider=provider)
        .execution_options(populate_existing=True)
    )
    if lock:
        stmt = stmt.with_for_update()
    if credential:
        stmt = stmt.options(undefer(Integration.token_ciphertext))
    return await db.scalar(stmt)


async def manage(
    db: AsyncSession,
    project: UUID,
    provider: Provider,
    user: User,
    expected: UUID | None,
    values: Connect | None,
) -> Integration | None:
    from app.services import change_request_settings as drafts

    if (
        not drafts.human_sponsor(user)
        or api_key_grant(user) is not None
        or not await holds_role_for_project_write(db, user, project, UserRole.QA_LEAD)
    ):
        raise HTTPException(
            403, "A signed-in project QA lead must manage this credential."
        )
    active = await db.scalar(
        select(Project).filter_by(id=project, is_active=True).with_for_update()
    )
    if not active:
        raise HTTPException(404, "Project not found.")
    item = await get(db, project, provider, lock=True)
    if (item.id if item else None) != expected:
        raise HTTPException(409, "The connection changed. Reload before saving.")
    policy = await drafts.settings_row(db, project, lock=True)
    if policy and policy.git_provider == provider:
        if policy.enabled:
            raise HTTPException(
                409, "Switch off drafting before changing this connection."
            )
        policy.target_hash = policy.webhook_ciphertext = None
        policy.comment_enabled = False
        policy.poll_error = policy.last_poll_at = None
    if values is None:
        if not item:
            raise HTTPException(404, "Connection not found.")
        await db.delete(item)
        item = None
    else:
        token = values.token.get_secret_value()
        if (
            not 12 <= len(token) <= 4096
            or not token.isascii()
            or not token.isprintable()
            or " " in token
            or not github_webhook_auth.usable(token)
        ):
            raise HTTPException(422, "Enter a valid Bitbucket access token.")
        try:
            base = https_base(values.api_base)
            repo = repository(values.repository)
            if (provider == "bitbucket_cloud") != (base == CLOUD):
                raise ValueError
            Target(provider, base, repo, token)
        except ValueError:
            raise HTTPException(
                422, "Check the Bitbucket HTTPS base and repository."
            ) from None
        if values.comment_author is not None:
            if provider == "bitbucket_dc":
                valid = bool(re.fullmatch(r"[1-9][0-9]{0,18}", values.comment_author))
            else:
                try:
                    valid = (
                        values.comment_author
                        == "{" + str(UUID(values.comment_author)) + "}"
                    )
                except ValueError:
                    valid = False
            if not valid:
                raise HTTPException(
                    422,
                    "Enter the service user's numeric Data Center ID or Cloud UUID in braces.",
                )
        if not item:
            item = Integration(project_id=project, provider=provider)
            db.add(item)
        item.id = uuid4()
        item.repository = repo
        item.api_base = base
        item.enabled = True
        item.comment_author = values.comment_author
        item.token_ciphertext = secret_service.encrypt_value(token)
    await db.flush()
    await record(
        db,
        project_id=project,
        event_type="project.updated",
        actor=ActorRef.from_user(user),
        entity_id=project,
        entity_label=active.name,
        changed_fields=[
            provider + "_connection" if item else provider + "_disconnected"
        ],
        strict=True,
    )
    return item


async def for_project(
    sessions: async_sessionmaker[AsyncSession],
    project_id: UUID,
    repo: str,
    *,
    provider: str,
    expected: str,
    excluded_paths: tuple[str, ...] = (),
    excluded_bots: tuple[str, ...] = (),
) -> Source:
    from app.services import change_request_settings as drafts
    from app.services.bitbucket_dc import DataCenter
    from app.services.bitbucket_cloud import Cloud

    async with sessions() as db:
        item = await get(db, project_id, provider, credential=True)
        policy = await drafts.settings_row(db, project_id)
        if (
            not item
            or item.repository != repo
            or provider not in EDITIONS
            or binding(item) != expected
            or not await drafts.active_for(db, item, policy)
        ):
            raise ChangeUnavailable(DENIED)
        token = secret_service.decrypt_value(item.token_ciphertext)
        if not token:
            raise ChangeUnavailable(DENIED)
        target = Target(
            cast(Provider, provider), item.api_base, repo, token, item.comment_author
        )
    reader = Cloud if provider == "bitbucket_cloud" else DataCenter
    return reader(target, excluded_paths, excluded_bots)
