"""Electronic signatures on test management decisions (TM-4 A5).

Reading: the signatures on a test case, a strategy, a baseline or a test plan
run, open to every member of the project. Signing has no route of its own: a
signature is sent with the approval, the rejection, the new baseline or the
close it is on, and :func:`signed_by` checks the person first.
"""
from __future__ import annotations

import uuid
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_active_user, resolve_project_scope
from app.db.postgres import get_db
from app.models.postgres import ManagedTestCase, TestBaseline, TestPlanRun, User
from app.models.schemas import SignatureInput, TestPlanRunSignOffResponse, TestSignatureResponse
from app.routers.test_management_shared import require_baseline_access, require_case_access, require_plan_run_access
from app.services import test_plan_run_service as runs
from app.services import test_signature_service as signatures
from app.services import test_signature_vocab as vocab
from app.services.test_management_ai_service import get_strategy_or_404

router = APIRouter()

Limit = Annotated[int, Query(ge=1, le=vocab.LIST_MAX)]


async def signed_by(
    db: AsyncSession, request: Optional[Request], user: User, sent: Optional[SignatureInput], action: str,
) -> Optional[signatures.Signing]:
    """Check the person behind a signature, before the change it is on is made. None when none was sent.

    Committed here, also when it refuses: a wrong attempt stays counted, a
    code that was accepted cannot be used again, and the account's row is not
    held while the change is made. The change itself follows in a transaction
    of its own and is saved together with its signature.
    """
    if sent is None:
        return None
    if action not in vocab.ACTIONS:
        raise HTTPException(status_code=422, detail=vocab.NOT_SIGNED)
    if action == vocab.REJECT and sent.meaning == vocab.APPROVED:
        raise HTTPException(status_code=422, detail=vocab.REJECT_IS_NOT_APPROVED)
    client = request.client if request is not None else None
    try:
        signing = await signatures.check_signer(
            db, user, meaning=sent.meaning, method=sent.method, proof=sent.proof.get_secret_value(),
            ip_address=client.host if client else None,
        )
    except HTTPException:
        await db.commit()
        raise
    await db.commit()
    return signing


@router.get("/cases/{case_id}/signatures", response_model=list[TestSignatureResponse])
async def list_test_case_signatures(
    case_id: uuid.UUID,
    limit: Limit = vocab.LIST_LIMIT,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    case: ManagedTestCase = Depends(require_case_access),
):
    """The electronic signatures on the case's approvals and rejections, newest first."""
    return await signatures.signatures_of(db, vocab.CASE, case.id, limit=limit)


@router.get("/strategies/{strategy_id}/signatures", response_model=list[TestSignatureResponse])
async def list_test_strategy_signatures(
    strategy_id: uuid.UUID,
    limit: Limit = vocab.LIST_LIMIT,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """The electronic signatures on the strategy's approvals, newest first."""
    strategy = await get_strategy_or_404(db, strategy_id)
    await resolve_project_scope(db, current_user, str(strategy.project_id))
    return await signatures.signatures_of(db, vocab.STRATEGY, strategy.id, limit=limit)


@router.get("/baselines/{baseline_id}/signatures", response_model=list[TestSignatureResponse])
async def list_test_baseline_signatures(
    baseline_id: uuid.UUID,
    limit: Limit = vocab.LIST_LIMIT,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    baseline: TestBaseline = Depends(require_baseline_access),
):
    """The electronic signature the baseline was created with, if there is one."""
    return await signatures.signatures_of(db, vocab.BASELINE, baseline.id, limit=limit)


@router.get("/plan-runs/{plan_run_id}/signatures", response_model=list[TestSignatureResponse])
async def list_test_plan_run_signatures(
    plan_run_id: uuid.UUID,
    limit: Limit = vocab.LIST_LIMIT,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """The electronic signatures the run was closed with, newest first: one for each time it was closed."""
    return await signatures.signatures_of(db, vocab.PLAN_RUN, run.id, limit=limit)


@router.get("/plan-runs/{plan_run_id}/sign-off", response_model=TestPlanRunSignOffResponse)
async def get_test_plan_run_sign_off(
    plan_run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    run: TestPlanRun = Depends(require_plan_run_access),
):
    """What closing the run now would sign. Send ``content_digest`` back as ``expected_digest`` to close it:
    results recorded in between answer 409."""
    return await runs.sign_off_facts(db, run)
