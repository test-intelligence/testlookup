"""
Unified test data ingestion endpoint.

Accepts either:
  1. JSON body (IngestPayload) — batch of test results from SDKs or scripts
  2. Multipart file upload — a report in one of the supported formats
     (JUnit XML, TestNG, Allure, pytest, Cucumber, Robot Framework, NUnit,
     xUnit, TRX, Cypress or Playwright); the format is detected from the file

Returns 202 Accepted with run_id. Processing is async via Celery.

Auth: JWT Bearer OR API key (via get_api_key_context).
Project-scoped API keys are restricted to their bound project; non-scoped
keys / JWTs must still be members of the target project (enforced by
``resolve_project_scope``).
"""
import re
import threading
import uuid
from datetime import datetime
from typing import Any

import structlog
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    ensure_ingest_role,
    ensure_ingest_role_in_project,
    ensure_ingest_status_read_scope,
    get_api_key_context,
    get_db,
    resolve_project_scope,
)
from app.models.postgres import IngestionSource, User
from app.services.activity.service import ActorRef, record as record_activity
from app.services.run_tombstone_service import run_is_tombstoned
from app.models.schemas import (
    BUILD_NUMBER_MAX_LENGTH, IngestPayload, IngestResponse, UploadStatusResponse, http_ci_run_url,
)

router = APIRouter(prefix="/api/v1/ingest", tags=["Ingest"])
logger = structlog.get_logger("routers.ingest")

MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB
_READ_CHUNK_SIZE = 1 * 1024 * 1024  # 1 MB chunks when streaming uploads
# Leave room for the lock holder's metadata/storage-configuration query in the
# shipped 2+1 pool. Rejected work keeps its durable receipt for keyed recovery.
_PREPARATION_SLOTS = threading.BoundedSemaphore(1)
_UPLOAD_PREPARATIONS: set[Any] = set()
_DISPATCH_RESPONSES: dict[int | str, dict[str, Any]] = {
    409: {"description": "The upload identity conflicts with existing content or a deleted run."},
    503: {
        "description": (
            "Upload admission or queue confirmation unavailable. If Location and "
            "X-Upload-Task-ID are present, the upload was recorded and processing may "
            "still start: poll that upload, or repeat the identical request with the "
            "same Idempotency-Key. Do not send it as a new upload. Without those "
            "headers nothing was recorded."
        ),
        "headers": {
            "Location": {"description": "Existing upload status URL, when dispatch is unconfirmed", "schema": {"type": "string"}},
            "X-Upload-Task-ID": {"description": "Existing upload task identifier, when dispatch is unconfirmed", "schema": {"type": "string"}},
            "X-Upload-Run-ID": {"description": "Existing run identifier, when dispatch is unconfirmed", "schema": {"type": "string"}},
        },
    },
}


async def _read_upload_bounded(file: UploadFile, max_size: int) -> bytes:
    """
    Read an uploaded file in chunks, aborting as soon as the running total
    exceeds ``max_size``. This prevents an attacker from OOM-ing the server
    by POSTing a multi-gigabyte file — the previous implementation called
    ``await file.read()`` unconditionally and only checked the length
    afterwards, so the entire payload was already resident in memory by
    the time the size check could fire.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_READ_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_size:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File exceeds {max_size // (1024 * 1024)}MB limit",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _require_nonempty_upload(content: bytes) -> None:
    """Reject an empty upload up-front (400 otherwise).

    A zero-byte file auto-detects to ``junit`` (the ``_detect_format`` default)
    and would otherwise be accepted with a 202, then silently parse to zero
    results in the worker. A self-hoster curling the endpoint with a wrong or
    empty path (e.g. ``-F file=@results.xml`` where ``results.xml`` is empty)
    would see success and never learn nothing was ingested. Fail fast instead.
    """
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty",
        )


def _parse_project_uuid(raw: str) -> uuid.UUID:
    """Validate a user-supplied project_id string as a UUID (400 otherwise)."""
    try:
        return uuid.UUID(raw)
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid project_id — expected a UUID",
        )


def _unconfirmed_dispatch(task_id: str, run_id: str) -> HTTPException:
    """Keep the existing 503/string-detail contract and expose the polling ID.

    The broker may have accepted the task. Do not tell a caller to submit a
    second manual upload before checking the first one's status.
    """
    status_url = f"/api/v1/ingest/uploads/{task_id}"
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=(
            "Upload queue confirmation is unavailable; processing may still start. "
            f"Check {status_url} before resubmitting."
        ),
        headers={
            "Location": status_url,
            "X-Upload-Task-ID": task_id,
            "X-Upload-Run-ID": run_id,
        },
    )


async def _publish_receipt(row) -> None:
    from app.services.upload_receipts import TERMINAL_STATES
    from app.worker.tasks import ingest_uploaded_file, ingest_uploaded_results
    from app.worker.upload_dispatch import publish_upload

    if row.state in TERMINAL_STATES:
        return
    task = ingest_uploaded_results if row.kind == "batch" else ingest_uploaded_file
    try:
        await publish_upload(task, kwargs={**row.task_kwargs, "upload_receipt_id": str(row.task_id)}, task_id=str(row.task_id))
    except Exception as exc:  # noqa: BLE001 — durable identity covers refused, unknown and late publication
        logger.warning("upload_dispatch_unconfirmed", task_id=str(row.task_id), error_type=type(exc).__name__)
        raise _unconfirmed_dispatch(str(row.task_id), str(row.run_id)) from exc


async def _stage_upload(*, content: bytes, metadata: dict, kind: str, project_id: str,
                        actor_id: str, run_id: str, storage_key: str,
                        task_kwargs: dict, idempotency_key: str | None,
                        content_type: str, request: Request):
    import asyncio
    import hashlib

    from app.db.storage import get_storage_provider
    from app.services import upload_receipts as receipts
    from app.worker import upload_receipts as boundary

    try:
        key_digest = receipts.idempotency_digest(idempotency_key)
        content_digest = receipts.request_digest(content, metadata)
        legacy_digest = None
        if key_digest:
            # FastAPI has cached these inputs. Bind even ignored or redacted
            # values without putting them into storage or worker arguments.
            # Earlier receipts knew only the normalized request.
            legacy_digest = content_digest
            if kind == "batch":
                content_digest = receipts.request_digest(b"", {"batch": await request.json()})
            else:
                form = await request.form()
                fields = {
                    key: [value if isinstance(value, str) else value.filename for value in form.getlist(key)]
                    for key in form
                }
                content_digest = receipts.request_digest(content, {"file": fields})
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from None
    if not _PREPARATION_SLOTS.acquire(blocking=False):
        raise HTTPException(503, detail="Upload preparation is busy; try again later.", headers={"Retry-After": "1"})
    task_id = str(uuid.uuid4())
    try:
        row = await boundary.reserve_upload(
            task_id=task_id, run_id=run_id, project_id=project_id, actor_id=actor_id,
            kind=kind, key_digest=key_digest, content_digest=content_digest, legacy_digest=legacy_digest,
            payload_sha256=hashlib.sha256(content).hexdigest(), storage_key=storage_key, task_kwargs=task_kwargs,
        )
    except receipts.UploadIdentityConflict as exc:
        _PREPARATION_SLOTS.release()
        raise HTTPException(409, detail=str(exc)) from None
    except receipts.UploadProjectUnavailable as exc:
        _PREPARATION_SLOTS.release()
        raise HTTPException(409, detail=str(exc)) from None
    except receipts.UploadAdmissionFull as exc:
        _PREPARATION_SLOTS.release()
        raise HTTPException(503, detail=str(exc), headers={"Retry-After": "60"}) from None
    except Exception as exc:  # noqa: BLE001 — an uncertain commit may have reserved this identity
        _PREPARATION_SLOTS.release()
        raise _unconfirmed_dispatch(task_id, run_id) from exc
    except BaseException:
        _PREPARATION_SLOTS.release()
        raise
    task_id, run_id = str(row.task_id), str(row.run_id)
    if row.state in receipts.TERMINAL_STATES:
        _PREPARATION_SLOTS.release()
        return row
    # Serialize object preparation against both another keyed POST and a
    # consumer. Identical retries can repair interrupted storage safely.
    try:
        connection = await boundary.acquire_upload_lock(task_id)
    except BaseException as exc:
        _PREPARATION_SLOTS.release()
        if not isinstance(exc, Exception):
            raise
        raise _unconfirmed_dispatch(task_id, run_id) from exc
    if connection is None:
        _PREPARATION_SLOTS.release()
        raise _unconfirmed_dispatch(task_id, run_id)

    async def prepare():
        try:
            latest = await boundary.read_upload(task_id)
            if latest is None:
                raise RuntimeError("Reserved upload receipt is unavailable")
            if latest.state not in receipts.TERMINAL_STATES and latest.payload_ready_at is None:
                # Shield the whole preparation lifetime. A local provider's
                # filesystem thread can outlive cancellation of its coroutine.
                await get_storage_provider().put_object(latest.storage_key, content, content_type=content_type)
                await boundary.mark_payload_ready(task_id)
            return latest
        finally:
            try:
                await boundary.release_upload_lock(connection, task_id)
            finally:
                _PREPARATION_SLOTS.release()

    preparation = asyncio.create_task(prepare())
    _UPLOAD_PREPARATIONS.add(preparation)

    def finished(future):
        _UPLOAD_PREPARATIONS.discard(future)
        if not future.cancelled():
            future.exception()

    preparation.add_done_callback(finished)
    try:
        row = await asyncio.wait_for(asyncio.shield(preparation), boundary.OBJECT_OPERATION_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 — the real preparer retains its lock until its write ends
        raise _unconfirmed_dispatch(task_id, run_id) from exc
    await _publish_receipt(row)
    return row


@router.post(
    "",
    response_model=IngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest test results (JSON batch)",
    responses=_DISPATCH_RESPONSES,
)
async def ingest_batch(
    payload: IngestPayload,
    request: Request,
    idempotency_key: str | None = Header(
        None, alias="Idempotency-Key", max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$",
        description=(
            "Optional. Repeat the identical request with the same key to get the first upload's "
            "task_id and run_id back instead of a second run. The same key with different content or "
            "metadata answers 409, including reuse on the file route. Remembered while the receipt is kept."
        ),
    ),
    db: AsyncSession = Depends(get_db),
    auth: tuple[User, None] = Depends(get_api_key_context),
):
    """
    Accept a JSON batch of test results and queue for async processing.

    For direct submissions, limit each ``run_context.env`` value to 200
    characters. Longer values are refused with HTTP 422. If ``executed_at``
    is more than 365 days old, the receipt includes ``result.executed_at_warning``.

    The batch is dispatched to a Celery worker which creates the TestRun,
    upserts test cases, runs post-ingestion tagging, and triggers the
    AI analysis pipeline.
    """
    current_user, bound_project_id = auth
    ensure_ingest_role(current_user)
    target_project_id = _parse_project_uuid(str(payload.project_id))

    # Project-scoped API key: enforce that ingestion targets the bound project
    if bound_project_id is not None and bound_project_id != target_project_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This API key is restricted to a different project",
        )

    # Tenant isolation: verify the caller is actually a member of the target
    # project (or ADMIN). Previously, a non-project-scoped API key or JWT
    # could POST test data into ANY project and pollute another tenant's
    # run history / trigger their AI pipeline.
    await resolve_project_scope(db, current_user, str(target_project_id))
    # ...and holds the ingest role in it: the lower of the instance and project roles decides.
    await ensure_ingest_role_in_project(db, current_user, target_project_id)

    # Re-audit M4. Admission gates, after authorisation on purpose: charging
    # the per-project bucket BEFORE the scope check would let any caller burn
    # another tenant's quota. /api/v1/stream/* has had both gates since the
    # scalable-ingestion work; these two routes -- the ones CI actually
    # uploads through -- had neither, so one runaway pipeline could fill Redis
    # and the worker queue for every project. Backpressure first: it needs no
    # project and is the cheaper failure.
    from app.services.ingestion_backpressure import enforce_redis_memory_backpressure
    from app.services.ingestion_rate_limit import enforce_ingest_rate_limit

    await enforce_redis_memory_backpressure()
    await enforce_ingest_rate_limit(str(target_project_id))

    run_id = await _resolve_run_id(
        db,
        target_project_id,
        payload.build_number,
        ci_provider=payload.ci_provider,
        ci_repo=payload.ci_repo,
        ci_run_url=payload.ci_run_url,
        jenkins_job=payload.jenkins_job,
    )
    await _refuse_deleted_build(db, run_id, payload.build_number)
    # Authentication's last-used writes are committed before the independent
    # receipt/preparation boundary needs this process's bounded pool.
    await db.commit()
    import json
    batch_storage_key = f"uploads/{target_project_id}/{run_id}/queued/{uuid.uuid4().hex}.json"
    row = await _stage_upload(
        content=json.dumps(payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode(),
        metadata={}, kind="batch", project_id=str(target_project_id), actor_id=str(current_user.id),
        run_id=run_id, storage_key=batch_storage_key,
        task_kwargs={"run_id": run_id, "payload_storage_key": batch_storage_key},
        idempotency_key=idempotency_key if isinstance(idempotency_key, str) else None,
        content_type="application/json", request=request,
    )
    run_id, task_id = str(row.run_id), str(row.task_id)

    logger.info(
        "batch_ingest_accepted",
        run_id=run_id,
        project_id=payload.project_id,
        result_count=len(payload.results),
        user_id=str(current_user.id),
    )

    # Epic ACT: "did my run land?" is the most common question the feed has to
    # answer, and it must be answerable BEFORE the worker finishes. Recorded as
    # an attempt (own session, survives a caller rollback) precisely because a
    # report that arrived and then failed to ingest is the case worth seeing.
    if row.state not in ("succeeded", "failed"):
        await record_activity(
            None,
            project_id=target_project_id,
            event_type="run.received",
            actor=ActorRef.from_user(current_user),
            entity_id=run_id,
            entity_label=f"Build {payload.build_number}",
            context={"result_count": len(payload.results), "source": "json_batch"},
            group_key=f"upload:{task_id}",
        )

    return IngestResponse(
        run_id=run_id,
        task_id=task_id,
        total_results=len(payload.results),
    )


async def _refuse_deleted_build(db, run_id: str, build_number: str | None) -> None:
    """Answer 409 when this delivery resolves to a run an operator deleted.

    A run id is derived from the build's identity, so re-sending a deleted
    build lands on the tombstoned id. The worker refuses to re-create it, but
    by then the caller has a 202: the CI job reads success and the run never
    appears. Refuse here, before anything is stored or queued.
    """
    if not await run_is_tombstoned(db, run_id):
        return
    label = f"Build {build_number!r}" if build_number else "This run"
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            f"{label} was deleted from this project and is not accepted again. "
            "Send the results under a new build number."
        ),
    )


def _one_scalar_or_none(result):
    """Return one id; ambiguous legacy duplicates must not pick arbitrarily."""
    from sqlalchemy.exc import MultipleResultsFound
    try:
        return result.scalar_one_or_none()
    except MultipleResultsFound:
        return None


async def _resolve_run_id(
    db,
    project_id,
    build_number: str | None,
    *,
    ci_provider: str | None = None,
    ci_repo: str | None = None,
    ci_run_url: str | None = None,
    jenkins_job: str | None = None,
) -> str:
    """The run id this ingest will actually land on.

    Ingest is asynchronous — 202 plus a Celery task — so the router used to
    mint a fresh ``uuid4()``, hand it to the worker and return it. But the
    pipeline dedupes on ``(project_id, build_number)`` and **reuses** the
    existing run, discarding the minted id. On a duplicate build number the
    caller therefore received a 202 and an id that was never persisted:
    ``GET /runs/{that_id}`` answered 404 and the row did not exist at all.

    That is precisely the CI-retry case — re-running a failed job reuses its
    build number — so the callers most likely to hit it are the automated ones
    that POST results and then poll or link the run.

    Returning the existing id makes the response truthful. New deliveries
    derive a deterministic UUID5 from the source identity, so concurrent first
    deliveries submit the same primary key and the database identity index
    selects one canonical row.
    """
    if not build_number:
        return str(uuid.uuid4())
    from app.models.postgres import TestRun
    from app.services.ingestion_pipeline import build_ingestion_identity

    identity = build_ingestion_identity(
        project_id=project_id,
        build_number=build_number,
        ingestion_source="sdk",
        ci_provider=ci_provider,
        ci_repo=ci_repo,
        ci_run_url=ci_run_url,
        jenkins_job=jenkins_job,
    )
    existing = _one_scalar_or_none(
        await db.execute(
            select(TestRun.id).where(
                TestRun.project_id == project_id,
                TestRun.ingestion_identity == identity,
            )
        )
    )
    if existing:
        return str(existing)
    if not (ci_provider or ci_repo or ci_run_url or jenkins_job):
        # Legacy rows have no identity. Reuse one only when the label is
        # unambiguous; multiple historical jobs require a new canonical id.
        legacy = _one_scalar_or_none(
            await db.execute(
                select(TestRun.id).where(
                    TestRun.project_id == project_id,
                    TestRun.ingestion_identity.is_(None),
                    TestRun.build_number == build_number,
                    TestRun.ingestion_source != IngestionSource.UPLOAD.value,
                )
            )
        )
        if legacy:
            return str(legacy)
    # UUID5 makes concurrent first deliveries for one identity submit the
    # same primary key; the worker's unique index still returns the winner.
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"testlookup:{project_id}:{identity}"))


#: Most commits one upload's supplied range keeps (the rest are cut, and said so).
MAX_SUPPLIED_COMMITS = 100


def _parse_form_commit_range(raw: str | None) -> tuple[object, bool]:
    """Parse the multipart ``commit_range`` field: ``(value, truncated)``.

    422 for text that is not a JSON list or object. Each shape keeps at most
    ``MAX_SUPPLIED_COMMITS`` commits; ``truncated`` says whether any were cut.
    """
    if not raw:
        return None, False
    import json

    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        parsed = None
    if isinstance(parsed, list):
        return parsed[:MAX_SUPPLIED_COMMITS], len(parsed) > MAX_SUPPLIED_COMMITS
    if isinstance(parsed, dict):
        # Boundary-carrying shape ``{base, head, commits}`` — keep the refs;
        # without them the stored row can't say what the range was measured
        # from (and is useless as TIA training data).
        commits = parsed.get("commits")
        commits = commits if isinstance(commits, list) else []
        return (
            {**parsed, "commits": commits[:MAX_SUPPLIED_COMMITS]},
            len(commits) > MAX_SUPPLIED_COMMITS,
        )
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=(
            "commit_range must be a JSON list of commits, or an object with "
            "base, head and commits."
        ),
    )


_SUPPORTED_FORMATS = {
    "auto", "junit", "testng", "allure", "cypress", "playwright", "pytest",
    "robot", "cucumber", "nunit", "trx", "xunit",
}


@router.post(
    "/file",
    response_model=IngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload test result file (JUnit/TestNG XML, Allure/Cypress/Playwright JSON)",
    responses=_DISPATCH_RESPONSES,
)
async def ingest_file(
    request: Request,
    file: UploadFile = File(...),
    project_id: str = Form(...),
    build_number: str = Form(..., min_length=1, max_length=BUILD_NUMBER_MAX_LENGTH),
    # Bounded to match the JSON `IngestPayload` schema and the underlying
    # TestRun columns (branch String(255), commit_hash String(64)) / release
    # name String(255). Without these caps the multipart path let an over-long
    # value past the router's validation, only for it to blow up (or silently
    # truncate) at insert time in the worker — off the request path, so the
    # caller saw a 202 and never learned the run failed. The JSON path already
    # returns a clean 422 here; this makes the file path do the same.
    branch: str = Form(None, max_length=255),
    commit_hash: str = Form(None, max_length=64),
    release_name: str = Form(None, max_length=255),
    format: str = Form("auto"),
    run_ai: bool = Form(True),
    # CI context (US-4.3) — optional; the CLI auto-detects these from standard
    # CI env vars and forwards them here.
    ci_provider: str = Form(None, max_length=30),
    ci_repo: str = Form(None, max_length=300),
    pr_number: int = Form(None, ge=1),
    ci_actor: str = Form(None, max_length=120),
    ci_run_url: str = Form(None, max_length=1000),
    jenkins_job: str = Form(None, max_length=500),
    # Environment this run executed against (roadmap Phase 0). Optional —
    # omitting it records "not known" rather than a synthetic default.
    environment: str = Form(None, max_length=100),
    # When the run actually EXECUTED, ISO-8601. Optional; omitting it keeps the
    # pre-existing behaviour of stamping ingest time.
    #
    # This matters beyond accuracy: release attribution resolves which release
    # was active AS OF this moment, so for a batch upload the difference
    # between execution and ingest is the difference between the right release
    # and whichever one happens to be current. Bounded by
    # ``services/execution_time`` — a client value is not trusted, because a
    # bad one silently removes the run from every default time window rather
    # than raising.
    executed_at: datetime = Form(None),
    # Commit attribution (US-8.1, air-gapped path) — an optional JSON-encoded
    # list of ``{sha, author, message, files}`` the CLI can supply so suspect
    # ranking needs no outbound VCS call. Parsed + bounded below.
    commit_range: str = Form(None),
    # Run context (FAIL-13): the CLI's runtime / lockfile / image / allowlisted-env
    # context as JSON text. Validated and redacted by ``schemas.RunContext`` below,
    # BEFORE any storage write or Celery kwarg; a malformed one is a 422.
    run_context: str = Form(None, max_length=16384),
    idempotency_key: str | None = Header(
        None, alias="Idempotency-Key", max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$",
        description=(
            "Optional. Repeat the identical request with the same key to get the first upload's "
            "task_id and run_id back instead of a second run. The same key with different content or "
            "metadata answers 409, including reuse on the JSON batch route. Remembered while the receipt is kept."
        ),
    ),
    db: AsyncSession = Depends(get_db),
    auth: tuple[User, None] = Depends(get_api_key_context),
):
    """
    Upload a test result file for async parsing and ingestion.

    At acceptance ``total_results`` is 0 because parsing is pending. Read
    ``result.total`` on the completed upload receipt for the stored count.
    If a supplied ``executed_at`` is more than 365 days old, the new run
    uses the upload time and the receipt includes ``result.executed_at_warning``.

    Supported formats: ``junit`` | ``testng`` | ``allure`` | ``cypress`` |
    ``playwright`` | ``pytest`` | ``robot`` | ``cucumber`` | ``nunit`` |
    ``trx`` | ``xunit``. Use
    ``format=auto`` (default) for content-based detection.
    The Cypress and Playwright parsers are gated behind the ``cypress_ingest``
    and ``playwright_ingest`` feature flags respectively — 503 is returned if
    a disabled format is requested.
    """
    # PostgreSQL text cannot hold U+0000: a NUL in a form field failed the
    # run-identity lookup with a 500. The JSON bodies strip them in the schema
    # (``_NulFreeInput``); multipart fields arrive here as plain strings.
    (
        build_number, branch, commit_hash, release_name, ci_provider, ci_repo,
        ci_actor, ci_run_url, jenkins_job, environment, commit_range, run_context,
    ) = (
        v.replace("\x00", "") if isinstance(v, str) else v
        for v in (
            build_number, branch, commit_hash, release_name, ci_provider, ci_repo,
            ci_actor, ci_run_url, jenkins_job, environment, commit_range, run_context,
        )
    )
    # The CI job link is printed as a link in mail and the app: only an http(s) URL is
    # kept. Anything else is dropped (and logged), so the upload itself still succeeds.
    ci_run_url = http_ci_run_url(ci_run_url)  # type: ignore[assignment]  # the form default is None too
    if not build_number:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="build_number must not be empty",
        )
    if format not in _SUPPORTED_FORMATS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Unsupported format '{format}'. Expected one of: "
                + ", ".join(sorted(_SUPPORTED_FORMATS))
            ),
        )
    # FAIL-13: parse, validate and redact the run context before anything is
    # stored or queued, so neither object storage nor the broker sees a raw value.
    from app.services.run_context_service import RunContextRefused, parse_form_run_context

    try:
        run_context_arg = parse_form_run_context(run_context)
    except RunContextRefused as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.detail(),
        ) from None
    # US-8.1 — the optional supplied commit range (JSON text on the form).
    # S-C-5: text that is not a JSON list or object used to be dropped after
    # the 202 with only a log line; it is a 422 now, before anything is stored.
    # A list longer than the cap is cut, and the upload status says so
    # (``result.commit_range == "truncated"``).
    commit_range_arg, commit_range_truncated = _parse_form_commit_range(commit_range)

    current_user, bound_project_id = auth
    ensure_ingest_role(current_user)
    target_project_id = _parse_project_uuid(project_id)

    # Project-scoped API key: enforce that ingestion targets the bound project
    if bound_project_id is not None and bound_project_id != target_project_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This API key is restricted to a different project",
        )

    # Tenant isolation: non-admin users can only ingest into projects they
    # are members of (raises 403 otherwise).
    await resolve_project_scope(db, current_user, str(target_project_id))
    # ...and holds the ingest role in it: the lower of the instance and project roles decides.
    await ensure_ingest_role_in_project(db, current_user, target_project_id)

    # Re-audit M4. Admission gates, after authorisation on purpose: charging
    # the per-project bucket BEFORE the scope check would let any caller burn
    # another tenant's quota. /api/v1/stream/* has had both gates since the
    # scalable-ingestion work; these two routes -- the ones CI actually
    # uploads through -- had neither, so one runaway pipeline could fill Redis
    # and the worker queue for every project. Backpressure first: it needs no
    # project and is the cheaper failure.
    from app.services.ingestion_backpressure import enforce_redis_memory_backpressure
    from app.services.ingestion_rate_limit import enforce_ingest_rate_limit

    await enforce_redis_memory_backpressure()
    await enforce_ingest_rate_limit(str(target_project_id))

    # Stream-read the upload with a hard cap so an attacker cannot OOM the
    # server by POSTing a multi-gigabyte file.
    content = await _read_upload_bounded(file, MAX_FILE_SIZE)
    _require_nonempty_upload(content)

    # A ZIP is binary — detect it by magic bytes / extension BEFORE the utf-8
    # decode below (which would corrupt it), and route it to the archive parser
    # regardless of the requested format. The worker safe-extracts + dispatches.
    from app.services.safe_archive import looks_like_zip
    is_archive = looks_like_zip(content) or (file.filename or "").lower().endswith(".zip")

    # Feature-flag gate: cypress/playwright ingestion is admin-gated (flags seeded
    # by migration 0063; enabled by default since migration 0099 — an admin can
    # still disable either format from Settings > Feature Flags). For single
    # files we reject up-front; for a zip we can't know its contents here, so
    # resolve which gated formats are DISABLED and pass that set to the worker,
    # which skips matching tier-2 entries — otherwise zipping a Cypress/
    # Playwright report would bypass the gate.
    from app.services.feature_flags import is_enabled

    disabled_formats: list[str] = []
    if is_archive:
        detected_format = "archive"
        for gated in ("cypress", "playwright"):
            if not await is_enabled(
                f"{gated}_ingest", db=db, project_id=target_project_id, user=current_user,
            ):
                disabled_formats.append(gated)
    else:
        detected_format = format
        if format == "auto":
            from starlette.concurrency import run_in_threadpool

            detected_format = await run_in_threadpool(_detect_format, file.filename or "", content)

        if detected_format in ("cypress", "playwright"):
            flag_key = f"{detected_format}_ingest"
            if not await is_enabled(
                flag_key,
                db=db,
                project_id=target_project_id,
                user=current_user,
            ):
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=(
                        f"{detected_format.title()} ingestion is disabled. "
                        f"Ask an admin to enable the '{flag_key}' feature flag."
                    ),
                )

    # Manual uploads are independent submissions. Mint one durable run ID per
    # request so a repeated build label cannot resume an unrelated CI/SDK run.
    # Celery retries keep this same ID and therefore resume only this job.
    run_id = str(uuid.uuid4())

    # Keep large uploads out of the Celery broker.  The worker receives only
    # this server-generated key and fetches the bytes from object storage.
    queued_storage_key = (
        f"uploads/{target_project_id}/{run_id}/queued/{uuid.uuid4().hex}"
    )

    task_kwargs = dict(
        run_id=run_id,
        file_storage_key=queued_storage_key,
        file_name=file.filename or "unknown",
        file_format=detected_format,
        # Canonical UUID string so worker writes match the seeded record
        # and the project-scoped-key check in the status poll.
        project_id=str(target_project_id),
        build_number=build_number,
        branch=branch,
        commit_hash=commit_hash,
        release_name=release_name,
        disabled_formats=disabled_formats,
        run_ai=run_ai,
        ci_provider=ci_provider,
        ci_repo=ci_repo,
        pr_number=pr_number,
        ci_actor=ci_actor,
        ci_run_url=ci_run_url,
        jenkins_job=jenkins_job,
        environment=environment,
        # ISO string, not a datetime: Celery serializes task kwargs as JSON.
        executed_at=executed_at.isoformat() if executed_at else None,
        commit_range=commit_range_arg,
    )
    if run_context_arg is not None:
        # Already validated and redacted (``parse_form_run_context``): the broker
        # carries the redacted form only. Absent when none was sent, so a task
        # this router queues still binds a worker that predates the field.
        task_kwargs["run_context"] = run_context_arg
    if commit_range_truncated:
        # Sent only when true, so a task queued here still binds a worker that
        # predates the field (the run_context rule above).
        task_kwargs["commit_range_truncated"] = True
    await db.commit()
    identity_metadata = {key: value for key, value in task_kwargs.items()
                         if key not in {"run_id", "file_storage_key", "user_id", "disabled_formats"}}
    # Feature policy can change between attempts. Bind the client format
    # request, while the first receipt keeps its accepted parser policy.
    identity_metadata["file_format"] = format
    row = await _stage_upload(
        content=content, metadata=identity_metadata, kind="file", project_id=str(target_project_id),
        request=request,
        actor_id=str(current_user.id), run_id=run_id, storage_key=queued_storage_key,
        task_kwargs=task_kwargs, idempotency_key=idempotency_key if isinstance(idempotency_key, str) else None,
        content_type="application/zip" if is_archive else "application/octet-stream",
    )
    run_id, task_id = str(row.run_id), str(row.task_id)

    logger.info(
        "file_ingest_accepted",
        run_id=run_id,
        project_id=project_id,
        file_name=file.filename,
        format=detected_format,
        size_bytes=len(content),
        user_id=str(current_user.id),
    )

    # Epic ACT — see the note on the JSON path above.
    if row.state not in ("succeeded", "failed"):
        await record_activity(
            None,
            project_id=target_project_id,
            event_type="run.received",
            actor=ActorRef.from_user(current_user),
            entity_id=run_id,
            entity_label=f"Build {build_number}",
            context={"source_format": detected_format, "file_name": file.filename},
            group_key=f"upload:{task_id}",
        )

    return IngestResponse(
        run_id=run_id,
        task_id=task_id,
        total_results=0,  # unknown until parsed
    )


@router.get(
    "/uploads/{task_id}",
    response_model=UploadStatusResponse,
    summary="Read an upload's receipt: the processing status of a file upload or JSON batch",
)
async def get_upload_status(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    auth: "tuple[User, uuid.UUID | None]" = Depends(get_api_key_context),
):
    """Return the receipt of a file upload or a JSON batch.

    `state` is pending, parsing, ingesting, succeeded or failed; the last two are
    final. `payload_state` and the three timestamps are null for a task queued
    before upload receipts existed.

    Any member of the receipt's project may read it. 404: unknown or expired.
    403: not a member, or a key bound to another project (so a leaked or guessed
    task_id cannot reveal another tenant's run). Revoking the key that sent the
    upload does not remove the receipt. A scoped key needs
    ``project:read``/``project:admin``, ``project:write``, or a project-bound
    ``stream:write`` grant; this polling exception grants no other reads.
    """
    from app.services import upload_status

    from app.services.upload_receipts import get_receipt, status_record

    current_user, bound_project_id = auth
    ensure_ingest_status_read_scope(current_user, bound_project_id)

    receipt = await get_receipt(db, task_id)
    record = status_record(receipt) if receipt is not None else await upload_status.get_status(task_id)
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Upload task not found or expired",
        )

    record_project_id = record.get("project_id")

    # Project-scoped API key: must match the record's project.
    if bound_project_id is not None and str(bound_project_id) != str(record_project_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This API key is restricted to a different project",
        )

    # Tenant isolation: caller must be a member of the run's project (403 else).
    if record_project_id:
        await resolve_project_scope(db, current_user, str(record_project_id))

    return UploadStatusResponse(
        task_id=record.get("task_id", task_id),
        run_id=record.get("run_id"),
        state=record.get("state", "pending"),
        progress=record.get("progress"),
        result=record.get("result"),
        error=record.get("error"),
        payload_state=(
            "deleted" if receipt.payload_deleted_at else "ready" if receipt.payload_ready_at else "reserved"
        ) if receipt is not None else None,
        accepted_at=receipt.created_at if receipt is not None else None,
        payload_ready_at=receipt.payload_ready_at if receipt is not None else None,
        completed_at=receipt.completed_at if receipt is not None else None,
    )


async def _authorized_receipt(task_id: str, db: AsyncSession, auth):
    from app.services.upload_receipts import get_receipt

    current_user, bound_project_id = auth
    ensure_ingest_role(current_user)
    row = await get_receipt(db, task_id)
    if row is None:
        raise HTTPException(404, detail="Durable upload receipt not found or expired")
    if bound_project_id is not None and bound_project_id != row.project_id:
        raise HTTPException(403, detail="This API key is restricted to a different project")
    await resolve_project_scope(db, current_user, str(row.project_id))
    await ensure_ingest_role_in_project(db, current_user, row.project_id)
    return row


@router.post(
    "/uploads/{task_id}/retry", response_model=IngestResponse, status_code=202,
    responses=_DISPATCH_RESPONSES, summary="Resume a retained upload using its original identity",
)
async def retry_upload(task_id: str, db: AsyncSession = Depends(get_db),
                       auth: tuple[User, None] = Depends(get_api_key_context)):
    from app.services import upload_receipts as receipts
    from app.services.ingestion_backpressure import enforce_redis_memory_backpressure
    from app.services.ingestion_rate_limit import enforce_ingest_rate_limit
    from app.worker import upload_receipts as boundary

    row = await _authorized_receipt(task_id, db, auth)
    await db.commit()
    if row.state not in receipts.TERMINAL_STATES:
        await enforce_redis_memory_backpressure()
        await enforce_ingest_rate_limit(str(row.project_id))
        if not _PREPARATION_SLOTS.acquire(blocking=False):
            raise _unconfirmed_dispatch(str(row.task_id), str(row.run_id))
        try:
            connection = await boundary.acquire_upload_lock(str(row.task_id))
        except BaseException as exc:
            _PREPARATION_SLOTS.release()
            if not isinstance(exc, Exception):
                raise
            raise _unconfirmed_dispatch(str(row.task_id), str(row.run_id)) from exc
        if connection is None:
            _PREPARATION_SLOTS.release()
            raise _unconfirmed_dispatch(str(row.task_id), str(row.run_id))
        else:
            try:
                latest = await boundary.read_upload(str(row.task_id))
                if latest is None:
                    raise RuntimeError("Upload receipt is unavailable")
                row = latest
                await boundary.ensure_payload_ready(row)
            except Exception as exc:  # noqa: BLE001 — original payload and identity remain recoverable
                raise _unconfirmed_dispatch(str(row.task_id), str(row.run_id)) from exc
            finally:
                try:
                    await boundary.release_upload_lock(connection, str(row.task_id))
                finally:
                    _PREPARATION_SLOTS.release()
            await _publish_receipt(row)
            if row.state not in receipts.TERMINAL_STATES:
                await record_activity(
                    None, project_id=row.project_id, event_type="run.upload_resumed",
                    actor=ActorRef.from_user(auth[0]), entity_id=str(row.run_id),
                    entity_label=str(row.run_id), context={"source": "upload_retry"},
                    group_key=f"run:{row.run_id}:upload_retry:{row.task_id}",
                )
    return IngestResponse(run_id=str(row.run_id), task_id=str(row.task_id), total_results=0)


# activity: none - removes ephemeral queued bytes after an immutable receipt outcome, matching worker/hourly cleanup; run data and retained archives stay intact.
@router.post("/uploads/{task_id}/cleanup", summary="Remove a terminal upload's temporary queued payload")
async def cleanup_upload(task_id: str, db: AsyncSession = Depends(get_db),
                         auth: tuple[User, None] = Depends(get_api_key_context)):
    from app.services.upload_receipts import TERMINAL_STATES
    from app.worker.upload_receipts import cleanup_terminal_upload

    row = await _authorized_receipt(task_id, db, auth)
    await db.commit()
    if row.state not in TERMINAL_STATES:
        raise HTTPException(409, detail="The upload is unresolved; its queued payload must be retained")
    try:
        cleaned = await cleanup_terminal_upload(str(row.task_id))
    except Exception as exc:  # noqa: BLE001 — cleanup failure leaves the receipt for another attempt
        raise HTTPException(503, detail="Upload payload cleanup is temporarily unavailable") from exc
    return {"task_id": str(row.task_id), "cleaned": cleaned}


_JSON_START = re.compile(rb'(?:\xef\xbb\xbf)?\s*([\[{])')
_PLAYWRIGHT_ROOT_RE = re.compile(rb'\s*"config"\s*:\s*\{')
_PLAYWRIGHT_CONFIG_MARKERS = (
    b'"projects"', b'"rootDir"', b'"configFile"', b'"forbidOnly"', b'"fullyParallel"', b'"reportSlowTests"',
)


def _detect_format(filename: str, content: bytes) -> str:
    """Sniff the bounded upload without constructing a second report in memory."""
    from io import BytesIO

    from defusedxml import DefusedXmlException, ElementTree

    start = _JSON_START.match(content)
    if start:
        # Search the whole upload. Configuration and environment blocks can
        # precede the distinguishing keys. XML in an error message is just text.
        if start[1] == b"[":
            if b'"elements"' in content and b'"keyword"' in content:
                return "cucumber"
        elif b'"config"' in content and (
            (b'"projects"' in content and b'"suites"' in content)
            or (_PLAYWRIGHT_ROOT_RE.match(content, start.end())
                and any(key in content for key in _PLAYWRIGHT_CONFIG_MARKERS))
        ):
            return "playwright"
        elif b'"exitcode"' in content and b'"root"' in content:
            return "pytest"
        elif b'"stats"' in content and b'"passes"' in content and b'"results"' in content:
            return "cypress"
        if b'"uuid"' in content and b'"name"' in content and b'"status"' in content:
            return "allure"
    else:
        # Stop at the first real element even after a long comment. Let the
        # XML reader handle namespaces, byte order and declared encodings.
        try:
            _, root = next(ElementTree.iterparse(BytesIO(content), events=("start",)))
        except (StopIteration, SyntaxError, ValueError, LookupError, DefusedXmlException):
            # Malformed files still get a receipt and a worker parse error.
            pass
        else:
            tag = root.tag.rsplit("}", 1)[-1]
            if tag == "TestRun" and "microsoft.com/schemas/VisualStudio/TeamTest" in root.tag:
                return "trx"
            if tag == "assemblies" or (tag == "assembly" and "test-framework" in root.attrib):
                return "xunit"
            if tag == "testng-results":
                return "testng"
            if tag == "test-run":
                return "nunit"
            if tag == "robot":
                return "robot"
            if tag in {"testsuite", "testsuites"}:
                return "junit"

    return "allure" if filename.lower().endswith(".json") else "junit"
