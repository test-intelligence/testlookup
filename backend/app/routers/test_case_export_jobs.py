"""Background exports of test cases, their version history (TM-2 E4) and the audit trail (TM-4 A2).

A direct export is built inside the request and holds at most
``DIRECT_MAX_ROWS`` rows of its kind. Above that the direct routes refuse with
``export_too_large`` and the export runs here as a job: a worker builds the
file, the requester downloads it when it is ready, and a janitor removes it a
day later.

Protected (under ``/api/v1/test-management``):

* ``POST /case-exports/cases`` (any member of the project) and
  ``POST /case-exports/history`` (``QA_LEAD`` or higher): the list's filters in
  the body, one project per export. ``POST /case-exports/audit`` (``QA_LEAD`` or
  higher) takes the audit trail's filters. The route counts first (more than
  ``JOB_MAX_ROWS`` is refused with the count), stages the job, commits, THEN
  sends it to a worker. One queued / running export per person and project.
* ``GET /case-exports?project_id=``, ``GET /case-exports/{job_id}``: the
  requester's own exports. Any other account's job is 404.
* ``GET /case-exports/{job_id}/download``: the file, for a client that sends
  its credential (the CLI).
* ``POST /case-exports/{job_id}/download-ticket``: a 60-second, single-use
  ticket for the public download below (a browser navigation cannot send an
  ``Authorization`` header). The ticket store is the project export's.

Public (the ticket is the credential):

* ``GET /api/v1/test-management-downloads/{job_id}?ticket=``: spends the
  ticket, checks again as the account it was issued to, then streams the file.
  Every refusal is ONE 404 sentence a browser shows.

Each download writes one ``settings_audit_log`` row (never a row in the audit
trail of the catalogue) and commits it before the first byte.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Coroutine, List, Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse, StreamingResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_active_user, require_role, resolve_project_scope
from app.db.postgres import get_db
from app.models.postgres import TestCaseExportJob, User, UserRole
from app.routers.test_management_audit import audit_filters
from app.services import download_audit
from app.services import project_data_download_ticket as tickets
from app.services import test_case_export_job_service as jobs
from app.services import test_case_export_job_vocab as vocab
from app.services import test_management_audit_export as audit_export

_slog = structlog.get_logger(__name__)

#: The public download; the ticket POST answers it with ``?ticket=<ticket>``.
DOWNLOAD_URL = "/api/v1/test-management-downloads/{job_id}"
#: Every refusal of the public download (unknown / spent / expired / foreign ticket, failed re-check).
LINK_GONE = "This download link has expired or was already used. Go back to Test management and click Download again."
TICKET_MIN_LENGTH, TICKET_MAX_LENGTH = 16, 128
#: The download record's action of the case exports. The audit trail's has a record of its own (:func:`_download_row`).
DOWNLOAD_ACTIONS = {
    vocab.KIND_CASES: download_audit.TEST_CASES_DOWNLOADED,
    vocab.KIND_HISTORY: download_audit.TEST_HISTORY_DOWNLOADED,
}

router = APIRouter()


class CaseExportRequest(BaseModel):
    """What to export: a format of the kind, and the case list's filters (all optional)."""

    format: str = Field(..., max_length=20)
    status: Optional[List[str]] = Field(None, max_length=20)
    test_type: Optional[List[str]] = Field(None, max_length=20)
    priority: Optional[List[str]] = Field(None, max_length=20)
    search: Optional[str] = Field(None, max_length=500)
    owner: Optional[str] = Field(None, max_length=100)
    automation: Optional[str] = Field(None, max_length=50)
    requirement: Optional[str] = Field(None, max_length=200)
    folder: Optional[str] = Field(None, max_length=40)
    subfolders: bool = True
    custom_field: Optional[List[str]] = Field(None, max_length=20)
    suite_name: Optional[str] = Field(None, max_length=500)
    ai_generated: Optional[bool] = None


class AuditTrailExportRequest(BaseModel):
    """What to export: ``csv`` or ``json``, and the filters of ``GET /audit`` (all optional)."""

    model_config = ConfigDict(populate_by_name=True)

    format: str = Field(..., max_length=20)
    entity_type: Optional[str] = Field(None, max_length=50)
    action: Optional[List[str]] = Field(None, max_length=20)
    actor_id: Optional[uuid.UUID] = None
    entity_id: Optional[uuid.UUID] = None
    created_from: Optional[datetime] = Field(None, alias="from")
    created_to: Optional[datetime] = Field(None, alias="to")


class CaseExportJobRead(BaseModel):
    """One background export as its requester reads it. The stored file's key is never part of it."""

    id: uuid.UUID
    project_id: uuid.UUID
    kind: str
    format: str
    filters: dict
    status: str
    row_count: Optional[int] = None
    bytes: Optional[int] = None
    file_name: Optional[str] = None
    #: An audit export's manifest: its row count, the digest of its entries and the newest signed checkpoint.
    manifest: Optional[dict] = None
    error_code: Optional[str] = None
    error: Optional[str] = None
    requested_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None


class CaseExportJobList(BaseModel):
    items: List[CaseExportJobRead]


class CaseExportDownloadTicket(BaseModel):
    """The ticket POST's answer: navigate to ``url`` within ``expires_in`` seconds, once."""

    ticket: str
    expires_in: int
    url: str


class FileUnreadable(Exception):
    """Storage gave no first byte (502 ``file_unreadable``)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _refusal(code: str, http_status: int, **fmt: Any) -> HTTPException:
    return HTTPException(status_code=http_status, detail=vocab.error_detail(code, **fmt))


def _read(job: TestCaseExportJob) -> CaseExportJobRead:
    return CaseExportJobRead(**jobs.to_read(job))


# ── start an export ──────────────────────────────────────────────────────────


async def _scope_then_start(
    db: AsyncSession, user: User, *, kind: str, project_id: Optional[uuid.UUID], fmt: str, given: Callable[[], dict],
) -> CaseExportJobRead:
    """Scope, count, stage, commit, THEN send: the worker is never handed a job it cannot see.

    The scope check is the first thing done, and it is what confines an API key limited to one project
    to that project (``tests/regression/test_admin_routes_refuse_project_keys.py`` names this function)."""
    from app.worker import test_case_export_runner as runner  # noqa: PLC0415

    # Scope first (F-042): a non-member naming a project is refused before anything is read.
    await resolve_project_scope(db, user, str(project_id) if project_id else None)
    if project_id is None:
        raise _refusal("project_required", status.HTTP_422_UNPROCESSABLE_ENTITY)
    fmt = fmt.strip().lower()
    if fmt not in vocab.JOB_FORMATS[kind]:
        raise _refusal("format_invalid", status.HTTP_422_UNPROCESSABLE_ENTITY, noun=vocab.ROW_NOUNS[kind],
                       formats=", ".join(vocab.JOB_FORMATS[kind]))
    # The list route's own 422 for a filter value it does not know: nothing is queued for it.
    filters = jobs.clean_filters(given(), kind=kind)
    statement = await jobs.filtered_statement(db, user, kind=kind, project_id=project_id, filters=filters)
    total = await jobs.count_rows(db, statement)
    if total > vocab.JOB_MAX_ROWS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=vocab.too_large("job_too_large", kind, total, vocab.JOB_MAX_ROWS),
        )
    try:
        job = await jobs.create_job(db, project_id=project_id, actor=user, kind=kind, fmt=fmt, filters=filters)
    except jobs.ExportRunning as running:
        detail = vocab.error_detail("export_running")
        if running.job_id is not None:
            detail["job_id"] = str(running.job_id)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail) from None
    answer = _read(job)
    await db.commit()
    runner.dispatch(job.id)
    return answer


# activity: none - starts a read-only export; the download writes its own settings audit row
@router.post("/case-exports/cases", response_model=CaseExportJobRead, status_code=status.HTTP_202_ACCEPTED)
async def start_case_export(
    payload: CaseExportRequest,
    project_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.VIEWER)),
) -> CaseExportJobRead:
    """Export the cases the list's filters select, in the background (``xlsx-v2``, ``csv`` or ``json``).

    Open to every member of the project, like the direct export (the role is stated, as every write route's
    is: ``VIEWER``, the lowest). 409 ``export_running`` while this account
    has another export of the project in progress; 422 ``job_too_large`` above 100,000 cases.
    """
    return await _scope_then_start(
        db, current_user, kind=vocab.KIND_CASES, project_id=project_id, fmt=payload.format, given=payload.model_dump,
    )


# activity: none - starts a read-only export; the download writes its own settings audit row
@router.post("/case-exports/history", response_model=CaseExportJobRead, status_code=status.HTTP_202_ACCEPTED)
async def start_case_history_export(
    payload: CaseExportRequest,
    project_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD, allow_project_key=True)),
) -> CaseExportJobRead:
    """Export every saved version of the cases the list's filters select, in the background (``QA_LEAD`` or
    higher; ``csv``, ``xlsx`` or ``json``). The refusals of ``POST /case-exports/cases``, counted in versions.

    Open to an API key limited to one project, for that project only, like the direct export
    (``GET /cases/history/export``)."""
    return await _scope_then_start(
        db, current_user, kind=vocab.KIND_HISTORY, project_id=project_id, fmt=payload.format, given=payload.model_dump,
    )


# activity: none - starts a read-only export; the download writes its own settings audit row
@router.post("/case-exports/audit", response_model=CaseExportJobRead, status_code=status.HTTP_202_ACCEPTED)
async def start_audit_trail_export(
    payload: AuditTrailExportRequest,
    project_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_LEAD)),
) -> CaseExportJobRead:
    """Export the audit entries the filters of ``GET /audit`` select, in the background (``QA_LEAD`` or higher;
    ``csv`` or ``json``). The file is the one ``GET /audit/export`` writes, for up to 100,000 entries, and the
    finished export answers its ``manifest``. The refusals of ``POST /case-exports/cases``."""
    def given() -> dict:
        actions, actor_id, entity_id, created_from, created_to = audit_filters(
            payload.action, payload.actor_id, payload.entity_id, payload.created_from, payload.created_to,
        )
        return {"entity_type": payload.entity_type, "action": actions, "actor_id": actor_id, "entity_id": entity_id,
                "from": created_from, "to": created_to}

    return await _scope_then_start(
        db, current_user, kind=vocab.KIND_AUDIT, project_id=project_id, fmt=payload.format, given=given,
    )


# ── read ─────────────────────────────────────────────────────────────────────


def require_case_export_job() -> Callable[..., Coroutine[Any, Any, TestCaseExportJob]]:
    """The job of the path, for the account that asked for it; anything else is 404 ``job_not_found``."""

    async def _check(
        job_id: uuid.UUID,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(get_current_active_user),
    ) -> TestCaseExportJob:
        return await jobs.load_job_for(db, job_id, current_user)

    return _check


@router.get("/case-exports", response_model=CaseExportJobList)
async def list_case_exports(
    project_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> CaseExportJobList:
    """This account's ten newest background exports of the project, newest first."""
    await resolve_project_scope(db, current_user, str(project_id) if project_id else None)
    if project_id is None:
        raise _refusal("project_required", status.HTTP_422_UNPROCESSABLE_ENTITY)
    found = await jobs.list_mine(db, current_user, project_id)
    return CaseExportJobList(items=[_read(job) for job in found])


@router.get("/case-exports/{job_id}", response_model=CaseExportJobRead)
async def get_case_export(job: TestCaseExportJob = Depends(require_case_export_job())) -> CaseExportJobRead:
    """One background export: its status, and its size and file name once it has succeeded."""
    return _read(job)


# ── download ─────────────────────────────────────────────────────────────────


async def stream_file(
    job: TestCaseExportJob, *, extra_headers: Optional[dict[str, str]] = None,
) -> StreamingResponse:
    """The stored file of a downloadable ``job``: the first chunk is pulled before the response
    (``FileUnreadable`` otherwise), named by ``file_name``, ``Cache-Control: no-store``."""
    from app.db.storage import get_storage_provider  # noqa: PLC0415
    from app.services.retention_export_service import stream_archive  # noqa: PLC0415

    if not job.storage_key:
        raise FileUnreadable()
    chunks = stream_archive(get_storage_provider(), key=job.storage_key)
    try:
        first = await chunks.__anext__()
    except StopAsyncIteration:
        first = b""
    except Exception as exc:  # noqa: BLE001 - any storage failure before the first byte
        _slog.warning("test_case_export_unreadable", job_id=str(job.id), error_type=type(exc).__name__)
        raise FileUnreadable() from exc

    async def _body() -> Any:
        yield first
        async for chunk in chunks:
            yield chunk

    headers = {
        "Content-Disposition": f'attachment; filename="{jobs.file_name(job)}"',
        "Cache-Control": "no-store",
    }
    if job.manifest:
        headers.update(audit_export.headers(job.manifest))
    if job.bytes is not None:
        headers["Content-Length"] = str(int(job.bytes))
    headers.update(extra_headers or {})
    return StreamingResponse(_body(), media_type=vocab.MEDIA_TYPES[job.format], headers=headers)


def _download_row(job: TestCaseExportJob, actor: Any, via: str) -> Any:
    if job.kind == vocab.KIND_AUDIT:
        return download_audit.audit_trail_download_row(
            project_id=job.project_id, actor=actor, fmt=job.format, rows=int(job.row_count or 0),
            sha256=(job.manifest or {}).get("sha256", ""), subject=f"job:{job.id}", via=via,
        )
    return download_audit.test_data_download_row(
        action=DOWNLOAD_ACTIONS[job.kind], project_id=job.project_id, actor=actor, fmt=job.format,
        rows=int(job.row_count or 0), subject=f"job:{job.id}", via=via,
    )


@router.get("/case-exports/{job_id}/download")
async def download_case_export(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    job: TestCaseExportJob = Depends(require_case_export_job()),
) -> Response:
    """The export's file, for a client that sends its credential. 409 while it is not ready or after it failed,
    410 once it has expired, 502 when the stored file cannot be read."""
    refusal = jobs.download_refusal(job, _now())
    if refusal is not None:
        raise refusal
    try:
        response = await stream_file(job)
    except FileUnreadable:
        raise _refusal("file_unreadable", status.HTTP_502_BAD_GATEWAY) from None
    db.add(_download_row(job, current_user, download_audit.VIA_SESSION))
    await db.commit()
    _slog.info("test_case_export_downloaded", job_id=str(job.id), bytes=job.bytes, via="session")
    return response


# activity: none - issues a 60-second, single-use download credential; the download writes its own audit row
@router.post("/case-exports/{job_id}/download-ticket", response_model=CaseExportDownloadTicket)
async def issue_case_export_download_ticket(
    response: Response,
    current_user: User = Depends(require_role(UserRole.VIEWER)),
    job: TestCaseExportJob = Depends(require_case_export_job()),
) -> CaseExportDownloadTicket:
    """A single-use ticket for ``GET /api/v1/test-management-downloads/{job_id}``. Refuses exactly as the
    download does; 503 ``ticket_unavailable`` when the ticket store cannot be reached."""
    now = _now()
    refusal = jobs.download_refusal(job, now)
    if refusal is not None:
        raise refusal
    try:
        ticket, ttl = await tickets.issue_download_ticket(
            job.id, current_user.id, expires_at=job.expires_at or now, now=now,
        )
    except tickets.ExportExpiring:
        raise _refusal("export_expired", status.HTTP_410_GONE) from None
    except tickets.TicketUnavailable:
        _slog.warning("test_case_export_ticket_unavailable", job_id=str(job.id))
        raise _refusal("ticket_unavailable", status.HTTP_503_SERVICE_UNAVAILABLE) from None
    response.headers["Cache-Control"] = "no-store"
    _slog.info("test_case_export_ticket_issued", job_id=str(job.id), expires_in=ttl)
    return CaseExportDownloadTicket(
        ticket=ticket, expires_in=ttl, url=f"{DOWNLOAD_URL.format(job_id=job.id)}?ticket={ticket}",
    )


# ── the public download (the ticket is the credential) ──────────────────────


class _LinkGone(Exception):
    """A refused ticket download, answered as the ONE ``LINK_GONE`` 404."""


def _plain(text: str, status_code: int) -> PlainTextResponse:
    return PlainTextResponse(
        text, status_code=status_code, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


class _TicketDownloadRoute(APIRoute):
    """A browser navigation shows the body as text: every refusal (a bad, spent, expired or foreign ticket, a
    failed re-check, a malformed link) is the ONE 404 ``text/plain`` ``LINK_GONE``, never a JSON envelope."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def plain(request: Request) -> Response:
            try:
                return await handler(request)
            except (_LinkGone, RequestValidationError):
                return _plain(LINK_GONE, status.HTTP_404_NOT_FOUND)

        return plain


#: A navigation cannot attach the router-wide credential of PROTECTED_ROUTERS, so the ticket download lives on
#: its own PUBLIC router; its one route authenticates with the job-bound, single-use ticket the protected
#: ``router`` issues behind ``require_case_export_job``.
public_router = APIRouter(prefix="/api/v1", tags=["Test Management"], route_class=_TicketDownloadRoute)


def _gone(job_id: uuid.UUID, reason: str) -> _LinkGone:
    _slog.info("test_case_export_ticket_refused", job_id=str(job_id), reason=reason)
    return _LinkGone(reason)


def require_case_export_ticket() -> Callable[..., Coroutine[Any, Any, TestCaseExportJob]]:
    """The export a ticket opens, checked again as the account it was issued to; anything else is ``_LinkGone``.

    The ticket is spent first (GETDEL), whatever follows. The path job must be the ticket's job; the issuing
    account must still be active and still pass ``load_job_for``; the job must still be downloadable."""

    async def _check(
        request: Request,
        ticket: str = Query(..., min_length=TICKET_MIN_LENGTH, max_length=TICKET_MAX_LENGTH),
        db: AsyncSession = Depends(get_db),
    ) -> TestCaseExportJob:
        try:
            job_id = uuid.UUID(str(request.path_params.get("job_id")))
        except ValueError:
            raise _LinkGone("malformed") from None
        user_id = await tickets.redeem_download_ticket(ticket, job_id)
        if user_id is None:
            raise _gone(job_id, "ticket")
        user = await db.get(User, user_id)
        if user is None or not user.is_active:
            raise _gone(job_id, "user")
        try:
            job = await jobs.load_job_for(db, job_id, user)
        except HTTPException:
            raise _gone(job_id, "access") from None
        if job.status != jobs.SUCCEEDED or jobs.download_refusal(job, _now()) is not None:
            raise _gone(job_id, "job")
        # The account the ticket was issued to, for the download's audit row.
        request.state.case_export_downloader = user
        return job

    return _check


@public_router.get("/test-management-downloads/{job_id}")
async def download_case_export_by_ticket(
    job_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    job: TestCaseExportJob = Depends(require_case_export_ticket()),
) -> Response:
    """Stream the export the ticket opens, as the credentialed download does, plus ``Referrer-Policy:
    no-referrer``. Every refusal is the 404 ``LINK_GONE`` text; a storage fault before the first byte is a 502
    text. Writes one audit row (the account the ticket was issued to) before the first byte."""
    try:
        response = await stream_file(job, extra_headers={"Referrer-Policy": "no-referrer"})
    except FileUnreadable:
        return _plain(vocab.sentence("file_unreadable"), status.HTTP_502_BAD_GATEWAY)
    db.add(_download_row(job, getattr(request.state, "case_export_downloader", None), download_audit.VIA_TICKET))
    await db.commit()
    _slog.info("test_case_export_downloaded", job_id=str(job.id), bytes=job.bytes, via="ticket")
    return response
