"""persist_investigation_proposals: what reaches the approval ledger, on real rows (in-memory SQLite).

The PostgreSQL integration suite drives this through the investigator's finalize; here each refusal, the
"already done" and "superseded" rules and their project scope are exercised one at a time. The activity feed
write is replaced (its own tables, its own tests).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.postgres import AgentActionLedger, Defect, FlakyQuarantineRequest, TestCase, TestRun
from app.services import investigation_action_proposals as proposals
from tests.agents.agent_sqlite import sqlite_sessions

NOW = datetime(2026, 10, 1, tzinfo=timezone.utc)
P, Q = uuid.UUID(int=1 << 100), uuid.UUID(int=2 << 100)
RUN = uuid.UUID("aaaaaaaa-0000-4000-8000-00000000000a")
CASE = "bbbbbbbb-0000-4000-8000-00000000000b"
OWNER = "cccccccc-0000-4000-8000-00000000000c"
CLUSTER = "dddddddd-0000-4000-8000-00000000000d"


def action(kind, target_id, target_type, **payload):
    base = {"title": "t", "rationale": "r", "risk": "low", "proposing_agent_id": "investigator",
            "proposing_agent_mode": "suggest", "investigation_id": "x", "test_run_id": "x"}
    return {"action_type": kind, "target_type": target_type, "target_id": target_id, "title": "t",
            "payload": {**base, **payload}}


def target_type(kind):
    return proposals.ACTION_TYPES[kind].target_type


def quarantine(fingerprint="fpAbC3d4"):
    return action("quarantine.apply", fingerprint, target_type("quarantine.apply"),
                  test_fingerprint=fingerprint, test_name="test_checkout")


def reassign(case_id=CASE, assignee=OWNER):
    return action("failure.reassign", case_id, target_type("failure.reassign"),
                  test_case_id=case_id, assignee_user_id=assignee, suite_name="checkout")


def promote(cluster_id="cl_001"):
    return action("defect.promote", cluster_id, target_type("defect.promote"),
                  failure_cluster_id=CLUSTER, cluster_id=cluster_id)


@pytest.fixture
async def db(monkeypatch):
    async def no_feed(*_a, **_k):
        return None

    monkeypatch.setattr("app.services.activity.service.record", no_feed)
    async with sqlite_sessions(AgentActionLedger, Defect, FlakyQuarantineRequest, TestCase, TestRun) as sessions:
        async with sessions() as session:
            session.add(TestRun(id=RUN, project_id=P, build_number="1"))
            session.add(TestCase(id=uuid.UUID(CASE), test_run_id=RUN, test_name="test_checkout", status="FAILED", test_fingerprint="fp"))
            await session.commit()
            yield session


def investigation(mode="suggest", *, project=P, scope="run", id=None):
    return SimpleNamespace(id=id or uuid.uuid4(), mode=mode, scope_type=scope, project_id=project, run_id=RUN)


async def file(db, *actions, inv=None, pipeline=None):
    return await proposals.persist_investigation_proposals(
        db, investigation=inv or investigation(), pipeline_run_id=pipeline or uuid.uuid4(), actions=actions, now=NOW)


async def ledger(db):
    return (await db.execute(select(AgentActionLedger).order_by(AgentActionLedger.action_type))).scalars().all()


# ── What is filed ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("mode", ["suggest", "act"])
async def test_every_action_waits_for_a_person_and_carries_the_investigations_identity(db, mode):
    inv, pipeline = investigation(mode), uuid.uuid4()
    ids = await file(db, quarantine(), reassign(), promote(), inv=inv, pipeline=pipeline)

    rows = await ledger(db)
    assert {row.id for row in rows} == set(ids) and len(ids) == 3
    for row in rows:
        assert (row.status, row.approval_required) == ("pending_review", True), "no mode approves its own action"
        assert (row.project_id, row.pipeline_run_id, row.test_run_id) == (P, pipeline, RUN)
        assert row.request_payload["investigation_id"] == str(inv.id)
        assert row.request_payload["test_run_id"] == str(RUN)
        assert row.request_payload["proposing_agent_mode"] == mode


async def test_the_model_cannot_name_another_agent_or_run(db):
    forged = quarantine()
    forged["payload"].update(proposing_agent_id="agent.decision_report.v1", test_run_id=str(uuid.uuid4()),
                             proposing_agent_mode="act")
    await file(db, forged)
    [row] = await ledger(db)
    assert row.request_payload["proposing_agent_id"] == "investigator"
    assert row.request_payload["test_run_id"] == str(RUN)
    assert row.request_payload["proposing_agent_mode"] == "suggest"


async def test_a_replayed_finalize_returns_the_same_rows(db):
    inv, pipeline = investigation(), uuid.uuid4()
    first = await file(db, quarantine(), promote(), inv=inv, pipeline=pipeline)
    assert await file(db, quarantine(), promote(), inv=inv, pipeline=pipeline) == first
    assert len(await ledger(db)) == 2


async def test_a_reused_key_with_another_payload_is_skipped_and_the_rest_filed(db):
    inv, pipeline = investigation(), uuid.uuid4()
    [first] = await file(db, quarantine(), inv=inv, pipeline=pipeline)
    changed = quarantine()
    changed["payload"]["rationale"] = "another reason"
    ids = await file(db, changed, promote(), inv=inv, pipeline=pipeline)
    assert first not in ids and len(ids) == 1
    assert {row.request_payload["rationale"] for row in await ledger(db)} == {"r"}


@pytest.mark.parametrize("case", ["shadow", "cluster scope", "no actions", "bad pipeline id"])
async def test_nothing_is_filed_or_superseded_for(db, case):
    await file(db, quarantine())
    out = await proposals.persist_investigation_proposals(
        db, investigation=investigation("shadow" if case == "shadow" else "suggest",
                                        scope="cluster" if case == "cluster scope" else "run"),
        pipeline_run_id="nope" if case == "bad pipeline id" else uuid.uuid4(),
        actions=[] if case == "no actions" else [quarantine()])
    assert out == []
    assert [row.status for row in await ledger(db)] == ["pending_review"]


# ── What is refused ──────────────────────────────────────────────────────────


def _with(raw, **changes):
    return {**raw, **changes}


@pytest.mark.parametrize("bad", [
    {"action_type": "quarantine.apply"},
    _with(quarantine(), action_type="ticket.delete"),
    _with(quarantine(), action_type="decision.acknowledge"),
    _with(quarantine(), target_type="another_type"),
    _with(quarantine(), target_id="another-test"),
    _with(quarantine(), payload={**quarantine()["payload"], "also_run": "rm"}),
    quarantine("4111111111111111"),
], ids=["incomplete", "unknown type", "another agent's type", "wrong target type", "target is not the payload's",
        "extra field", "id the redactor rewrites"])
async def test_a_bad_action_is_dropped_and_the_good_one_still_filed(db, bad):
    await file(db, bad, promote())
    assert [row.action_type for row in await ledger(db)] == ["defect.promote"]


# ── Already done ─────────────────────────────────────────────────────────────


async def seed_done(db, project, status="QUARANTINED", resolution="OPEN"):
    db.add(FlakyQuarantineRequest(project_id=project, test_fingerprint="fpAbC3d4", status=status))
    db.add(Defect(project_id=project, cluster_id="cl_001", resolution_status=resolution, title="open",
                  test_case_id=uuid.UUID(CASE)))
    await db.flush()


@pytest.mark.parametrize("resolution", ["OPEN", "IN_PROGRESS"])
async def test_a_quarantined_test_and_a_live_defect_are_not_proposed_again(db, resolution):
    await seed_done(db, P, resolution=resolution)
    assert await file(db, quarantine(), promote()) == []
    assert await ledger(db) == []


async def test_a_defect_without_a_test_case_is_still_known_by_the_run_it_came_from(db):
    db.add(Defect(project_id=P, cluster_id="cl_001", title="open", policy_evaluation={"source_run_id": str(RUN)}))
    db.add(Defect(project_id=P, cluster_id="cl_002", title="open", policy_evaluation={"source_run_id": str(P)}))
    await db.flush()
    await file(db, promote("cl_001"), promote("cl_002"))
    assert [row.target_id for row in await ledger(db)] == ["cl_002"]


async def test_what_another_project_did_does_not_count(db):
    await seed_done(db, Q)
    assert len(await file(db, quarantine(), promote())) == 2


async def test_a_finished_quarantine_and_a_closed_defect_do_not_count(db):
    await seed_done(db, P, status="REJECTED", resolution="RESOLVED")
    assert len(await file(db, quarantine(), promote())) == 2


async def test_a_failure_already_with_its_owner_is_not_reassigned(db):
    case = await db.get(TestCase, uuid.UUID(CASE))
    case.assigned_to_user_id = uuid.UUID(OWNER)
    await db.flush()
    assert await file(db, reassign()) == []
    assert len(await file(db, reassign(assignee=str(uuid.uuid4())))) == 1, "a different owner is new work"


@pytest.mark.parametrize("raw", [
    reassign(case_id="not-a-uuid"), reassign(assignee="somebody"), reassign(case_id=str(uuid.UUID(int=77 << 90))),
], ids=["bad case id", "bad assignee", "unknown case"])
async def test_a_reassignment_that_cannot_be_carried_out_is_not_proposed(db, raw):
    assert await file(db, raw) == []


async def test_a_test_case_of_another_project_is_never_reassigned(db):
    assert await file(db, reassign(), inv=investigation(project=Q)) == []
    assert await ledger(db) == []


async def test_an_open_defect_for_an_earlier_runs_cluster_does_not_block_this_runs(db):
    other_run = uuid.uuid4()
    case = TestCase(id=uuid.uuid4(), test_run_id=other_run, test_name="test_search", status="FAILED", test_fingerprint="fp")
    db.add_all([TestRun(id=other_run, project_id=P, build_number="0"), case])
    db.add(Defect(project_id=P, cluster_id="cl_001", test_case_id=case.id, resolution_status="OPEN", title="search"))
    await db.flush()
    assert len(await file(db, promote("cl_001"))) == 1


# ── Superseding ──────────────────────────────────────────────────────────────


async def test_a_newer_investigation_replaces_only_the_pending_proposal_for_the_same_target(db):
    earlier_run = investigation()
    earlier_run.run_id = uuid.uuid4()
    [old] = await file(db, quarantine(), inv=earlier_run)
    [other_target] = await file(db, quarantine("fpOther9z"))
    [other_project] = await file(db, quarantine(), inv=investigation(project=Q))
    [new] = await file(db, quarantine())

    rows = {row.id: row for row in await ledger(db)}
    assert (rows[old].status, rows[old].error_code) == ("rejected", "superseded")
    assert rows[old].execution_completed_at.replace(tzinfo=timezone.utc) == NOW
    assert {rows[i].status for i in (other_target, other_project, new)} == {"pending_review"}


@pytest.mark.parametrize("status", ["approved", "executed", "rejected"])
async def test_a_decided_proposal_is_never_rewritten(db, status):
    [old] = await file(db, quarantine())
    row = await db.get(AgentActionLedger, old)
    row.status = status
    await db.flush()
    await file(db, quarantine())
    assert (row.status, row.error_code) == (status, None)


async def test_the_same_pipeline_does_not_supersede_its_own_proposal(db):
    inv, pipeline = investigation(), uuid.uuid4()
    await file(db, quarantine(), inv=inv, pipeline=pipeline)
    await file(db, quarantine(), inv=inv, pipeline=pipeline)
    assert [row.status for row in await ledger(db)] == ["pending_review"]


async def test_a_promotion_is_superseded_only_within_its_own_run(db):
    earlier = investigation()
    earlier.run_id = uuid.uuid4()
    [other_run] = await file(db, promote("cl_001"), inv=earlier)
    [first] = await file(db, promote("cl_001"))
    [second] = await file(db, promote("cl_001"))
    rows = {row.id: row.status for row in await ledger(db)}
    assert rows == {other_run: "pending_review", first: "rejected", second: "pending_review"}
