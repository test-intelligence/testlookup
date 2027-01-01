from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ai_request_limit import refuse_past_the_generation_limit
from app.core.deps import (
    get_current_active_user,
    holds_role_for_project_write,
    require_role,
    resolve_project_scope,
)
from app.core.deps import AI_GENERATE, uses_ai
from app.core.refusal_wording import role_label
from app.db.postgres import get_db
from app.models.postgres import TestStrategy, User, UserRole
from app.models.schemas import (
    AIGenerateStrategyRequest,
    AITaskEnqueueResponse,
    TestStrategyResponse,
    TestStrategyRestoreRequest,
    TestStrategyRestoreResponse,
    TestStrategyUpdate,
    TestStrategyVersionResponse,
)
from app.routers.test_management_shared import row
from app.routers.test_management_signatures import signed_by
from app.services import test_signature_vocab as signature_vocab
from app.services import test_strategy_history_vocab as strategy_history_vocab
from app.services.test_management_ai_service import (
    enqueue_ai_strategy_generation,
    generate_ai_strategy,
    get_strategy_or_404,
    list_strategies as list_strategy_models,
    update_strategy as update_strategy_model,
)
from app.services.test_strategy_history_service import (
    restore_strategy_version,
    strategies_read,
    strategy_history,
)

router = APIRouter()

# Role floors (instance role, taken as a route PARAMETER so the decorator lines
# and their activity-coverage baseline keys are unchanged). These routes checked
# project membership only: a VIEWER rewrote a strategy, set it to "approved"
# and started AI generation charged to the project. Editing: TESTER, like a
# test-case write. Changing the status is a sign-off: QA_LEAD. The two AI
# routes spend model budget: QA_ENGINEER. Reads stay open to every member.

STRATEGY_STATUS_CHANGE_REFUSED = (
    f"Changing a strategy's status needs the {role_label(UserRole.QA_LEAD)} role or higher in this project. "
    "Ask a QA lead to change the status, or save your other edits without it."
)


async def _strategy_response(db: AsyncSession, strategy: TestStrategy) -> TestStrategyResponse:
    """The strategy with its approver's name and whether its text changed since the approval (TM-3 V2)."""
    facts = await strategies_read(db, [strategy])
    response: TestStrategyResponse = row(strategy, TestStrategyResponse)
    return response.model_copy(update=facts.get(strategy.id, {}))


@router.get("/strategies", response_model=list[TestStrategyResponse])
async def list_strategies(
    project_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    # F-042: this check ran ONLY in the ``not project_id`` branch, so naming a
    # project skipped it entirely — the guard fired only where there was
    # nothing to guard. Third recurrence of the class (F-033 digests, F-040
    # chat). ``resolve_project_scope`` 403s a non-admin naming a project they
    # do not belong to. A non-admin who names no project (All Projects) reads
    # the strategies of the projects they belong to (S-D-4: this used to
    # answer an empty list for every non-admin).
    from app.core.deps import resolve_project_scope  # noqa: PLC0415

    scoped_project_id, allowed = await resolve_project_scope(
        db, current_user, str(project_id) if project_id else None
    )
    strategies = await list_strategy_models(db, scoped_project_id, allowed_project_ids=allowed)
    facts = await strategies_read(db, strategies)
    return [
        row(strategy, TestStrategyResponse).model_copy(update=facts.get(strategy.id, {}))
        for strategy in strategies
    ]


@router.post("/strategies/ai-generate", response_model=TestStrategyResponse)
@uses_ai(AI_GENERATE)
async def ai_generate_strategy(
    payload: AIGenerateStrategyRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
):
    # Tenant guard — caller must be a member of the target project before we
    # persist an AI-generated strategy into it (matches /plans/ai-create).
    await resolve_project_scope(db, current_user, str(payload.project_id))
    await refuse_past_the_generation_limit(current_user)
    strategy = await generate_ai_strategy(db, payload, current_user)
    await db.commit()
    await db.refresh(strategy)
    return await _strategy_response(db, strategy)


@router.post("/strategies/ai-generate/async", response_model=AITaskEnqueueResponse)
@uses_ai(AI_GENERATE)
async def ai_generate_strategy_async(
    payload: AIGenerateStrategyRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.QA_ENGINEER)),
):
    # Verify access before queueing — the worker runs without request context.
    await resolve_project_scope(db, current_user, str(payload.project_id))
    await refuse_past_the_generation_limit(current_user)
    return await enqueue_ai_strategy_generation(payload, current_user)


@router.get("/strategies/{strategy_id}", response_model=TestStrategyResponse)
async def get_strategy(
    strategy_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    # ``get_strategy_or_404`` is a bare ``db.get`` by primary key. Every other
    # route in this file resolves project scope; these two did not, so GET read
    # and PUT overwrote another tenant's strategy -- and ``update_strategy``
    # passes ``project_id`` to ``audit_event``, so the audit row landed in the
    # victim's project naming the attacker as actor.
    strategy = await get_strategy_or_404(db, strategy_id)
    await resolve_project_scope(db, current_user, str(strategy.project_id))
    return await _strategy_response(db, strategy)


@router.get("/strategies/{strategy_id}/history", response_model=list[TestStrategyVersionResponse])
async def get_strategy_history(
    strategy_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    limit: int = Query(strategy_history_vocab.HISTORY_LIMIT, ge=1, le=strategy_history_vocab.HISTORY_LIMIT),
):
    """The strategy's newest versions, newest first (``limit``, at most 100): each whole document, who saved it
    and what it changed. A version whose ``change_type`` is ``approved`` is an approval."""
    strategy = await get_strategy_or_404(db, strategy_id)
    await resolve_project_scope(db, current_user, str(strategy.project_id))
    return await strategy_history(db, strategy, limit=limit)


@router.post("/strategies/{strategy_id}/restore", response_model=TestStrategyRestoreResponse)
async def restore_strategy(
    strategy_id: uuid.UUID,
    payload: TestStrategyRestoreRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
):
    """Bring the strategy's text back to an older version, saved as a new version (TM-3 V2).

    The status, the label and the approval record stay as they are.
    """
    existing = await get_strategy_or_404(db, strategy_id)
    await resolve_project_scope(db, current_user, str(existing.project_id))
    strategy, restored = await restore_strategy_version(
        db, strategy_id, payload.version, payload.expected_version, payload.change_summary, current_user,
    )
    await db.commit()
    await db.refresh(strategy)
    return TestStrategyRestoreResponse(
        strategy=await _strategy_response(db, strategy), from_version=payload.version, restored=restored,
    )


@router.put("/strategies/{strategy_id}", response_model=TestStrategyResponse)
async def update_strategy(
    strategy_id: uuid.UUID,
    payload: TestStrategyUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.TESTER)),
    request: Request = None,  # type: ignore[assignment]  # FastAPI supplies it; a direct call has none
):
    """Edit the strategy. In a project that requires electronic signatures, setting the status to ``approved``
    without a ``signature`` answers 403 with the code ``signature_required``."""
    existing = await get_strategy_or_404(db, strategy_id)
    await resolve_project_scope(db, current_user, str(existing.project_id))
    # A status the caller merely sends back unchanged is not a status change, so
    # a client that saves the whole strategy keeps working for a TESTER. The
    # whole request is refused, not just the status: no partial save.
    changes_status = "status" in payload.model_fields_set and payload.status != existing.status
    if changes_status and not await holds_role_for_project_write(
        db, current_user, existing.project_id, UserRole.QA_LEAD
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=STRATEGY_STATUS_CHANGE_REFUSED,
        )
    approves = changes_status and payload.status == strategy_history_vocab.STATUS_APPROVED
    status_checked = existing.status
    signing = await signed_by(
        db, request, current_user, payload.signature, signature_vocab.APPROVE if approves else "edit",
    )
    strategy = await update_strategy_model(
        db, strategy_id, payload, current_user, status_checked=status_checked, signing=signing,
    )
    await db.commit()
    await db.refresh(strategy)
    return await _strategy_response(db, strategy)
