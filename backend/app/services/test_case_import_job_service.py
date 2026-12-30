"""The life of a background import, or of an undo (TM-1 I3, I7): asked for, claimed, advanced, over.

The row is the job. A worker holds it by ``run_token``: every change it makes
is guarded on the token, in the same transaction as the cases it wrote, so a
worker that lost the job (it was thought dead, and another took over) writes
nothing more. ``last_row`` moves with the cases, so a job goes on after the
last committed batch.

Stage-only: the route or the runner commits.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional

from fastapi import HTTPException, status
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.case_import_mapping import ImportMapping, read_mapping
from app.core.credential_context import REQUEST_CREDENTIAL_CTX
from app.core.permissions import rank_index
from app.models.postgres import ProjectMember, TestCaseImport, TestCaseImportRow, User, UserRole
from app.services import test_case_import_job_vocab as vocab
from app.services import test_case_import_record as record
from app.services.test_case_import_job_vocab import CANCELLED, CHECKED, FAILED, QUEUED, RUNNING, SUCCEEDED

_JOB, _ROW = TestCaseImport, TestCaseImportRow


def _now() -> datetime:
    return datetime.now(timezone.utc)


def refusal(code: str, http_status: int = status.HTTP_409_CONFLICT, **fmt: Any) -> HTTPException:
    return HTTPException(status_code=http_status, detail=vocab.error_detail(code, **fmt))


# ── asked for ────────────────────────────────────────────────────────────────


async def live_job(db: AsyncSession, project_id: uuid.UUID) -> Optional[TestCaseImport]:
    rows = await db.execute(
        select(_JOB).where(_JOB.project_id == project_id, _JOB.status.in_(vocab.LIVE_STATUSES)).limit(1)
    )
    return rows.scalar_one_or_none()


async def _create(db: AsyncSession, job: TestCaseImport) -> TestCaseImport:
    """Stage the job; 409 ``import_running`` when the project has one in progress (the unique index decides)."""
    if await live_job(db, job.project_id) is not None:
        raise refusal("import_running")
    try:
        async with db.begin_nested():
            db.add(job)
            await db.flush()
    except IntegrityError:
        raise refusal("import_running") from None
    return job


def _new(project_id: uuid.UUID, user: User, *, kind: str, file_name: str, fmt: str, **values: Any) -> TestCaseImport:
    credential_kind, credential_id = REQUEST_CREDENTIAL_CTX.get() or (None, None)
    now = _now()
    return TestCaseImport(
        id=uuid.uuid4(), project_id=project_id, requested_by_id=user.id, kind=kind, background=True, status=QUEUED,
        file_name=file_name, format=fmt, counts={}, report={}, credential_kind=credential_kind,
        credential_id=credential_id, requested_at=now, queued_at=now, **values,
    )


async def create_check(db: AsyncSession, project_id: uuid.UUID, user: User, *, file_name: str, fmt: str, mode: str,
                       apply_status: bool, file_bytes: int, mapping: ImportMapping = ImportMapping()) -> TestCaseImport:
    """A queued check of a file. The key is on the row before the file is stored, so no file is ever left behind."""
    job = _new(project_id, user, kind=vocab.KIND_CHECK, file_name=file_name, fmt=fmt, mode=mode,
               apply_status=apply_status, file_bytes=file_bytes, mapping=mapping.stored())
    job.storage_key = f"{vocab.STORAGE_PREFIX}/{project_id}/{job.id}.{fmt}"
    return await _create(db, job)


async def create_undo(db: AsyncSession, imported: TestCaseImport, user: User) -> TestCaseImport:
    """A queued undo of an import. The import's row is locked, so two requests cannot both start one."""
    locked = (
        await db.execute(
            select(_JOB).where(_JOB.id == imported.id).with_for_update().execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if locked is None:
        raise refusal("import_not_found", status.HTTP_404_NOT_FOUND)
    code = record.undo_refusal(locked, (await record.latest_undos(db, [locked.id])).get(locked.id))
    if code is not None:
        raise refusal(code)
    left = await db.execute(
        select(func.count()).select_from(_ROW).where(
            _ROW.import_id == locked.id, _ROW.outcome.in_(vocab.CHANGED_OUTCOMES), _ROW.undo_outcome.is_(None),
        )
    )
    return await _create(db, _new(
        locked.project_id, user, kind=vocab.KIND_UNDO, undoes_id=locked.id, file_name=locked.file_name,
        fmt=locked.format, mode=locked.mode, apply_status=locked.apply_status, total_rows=int(left.scalar_one()),
    ))


async def apply_check(db: AsyncSession, job_id: uuid.UUID) -> bool:
    """A finished check becomes the import; False when it is not one (applied already, discarded).

    409 ``import_running`` when another import of the project started since."""
    now = _now()
    try:
        async with db.begin_nested():
            changed = await db.execute(
                update(_JOB).where(_JOB.id == job_id, _JOB.kind == vocab.KIND_CHECK, _JOB.status == CHECKED)
                .values(
                    kind=vocab.KIND_IMPORT, status=QUEUED, queued_at=now, requested_at=now, done_rows=0, last_row=0,
                    report=_JOB.report.op("||")(func.jsonb_build_object("checked", _JOB.counts)), counts={},
                    attempts=0, run_token=None, heartbeat_at=None, started_at=None, finished_at=None,
                )
                .returning(_JOB.id).execution_options(synchronize_session=False)
            )
    except IntegrityError:
        raise refusal("import_running") from None
    return changed.first() is not None


async def request_cancel(db: AsyncSession, job_id: uuid.UUID) -> str:
    """Stop a job: at once when no worker has it, else after the batch it is in. Answers the status it has now."""
    job = (
        await db.execute(
            select(_JOB).where(_JOB.id == job_id).with_for_update().execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if job is None:
        raise refusal("import_not_found", status.HTTP_404_NOT_FOUND)
    if job.status == RUNNING:
        job.cancel_requested_at = job.cancel_requested_at or _now()
        await db.flush()
        return RUNNING
    if job.status in (QUEUED, CHECKED):
        await finish(db, job, CANCELLED)
        return CANCELLED
    raise refusal("import_finished")


# ── in a worker ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Work:
    """What a worker needs of its job, read when it claimed it."""

    id: uuid.UUID
    project_id: uuid.UUID
    requested_by_id: Optional[uuid.UUID]
    kind: str
    undoes_id: Optional[uuid.UUID]
    file_name: str
    format: str
    mode: str
    apply_status: bool
    mapping: ImportMapping
    storage_key: Optional[str]
    last_row: int
    counts: dict[str, int]
    credential_kind: Optional[str]
    credential_id: Optional[uuid.UUID]
    token: uuid.UUID


async def claim(db: AsyncSession, job_id: uuid.UUID) -> Optional[Work]:
    """``queued`` → ``running``. ``None`` when there is nothing to do, so a message delivered twice is a no-op."""
    now, token = _now(), uuid.uuid4()
    claimed = await db.execute(
        update(_JOB).where(_JOB.id == job_id, _JOB.status == QUEUED)
        .values(status=RUNNING, run_token=token, heartbeat_at=now, started_at=func.coalesce(_JOB.started_at, now))
        .returning(_JOB.id).execution_options(synchronize_session=False)
    )
    if claimed.first() is None:
        return None
    job = await db.get(_JOB, job_id, populate_existing=True)
    assert job is not None
    return Work(
        id=job.id, project_id=job.project_id, requested_by_id=job.requested_by_id, kind=job.kind,
        undoes_id=job.undoes_id, file_name=job.file_name, format=job.format, mode=job.mode,
        apply_status=job.apply_status, mapping=read_mapping(job.mapping or {}), storage_key=job.storage_key,
        last_row=job.last_row, counts=dict(job.counts or {}),
        credential_kind=job.credential_kind, credential_id=job.credential_id, token=token,
    )


class NoAccess(Exception):
    """The person who asked for the job may not do it any more."""


async def acting_user(db: AsyncSession, work: Work) -> User:
    """The person who asked for the job, as they are now: active, in the project, with the role it takes.

    Asked again before every batch, not trusted from the request: an import of
    50,000 rows outlives a removed account. The audit rows say which credential
    asked for it, and a key's changes read as a key's."""
    from app.core.agent_principals import is_agent  # noqa: PLC0415
    from app.core.credential_context import KIND_API_KEY  # noqa: PLC0415
    from app.core.deps import CREDENTIAL_KIND_API_KEY, _bind_credential_kind, resolve_project_scope  # noqa: PLC0415
    from app.services.agent_case_visibility import require_safe_access  # noqa: PLC0415

    user = await db.get(User, work.requested_by_id) if work.requested_by_id is not None else None
    if user is None or not user.is_active:
        raise NoAccess
    try:
        await resolve_project_scope(db, user, str(work.project_id))
        if is_agent(user):
            await require_safe_access(db, work.project_id)
    except HTTPException:
        raise NoAccess from None
    needed = UserRole.ADMIN if work.apply_status else (
        UserRole.QA_LEAD if work.kind == vocab.KIND_UNDO else UserRole.TESTER)
    roles = [user.role]
    if rank_index(user.role) < rank_index(UserRole.ADMIN):
        held = await db.execute(select(ProjectMember.role).where(
            ProjectMember.user_id == user.id, ProjectMember.project_id == work.project_id))
        in_project = held.scalar_one_or_none()
        if in_project is None:
            raise NoAccess
        roles.append(in_project)
    if any(rank_index(role) < rank_index(needed) for role in roles):
        raise NoAccess
    if work.credential_kind == KIND_API_KEY:
        _bind_credential_kind(user, CREDENTIAL_KIND_API_KEY)
    return user


class Superseded(Exception):
    """The job is another worker's now, or it is over: what this one was about to commit must not be."""


async def _held(db: AsyncSession, work: Work, **values: Any) -> TestCaseImport:
    changed = await db.execute(
        update(_JOB).where(_JOB.id == work.id, _JOB.status == RUNNING, _JOB.run_token == work.token)
        .values(**values).returning(_JOB.id).execution_options(synchronize_session=False)
    )
    if changed.first() is None:
        raise Superseded
    job = await db.get(_JOB, work.id, populate_existing=True)
    assert job is not None
    return job


async def begin_check(db: AsyncSession, work: Work) -> None:
    """A check starts at the first row, also when it is taken up again: what an earlier attempt found is dropped."""
    await _held(db, work, done_rows=0, last_row=0, counts={}, total_rows=None, heartbeat_at=_now())
    await db.execute(delete(_ROW).where(_ROW.import_id == work.id))


async def advance(db: AsyncSession, work: Work, *, rows: int, last_row: int, counts: Mapping[str, int],
                  report: Optional[Mapping[str, Any]] = None) -> bool:
    """Move the job past a batch, with the batch's own transaction; True when the person asked to stop.

    :class:`Superseded` when the job is not this worker's any more: the caller rolls the batch back."""
    values: dict[str, Any] = {
        "done_rows": _JOB.done_rows + rows, "last_row": last_row, "counts": dict(counts), "heartbeat_at": _now(),
        "attempts": 0,                                     # it got further: a crash later counts anew
    }
    if report is not None:
        values["report"] = _JOB.report.op("||")(dict(report))
    return (await _held(db, work, **values)).cancel_requested_at is not None


async def requeue(db: AsyncSession, work: Work, *, failed: bool) -> bool:
    """Give the job back to the queue: after its turn, or (``failed``) after an error that may pass.

    False when it has failed too often without getting further: the caller ends it."""
    job = await _held(db, work, heartbeat_at=_now())
    if failed and job.attempts + 1 >= vocab.MAX_ATTEMPTS:
        return False
    job.status, job.run_token, job.queued_at = QUEUED, None, _now()
    job.attempts = job.attempts + 1 if failed else 0
    await db.flush()
    return True


async def checked(db: AsyncSession, work: Work, *, counts: Mapping[str, int], total: int,
                  report: Mapping[str, Any]) -> str:
    """The check read the whole file: it waits for the person to apply it. Answers the status it has now."""
    job = await _held(db, work, counts=dict(counts), total_rows=total, done_rows=total, report=dict(report),
                      heartbeat_at=_now())
    await finish(db, job, CANCELLED if job.cancel_requested_at is not None else CHECKED)
    return job.status


async def end(db: AsyncSession, work: Work, outcome: str, *, code: Optional[str] = None,
              report: Optional[Mapping[str, Any]] = None, **fmt: Any) -> None:
    """The worker's last word on its job (:func:`finish`)."""
    values = {"report": dict(report)} if report is not None else {}
    await finish(db, await _held(db, work, heartbeat_at=_now(), **values), outcome, code=code, **fmt)


async def finish(db: AsyncSession, job: TestCaseImport, outcome: str, *, code: Optional[str] = None,
                 **fmt: Any) -> None:
    """``succeeded``, ``cancelled`` or ``failed``: the counts from the rows, and an import that changed a case is
    announced once, also one that stopped half way: its cases stay, and the job says how many."""
    from app.services import test_case_import_service as imports

    job.status, job.finished_at, job.run_token = outcome, _now(), None
    job.error_code, job.error = code, vocab.sentence(code, **fmt) if code is not None else None
    if job.kind == vocab.KIND_CHECK:
        await db.flush()
        return
    if job.kind == vocab.KIND_UNDO:
        await _finish_undo(db, job)
        return
    await record.mark_not_reached(db, job.id, outcome)
    job.counts = await record.counts_of(db, job.id)
    changed = record.changed_count(job.counts)
    if outcome != SUCCEEDED and changed:
        kept = vocab.KEPT.format(count=vocab.cases_text(changed))
        job.error = f"{job.error} {kept}" if job.error else kept
    await db.flush()
    if changed:
        await imports.announce(
            db, project_id=job.project_id, actor=await _requester(db, job), file_name=job.file_name,
            import_id=job.id, counts=job.counts, updating=bool(job.counts.get("updated")),
        )


async def _requester(db: AsyncSession, job: TestCaseImport) -> Optional[User]:
    return await db.get(User, job.requested_by_id) if job.requested_by_id is not None else None


async def _finish_undo(db: AsyncSession, job: TestCaseImport) -> None:
    from app.services import test_case_import_undo_service as undo

    assert job.undoes_id is not None
    job.counts = await record.undo_counts_of(db, job.undoes_id)
    await db.flush()
    if job.done_rows and (job.counts.get(vocab.UNDO_DEPRECATED) or job.counts.get(vocab.UNDO_RESTORED)):
        await undo.announce(db, job, await _requester(db, job))


# ── the janitor ──────────────────────────────────────────────────────────────


async def waiting(db: AsyncSession, now: datetime) -> list[uuid.UUID]:
    """Queued jobs whose message may be lost: they are sent again. ``queued_at`` moves, so each waits its turn."""
    before = now - timedelta(minutes=vocab.QUEUED_REDISPATCH_MINUTES)
    rows = await db.execute(
        update(_JOB).where(_JOB.status == QUEUED, or_(_JOB.queued_at.is_(None), _JOB.queued_at <= before))
        .values(queued_at=now).returning(_JOB.id).execution_options(synchronize_session=False)
    )
    return [job_id for (job_id,) in rows.all()]


async def stale(db: AsyncSession, now: datetime) -> list[uuid.UUID]:
    """Running jobs whose worker has not reported for :data:`~vocab.STALE_MINUTES`."""
    before = now - timedelta(minutes=vocab.STALE_MINUTES)
    rows = await db.execute(
        select(_JOB.id).where(_JOB.status == RUNNING, or_(_JOB.heartbeat_at.is_(None), _JOB.heartbeat_at <= before))
        .order_by(_JOB.requested_at).limit(vocab.SWEEP_LIMIT)
    )
    return [job_id for (job_id,) in rows.all()]


async def recover(db: AsyncSession, job_id: uuid.UUID, now: datetime) -> Optional[str]:
    """Take a job from the worker that lost it: ended when a stop was asked for or it was lost too often, else
    back in the queue, where it goes on after its last committed batch. Answers its status; ``None``: it reported."""
    before = now - timedelta(minutes=vocab.STALE_MINUTES)
    job = (
        await db.execute(
            select(_JOB).where(_JOB.id == job_id, _JOB.status == RUNNING,
                               or_(_JOB.heartbeat_at.is_(None), _JOB.heartbeat_at <= before))
            .with_for_update(skip_locked=True).execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if job is None:
        return None
    if job.cancel_requested_at is not None:
        await finish(db, job, CANCELLED)
    elif job.attempts + 1 >= vocab.MAX_ATTEMPTS:
        await finish(db, job, FAILED, code="interrupted")
    else:
        job.status, job.run_token, job.queued_at, job.attempts = QUEUED, None, now, job.attempts + 1
        await db.flush()
    return job.status


async def with_leftover_files(db: AsyncSession, now: datetime) -> list[tuple[uuid.UUID, str]]:
    """Files that no job needs: of a job that is over, and of a check nobody applied in time."""
    before = now - timedelta(hours=vocab.CHECK_TTL_HOURS)
    rows = await db.execute(
        select(_JOB.id, _JOB.storage_key).where(
            _JOB.storage_key.is_not(None),
            or_(_JOB.status.in_(vocab.FINAL_STATUSES), (_JOB.status == CHECKED) & (_JOB.finished_at <= before)),
        ).order_by(_JOB.requested_at).limit(vocab.SWEEP_LIMIT)
    )
    return [(job_id, key) for job_id, key in rows.all()]


async def file_removed(db: AsyncSession, job_id: uuid.UUID) -> None:
    await db.execute(
        update(_JOB).where(_JOB.id == job_id).values(storage_key=None).execution_options(synchronize_session=False)
    )


async def remove_old_checks(db: AsyncSession, now: datetime) -> int:
    """Checks that are over or were never applied, a day later: they are nobody's record. Their file goes first."""
    before = now - timedelta(hours=vocab.CHECK_TTL_HOURS)
    old = (
        select(_JOB.id).where(
            _JOB.kind == vocab.KIND_CHECK, _JOB.status.not_in(vocab.LIVE_STATUSES), _JOB.storage_key.is_(None),
            func.coalesce(_JOB.finished_at, _JOB.requested_at) <= before,
        ).limit(vocab.SWEEP_LIMIT)
    )
    rows = await db.execute(
        delete(_JOB).where(_JOB.id.in_(old)).returning(_JOB.id).execution_options(synchronize_session=False)
    )
    return len(rows.all())
