from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.mongo import Collections
from app.services.defect_status import INVALID, RESOLVED, apply_status
from app.services.eval_label_provenance import checksum_from_analysis
from app.services.failure_category_sync import apply_human_category
from app.services.privacy_service import sanitize_for_persistence

from app.core.refusal_wording import role_needed_detail
from app.models.postgres import AIAnalysis, AIFeedback, DecisionReportFeedback, Defect, FeedbackRating, ModelVersion, TestRun, UserRole


def _is_correction(body) -> bool:
    """A correction is a rating of INCORRECT that names a replacement category.

    One predicate, used by the submit path, the edit path and the cache
    eviction. Spelling it out three times is how the edit path came to disagree
    with the submit path in the first place.
    """
    return bool(body.corrected_category) and body.rating == FeedbackRating.INCORRECT


#: What a QA engineer whose role in the analysis's project is lower is told.
CORRECTION_PROJECT_ROLE_DETAIL = role_needed_detail(UserRole.QA_ENGINEER, in_project=True, to="correct an AI analysis")
#: And one whose role on the instance is lower.
CORRECTION_ROLE_DETAIL = role_needed_detail(UserRole.QA_ENGINEER, to="correct an AI analysis")


def _holds_correction_role_on_instance(current_user) -> bool:
    from app.core.deps import _normalize_user_role  # noqa: PLC0415
    from app.core.permissions import rank_index  # noqa: PLC0415
    from app.models.postgres import UserRole  # noqa: PLC0415

    try:
        idx = rank_index(_normalize_user_role(current_user.role))
    except ValueError:
        idx = -1
    return idx >= rank_index(UserRole.QA_ENGINEER)


def _require_correction_role(body, current_user) -> None:
    """A correction rewrites the analysis every surface renders: QA_ENGINEER.

    Plain rating feedback stays open to every member. Applying a correction
    overwrites the root cause and category, clears ``requires_human_review``
    and plants a training label, and reading that analysis already needs
    QA_ENGINEER (``GET /analyze``). With membership alone a VIEWER did all of
    that (E2E 2026-10-10).

    This is the role on the instance. The role in the analysis's project is
    checked by ``_require_analysis_access``, which knows the project.
    """
    if not _is_correction(body):
        return
    if not _holds_correction_role_on_instance(current_user):
        raise HTTPException(403, detail=CORRECTION_ROLE_DETAIL)


async def _stage_correction_version(db: AsyncSession, analysis, current_user) -> None:
    """AIH-01: keep the corrected analysis as a new immutable version (``version+1``,
    trigger ``human_correction``, the correcting user as actor). Flush only, in
    the caller's transaction; skipped when identical to the latest version; a
    history error never fails the correction."""
    from app.db.mongo import get_mongo_db  # noqa: PLC0415
    from app.services.ai_history_service import (  # noqa: PLC0415
        snapshot_from_orm,
        stage_analysis_version,
    )

    try:
        snapshot = snapshot_from_orm(analysis)
    except (AttributeError, TypeError, ValueError):
        return
    await stage_analysis_version(
        db,
        snapshot,
        trigger="human_correction",
        actor_user_id=getattr(current_user, "id", None),
        mongo=get_mongo_db(),
    )


def _apply_correction(analysis, body) -> None:
    """Push a correction onto the analysis every product surface renders.

    Staged only -- the router commits, and the semantic cache is evicted after
    that commit by ``evict_corrected_analysis_cache``.

    The whole card follows the category (D-06). Only the category and the
    summary used to change, so a test corrected from Flaky to Product Bug kept
    "High Flakiness", "Exhibits flaky behavior", the quarantine and retry
    actions and "estimated 85%", with nothing saying a person had set it. The
    row now matches what the pipeline's replay of a correction stores
    (``analysis_corrections.build_corrected_analysis``).
    """
    from app.services.analysis_corrections import (  # noqa: PLC0415
        _HUMAN_CORRECTION_CONFIDENCE,
    )
    from app.services.rules_engine import _default_actions  # noqa: PLC0415

    category = body.corrected_category
    changed = str(analysis.failure_category or "").upper() != str(category).upper()
    analysis.failure_category = category
    if body.corrected_root_cause:
        analysis.root_cause_summary = body.corrected_root_cause
    elif changed:
        # The automatic explanation argued for the old category.
        analysis.root_cause_summary = (
            "Classification set by human review (a prior automatic verdict was corrected)."
        )
    analysis.is_flaky = str(category).upper() == "FLAKY"
    analysis.recommended_actions = _default_actions(str(category).upper())
    analysis.confidence_score = _HUMAN_CORRECTION_CONFIDENCE
    analysis.requires_human_review = False
    routing = dict(getattr(analysis, "routing_metadata", None) or {})
    routing.update({
        "analysis_mode": "human_corrected",
        "confidence_basis": "human_corrected",
        "human_corrected": True,
    })
    analysis.routing_metadata = routing


async def corrected_project_id(db: AsyncSession, analysis_id: uuid.UUID, body) -> Optional[uuid.UUID]:
    """The project whose analytics a correction changed, or None.

    A correction now writes ``test_cases.failure_category`` -- the column the
    Failure Analysis categories, chart rows and digests read -- so the router
    bumps that project's analytics epoch after its commit (the
    ``backend.analytics-epoch-bump`` guard), or the cached charts would keep
    the old category until their TTL.
    """
    if not _is_correction(body):
        return None
    from app.models.postgres import TestCase  # noqa: PLC0415

    return (
        await db.execute(
            select(TestRun.project_id)
            .join(TestCase, TestCase.test_run_id == TestRun.id)
            .join(AIAnalysis, AIAnalysis.test_case_id == TestCase.id)
            .where(AIAnalysis.id == analysis_id)
        )
    ).scalar_one_or_none()


async def evict_corrected_analysis_cache(
    db: AsyncSession, analysis_id: uuid.UUID, body
) -> None:
    """Drop the now-known-wrong verdict from the semantic cache.

    **Called by the router AFTER its commit**, never from inside the staged
    service. Evicting mid-transaction lets a concurrent reader re-populate the
    cache from the old *committed* row, which then stands for the full TTL --
    the failure this codebase already measured live on the feature-flag caches
    (``feature_flags.invalidate_flag_cache``) and fixed there the same way.

    Best-effort: a cache that will not drop must never fail a correction the
    user has already had accepted.
    """
    if not _is_correction(body):
        return
    try:
        test_case_id = (
            await db.execute(
                select(AIAnalysis.test_case_id).where(AIAnalysis.id == analysis_id)
            )
        ).scalar_one_or_none()
        if test_case_id:
            await _invalidate_analysis_cache_for(db, test_case_id)
    except Exception:  # noqa: BLE001 -- the correction is already committed
        pass


async def submit_feedback(db: AsyncSession, analysis_id: uuid.UUID, body, current_user) -> dict:
    analysis = (await db.execute(select(AIAnalysis).where(AIAnalysis.id == analysis_id))).scalar_one_or_none()
    if not analysis:
        raise HTTPException(404, detail="Analysis not found")

    # ``AIAnalysis`` carries no project of its own; it is reached through
    # ``TestCase -> TestRun.project_id``. Without this the endpoint was a
    # cross-tenant WRITE behind nothing but an authenticated session (no role
    # gate at all): a ``rating=INCORRECT`` submission overwrites another
    # tenant's ``failure_category`` and ``root_cause_summary``, clears their
    # ``requires_human_review`` flag, and evicts their semantic-cache entry.
    # ``_invalidate_analysis_cache_for`` below already performs exactly this
    # join -- the scope was one line away the whole time.
    await _require_analysis_access(db, analysis, current_user, correcting=_is_correction(body))
    _require_correction_role(body, current_user)

    feedback = AIFeedback(
        analysis_id=analysis_id,
        test_case_id=analysis.test_case_id,
        user_id=current_user.id,
        rating=body.rating,
        corrected_category=body.corrected_category,
        corrected_root_cause=body.corrected_root_cause,
        comment=body.comment,
        source="manual",
        exported=False,
        eval_manifest_checksum=checksum_from_analysis(analysis),
    )
    db.add(feedback)

    if _is_correction(body):
        # Close the correction loop. The analysis is what every product surface
        # renders; the AIFeedback row is only the training label.
        _apply_correction(analysis, body)
        await apply_human_category(db, analysis.test_case_id, body.corrected_category)
        await _stage_correction_version(db, analysis, current_user)

    # The id is a column default, so the row has none until it is flushed. A
    # plain rating stages nothing else that flushes, and the response used to
    # carry the text "None" where the record's id belongs.
    await db.flush()
    # stage-only: router handler commits
    return {"feedback_id": str(feedback.id), "message": "Feedback recorded — thank you!"}


async def _require_analysis_access(
    db: AsyncSession, analysis, current_user, *, correcting: bool = False,
) -> None:
    """Verify the caller may act on the project that owns ``analysis``.

    An analysis with no reachable test case (the test run was purged) is
    treated as not found rather than silently allowed -- failing closed, since
    an unreachable owner cannot be checked against.

    ``correcting``: the request is a correction, which needs QA_ENGINEER in
    this project as well as on the instance. ``_require_correction_role`` read
    the instance role only, so a QA engineer who is a VIEWER in a project
    rewrote its analyses. The lower of the two roles decides, as on every
    other write; a member below QA_ENGINEER whose job role in the project
    holds ``classification.correct`` (a developer) passes, as the permission
    table says. A caller below QA_ENGINEER on the instance is left to
    ``_require_correction_role`` and its own refusal.
    """
    from app.core.deps import holds_role_for_project_write, resolve_project_scope
    from app.core.permissions import Permission
    from app.models.postgres import TestCase, UserRole

    project_id = (
        await db.execute(
            select(TestRun.project_id)
            .join(TestCase, TestCase.test_run_id == TestRun.id)
            .where(TestCase.id == analysis.test_case_id)
        )
    ).scalar_one_or_none()
    if project_id is None:
        raise HTTPException(404, detail="Analysis not found")
    await resolve_project_scope(db, current_user, str(project_id))
    if (
        correcting
        and _holds_correction_role_on_instance(current_user)
        and not await holds_role_for_project_write(
            db, current_user, project_id, UserRole.QA_ENGINEER, Permission.CLASSIFICATION_CORRECT,
        )
    ):
        raise HTTPException(403, detail=CORRECTION_PROJECT_ROLE_DETAIL)


async def _invalidate_analysis_cache_for(db: AsyncSession, test_case_id) -> None:
    """Evict a corrected test's answer from both analysis caches."""
    try:
        from app.models.postgres import TestCase, TestRun
        from app.services.agent import evict_analysis_cache
        from app.services.input_sanitizer import sanitize_failure_text
        from app.services.semantic_cache import semantic_cache_invalidate

        row = (
            await db.execute(
                select(
                    TestCase.test_name,
                    TestCase.error_message,
                    TestCase.stack_trace,
                    TestRun.project_id,
                )
                .join(TestRun, TestCase.test_run_id == TestRun.id)
                .where(TestCase.id == test_case_id)
            )
        ).first()
        if row is None:
            return
        test_name, error_message, stack_trace = sanitize_failure_text(
            row.test_name or "", row.error_message or "", row.stack_trace or "",
        )
        failure: dict[str, Any] = {
            "test_name": test_name,
            "error_message": error_message,
            "stack_trace": stack_trace,
            "project_id": str(row.project_id) if row.project_id else None,
        }
        await evict_analysis_cache(**failure)
        await semantic_cache_invalidate(**failure)
    except Exception:  # pragma: no cover — best-effort, must not block feedback
        pass


async def latest_analysis_for_fingerprint(
    db: AsyncSession, project_id: uuid.UUID, fingerprint: str,
) -> dict | None:
    """Latest AI analysis for a ``(project, test_fingerprint)`` pair (US-2.4).

    The Failure Analysis page identifies tests by fingerprint (from the
    analytics top-failing/flaky lists) but the feedback endpoints key on
    ``analysis_id`` — this bridges the two. Project-scoped via the
    ``TestCase → TestRun`` join because ``test_fingerprint`` is not salted
    per-project (two projects with a same-named test share a fingerprint).

    Read-only; returns ``None`` when the test has never been analysed.
    """
    from app.models.postgres import TestCase, TestRun

    row = (
        await db.execute(
            select(
                AIAnalysis.id,
                AIAnalysis.failure_category,
                AIAnalysis.created_at,
            )
            .join(TestCase, AIAnalysis.test_case_id == TestCase.id)
            .join(TestRun, TestCase.test_run_id == TestRun.id)
            .where(
                TestRun.project_id == project_id,
                TestCase.test_fingerprint == fingerprint,
            )
            .order_by(AIAnalysis.created_at.desc())
            .limit(1)
        )
    ).first()
    if row is None:
        return None
    category = row.failure_category
    return {
        "analysis_id": row.id,
        # Normalise enum instances to their wire value; the column is a plain
        # String(30) so raw driver rows already come back as str.
        "failure_category": getattr(category, "value", category),
        "analyzed_at": row.created_at,
    }


# ── Fix outcomes ─────────────────────────────────────────────────────────────

# Outcome vocabulary for record_fix_outcome. "fixed" = a fix informed by the
# diagnosis merged and verified green; "not_fixed" = the attempted fix did not
# resolve the failure; "reverted" = the fix was rolled back.
FIX_OUTCOMES = ("fixed", "not_fixed", "reverted")

# Outcome → FeedbackRating mapping. A merged-and-verified fix confirms the
# analysis verdict (CORRECT ⇒ the analysis category becomes a usable training
# label via label_provenance.resolve_feedback_label). A failed or reverted fix
# marks the verdict suspect (INCORRECT) — but carries NO corrected category,
# so it is honestly unusable as a classification label while still counting
# as negative-rating signal.
_FIX_OUTCOME_RATINGS = {
    "fixed": FeedbackRating.CORRECT,
    "not_fixed": FeedbackRating.INCORRECT,
    "reverted": FeedbackRating.INCORRECT,
}


def compose_fix_outcome_comment(
    outcome: str, reference: str | None = None, comment: str | None = None,
) -> str:
    """Fold outcome + reference + free text into the AIFeedback comment.

    ``ai_feedback`` has no dedicated reference column and this signal does not
    justify a migration — the structured prefix keeps the outcome and the
    PR/commit reference greppable in exports and the audit UI.
    """
    parts = [f"[fix_outcome:{outcome}]"]
    if reference:
        parts.append(f"ref={reference}")
    if comment:
        parts.append(comment)
    return " ".join(parts)


async def record_fix_outcome(
    db: AsyncSession,
    project_id: uuid.UUID,
    fingerprint: str,
    outcome: str,
    reference: str | None,
    comment: str | None,
    current_user,
) -> dict:
    """Record a fix outcome for a test fingerprint as a classifier training signal.

    After a coding agent or a person ships a fix informed by TestLookup's
    diagnosis, the merged / reverted outcome lands as an ``ai_feedback`` row with
    ``source="fix_outcome"`` — mapped by ``label_provenance`` into the
    ``human_indirect`` bucket (human-originated, but not an explicit rating),
    never ``human_direct`` and never ``llm_pseudo``.

    Stage-only: the router handler commits.
    """
    if outcome not in FIX_OUTCOMES:
        raise HTTPException(
            422, detail=f"outcome must be one of {list(FIX_OUTCOMES)}",
        )

    from app.models.postgres import TestCase, TestRun

    # Latest analysis for the (project, fingerprint) pair — same
    # project-scoped join discipline as latest_analysis_for_fingerprint
    # (fingerprints are not salted per project), plus test_case_id which the
    # feedback row needs.
    row = (
        await db.execute(
            select(
                AIAnalysis.id,
                AIAnalysis.test_case_id,
                AIAnalysis.failure_category,
                AIAnalysis.routing_metadata,
            )
            .join(TestCase, AIAnalysis.test_case_id == TestCase.id)
            .join(TestRun, TestCase.test_run_id == TestRun.id)
            .where(
                TestRun.project_id == project_id,
                TestCase.test_fingerprint == fingerprint,
            )
            .order_by(AIAnalysis.created_at.desc())
            .limit(1)
        )
    ).first()
    if row is None:
        raise HTTPException(
            404,
            detail=(
                "No AI analysis recorded for this fingerprint in this project "
                "yet — there is no diagnosis to grade. Trigger an analysis "
                "first, then record the fix outcome."
            ),
        )

    rating = _FIX_OUTCOME_RATINGS[outcome]
    feedback = AIFeedback(
        analysis_id=row.id,
        test_case_id=row.test_case_id,
        user_id=current_user.id,
        rating=rating,
        comment=compose_fix_outcome_comment(outcome, reference, comment),
        source="fix_outcome",
        exported=False,
        eval_manifest_checksum=checksum_from_analysis(row),
    )
    db.add(feedback)
    # Flush so the Python-side uuid default is applied and the returned
    # feedback_id is real (stage-only — the router handler still commits).
    await db.flush()

    category = row.failure_category
    return {
        "feedback_id": str(feedback.id),
        "analysis_id": str(row.id),
        "fingerprint": fingerprint,
        "outcome": outcome,
        "rating": rating.value,
        "analysis_category": getattr(category, "value", category),
        "label_provenance": "human_indirect",
        "message": (
            "Fix outcome recorded as a training signal "
            f"(source=fix_outcome, rating={rating.value})."
        ),
    }


async def update_feedback(db: AsyncSession, analysis_id: uuid.UUID, body, current_user) -> dict:
    feedback = (
        await db.execute(
            select(AIFeedback)
            .where(AIFeedback.analysis_id == analysis_id)
            .where(AIFeedback.user_id == current_user.id)
            .where(AIFeedback.source == "manual")
            .order_by(AIFeedback.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if not feedback:
        raise HTTPException(404, detail="No feedback found for this analysis from current user")

    feedback.rating = body.rating
    feedback.corrected_category = body.corrected_category
    feedback.corrected_root_cause = body.corrected_root_cause
    feedback.comment = body.comment
    feedback.exported = False

    # Apply the revised correction to the analysis, exactly as the submit path
    # does. This wrote ONLY the AIFeedback row before, so editing a correction
    # moved the training label and nothing else: /analyze, the run intelligence
    # snapshot, the shared report and the compliance bundle all kept the value
    # from the first submission, and the exported label disagreed with every one
    # of them.
    analysis = (
        await db.execute(select(AIAnalysis).where(AIAnalysis.id == analysis_id))
    ).scalar_one_or_none()
    if not analysis:
        raise HTTPException(404, detail="Analysis not found")

    # Required now that this path writes to the analysis. Matching the feedback
    # row on ``user_id`` proves who authored it, never that the author may still
    # touch that project -- membership can be revoked after the fact. Without
    # this the edit is the cross-tenant write the submit path was fixed for.
    await _require_analysis_access(db, analysis, current_user, correcting=_is_correction(body))
    _require_correction_role(body, current_user)

    if _is_correction(body):
        _apply_correction(analysis, body)
        await apply_human_category(db, analysis.test_case_id, body.corrected_category)
        await _stage_correction_version(db, analysis, current_user)
    # A retraction (INCORRECT -> CORRECT, or the category cleared) deliberately
    # leaves the analysis alone. Since AIH-01 the pre-correction AI answer is
    # kept as the previous ``ai_analysis_versions`` row, but restoring it on a
    # retraction is a separate feature (an owner decision), not done here.

    # stage-only: router handler commits; the cache is evicted after that.
    return {"message": "Feedback updated"}


async def get_feedback_stats(db: AsyncSession) -> dict:
    rows = await db.execute(select(AIFeedback.rating, func.count(AIFeedback.id)).group_by(AIFeedback.rating))
    counts = {str(row[0]): row[1] for row in rows.all()}
    # total + unexported in one aggregate query instead of two separate COUNTs
    # over the same table. FILTER (exported IS FALSE) matches the prior
    # ``WHERE exported.is_(False)`` exactly (NULL is excluded by both).
    totals = (
        await db.execute(
            select(
                func.count(AIFeedback.id).label("total"),
                func.count(AIFeedback.id)
                .filter(AIFeedback.exported.is_(False))
                .label("unexported"),
                # Folded into this same aggregate rather than issued as a
                # second round-trip: test_feedback_stats_single_aggregate pins
                # execute() to ONE call, and it is right to -- a status
                # endpoint should not fan out queries to answer one question.
                func.count(AIFeedback.id)
                .filter(AIFeedback.corrected_category.isnot(None))
                .label("labelled"),
            )
        )
    ).one()
    return {
        "total_feedback": totals.total,
        "unexported": totals.unexported,
        "by_rating": counts,
    }


def trigger_export() -> dict:
    from app.worker.training_tasks import export_training_data

    task = export_training_data.apply_async(queue="default")
    return {"message": "Training data export queued", "task_id": task.id}


def trigger_finetune(track: str) -> dict:
    if track not in ("classifier", "reasoning", "embedding"):
        raise HTTPException(400, detail="track must be classifier | reasoning | embedding")

    from app.worker.training_tasks import run_finetune_pipeline

    task = run_finetune_pipeline.apply_async(kwargs={"track": track}, queue="default")
    return {"message": f"Fine-tuning queued for track={track}", "task_id": task.id}


async def promote_model(db: AsyncSession, body, provider: str) -> dict:
    from app.services.model_registry import ModelRegistry

    await ModelRegistry.promote(
        track=body.track,
        model_name=body.model_name,
        metrics={
            "eval_accuracy": body.eval_accuracy,
            "baseline_accuracy": body.baseline_accuracy,
            "promoted_by": "manual",
        },
    )

    # One version of a track is live: the one it replaces ends here.
    now = datetime.now(timezone.utc)
    await db.execute(
        update(ModelVersion)
        .where(ModelVersion.track == body.track, ModelVersion.status == "active")
        .values(status="retired", retired_at=now)
    )
    version = ModelVersion(
        track=body.track,
        model_name=body.model_name,
        provider=provider,
        status="active",
        eval_accuracy=body.eval_accuracy,
        baseline_accuracy=body.baseline_accuracy,
        promoted_at=now,
    )
    db.add(version)
    # stage-only: router handler commits
    return {"message": f"Model {body.model_name} promoted for track={body.track}"}


async def get_training_status(db: AsyncSession, settings) -> dict:
    from app.services.model_registry import ModelRegistry

    registry = await ModelRegistry.get_all_status()
    # total + unexported + labelled in one aggregate query (was two COUNTs).
    # ``labelled`` was folded into get_feedback_stats' aggregate instead of
    # this one when the ML activation gate was added (F-10), so this endpoint
    # read a column it never selected and 500'd for every caller (route/API
    # sweep, reference K3s install 2026-10-10). The unit tests passed: their fake row had it.
    totals = (
        await db.execute(
            select(
                func.count(AIFeedback.id).label("total"),
                func.count(AIFeedback.id)
                .filter(AIFeedback.exported.is_(False))
                .label("unexported"),
                func.count(AIFeedback.id)
                .filter(AIFeedback.corrected_category.isnot(None))
                .label("labelled"),
            )
        )
    ).one()
    total = totals.total
    unexported = totals.unexported

    # F-10: this endpoint reported the FINE-TUNE thresholds but not the ML
    # activation gate -- the one that actually decides whether feedback changes
    # anything. `auto` resolves ML -> LLM -> rules and ML only wins once a
    # trained model exists, which needs ML_MIN_TRAINING_SAMPLES labels. Below
    # that the LLM runs and learns nothing from corrections except
    # exact-fingerprint replay, and the only mechanism that would improve the
    # LLM itself (fine-tuning) is off by default, OpenAI-only, and refused under
    # AI_OFFLINE_MODE.
    #
    # None of that was visible anywhere. Measured on a live deployment: 4,849
    # analyses and ZERO feedback rows -- the loop had never been started, and
    # nothing said so. Reporting the gate here makes the cold start legible
    # instead of leaving someone to infer it from an unchanging model registry.
    labelled = totals.labelled
    try:
        from app.services.ml.classifier import MLClassifier

        model_available = bool(MLClassifier.is_available())
    except Exception:  # pragma: no cover - readiness must not raise
        model_available = False

    min_required = int(getattr(settings, "ML_MIN_TRAINING_SAMPLES", 0) or 0)
    if model_available:
        blocked_reason = None
    elif labelled < min_required:
        blocked_reason = (
            f"{labelled} of {min_required} labelled corrections collected; "
            "until a model is trained, corrections only replay on an exact "
            "test-fingerprint match"
        )
    else:
        blocked_reason = (
            f"{labelled} labelled corrections meet the {min_required} threshold "
            "but no trained model is present yet"
        )

    # AIC-01: the EFFECTIVE fine-tuning switch (Settings > AI over env, the
    # value the training tasks obey) and where it came from; it used to report
    # the env flag only, so ticking the box changed nothing here. Read through
    # the request session (a cache miss never opens a second one).
    from app.services.ai_config_resolver import SOURCE_ENV_DEFAULT, get_effective_ai_config

    ai_cfg = await get_effective_ai_config(db=db)
    finetune_enabled = ai_cfg.get("finetune_enabled")
    if not isinstance(finetune_enabled, bool):
        finetune_enabled = bool(settings.FINETUNE_ENABLED)
    finetune_source = str(ai_cfg.get("finetune_enabled_source") or SOURCE_ENV_DEFAULT)

    return {
        "finetune_enabled": finetune_enabled,
        "finetune_enabled_source": finetune_source,
        "feedback": {"total": total, "unexported": unexported},
        "ml_activation": {
            "labelled_corrections": labelled,
            "min_required": min_required,
            "model_available": model_available,
            # What `auto` would pick right now, so the answer to "is feedback
            # doing anything?" is one field rather than an inference.
            "auto_resolves_to": "ml" if model_available else "llm_or_rules",
            "blocked_reason": blocked_reason,
        },
        "thresholds": {
            "classifier": settings.FINETUNE_CLASSIFIER_MIN_EXAMPLES,
            "reasoning": settings.FINETUNE_REASONING_MIN_EXAMPLES,
            "embedding": settings.FINETUNE_EMBED_MIN_PAIRS,
            "incremental_retrigger": settings.FINETUNE_INCREMENTAL_TRIGGER,
        },
        "active_models": registry,
    }


async def jira_resolution_webhook(db: AsyncSession, payload: dict) -> dict:
    # ``or {}`` / ``or ""``: Jira sends explicit nulls (QA-B45-2 note).
    issue = payload.get("issue") or {}
    fields = issue.get("fields") or {} if isinstance(issue, dict) else {}
    issue_key = (issue.get("key") if isinstance(issue, dict) else "") or ""
    status = str(((fields.get("status") or {}).get("name")) or "").lower()
    resolution = str(((fields.get("resolution") or {}).get("name")) or "").lower()

    is_resolved = status in ("done", "resolved", "closed", "fixed")
    is_invalid = resolution in ("won't fix", "duplicate", "invalid", "not a bug", "cannot reproduce")

    if not is_resolved and not is_invalid:
        return {"message": "no action — not a resolution event"}

    # EVERY defect linked to the issue (W06 §0.15): two defects may share one
    # Jira key (a key linked by hand, a dedup on approve), and keys are global
    # to the one configured Jira, so the fix closes all of them. The single-row
    # read raised MultipleResultsFound -- a 500 -- the first time a key was shared.
    defects = list(
        (
            await db.execute(
                select(Defect)
                .where(Defect.jira_ticket_id == issue_key)
                .order_by(Defect.created_at.asc(), Defect.id.asc())
            )
        ).scalars().all()
    ) if issue_key else []
    if not defects:
        return {"message": f"no defect found for {issue_key}"}

    # ``apply_status`` stamps ``resolved_at`` on every close, INVALID included
    # (it used to stay NULL, so the trend could not place the close).
    target = INVALID if is_invalid else RESOLVED
    now = datetime.now(timezone.utc)
    for row in defects:
        row.jira_status = status
        apply_status(row, target, now=now)

    # The feedback row: for the first linked defect whose test has an analysis (as before).
    defect = defects[0]
    analysis = None
    for row in defects:
        if row.test_case_id is None:
            continue
        analysis = (await db.execute(select(AIAnalysis).where(AIAnalysis.test_case_id == row.test_case_id))).scalar_one_or_none()
        if analysis:
            defect = row
            break
    rating = None
    if analysis:
        rating = FeedbackRating.INCORRECT if is_invalid else FeedbackRating.CORRECT
        source = "jira_invalid" if is_invalid else "jira_resolved"
        # Jira tells of every later edit of a closed ticket too. That is the
        # same answer again, not one more label for the training.
        last_answer = await db.scalar(
            select(AIFeedback.source)
            .where(AIFeedback.analysis_id == analysis.id, AIFeedback.source.in_(("jira_invalid", "jira_resolved")))
            .order_by(AIFeedback.created_at.desc())
            .limit(1)
        )
        if last_answer != source:
            db.add(
                AIFeedback(
                    analysis_id=analysis.id,
                    test_case_id=defect.test_case_id,
                    user_id=None,
                    rating=rating,
                    source=source,
                    exported=False,
                    eval_manifest_checksum=checksum_from_analysis(analysis),
                )
            )

    # stage-only: router handler commits
    return {
        "message": f"Feedback recorded: {issue_key} → {rating if analysis else 'no analysis found'}",
        "defect_id": str(defects[0].id),
        "defect_ids": [str(row.id) for row in defects],
    }

# ── Immutable DecisionReport feedback (Phase 5 FR-D4) ────────────────────────

_UTILITY_RATINGS = {"useful", "partially_useful", "not_useful"}
_CORRECTION_TYPES = {"category", "cause", "flaky", "release"}
_EVIDENCE_REF_FIELDS = ("id", "evidence_id", "type", "source", "kind", "checksum_sha256", "definition_version")


def _claim_map(report: dict) -> dict[str, dict]:
    intelligence = report.get("decision_intelligence") or {}
    claims = intelligence.get("claims") or []
    return {
        str(claim.get("claim_id")): claim
        for claim in claims
        if isinstance(claim, dict) and claim.get("claim_id")
    }


def _approved_claim_evidence(claim: dict, evidence_ids: list[str]) -> list[dict]:
    """Return only evidence projections already signed into the claim.

    The client submits IDs, never arbitrary evidence payloads. This prevents a
    reviewer from laundering a foreign URI/excerpt into the feedback ledger.
    """
    available: dict[str, dict] = {}
    for bucket in (claim.get("evidence") or [], claim.get("counter_evidence") or []):
        for ref in bucket:
            if not isinstance(ref, dict):
                continue
            ref_id = ref.get("id") or ref.get("evidence_id")
            if ref_id:
                available[str(ref_id)] = ref
    approved: list[dict] = []
    for requested in evidence_ids:
        ref = available.get(str(requested))
        if ref is None:
            raise HTTPException(422, detail=f"Evidence reference is not bound to claim: {requested}")
        projection = {
            key: ref[key]
            for key in _EVIDENCE_REF_FIELDS
            if key in ref and isinstance(ref[key], (str, int, float, bool))
        }
        projection["id"] = str(ref.get("id") or ref.get("evidence_id"))
        approved.append(projection)
    return approved


async def submit_decision_report_feedback(
    db: AsyncSession,
    mongo_db,
    *,
    run_id: uuid.UUID,
    report_id: str,
    body,
    current_user,
) -> dict:
    """Record utility/correction feedback against an exact published report.

    The SQL row is an immutable audit signal. The report itself is resolved from
    Mongo by project, run, report ID, version and published status; caller
    supplied hashes, claim text, and evidence payloads are never trusted.
    """
    run_row = (
        await db.execute(select(TestRun.project_id).where(TestRun.id == run_id))
    ).scalar_one_or_none()
    if run_row is None:
        raise HTTPException(404, detail="Test run not found")
    project_id = str(run_row)
    report = await mongo_db[Collections.DECISION_REPORTS].find_one(
        {
            "project_id": project_id,
            "test_run_id": str(run_id),
            "report_id": report_id,
            "report_version": int(body.report_version),
            "status": "published",
        },
        {"_id": 0},
    )
    if report is None:
        raise HTTPException(404, detail="Published DecisionReport version not found")
    report_hash = str(
        report.get("evidence_bundle_sha256")
        or (report.get("decision_intelligence") or {}).get("evidence_bundle_sha256")
        or ""
    )
    if len(report_hash) != 64:
        raise HTTPException(409, detail="Published report has no valid evidence fingerprint")

    idempotency_key = str(body.idempotency_key or uuid.uuid4())
    existing = (
        await db.execute(
            select(DecisionReportFeedback).where(
                DecisionReportFeedback.user_id == current_user.id,
                DecisionReportFeedback.idempotency_key == idempotency_key,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        if (
            str(existing.test_run_id) != str(run_id)
            or existing.report_id != report_id
            or int(existing.report_version) != int(body.report_version)
        ):
            raise HTTPException(409, detail="Idempotency key is bound to another report")
        return {
            "feedback_id": str(existing.id),
            "status": "already_recorded",
            "report_id": report_id,
            "report_version": int(body.report_version),
        }

    feedback_kind = str(body.feedback_kind)
    utility_rating = getattr(body, "utility_rating", None)
    claim_id = getattr(body, "claim_id", None)
    correction_type = getattr(body, "correction_type", None)
    corrected_value = getattr(body, "corrected_value", None)
    reason = getattr(body, "reason", None)
    evidence_ids = [str(item) for item in (getattr(body, "evidence_ids", None) or [])]
    claim_kind = None
    evidence_refs: list[dict] = []
    if feedback_kind == "utility":
        if utility_rating not in _UTILITY_RATINGS:
            raise HTTPException(422, detail="utility_rating is required for utility feedback")
        if claim_id or correction_type or corrected_value is not None or evidence_ids:
            raise HTTPException(422, detail="utility feedback cannot include claim correction fields")
    elif feedback_kind == "claim_correction":
        if not claim_id or correction_type not in _CORRECTION_TYPES:
            raise HTTPException(422, detail="claim_id and a valid correction_type are required")
        if not isinstance(reason, str) or not reason.strip():
            raise HTTPException(422, detail="A correction reason is required")
        if not evidence_ids or len(evidence_ids) > 5:
            raise HTTPException(422, detail="A correction must cite 1 to 5 claim evidence IDs")
        if not isinstance(corrected_value, (str, bool)) or (isinstance(corrected_value, str) and not corrected_value.strip()):
            raise HTTPException(422, detail="A corrected value is required")
        claim = _claim_map(report).get(str(claim_id))
        if claim is None:
            raise HTTPException(422, detail="Claim is not present in the selected report")
        claim_kind = str(claim.get("kind")) if claim.get("kind") else None
        evidence_refs = _approved_claim_evidence(claim, evidence_ids)
        reason = sanitize_for_persistence(reason)[:4000]
    else:
        raise HTTPException(422, detail="feedback_kind must be utility or claim_correction")

    feedback = DecisionReportFeedback(
        project_id=run_row,
        test_run_id=run_id,
        report_id=report_id,
        report_version=int(body.report_version),
        report_evidence_sha256=report_hash,
        user_id=current_user.id,
        feedback_kind=feedback_kind,
        utility_rating=utility_rating,
        claim_id=str(claim_id) if claim_id else None,
        claim_kind=claim_kind,
        correction_type=correction_type,
        corrected_value={"value": corrected_value} if corrected_value is not None else None,
        reason=reason,
        evidence_refs=evidence_refs,
        idempotency_key=idempotency_key,
    )
    db.add(feedback)
    await db.flush()
    return {
        "feedback_id": str(feedback.id),
        "status": "recorded",
        "report_id": report_id,
        "report_version": int(body.report_version),
        "feedback_kind": feedback_kind,
    }
