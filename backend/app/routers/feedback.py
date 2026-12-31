"""
AI feedback endpoints — capture human signals for continuous fine-tuning.

POST /api/v1/feedback/{analysis_id}      — rate an AI analysis result
PUT  /api/v1/feedback/{analysis_id}      — update a previously submitted rating
GET  /api/v1/feedback/stats              — feedback summary for dashboard
POST /api/v1/training/export             — manually trigger training data export
POST /api/v1/training/promote            — manually promote a fine-tuned model
GET  /api/v1/training/status             — model registry + pending example counts

GET  /api/v1/projects/{project_id}/analyses/lookup — latest analysis_id for a
     test fingerprint (US-2.4; lives on ``lookup_router`` so the
     ``require_project_access`` guard applies to the {project_id} scope)
POST /api/v1/projects/{project_id}/fix-outcomes — record a merged/reverted fix
     outcome for a fingerprint as a ``human_indirect`` training signal
     (the MCP ``record_fix_outcome`` tool's endpoint)
"""
import hashlib
import hmac
import json
import math
import time
import uuid
from datetime import datetime
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    get_current_active_user,
    holds_role_for_project_write,
    require_project_access,
    require_role,
    require_run_access,
)
from app.core.refusal_wording import role_needed_detail
from app.core.config import _is_placeholder_secret, settings
from app.db.postgres import get_db
from app.db.mongo import get_mongo_db
from app.models.postgres import (
    FeedbackRating,
    FailureCategory,
    User,
    UserRole
)
from app.services import feedback_service
from app.routers.mcp_write_approvals import enforce_execution_approval
from app.services import mcp_write_approval_service as mcp_approvals

router = APIRouter(prefix="/api/v1", tags=["Feedback & Training"])
# US-2.4 — fingerprint → analysis_id bridge for the Failure Analysis page's
# "correct classification" dialog. Separate router because the project-scoped
# path must carry the ``require_project_access`` guard (authorization ratchet).
lookup_router = APIRouter(prefix="/api/v1/projects", tags=["Feedback & Training"])
# Jira's resolution webhook. A PUBLIC router (bootstrap.PUBLIC_ROUTERS): Jira
# sends no user session and cannot send an auth header, so the credential is
# the HMAC signature it computes with the webhook's secret (see
# ``_verify_jira_signature``).
jira_webhook_router = APIRouter(prefix="/api/v1", tags=["Feedback & Training"])

#: The header Jira Cloud signs a webhook delivery with, when the webhook has a
#: secret: ``sha256=<hex HMAC-SHA256 of the raw request body>``.
JIRA_SIGNATURE_HEADER = "X-Hub-Signature"

#: What a delivery is told while no secret is configured.
JIRA_SECRET_UNSET_DETAIL = (
    "The Jira webhook is disabled: JIRA_WEBHOOK_SECRET is not configured"
)


def _verify_jira_signature(raw_body: bytes, signature: Optional[str]) -> None:
    """Refuse a delivery that Jira did not sign with the configured secret.

    403 while the secret is unset or a shipped placeholder, in every
    environment (an HMAC with an empty or published key proves nothing); 401
    for a missing or wrong signature. The comparison is constant time: ``==``
    stops at the first differing character and leaks a prefix to a caller who
    can time it.
    """
    secret = settings.JIRA_WEBHOOK_SECRET or ""
    if _is_placeholder_secret(secret):
        raise HTTPException(status_code=403, detail=JIRA_SECRET_UNSET_DETAIL)
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    try:
        # Starlette decodes a header as latin-1, so a hostile byte arrives as
        # a non-ASCII str, which compare_digest refuses with a TypeError (a
        # public 500). A signature is ASCII hex: anything else is simply not
        # a valid one (QA-B45-1).
        presented = (signature or "").strip().encode("ascii")
    except UnicodeEncodeError:
        presented = b""
    if not presented or not hmac.compare_digest(expected.encode("ascii"), presented):
        raise HTTPException(status_code=401, detail="Invalid or missing Jira webhook signature")


#: The oldest delivery accepted, by its own ``timestamp``.
JIRA_REPLAY_WINDOW_SECONDS = 7 * 24 * 3600
#: How far AHEAD of our clock a delivery may be stamped (Jira's clock vs ours).
JIRA_CLOCK_SKEW_SECONDS = 15 * 60
#: How long a delivery is remembered. A body is accepted while
#: ``-skew <= now - stamp <= window``, so one that arrived stamped at the skew
#: edge stays acceptable for window + skew after it arrived: the record must
#: outlive that, or the body could be replayed once it expired.
JIRA_DEDUPE_TTL_SECONDS = JIRA_REPLAY_WINDOW_SECONDS + JIRA_CLOCK_SKEW_SECONDS
_JIRA_DELIVERY_KEY = "jira:webhook:delivery:"


def _delivery_outside_window(payload: dict) -> Optional[str]:
    """Why a signed delivery is outside the replay window, or None.

    Jira puts the event time in the body (``timestamp``, epoch milliseconds),
    inside the signature. Jira Cloud's admin webhooks, the ones that can be
    signed with a secret (``X-Hub-Signature``), carry it on every event.

    The dedupe record expires, so the timestamp is what bounds a replay. A
    body that cannot be bounded is refused, not waved through (R-B45-R2-4):
    no ``timestamp``, a null, a string, a boolean, NaN or infinity (``json``
    accepts both), or a number too large to be a time. So is a stamp more
    than the clock skew ahead of us: it would stay "inside" the window long
    after its record expired. Refused with 200 ``applied: false``, like a
    replay: a 4xx would make Jira retry a body that can never be applied.
    """
    stamp = payload.get("timestamp")
    if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
        return "ignored: the delivery has no numeric timestamp, so a replay of it cannot be bounded"
    try:
        sent = float(stamp) / 1000.0
    except OverflowError:
        sent = math.inf
    if not math.isfinite(sent):
        return "ignored: the delivery's timestamp is not a finite time"
    age = time.time() - sent
    if age > JIRA_REPLAY_WINDOW_SECONDS:
        return "ignored: delivery is older than the replay window"
    if age < -JIRA_CLOCK_SKEW_SECONDS:
        return "ignored: the delivery is stamped in the future"
    return None


async def _claim_delivery(raw_body: bytes) -> tuple[bool, str]:
    """Record a signed delivery once (QA-B45-2). Returns ``(first_time, key)``.

    Jira's HMAC carries no timestamp or nonce, so a captured delivery stays
    validly signed forever. The identifier is the sha256 of the raw body: it
    is covered by the signature (``X-Atlassian-Webhook-Identifier`` is not,
    so an attacker could vary it) and it is stable across Jira's own retries
    of one delivery. Jira's bodies carry the event ``timestamp`` (a body
    without one is refused earlier), so two real events do not share a body.
    SET NX with a TTL of :data:`JIRA_DEDUPE_TTL_SECONDS`.

    Redis unavailable: FAIL CLOSED with 503. A resolution event is not urgent,
    and Jira retries a failed delivery, so it is applied once Redis is back;
    applying it without the record would reopen the replay.
    """
    from app.db import redis_client

    key = _JIRA_DELIVERY_KEY + hashlib.sha256(raw_body).hexdigest()
    try:
        first = await redis_client.get_redis().set(key, "1", nx=True, ex=JIRA_DEDUPE_TTL_SECONDS)
    except Exception as exc:  # noqa: BLE001 -- any Redis failure refuses the delivery
        raise HTTPException(
            status_code=503, detail="The Jira webhook cannot record deliveries right now; retry later"
        ) from exc
    return bool(first), key


async def _release_delivery(key: str) -> None:
    """The delivery was not applied: let Jira's retry apply it."""
    from app.db import redis_client

    try:
        await redis_client.get_redis().delete(key)
    except Exception:  # noqa: BLE001 -- the TTL still bounds it
        pass


# ── Schemas ───────────────────────────────────────────────────────────────────

class FeedbackRequest(BaseModel):
    rating: FeedbackRating
    corrected_category: Optional[FailureCategory] = None
    corrected_root_cause: Optional[str] = None
    comment: Optional[str] = None



class DecisionReportFeedbackRequest(BaseModel):
    """Utility rating or claim correction for one immutable report version."""
    report_version: int = Field(..., ge=1)
    feedback_kind: Literal["utility", "claim_correction"]
    utility_rating: Optional[Literal["useful", "partially_useful", "not_useful"]] = None
    claim_id: Optional[str] = Field(default=None, min_length=1, max_length=128)
    correction_type: Optional[Literal["category", "cause", "flaky", "release"]] = None
    corrected_value: Optional[object] = None
    reason: Optional[str] = Field(default=None, max_length=4000)
    evidence_ids: list[str] = Field(default_factory=list, max_length=5)
    idempotency_key: Optional[str] = Field(default=None, min_length=1, max_length=128)

    @field_validator("evidence_ids")
    @classmethod
    def validate_evidence_ids(cls, values):
        if any(len(value) > 128 for value in values):
            raise ValueError("evidence_ids entries must be <= 128 characters")
        return values

    @model_validator(mode="after")
    def validate_feedback_shape(self):
        if self.feedback_kind == "utility":
            if self.utility_rating is None:
                raise ValueError("utility_rating is required for utility feedback")
            if any((self.claim_id, self.correction_type, self.corrected_value is not None, self.reason, self.evidence_ids)):
                raise ValueError("utility feedback cannot include claim correction fields")
        elif self.claim_id is None or self.correction_type is None:
            raise ValueError("claim_id and correction_type are required for a claim correction")
        elif not self.reason or not self.reason.strip() or not self.evidence_ids or self.corrected_value is None:
            raise ValueError("claim corrections require a value, reason, and evidence_ids")
        return self


class PromoteModelRequest(BaseModel):
    # A closed set, as ``/training/finetune`` checks: a typo used to write a
    # registry row for a track nothing reads, and answer "promoted".
    track: Literal["classifier", "reasoning", "embedding"]
    model_name: str
    eval_accuracy: Optional[float] = None
    baseline_accuracy: Optional[float] = None


class FixOutcomeRequest(BaseModel):
    """Outcome of a fix informed by TestLookup's diagnosis.

    ``outcome`` is a closed vocabulary validated here (the values map onto
    FeedbackRating in the service); ``fingerprint`` is the stable test
    identity (sha256(class::test)[:16]) the analytics surface uses.
    """
    fingerprint: str = Field(..., min_length=1, max_length=64)
    outcome: Literal["fixed", "not_fixed", "reverted"]
    reference: Optional[str] = Field(default=None, max_length=500)
    comment: Optional[str] = Field(default=None, max_length=4000)


class AnalysisLookupResponse(BaseModel):
    """US-2.4: latest AI analysis for a (project, fingerprint) pair.

    All fields are ``None`` when the test has never been analysed — the UI
    renders a "no AI analysis recorded yet" empty state instead of a 404
    (which axios would surface as a scary error toast).

    ``failure_category`` is a plain string, NOT the ``FailureCategory``
    enum: the backing column is ``String(30)`` and a strict enum here would
    422 the whole response if a stored value ever drifts out of vocab.
    """
    analysis_id: Optional[uuid.UUID] = None
    failure_category: Optional[str] = None
    analyzed_at: Optional[datetime] = None


# ── Feedback endpoints ────────────────────────────────────────────────────────

# On its own router, registered with the PUBLIC routers BEFORE the protected
# ones: FastAPI matches in registration order, and a literal segment placed
# after the same-shape ``/feedback/{analysis_id}`` is unreachable ("jira-webhook"
# parsed as a UUID: a 422 for every delivery, once). Guarded by
# tests/test_architectural_route_shadowing.py.
#
# No signed-in account (re-audit follow-up to N32). The route took any session
# or API key and let its holder close any project's defects and write AI
# training feedback with a forged payload, while a real Jira delivery, which
# carries no session, could only get in with a user's key pasted into Jira.
# The signature is the credential Jira actually has.
@jira_webhook_router.post("/feedback/jira-webhook", status_code=200)
async def jira_resolution_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    raw_body = await request.body()
    _verify_jira_signature(raw_body, request.headers.get(JIRA_SIGNATURE_HEADER))
    try:
        payload = json.loads(raw_body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="The body is not JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="The body must be a JSON object")
    # A replayed delivery is acknowledged with 200 and changes nothing. Not a
    # 409: Jira retries any non-2xx, so a genuine retry of a delivery that was
    # already applied would be re-sent for no reason.
    outside = _delivery_outside_window(payload)
    if outside:
        # R-B45-R3-4: a sender whose deliveries never apply must be diagnosable.
        # The digest prefix identifies the delivery; the body is never logged.
        import structlog

        stamp = payload.get("timestamp")
        kind = (
            "missing" if stamp is None
            else "invalid" if ("numeric" in outside or "finite" in outside)
            else "outside_window"
        )
        structlog.get_logger("routers.feedback").warning(
            "jira_webhook_delivery_refused",
            reason=kind,
            detail=outside,
            delivery=hashlib.sha256(raw_body).hexdigest()[:12],
        )
        return {"message": outside, "applied": False}
    first_time, key = await _claim_delivery(raw_body)
    if not first_time:
        return {"message": "ignored: this delivery was already received", "applied": False}
    try:
        result = await feedback_service.jira_resolution_webhook(db, payload)
        await db.commit()
    except BaseException:
        await _release_delivery(key)
        raise
    if isinstance(result, dict) and result.get("defect_id"):
        # VIZ-212: a resolved defect leaves the cached dashboard's open counts.
        # W06: the webhook closes EVERY defect linked to the key, which can sit
        # in several projects; each one's dashboard is refreshed.
        from sqlalchemy import select

        from app.models.postgres import Defect
        from app.services.cache_service import bump_analytics_epochs

        ids = [uuid.UUID(i) for i in (result.get("defect_ids") or [result["defect_id"]])]
        projects = (
            await db.execute(select(Defect.project_id).where(Defect.id.in_(ids)).distinct())
        ).scalars().all()
        await bump_analytics_epochs(projects)
    return result


@router.post("/feedback/{analysis_id}", status_code=201)
async def submit_feedback(
    analysis_id: uuid.UUID,
    body: FeedbackRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_active_user),
    mcp_approval_id: Annotated[
        Optional[uuid.UUID], Header(alias=mcp_approvals.EXECUTION_HEADER)
    ] = None,
):
    if mcp_approval_id is not None:
        await enforce_execution_approval(
            db,
            approval_id=mcp_approval_id,
            action="classification.correct",
            arguments={"analysis_id": str(analysis_id), **body.model_dump(mode="json", exclude_none=True)},
            user=current_user,
        )
    result = await feedback_service.submit_feedback(db, analysis_id, body, current_user)
    await db.commit()
    # AFTER the commit. Evicting from inside the staged service lets a
    # concurrent reader re-populate the cache from the old committed row, which
    # then stands for the full TTL — measured live on the feature-flag caches
    # and fixed there the same way.
    await feedback_service.evict_corrected_analysis_cache(db, analysis_id, body)
    # A correction moved the test case's category, which analytics read.
    corrected_project = await feedback_service.corrected_project_id(db, analysis_id, body)
    if corrected_project is not None:
        from app.services.cache_service import bump_analytics_epoch

        await bump_analytics_epoch(corrected_project)
    return result




@router.post("/runs/{run_id}/decision-reports/{report_id}/feedback", status_code=201)
async def submit_decision_report_feedback(
    run_id: uuid.UUID,
    report_id: str,
    body: DecisionReportFeedbackRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_run_access()),
):
    if body.feedback_kind == "claim_correction":
        # A claim correction feeds the report evaluation cycle
        # (``decision_report_eval_cycle_service``), like any other correction:
        # QA_ENGINEER in the run's project. A utility rating stays open to
        # every member who can read the run.
        from sqlalchemy import select  # noqa: PLC0415

        from app.models.postgres import TestRun  # noqa: PLC0415

        run_project = (
            await db.execute(select(TestRun.project_id).where(TestRun.id == run_id))
        ).scalar_one_or_none()
        if run_project is not None and not await holds_role_for_project_write(
            db, current_user, run_project, UserRole.QA_ENGINEER
        ):
            raise HTTPException(
                status_code=403,
                detail=role_needed_detail(UserRole.QA_ENGINEER, in_project=True, to="correct a report claim"),
            )
    result = await feedback_service.submit_decision_report_feedback(
        db,
        get_mongo_db(),
        run_id=run_id,
        report_id=report_id,
        body=body,
        current_user=current_user,
    )
    await db.commit()
    return result
@router.put("/feedback/{analysis_id}", status_code=200)
async def update_feedback(
    analysis_id: uuid.UUID,
    body: FeedbackRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_active_user),
):
    result = await feedback_service.update_feedback(db, analysis_id, body, current_user)
    await db.commit()
    await feedback_service.evict_corrected_analysis_cache(db, analysis_id, body)
    # A correction moved the test case's category, which analytics read.
    corrected_project = await feedback_service.corrected_project_id(db, analysis_id, body)
    if corrected_project is not None:
        from app.services.cache_service import bump_analytics_epoch

        await bump_analytics_epoch(corrected_project)
    return result


@lookup_router.get(
    "/{project_id}/analyses/lookup",
    response_model=AnalysisLookupResponse,
)
async def lookup_latest_analysis(
    project_id: uuid.UUID,
    fingerprint: str = Query(..., min_length=1, max_length=64),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_project_access()),
):
    """Latest AI analysis for a test fingerprint, project-scoped (US-2.4).

    Bridges the Failure Analysis page (which identifies tests by
    ``test_fingerprint``) to the feedback endpoints (which key on
    ``analysis_id``). Returns 200 with null fields when no analysis exists.
    """
    found = await feedback_service.latest_analysis_for_fingerprint(
        db, project_id, fingerprint,
    )
    if found is None:
        return AnalysisLookupResponse()
    return AnalysisLookupResponse(**found)


@lookup_router.post("/{project_id}/fix-outcomes", status_code=201)
async def record_fix_outcome(
    project_id: uuid.UUID,
    body: FixOutcomeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
    _: User = Depends(require_project_access()),
    mcp_approval_id: Annotated[
        Optional[uuid.UUID], Header(alias=mcp_approvals.EXECUTION_HEADER)
    ] = None,
):
    """Record a fix outcome for a fingerprint.

    Writes an ``ai_feedback`` row with ``source="fix_outcome"`` against the
    latest analysis for the (project, fingerprint) pair — the AI-F1 label
    system maps that source into the ``human_indirect`` provenance bucket.
    404 when the fingerprint has never been analysed (nothing to grade).
    Project-scoped via ``require_project_access`` (authorization ratchet).
    The row becomes a training label, so it needs QA_ENGINEER, the floor the
    correction-role rule in ``feedback_service`` sets for anything that plants
    a label (S-D-7: any member used to be able to write one).
    """
    await enforce_execution_approval(
        db,
        approval_id=mcp_approval_id,
        action="classification.outcome",
        arguments={
            "project_id": str(project_id),
            **body.model_dump(mode="json", exclude_none=True),
        },
        user=current_user,
    )
    result = await feedback_service.record_fix_outcome(
        db,
        project_id,
        fingerprint=body.fingerprint,
        outcome=body.outcome,
        reference=body.reference,
        comment=body.comment,
        current_user=current_user,
    )
    await db.commit()
    return result


@router.get("/feedback/stats")
async def get_feedback_stats(
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_active_user),
):
    """Feedback counts by rating, plus the total and the not-yet-exported count.

    The counts are instance-wide (every project's feedback together, no
    per-project breakdown and no feedback text) and are visible to every
    signed-in user, whatever their role or project membership.
    """
    return await feedback_service.get_feedback_stats(db)


# ── Training management endpoints ─────────────────────────────────────────────

# ADMIN for the export and the fine-tune request, like ``/training/promote``:
# both work on every project's feedback, so a role that is granted per project
# (QA_LEAD) is not enough. A project-bound API key is refused for the same
# reason (``require_role`` does that for ADMIN unless a route opts in).

@router.post("/training/export", status_code=202)
async def trigger_export(
    _=Depends(require_role(UserRole.ADMIN)),
):
    """Queue an export of every project's reviewed feedback as training data (ADMIN)."""
    return feedback_service.trigger_export()


@router.post("/training/finetune", status_code=202)
async def trigger_finetune(
    track: str = Body(..., embed=True),
    _=Depends(require_role(UserRole.ADMIN)),
):
    """Queue a fine-tune run for one track over the instance's training data (ADMIN)."""
    return feedback_service.trigger_finetune(track)


@router.post("/training/promote", status_code=200)
async def promote_model(
    body: PromoteModelRequest,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_role(UserRole.ADMIN)),
):
    result = await feedback_service.promote_model(db, body, settings_provider())
    await db.commit()
    return result


@router.get("/training/status")
async def get_training_status(
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_active_user),
):
    """Whether fine-tuning is enabled, the model registry state and feedback totals.

    The counts are instance-wide (every project's feedback together) and, with
    the rest of this answer, are visible to every signed-in user, whatever
    their role or project membership.
    """
    return await feedback_service.get_training_status(db, settings)


def settings_provider() -> str:
    from app.core.config import settings
    return settings.LLM_PROVIDER
