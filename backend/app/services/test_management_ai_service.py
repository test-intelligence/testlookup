from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.redis_client import get_redis
from app.models.postgres import ManagedTestCase, TestCaseReview, TestStrategy, User
from app.models.schemas import AICoverageAnalysisRequest, AIGenerateStrategyRequest, AIGenerateTestCasesRequest
from app.routers.test_management_shared import logger
from app.services import test_signature_service as signatures
from app.services import test_signature_vocab as signature_vocab
from app.services import test_strategy_history_vocab as strategy_vocab
from app.services.partial_updates import refuse_empty_values
from app.services.shared_step_vocab import without_links
from app.services.test_management_audit_service import audit_event
from app.services.test_management_service import get_test_case_or_404
from app.services.test_strategy_history_service import (
    lock_strategy_for_change,
    record_strategy_version,
    refuse_stale as refuse_stale_strategy,
)

# ── Who may read an AI task's status ──────────────────────────────────────
#
# The status route (GET /test-management/cases/ai-task/{task_id}) reads the
# Celery result backend, which holds every task's result under its id. So each
# AI enqueue (cases, plans, strategies) records who queued the task and for
# which project, and the route answers only for ids that have such a record.

#: As long as a stored result lives (``result_expires`` in worker/celery_app.py).
AI_TASK_OWNER_TTL_SECONDS = 3600

AI_TASK_NOT_FOUND_DETAIL = (
    "AI task not found. A task's status can be read for one hour after it was "
    "queued, by the user who queued it or by a member of its project."
)


def ai_task_owner_key(task_id: str) -> str:
    return f"ai-task-owner:{task_id}"


async def record_ai_task_owner(
    task_id: str,
    *,
    user_id: uuid.UUID | str,
    project_id: uuid.UUID | str,
) -> None:
    """Record who queued an AI task and for which project.

    Call it right after ``<task>.delay(...)`` in every enqueue whose task id
    is polled through the status route; without the record the route answers
    404 for that id.
    """
    await get_redis().set(
        ai_task_owner_key(task_id),
        json.dumps({"user_id": str(user_id), "project_id": str(project_id)}),
        ex=AI_TASK_OWNER_TTL_SECONDS,
    )


async def _read_ai_task_owner(task_id: str) -> Optional[tuple[str, str]]:
    """``(user_id, project_id)`` for a recorded task, else None.

    None also when Redis cannot be read or the record is not what
    ``record_ai_task_owner`` writes: with no proof of ownership the caller is
    refused.
    """
    try:
        raw = await get_redis().get(ai_task_owner_key(task_id))
    except Exception as exc:
        logger.warning("ai_task_owner_read_failed", task_id=task_id, error=str(exc))
        return None
    if raw is None:
        return None
    try:
        record = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    user_id, project_id = record.get("user_id"), record.get("project_id")
    if not isinstance(user_id, str) or not isinstance(project_id, str) or not user_id or not project_id:
        return None
    return user_id, project_id


def _refuse_failed_answer(result: dict, no_answer: str) -> None:
    """502 when the model failed: its ``{"error": ...}`` is not a result to save or to call empty.

    The same answer as ``POST /plans/ai-create``; the page gets the fixed sentence, the log the error.
    """
    if result.get("error"):
        logger.warning("ai_answer_failed", error=str(result["error"]))
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=no_answer)


async def generate_ai_cases(
    db: AsyncSession,
    payload: AIGenerateTestCasesRequest,
    current_user: User,
) -> dict:
    from app.services import case_generation as cases
    from app.services.test_case_ai_agent import ai_generate_test_cases

    confirmed = cases.safe_confirmation(
        getattr(payload, "confirmed", None), payload.requirements
    )
    try:
        options = {"confirmed": confirmed} if confirmed else {}
        raw = await ai_generate_test_cases(
            payload.requirements, project_id=payload.project_id, **options
        )
        result = cases.parsed(raw)
        drafts = cases.prepare(result, payload.project_id, confirmed)
        saved = (
            await cases.save(
                db,
                payload.project_id,
                current_user,
                payload.requirements,
                drafts,
                confirmed,
            )
            if payload.persist
            else {}
        )
    except cases.AICasesNotBuilt as exc:
        raise HTTPException(422 if str(exc) == cases.LONG else 503, str(exc)) from None
    return {
        "test_cases": drafts,
        "coverage_summary": result.get("coverage_summary"),
        "gaps_noted": result.get("gaps_noted", []),
        "created_ids": saved.get("created_ids", []),
    }


async def enqueue_case_requirements(payload, current_user: User) -> dict:
    from app.worker.tasks import extract_case_requirements_task

    try:
        task = extract_case_requirements_task.delay(
            payload.requirements, str(payload.project_id)
        )
        await record_ai_task_owner(
            task.id, user_id=current_user.id, project_id=payload.project_id
        )
        return {"task_id": task.id, "status": "queued"}
    except Exception:
        raise HTTPException(503, "AI task queue unavailable.") from None


async def enqueue_ai_case_generation(
    payload: AIGenerateTestCasesRequest, current_user: User
) -> dict:
    try:
        from app.worker.tasks import generate_ai_test_cases_task

        confirmed = getattr(payload, "confirmed", None)
        task = generate_ai_test_cases_task.delay(
            payload.requirements,
            str(payload.project_id),
            str(current_user.id),
            confirmed=confirmed.model_dump() if confirmed else None,
        )
        await record_ai_task_owner(
            task.id, user_id=current_user.id, project_id=payload.project_id
        )
        return {"task_id": task.id, "status": "queued"}
    except Exception as exc:
        # Keyword fields: this is a structlog logger, and once logging is
        # configured it rejects %-style positional arguments with a TypeError.
        logger.error(
            "ai_task_enqueue_failed",
            task="generate_ai_test_cases_task",
            error=type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI task queue unavailable. Check that the Celery worker and Redis are running.",
        )


def get_ai_task_status(task_id: str) -> dict:
    """Map a Celery result to the status response, for ANY task id.

    Not scoped to a caller: a route answers through
    ``get_ai_task_status_for_caller``.
    """
    from celery.result import AsyncResult
    from app.worker.celery_app import celery_app as _celery_app

    result = AsyncResult(task_id, app=_celery_app)
    if result.state == "SUCCESS":
        return {"task_id": task_id, "status": "success", "result": result.result}
    if result.state in ("FAILURE", "REVOKED"):
        # D-58 review: the page shows ``error``. Only a task's own plain
        # sentence (``AIPlanNotBuilt``) is passed on; any other exception's
        # text can carry a host, a URL or a driver message, so it is logged
        # here and the answer carries no text (the page says it generically).
        # Matched by name: the result backend may rebuild the class.
        from app.services.case_generation import SAFE_ERRORS

        if (
            type(result.info).__name__ == "AICasesNotBuilt"
            and str(result.info) in SAFE_ERRORS
        ):
            return {"task_id": task_id, "status": "failure", "error": str(result.info)}
        if type(result.info).__name__ == "AIPlanNotBuilt":
            return {"task_id": task_id, "status": "failure", "error": str(result.info)}
        logger.warning("ai_task_failed", task_id=task_id, error=str(result.info))
        return {"task_id": task_id, "status": "failure", "error": None}
    return {"task_id": task_id, "status": "pending"}


async def get_ai_task_status_for_caller(
    db: AsyncSession,
    task_id: str,
    current_user: User,
) -> dict:
    """The status of an AI task the caller may see; 404 for every other id.

    The caller may see a task when it has an owner record and either they
    queued it or they have access to the project it was queued for. An API key
    bound to a project stands for that project, not for the person who made it,
    so it always needs the second. The same
    404 covers "no such task", "not an AI task" and "not yours", and the
    result backend is read only after the check passes.
    """
    owner = await _read_ai_task_owner(task_id)
    if owner is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=AI_TASK_NOT_FOUND_DETAIL)
    owner_user_id, owner_project_id = owner
    from app.core.deps import _api_key_bound_project, resolve_project_scope

    if owner_user_id != str(current_user.id) or _api_key_bound_project(current_user) is not None:
        try:
            await resolve_project_scope(db, current_user, owner_project_id)
        except HTTPException:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=AI_TASK_NOT_FOUND_DETAIL,
            ) from None
    return get_ai_task_status(task_id)


async def review_test_case_with_ai(
    db: AsyncSession,
    case_id: uuid.UUID,
    current_user: User,
) -> dict:
    from app.core.deps import resolve_project_scope

    test_case = await get_test_case_or_404(db, case_id)
    # Tenant guard — get_test_case_or_404 is a bare by-id fetch; verify the
    # caller can access the case's project before reading it into the LLM
    # prompt and writing back an AI quality score (class-i IDOR otherwise).
    # Done before importing the LLM tool so a denied request never touches it.
    await resolve_project_scope(db, current_user, str(test_case.project_id))

    from app.services.test_case_ai_agent import ai_review_test_case

    tc_dict = {
        "title": test_case.title,
        "objective": test_case.objective,
        "preconditions": test_case.preconditions,
        "steps": without_links(test_case.steps),
        "expected_result": test_case.expected_result,
        "test_data": test_case.test_data,
        "test_type": test_case.test_type,
    }
    result = await ai_review_test_case(tc_dict, project_id=test_case.project_id)
    if result.get("error"):
        # The model failed: the case keeps its last score and notes, no review
        # took place, and the caller reads the reason in ``error``.
        logger.warning("ai_review_failed", test_case_id=str(case_id), error=str(result["error"]))
        return result

    test_case.ai_quality_score = result.get("quality_score")
    test_case.ai_review_notes = result

    # AI feedback is evidence, never human review ownership.  A distinct
    # terminal record prevents the AI path from claiming/reusing a pending
    # review or leaving a phantom ``in_progress`` claimant.
    review = TestCaseReview(
        test_case_id=case_id,
        requested_by_id=current_user.id,
        reviewer_id=None,
        status="ai_completed",
        ai_review_completed=True,
    )
    db.add(review)
    review.ai_quality_score = result.get("quality_score")
    review.ai_review_notes = result
    review.ai_reviewed_at = datetime.now(timezone.utc)

    await audit_event(
        db,
        "test_case",
        test_case.id,
        test_case.project_id,
        "ai_reviewed",
        current_user,
        new_values={"ai_quality_score": result.get("quality_score")},
    )
    # stage-only: router handler commits
    return result


async def analyze_case_coverage(db: AsyncSession, payload: AICoverageAnalysisRequest) -> dict:
    from app.services.test_case_ai_agent import ai_analyze_coverage

    result = await db.execute(
        select(ManagedTestCase).where(
            ManagedTestCase.project_id == payload.project_id,
            ManagedTestCase.status.in_(["approved", "active", "draft"]),
        ).limit(200)
    )
    existing = [{"title": test_case.title, "objective": test_case.objective or ""} for test_case in result.scalars().all()]
    return await ai_analyze_coverage(payload.requirements, existing, project_id=payload.project_id)


async def list_strategies(
    db: AsyncSession,
    project_id: Optional[uuid.UUID],
    allowed_project_ids: Optional[set[uuid.UUID]] = None,
) -> list[TestStrategy]:
    query = select(TestStrategy).order_by(TestStrategy.created_at.desc())
    if project_id:
        query = query.where(TestStrategy.project_id == project_id)
    elif allowed_project_ids is not None:
        # All Projects for a non-admin: the projects they belong to (S-D-4).
        query = query.where(TestStrategy.project_id.in_(allowed_project_ids))
    result = await db.execute(query)
    return list(result.scalars().all())


async def generate_ai_strategy(
    db: AsyncSession,
    payload: AIGenerateStrategyRequest,
    current_user: User,
) -> TestStrategy:
    from app.services.test_case_ai_agent import ai_generate_strategy
    from app.worker.tasks import AI_STRATEGY_NO_ANSWER

    result = await ai_generate_strategy(payload.project_context, project_id=payload.project_id)
    _refuse_failed_answer(result, AI_STRATEGY_NO_ANSWER)
    strategy = TestStrategy(
        project_id=payload.project_id,
        name=payload.strategy_name or f"Test Strategy - {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
        version_label="v1.0",
        status="draft",
        objective=result.get("objective"),
        scope=result.get("scope"),
        out_of_scope=result.get("out_of_scope"),
        test_approach=result.get("test_approach"),
        risk_assessment=result.get("risk_assessment"),
        test_types=result.get("test_types"),
        entry_criteria=result.get("entry_criteria"),
        exit_criteria=result.get("exit_criteria"),
        environments=result.get("environments"),
        automation_approach=result.get("automation_approach"),
        defect_management=result.get("defect_management"),
        ai_generated=True,
        generation_context=payload.project_context,
        ai_model_used=settings.LLM_MODEL,
        created_by_id=current_user.id,
    )
    db.add(strategy)
    await db.flush()  # materialize strategy.id for the audit row
    await audit_event(db, "test_strategy", strategy.id, payload.project_id, "ai_generated", current_user, details="AI-generated test strategy")
    # TM-3 V2: the strategy's first version, written with the strategy.
    await record_strategy_version(db, strategy, current_user, strategy_vocab.CREATED, source="ai")
    # stage-only: router handler commits + refreshes
    return strategy


async def enqueue_ai_strategy_generation(payload: AIGenerateStrategyRequest, current_user: User) -> dict:
    try:
        from app.worker.tasks import generate_ai_strategy_task

        task = generate_ai_strategy_task.delay(
            str(payload.project_id),
            str(current_user.id),
            payload.project_context,
            payload.strategy_name,
        )
        await record_ai_task_owner(task.id, user_id=current_user.id, project_id=payload.project_id)
        return {"task_id": task.id, "status": "queued"}
    except Exception as exc:
        logger.error("ai_task_enqueue_failed", task="generate_ai_strategy_task", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI task queue unavailable. Check that the Celery worker and Redis are running.",
        )


async def get_strategy_or_404(db: AsyncSession, strategy_id: uuid.UUID) -> TestStrategy:
    strategy = await db.get(TestStrategy, strategy_id)
    if not strategy:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return strategy


async def update_strategy(
    db: AsyncSession,
    strategy_id: uuid.UUID,
    payload,
    current_user: User,
    *,
    status_checked: Optional[str] = None,
    signing: Optional[signatures.Signing] = None,
) -> TestStrategy:
    """Edit a strategy as one version (TM-3 V2).

    ``status_checked`` is the status the caller compared the request with when
    it decided who may send it. The row is read again here under a lock: when
    the status has moved since, a "status sent back unchanged" would change
    it after all, so the edit is refused as stale.
    """
    strategy = await lock_strategy_for_change(db, strategy_id)
    changes = payload.model_dump(exclude_unset=True, exclude={"signature"})
    refuse_stale_strategy(strategy, changes.pop("expected_version", None))
    change_summary = changes.pop("change_summary", None)
    refuse_empty_values(TestStrategy, changes)
    if "status" in changes and status_checked is not None and strategy.status != status_checked:
        raise HTTPException(status_code=409, detail={
            "current_version": strategy.version, "message": strategy_vocab.STALE_STRATEGY,
        })
    old_values = {field: getattr(strategy, field) for field in changes}
    changed = {field for field, value in changes.items() if value != old_values[field]}
    if "status" in changed and changes["status"] == strategy_vocab.STATUS_APPROVED:
        await signatures.require_signature(db, strategy.project_id, signing, current_user)
    for field, value in changes.items():
        setattr(strategy, field, value)
    if "status" in changed and strategy.status == strategy_vocab.STATUS_APPROVED:
        change_type = strategy_vocab.APPROVED
    elif changed == {"status"}:
        change_type = strategy_vocab.STATUS_CHANGED
    else:
        change_type = strategy_vocab.UPDATED
    await record_strategy_version(db, strategy, current_user, change_type, summary=change_summary)
    approved = change_type == strategy_vocab.APPROVED
    await audit_event(
        db, "test_strategy", strategy.id, strategy.project_id, "approve" if approved else "updated", current_user,
        old_values=old_values,
        new_values={**changes, "approved_version": strategy.approved_version} if approved else changes,
        transition_from=old_values["status"] if approved else None,
        transition_to=strategy.status if approved else None,
    )
    if approved:
        await signatures.sign(
            db, signing, current_user, project_id=strategy.project_id, entity_type=signature_vocab.STRATEGY,
            entity_id=strategy.id, label=strategy.name, action=signature_vocab.APPROVE, version=strategy.version,
        )
    # stage-only: router handler commits + refreshes
    return strategy
