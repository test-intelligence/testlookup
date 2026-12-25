"""Promoting a cluster that already has an open defect, and one whose id another run used (in-memory SQLite).

``cl_001`` exists in every run: it is the first cluster of each. The approved action must look at this run's only.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.postgres import (
    AIAnalysis,
    DeepFinding,
    Defect,
    FailureCluster,
    Project,
    TestCase,
    TestRun,
)
from app.models.schemas import DefectPromotionRequest
from app.routers import deep_investigation
from app.services import defect_promotion_service as service
from app.services.agent_action_adapters.adapter_base import ActionRefused
from app.services.agent_action_adapters.defect_adapter import DefectPromoteAdapter
from app.services.agent_action_types import DefectPromotePayload
from tests.agents.agent_sqlite import accept_str_uuids, sqlite_sessions

PROJECT, RUN, EARLIER = (uuid.UUID(int=n << 99) for n in (1, 2, 3))
CASE, EARLIER_CASE, CLUSTER = (uuid.UUID(int=n << 99) for n in (4, 5, 6))
PG_REFUSAL = 'duplicate key value violates unique constraint "ix_defects_test_case_open_unique"'


@pytest.fixture
async def db(monkeypatch):
    async def no_owner(*_a, **_k):
        return None

    async def no_duplicate(**_k):
        return None, False

    async def pending(*_a, **_k):
        return {"initial_status": "pending_review", "requires_approval": True, "policy_reasons": []}

    accept_str_uuids(monkeypatch)
    monkeypatch.setattr(service, "_resolve_defect_owner_from_memory", no_owner)
    monkeypatch.setattr(service, "_find_duplicate_semantic", no_duplicate)
    monkeypatch.setattr(service, "check_defect_promotion_policy", pending)
    async with sqlite_sessions(AIAnalysis, DeepFinding, Defect, FailureCluster, Project, TestCase, TestRun) as sessions:
        async with sessions() as session:
            for run, case in ((RUN, CASE), (EARLIER, EARLIER_CASE)):
                session.add(TestRun(id=run, project_id=PROJECT, build_number="1", status="FAILED"))
                session.add(TestCase(id=case, test_run_id=run, test_name="t", status="FAILED", test_fingerprint="fp"))
            session.add(FailureCluster(id=CLUSTER, test_run_id=RUN, cluster_id="cl_001", label="Timeouts", size=1,
                                       member_test_ids=[str(CASE)]))
            await session.commit()
            yield session


def defect(**kw):
    return Defect(**{"project_id": PROJECT, "cluster_id": "cl_001", "title": "open", "resolution_status": "OPEN", **kw})


async def promote(db, **request):
    return await service.promote_cluster(str(RUN), "cl_001", str(PROJECT), {"severity": "HIGH", **request}, db)


async def check(db):
    payload = DefectPromotePayload.model_validate({
        "title": "t", "rationale": "r", "risk": "medium", "proposing_agent_id": "investigator",
        "proposing_agent_mode": "suggest", "investigation_id": str(uuid.uuid4()), "test_run_id": str(RUN),
        "failure_cluster_id": str(CLUSTER), "cluster_id": "cl_001"})
    await DefectPromoteAdapter().preflight(
        db, action=SimpleNamespace(project_id=PROJECT), payload=payload, approver=None)


async def test_a_long_title_is_saved_up_to_the_column(db):
    await promote(db, title="t" * 400)
    [saved] = (await db.execute(select(Defect))).scalars().all()
    assert saved.title == "t" * Defect.__table__.c.title.type.length


async def test_an_approved_promotion_is_not_refused_for_another_runs_cluster(db):
    db.add(defect(test_case_id=EARLIER_CASE))
    db.add(defect(policy_evaluation={"source_run_id": str(EARLIER)}))
    await db.flush()
    await check(db)


@pytest.mark.parametrize("link", [
    {"test_case_id": CASE}, {"policy_evaluation": {"source_run_id": str(RUN)}},
    {"test_case_id": CASE, "resolution_status": "IN_PROGRESS"},
], ids=["by its test", "by its run", "in progress"])
async def test_an_approved_promotion_is_refused_when_this_runs_cluster_has_a_defect(db, link):
    db.add(defect(**link))
    await db.flush()
    with pytest.raises(ActionRefused) as refused:
        await check(db)
    assert refused.value.code == "defect_already_exists"


def _refuse_the_insert(db, monkeypatch, message):
    async def flush(*_a, **_k):
        raise IntegrityError("INSERT INTO defects", {}, Exception(message))

    monkeypatch.setattr(db, "flush", flush)


async def test_the_databases_refusal_of_a_second_open_defect_has_its_own_error(db, monkeypatch):
    _refuse_the_insert(db, monkeypatch, PG_REFUSAL)
    with pytest.raises(service.DefectAlreadyOpen):
        await promote(db)
    _refuse_the_insert(db, monkeypatch, 'violates foreign key constraint "defects_project_id_fkey"')
    with pytest.raises(IntegrityError):
        await promote(db)


async def test_promoting_a_cluster_twice_says_a_defect_is_open(db, monkeypatch):
    rolled_back = []
    original = db.rollback

    async def rollback():
        rolled_back.append(True)
        await original()

    monkeypatch.setattr(db, "rollback", rollback)
    _refuse_the_insert(db, monkeypatch, PG_REFUSAL)
    with pytest.raises(HTTPException) as answer:
        await deep_investigation.promote_cluster_to_defect(
            RUN, "cl_001", DefectPromotionRequest(title="Timeouts"), current_user=None, db=db, _=None)
    assert (answer.value.status_code, answer.value.detail) == (409, "An open defect already covers this cluster.")
    assert rolled_back, "the failed insert leaves the request's session unusable until it is rolled back"
