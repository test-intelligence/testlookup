"""Single writer for PR snapshot state. Callers own the transaction.

All writers lock the request first. A worker carries the snapshot ID and revision
across network I/O, never a database session. Refresh locked rows even in a
session that has seen a previous version.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.postgres import ChangeDelivery, ChangeRequest, ChangeRequestSettings, ChangeSnapshot
from app.services import commit_author_pseudonym
from app.services.change_source import Change, ChangeSource, ChangeUnavailable, FetchedChange, file_digest
from app.services.redaction_service import redact_credential_shapes, redact_text
from app.services.retention_hold_service import project_not_held

RETENTION = timedelta(days=60)
_NEXT = {
    "received": {"fetching", "skipped"},
    "fetching": {"ready", "failed"},
    "ready": {"generating"},
    "generating": {"drafted", "no_tests", "failed"},
}
_RETRY = {"failed": "received", "skipped": "received", "drafted": "ready", "no_tests": "ready"}


class StaleSnapshot(ValueError):
    """The caller lost a race, or the row is outside the caller's project."""


def next_state(current: str, target: str, *, manual: bool = False) -> str:
    if manual and _RETRY.get(current) == target:
        return target
    if not manual and target in _NEXT.get(current, set()):
        return target
    raise ValueError("Invalid change snapshot transition")


def _move(snapshot: ChangeSnapshot, target: str, reason: str | None = None) -> None:
    snapshot.state = target
    snapshot.reason = reason
    snapshot.revision += 1


def _restart(snapshot: ChangeSnapshot) -> None:
    snapshot.attempt += 1
    # A rebase can reuse the same row while the previous worker is still
    # calling the provider. Keep its project lease until it exits or expires.
    snapshot.files = []
    snapshot.omitted_files = []
    snapshot.context_hash = None
    _move(snapshot, "received")


async def observe(db: AsyncSession, project_id: UUID, change: Change) -> ChangeSnapshot:
    """Serialize poll and webhook observations. Repeat delivery preserves work."""
    identity = dict(
        project_id=project_id,
        provider=change.provider,
        repository=change.repository,
        number=change.number,
    )
    title = redact_text(change.title)
    branch = redact_credential_shapes(change.base_branch)[:255]
    login = change.author_login
    if login and await commit_author_pseudonym.enabled_for(db, project_id):
        login = commit_author_pseudonym.pseudonym(project_id, login)
    await db.execute(
        insert(ChangeRequest)
        .values(
            **identity,
            head_sha=change.head_sha,
            base_branch=branch,
            state=change.state,
            closed_at=change.closed_at,
            url=change.url,
            title=title[:512],
            author_login=login,
        )
        .on_conflict_do_nothing(constraint="uq_change_request_identity")
    )
    request = (
        await db.scalars(
            select(ChangeRequest)
            .filter_by(**identity)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).one()
    # A new host can reuse the same repository path, number and even SHA.
    # Do not let a new integration inherit a different site's draft history.
    if change.provider in {"github", "gitlab", "bitbucket_dc", "bitbucket_cloud"} and request.url != change.url:
        if change.provider != "github" or request.url.lower() != change.url.lower():
            raise StaleSnapshot
    previous_state = request.state
    branch_changed = request.base_branch != branch

    async def find(head: str) -> ChangeSnapshot | None:
        return await db.scalar(
            select(ChangeSnapshot)
            .filter_by(change_request_id=request.id, head_sha=head)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    if request.head_sha != change.head_sha:
        if request.authorship_reason != "manual":
            request.authorship, request.authorship_reason = "unknown", "insufficient"
        old = await find(request.head_sha)
        if old is not None:
            _move(old, "superseded")
    request.head_sha = change.head_sha
    request.merge_sha = change.merge_sha if change.state == "merged" else None
    request.base_branch = branch
    request.title = title[:512]
    request.url = change.url
    request.state = change.state
    request.closed_at = change.closed_at
    if not request.login_erased:
        request.author_login = login

    snapshot = await find(change.head_sha)
    if snapshot is None:
        snapshot = ChangeSnapshot(
            change_request_id=request.id,
            head_sha=change.head_sha,
            base_sha=change.base_sha,
            state="received",
            revision=1,
            attempt=1,
            is_fork=change.is_fork,
        )
        db.add(snapshot)
    elif (
        branch_changed
        or snapshot.base_sha != change.base_sha
        or snapshot.is_fork != change.is_fork
        or snapshot.state == "superseded"
        or (previous_state != "open" and change.state == "open" and snapshot.state == "skipped")
    ):
        # An authoritative return to an old head reuses its unique row.
        _restart(snapshot)
        snapshot.base_sha = change.base_sha
        snapshot.is_fork = change.is_fork
    if change.state == "closed" or (change.state != "open" and snapshot.state not in {"drafted", "no_tests"}):
        if snapshot.state != "skipped" or snapshot.reason != change.state:
            _move(snapshot, "skipped", change.state)
    await db.flush()
    if change.state == "closed":
        from app.services.pr_draft_replacement import retire_closed

        await retire_closed(db, request)
    return snapshot


async def lock_current(
    db: AsyncSession,
    project_id: UUID,
    snapshot_id: UUID,
    revision: int,
) -> tuple[ChangeRequest, ChangeSnapshot]:
    request = await db.scalar(
        select(ChangeRequest)
        .join(ChangeSnapshot)
        .where(ChangeRequest.project_id == project_id, ChangeSnapshot.id == snapshot_id)
        .with_for_update(of=ChangeRequest)
        .execution_options(populate_existing=True)
    )
    if request is None or request.state != "open":
        raise StaleSnapshot
    snapshot = await db.get(ChangeSnapshot, snapshot_id, with_for_update=True, populate_existing=True)
    if (
        snapshot is None
        or snapshot.change_request_id != request.id
        or snapshot.head_sha != request.head_sha
        or snapshot.revision != revision
    ):
        raise StaleSnapshot
    return request, snapshot


def _metadata(
    request: ChangeRequest, snapshot: ChangeSnapshot, fetched: FetchedChange,
) -> tuple[list[dict], list[dict]]:
    info = fetched.change
    if (
        info.repository != request.repository
        or info.provider != request.provider
        or info.number != request.number
        or info.state != request.state
        or info.head_sha != snapshot.head_sha
        or info.base_sha != snapshot.base_sha
        or redact_credential_shapes(info.base_branch)[:255] != request.base_branch
        or info.is_fork != snapshot.is_fork
    ):
        raise StaleSnapshot
    included: list[dict] = []
    omitted: list[dict] = []
    for item in fetched.files:
        path = redact_credential_shapes(item.path)
        digest = item.digest
        if digest is None and item.patch and not item.omitted:
            digest = file_digest(item.patch, item.content)
        metadata = {"path": path[:1024], "digest": digest, "omitted": item.omitted}
        (omitted if item.omitted else included).append(metadata)
    if fetched.unlisted_files:
        omitted.append({"omitted": "provider_limit", "count": fetched.unlisted_files})
    return included, omitted


async def check_context(
    db: AsyncSession, project_id: UUID, snapshot_id: UUID, revision: int, fetched: FetchedChange
) -> ChangeSnapshot:
    """Validate the fetched input against the project and pinned file manifest."""
    request, snapshot = await lock_current(db, project_id, snapshot_id, revision)
    if snapshot.state != "ready":
        raise StaleSnapshot
    verify_material(request, snapshot, fetched)
    return snapshot


def verify_material(request: ChangeRequest, snapshot: ChangeSnapshot, fetched: FetchedChange) -> None:
    """Validate the same pinned file bytes for generation and later comparison."""
    for item in fetched.files:
        if not item.omitted and (
            not item.patch or (item.digest and item.digest != file_digest(item.patch, item.content))
        ):
            raise StaleSnapshot
    if (
        request.title != redact_text(fetched.change.title)[:512]
        or (snapshot.files, snapshot.omitted_files) != _metadata(request, snapshot, fetched)
    ):
        raise StaleSnapshot


def refresh_pending():
    """Correlate with the project settings and PR being checked."""
    return (
        select(ChangeDelivery.id)
        .where(
            ChangeDelivery.project_id == ChangeRequestSettings.project_id,
            ChangeDelivery.target_hash == ChangeRequestSettings.target_hash,
            ChangeDelivery.number == ChangeRequest.number,
            ChangeDelivery.finished_at.is_(None),
        )
        .correlate(ChangeRequestSettings, ChangeRequest)
        .exists()
    )


def fail_job(snapshot: ChangeSnapshot, reason: str) -> None:
    """Terminate a locked lease, including a failure preparing ready context."""
    if snapshot.state == "ready":
        _move(snapshot, "generating")
    if snapshot.state in {"fetching", "generating"}:
        _move(snapshot, "failed", redact_text(reason)[:160])


async def lock_generation(
    db: AsyncSession, project_id: UUID, snapshot_id: UUID, revision: int, digest: str
) -> ChangeSnapshot:
    """Require the current open head and the exact input the worker collected."""
    request, snapshot = await lock_current(db, project_id, snapshot_id, revision)
    if snapshot.state != "generating" or snapshot.context_hash != digest:
        raise StaleSnapshot
    if snapshot.generation_deadline and (
        snapshot.generation_deadline <= datetime.now(timezone.utc)
        or not await db.scalar(
            select(ChangeRequest.id)
            .join(ChangeRequestSettings, ChangeRequestSettings.project_id == ChangeRequest.project_id)
            .where(ChangeRequest.id == request.id, ~refresh_pending())
        )
    ):
        raise StaleSnapshot
    return snapshot


async def advance(
    db: AsyncSession,
    project_id: UUID,
    snapshot_id: UUID,
    revision: int,
    target: str,
    *,
    manual: bool = False,
    reason: str | None = None,
    fetched: FetchedChange | None = None,
) -> ChangeSnapshot:
    """Apply a worker result only to the exact active observation it claimed."""
    request, snapshot = await lock_current(db, project_id, snapshot_id, revision)
    if manual and snapshot.generation_deadline:
        raise StaleSnapshot
    next_state(snapshot.state, target, manual=manual)
    if (target == "ready" and not manual) != (fetched is not None):
        raise ValueError("Only completion of a fetch requires file metadata")
    if fetched is not None:
        snapshot.files, snapshot.omitted_files = _metadata(request, snapshot, fetched)
    if target in {"skipped", "failed", "no_tests"}:
        if not reason or not reason.strip():
            raise ValueError("A reason is required")
        reason = redact_text(reason)[:160]
    else:
        reason = None
    if manual and target == "received":
        _restart(snapshot)
    else:
        if manual:
            snapshot.attempt += 1
            snapshot.context_hash = None
        _move(snapshot, target, reason)
    await db.flush()
    return snapshot


async def fetch(
    sessions: async_sessionmaker[AsyncSession],
    project_id: UUID,
    snapshot_id: UUID,
    revision: int,
    source: ChangeSource,
) -> FetchedChange | None:
    """Claim once, release the transaction for HTTP, then recheck ownership.

    A changed head/base observed by the reader can supersede the claim only
    while it is still current. A newer poll or webhook always wins the race.
    """
    async with sessions.begin() as db:
        row = await advance(db, project_id, snapshot_id, revision, "fetching")
        parent = await db.get(ChangeRequest, row.change_request_id)
        if parent is None:
            raise StaleSnapshot
        provider, repository, number = parent.provider, parent.repository, parent.number
        claimed = row.revision
    try:
        async with asyncio.timeout(120):
            fetched = await source.read(repository, number)
        info = fetched.change
        if (info.provider, info.repository, info.number) != (provider, repository, number):
            raise ChangeUnavailable("The provider returned a different pull request.")
    except (ChangeUnavailable, TimeoutError) as exc:
        reason = str(exc) if isinstance(exc, ChangeUnavailable) else "The pull request read timed out."
        async with sessions.begin() as db:
            await advance(db, project_id, snapshot_id, claimed, "failed", reason=reason)
        raise
    async with sessions.begin() as db:
        await lock_current(db, project_id, snapshot_id, claimed)
        current = await observe(db, project_id, info)
        if current.state == "received":
            await advance(db, project_id, current.id, current.revision, "fetching")
        if current.state != "fetching":
            return None
        await advance(db, project_id, current.id, current.revision, "ready", fetched=fetched)
    return fetched


async def expire_closed(db: AsyncSession, *, now: datetime, limit: int = 500) -> int:
    """Expire closed requests and idle build reports, never the project's cases."""
    # Lock parents in the same order as observations. A concurrent reopen either
    # wins before the age check or creates a new active row after expiry.
    expired = (
        select(ChangeRequest.id)
        .where(
            or_(
                and_(
                    ChangeRequest.closed_at <= now - RETENTION,
                    ChangeRequest.state.in_(("closed", "merged")),
                ),
                # Isolated builds cannot provide an authoritative closure.
                and_(
                    ChangeRequest.provider == "ci",
                    ChangeRequest.updated_at <= now - RETENTION,
                ),
            ),
            project_not_held(ChangeRequest.project_id, now=now),
        )
        .order_by(ChangeRequest.closed_at, ChangeRequest.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    result = await db.execute(
        delete(ChangeRequest)
        .where(ChangeRequest.id.in_(expired))
        .execution_options(synchronize_session=False)
    )
    return int(getattr(result, "rowcount", 0) or 0)
