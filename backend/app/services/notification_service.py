"""
Notification preference and history service.

Transaction model (item #2): mutation functions stage changes only; the
router handler owns ``db.commit()``. Read-only helpers are side-effect
free and never touch the transaction.
"""
from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy import and_, delete, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.postgres import NotificationLog, NotificationPreference, Project, User
from app.models.schemas import NotificationPreferenceCreate
from app.services import notification_webhook_secret as webhook_secret
from app.services.notification.egress import (
    WebhookEgressBlocked,
    assert_user_webhook_configurable_async,
)

#: What a project-bound API key is told when it reaches for a preference
#: outside its project, including an "all projects" (``project_id=None``) one.
PREFERENCE_BINDING_DETAIL = (
    "This API key is restricted to a different project; it can only manage "
    "notification preferences for its own project"
)


async def authorize_preference_project(
    db: AsyncSession,
    current_user: User,
    project_id: uuid.UUID | None,
) -> None:
    """403 unless the caller may subscribe to ``project_id``'s notifications (QA-R3-1).

    A preference is a subscription: a row for project P makes the notification
    manager send P's run and transition notifications to the row's
    ``email_override`` or personal webhook. Writing one for a project the
    caller cannot read was a cross-tenant read by another name: any user,
    and any key bound to another project, subscribed to P's "run failed"
    notifications at an address of its choosing.

    * a project-bound API key: only its own project. ``None`` ("all
      projects") is refused too, since it spans every project;
    * a named project: the caller's membership, resolved the canonical way
      (``resolve_project_scope``: ADMIN passes, a member passes, anyone else
      is 403), then 404 for a project that does not exist;
    * ``None`` for anyone else: allowed. It means "every project I can see",
      and the manager confines each delivery to projects the recipient can
      access at send time.
    """
    from app.core.deps import _enforce_api_key_project_binding, resolve_project_scope

    _enforce_api_key_project_binding(current_user, project_id, detail=PREFERENCE_BINDING_DETAIL)
    if project_id is None:
        return
    await resolve_project_scope(db, current_user, str(project_id))
    exists = (
        await db.execute(select(Project.id).where(Project.id == project_id))
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(status_code=404, detail="Project not found")


def _bound_project(current_user: User) -> uuid.UUID | None:
    from app.core.deps import _api_key_bound_project

    return _api_key_bound_project(current_user)


async def get_preference_or_404(db: AsyncSession, pref_id: uuid.UUID, user_id: uuid.UUID) -> NotificationPreference:
    result = await db.execute(
        select(NotificationPreference).where(
            NotificationPreference.id == pref_id,
            NotificationPreference.user_id == user_id,
        )
    )
    pref = result.scalar_one_or_none()
    if not pref:
        raise HTTPException(status_code=404, detail="Preference not found")
    return pref


async def list_preferences(db: AsyncSession, current_user: User):
    stmt = (
        select(NotificationPreference)
        .where(NotificationPreference.user_id == current_user.id)
        .order_by(NotificationPreference.channel, NotificationPreference.project_id)
    )
    bound = _bound_project(current_user)
    if bound is not None:
        # The owner's preferences carry personal webhook URLs (credentials in
        # themselves) and name the owner's other projects. A key bound to one
        # project sees only that project's rows.
        stmt = stmt.where(NotificationPreference.project_id == bound)
    result = await db.execute(stmt)
    return result.scalars().all()


async def _validate_webhook_destinations(
    values: dict, pref: NotificationPreference | None = None
) -> None:
    """Reject unsafe personal webhook origins before changing persistent state."""
    for channel, field in (
        ("Slack", "slack_webhook_url"),
        ("Teams", "teams_webhook_url"),
    ):
        destination = values[field]
        # A disable with no replacement must work even after approval for
        # the retained URL is removed. Any new URL still needs validation.
        if destination is None and pref is not None and values["enabled"]:
            destination = webhook_secret.unseal(getattr(pref, field))
        if not destination:
            continue
        try:
            await assert_user_webhook_configurable_async(channel, destination)
        except WebhookEgressBlocked as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


async def _stored_preference(
    db: AsyncSession, user_id: uuid.UUID, project_id: uuid.UUID | None, channel: str
) -> NotificationPreference | None:
    """The user's subscription for ``project_id`` and ``channel``.

    ``uq_notif_pref`` does not hold for "every project": the project is NULL
    there, and PostgreSQL counts two NULLs as different values, so two first
    saves at once used to leave two rows. The earliest stays; any other is
    removed here, or it would go on sending what the user has changed.
    """
    mine = (
        NotificationPreference.user_id == user_id,
        NotificationPreference.project_id == project_id,
        NotificationPreference.channel == channel,
    )
    result = await db.execute(
        select(NotificationPreference).where(*mine)
        .order_by(NotificationPreference.created_at, NotificationPreference.id).limit(1)
    )
    pref = result.scalar_one_or_none()
    if pref is not None and project_id is None:
        await db.execute(delete(NotificationPreference).where(*mine, NotificationPreference.id != pref.id))
    return pref


async def upsert_preference(
    db: AsyncSession,
    payload: NotificationPreferenceCreate,
    current_user: User,
) -> NotificationPreference:
    await authorize_preference_project(db, current_user, payload.project_id)
    pref = await _stored_preference(db, current_user.id, payload.project_id, payload.channel)
    if pref is None:
        # A first save waits for another one of the same subscription (a double
        # click, a second tab), then looks again.
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"notification_preference:{current_user.id}:{payload.project_id}:{payload.channel}"},
        )
        pref = await _stored_preference(db, current_user.id, payload.project_id, payload.channel)

    values = payload.model_dump()
    await _validate_webhook_destinations(values, pref)
    if pref:
        pref.enabled = values["enabled"]
        pref.events = values["events"]
        pref.failure_rate_threshold = values["failure_rate_threshold"]
        pref.email_override = values["email_override"]
        for field in webhook_secret.FIELDS:
            webhook_secret.apply(pref, field, values[field])
    else:
        pref = NotificationPreference(
            user_id=current_user.id,
            project_id=payload.project_id,
            channel=payload.channel,
            enabled=values["enabled"],
            events=values["events"],
            failure_rate_threshold=values["failure_rate_threshold"],
            email_override=values["email_override"],
            slack_webhook_url=webhook_secret.seal(values["slack_webhook_url"]),
            teams_webhook_url=webhook_secret.seal(values["teams_webhook_url"]),
        )
        db.add(pref)
        await db.flush()  # materialize pref.id for the handler response
    return pref


async def update_preference(
    db: AsyncSession,
    pref_id: uuid.UUID,
    payload: NotificationPreferenceCreate,
    current_user: User,
) -> NotificationPreference:
    pref = await get_preference_or_404(db, pref_id, current_user.id)
    # ``project_id`` is never rewritten here, so the row being written is the
    # STORED project's subscription: that is the one to authorize. A caller
    # who has since lost access must not re-arm it with a new address.
    await authorize_preference_project(db, current_user, pref.project_id)
    values = payload.model_dump()
    await _validate_webhook_destinations(values, pref)
    pref.enabled = values["enabled"]
    pref.events = values["events"]
    pref.failure_rate_threshold = values["failure_rate_threshold"]
    pref.email_override = values["email_override"]
    for field in webhook_secret.FIELDS:
        webhook_secret.apply(pref, field, values[field])
    return pref


async def delete_preference(db: AsyncSession, pref_id: uuid.UUID, current_user: User) -> None:
    pref = await get_preference_or_404(db, pref_id, current_user.id)
    # Deleting one's own row needs no membership (an ex-member cleaning up a
    # stale subscription is fine), but a key bound to one project must not
    # silence its owner's other projects.
    from app.core.deps import _enforce_api_key_project_binding

    _enforce_api_key_project_binding(current_user, pref.project_id, detail=PREFERENCE_BINDING_DETAIL)
    await db.delete(pref)


async def _visible_history(db: AsyncSession, current_user: User):
    """Restrict inbox reads and read-state changes to the credential's current access."""
    from app.core.deps import get_accessible_project_ids
    from app.services.activity.live_vocab import ERASURE_REQUEST_DECLINED_EVENT, IN_APP_CHANNEL

    owned = NotificationLog.user_id == current_user.id
    projects = await get_accessible_project_ids(db, current_user)
    if projects is None:
        return owned
    visible = NotificationLog.project_id.in_(projects)
    if _bound_project(current_user) is not None:
        return and_(owned, visible)
    # A declined erasure request is personal. Other NULL project IDs may
    # belong to old project notifications whose FK was cleared on deletion.
    personal = and_(
        NotificationLog.project_id.is_(None),
        NotificationLog.channel == IN_APP_CHANNEL,
        NotificationLog.event_type == ERASURE_REQUEST_DECLINED_EVENT,
    )
    return and_(owned, or_(visible, personal))


async def list_notification_history(
    db: AsyncSession,
    current_user: User,
    unread_only: bool = False,
    limit: int = 50,
):
    query = (
        select(NotificationLog)
        .where(await _visible_history(db, current_user))
        .order_by(NotificationLog.created_at.desc())
        .limit(limit)
    )
    if unread_only:
        query = query.where(NotificationLog.is_read.is_(False))
    return (await db.execute(query)).scalars().all()


async def unread_notification_count(db: AsyncSession, current_user: User) -> int:
    result = await db.execute(
        select(func.count(NotificationLog.id)).where(
            await _visible_history(db, current_user),
            NotificationLog.is_read.is_(False),
        )
    )
    return result.scalar() or 0


async def mark_notification_read(db: AsyncSession, log_id: uuid.UUID, current_user: User) -> None:
    await db.execute(
        update(NotificationLog)
        .where(
            NotificationLog.id == log_id,
            await _visible_history(db, current_user),
        )
        .values(is_read=True)
    )


async def mark_all_notifications_read(db: AsyncSession, current_user: User) -> None:
    await db.execute(
        update(NotificationLog)
        .where(
            await _visible_history(db, current_user),
            NotificationLog.is_read.is_(False),
        )
        .values(is_read=True)
    )


async def resolve_notification_overrides(
    db: AsyncSession,
    current_user: User,
    preference_id: uuid.UUID | None,
):
    if not preference_id:
        return None, None, None

    result = await db.execute(
        select(NotificationPreference).where(
            NotificationPreference.id == preference_id,
            NotificationPreference.user_id == current_user.id,
        )
    )
    pref = result.scalar_one_or_none()
    if not pref:
        return None, None, None
    bound = _bound_project(current_user)
    if bound is not None and pref.project_id != bound:
        # Same as a missing preference: a bound key does not learn, or use,
        # the owner's overrides for another project.
        return None, None, None
    return (
        pref.email_override,
        webhook_secret.unseal(pref.slack_webhook_url),
        webhook_secret.unseal(pref.teams_webhook_url),
    )
