"""``/api/v1/release-readiness``: overriding a run's release decision, at once or after other people approved it."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import AsyncSession

import app.worker.tasks as worker_tasks
from app.core.config import settings
from app.db import postgres
from app.models.postgres import (
    AccessAuditLog,
    AgentPipelineRun,
    AIAnalysisVersion,
    AIFeedback,
    Defect,
    FailureCluster,
    ProjectActivityEvent,
    ReleaseDecision,
    ReleaseGatePolicy,
    ReleaseOverrideApproval,
    ReleaseOverrideRequest,
    ReviewRequest,
    RunIntelligenceSnapshot,
    TestCase,
    TestRun,
    User,
    UserRole,
)
from app.services import release_decision_webhook
from tests.agents.agent_sqlite import accept_str_uuids
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

GO = {"override_recommendation": "GO", "reason": "Known environment outage."}


@pytest.fixture
async def sessions(monkeypatch):
    accept_str_uuids(monkeypatch)
    async with database(TestRun, ReleaseDecision, ReleaseGatePolicy, ReleaseOverrideRequest, ReleaseOverrideApproval,
                        ReviewRequest, AgentPipelineRun, FailureCluster, Defect, RunIntelligenceSnapshot, TestCase,
                        AIAnalysisVersion, AIFeedback) as maker:
        @event.listens_for(maker.kw["bind"].sync_engine, "connect")
        def _connected(connection, _record):
            connection.create_function("greatest", 2, lambda a, b: max(filter(None, (a, b)), default=None))

        yield maker


@pytest.fixture
def announced(monkeypatch):
    """What leaves the process after the commit: the snapshot rebuild and the outbound webhook."""
    sent = []

    async def _webhook(run_id, **values):
        sent.append(("webhook", str(run_id), values["override_snapshot"]["recommendation"]))

    monkeypatch.setattr(worker_tasks, "_enqueue_snapshot_rebuild", lambda _task, run_id: sent.append(("rebuild", run_id)))
    monkeypatch.setattr(release_decision_webhook, "emit_release_decided", _webhook)
    return sent


@pytest.fixture
async def ledger():
    """Where ``release.decision_overridden`` lands: it has a session of its own, and SQLite takes one writer at a time."""
    async with database() as maker:
        yield maker


@pytest.fixture
async def client(sessions, ledger, monkeypatch, fake_redis, announced):
    monkeypatch.setattr(settings, "RELEASE_OVERRIDE_REQUIRED_APPROVALS", 0)
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        monkeypatch.setattr(postgres, "AsyncSessionLocal", ledger)
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def leads(sessions, project):
    return [await make_user(sessions, UserRole.QA_LEAD, project) for _ in range(3)]


@pytest.fixture
async def run(sessions, project):
    row = await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=project.id, build_number="41", status="FAILED", pass_rate=70.0))
    await save(sessions, ReleaseDecision(
        id=uuid.uuid4(), test_run_id=row.id, recommendation="NO_GO", risk_score=80, blocking_issues=["Payments fail"]))
    return row


async def _post(client, user, run, path, body=None):
    return await client.post(
        f"/api/v1/release-readiness/{getattr(run, 'id', run)}/{path}", headers=auth(user), json=body)


async def _decision(sessions, run) -> ReleaseDecision:
    async with sessions() as db:
        return (await db.execute(select(ReleaseDecision).where(ReleaseDecision.test_run_id == run.id))).scalar_one()


async def _rows(sessions, model):
    async with sessions() as db:
        return (await db.execute(select(model).order_by(text("rowid")))).scalars().all()


async def _unchanged(sessions, run, announced) -> bool:
    row = await _decision(sessions, run)
    return (row.recommendation, row.human_override, row.override_audit, announced) == ("NO_GO", None, None, [])


# -- applied at once --------------------------------------------------------------


async def test_an_override_is_applied_recorded_and_announced(client, sessions, ledger, leads, run, announced):
    lead = leads[0]
    await save(sessions, RunIntelligenceSnapshot(
        id=uuid.uuid4(), run_id=run.id, payload={"recommendation": "NO_GO"}))
    answer = await _post(client, lead, run, "override", GO)
    assert answer.status_code == 200, answer.text
    assert (answer.json()["recommendation"], answer.json()["original_recommendation"]) == ("GO", "NO_GO")
    row = await _decision(sessions, run)
    assert (row.recommendation, row.human_override, row.overridden_by) == ("GO", GO["reason"], lead.id)
    assert [(a["before_recommendation"], a["after_recommendation"], a["actor_id"]) for a in row.override_audit] == [
        ("NO_GO", "GO", str(lead.id))]
    assert await _rows(sessions, RunIntelligenceSnapshot) == []  # it still said NO_GO
    [entry] = await _rows(ledger, ProjectActivityEvent)
    assert (entry.event_type, entry.entity_label, entry.context["reason"], entry.diff["before"], entry.diff["after"]) == (
        "release.decision_overridden", "41", GO["reason"], {"recommendation": "NO_GO"}, {"recommendation": "GO"})
    assert announced == [("rebuild", str(run.id)), ("webhook", str(run.id), "GO")]


async def test_a_failing_announcement_does_not_undo_the_override(client, sessions, leads, run, monkeypatch):
    def _broken(*_args, **_kwargs):
        raise RuntimeError("the broker is down")

    monkeypatch.setattr(worker_tasks, "_enqueue_snapshot_rebuild", _broken)
    monkeypatch.setattr(release_decision_webhook, "emit_release_decided", _broken)
    assert (await _post(client, leads[0], run, "override", GO)).status_code == 200
    assert (await _decision(sessions, run)).recommendation == "GO"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "BUG: app/services/activity/events.py lists release.decision_overridden as an attempt write, so the entry is "
    "committed apart from the override and outlives its rollback; release_readiness.py says it must not"))
async def test_an_override_that_could_not_be_stored_is_not_in_the_activity_log(
        client, sessions, ledger, leads, run, announced):
    class _LostConnection(AsyncSession):
        async def commit(self):
            raise ConnectionError("the database went away")

    sessions.class_ = _LostConnection
    with pytest.raises(ConnectionError):
        await _post(client, leads[0], run, "override", GO)
    sessions.class_ = AsyncSession
    if not await _unchanged(sessions, run, announced):
        pytest.fail("the override was stored")
    assert await _rows(ledger, ProjectActivityEvent) == []


@pytest.mark.parametrize("body", [
    {**GO, "override_recommendation": "MAYBE"}, {**GO, "override_recommendation": "go"}, {**GO, "reason": "   "},
    {"reason": "No verdict."}, {"override_recommendation": "GO"},
])
@pytest.mark.parametrize("path,approvals", [("override", 0), ("override-requests", 1)])
async def test_an_override_needs_a_verdict_and_a_reason(
        client, sessions, leads, run, announced, monkeypatch, path, approvals, body):
    monkeypatch.setattr(settings, "RELEASE_OVERRIDE_REQUIRED_APPROVALS", approvals)
    assert (await _post(client, leads[0], run, path, body)).status_code == 422
    assert await _unchanged(sessions, run, announced) and await _rows(sessions, ReleaseOverrideRequest) == []


async def test_a_run_without_a_decision_has_nothing_to_override(client, sessions, project, leads, monkeypatch):
    bare = await save(sessions, TestRun(id=uuid.uuid4(), project_id=project.id, build_number="42", status="PASSED"))
    missing = await _post(client, leads[0], bare, "override", GO)
    assert (missing.status_code, missing.json()["detail"]) == (404, "No release decision found for this run.")
    monkeypatch.setattr(settings, "RELEASE_OVERRIDE_REQUIRED_APPROVALS", 1)
    missing = await _post(client, leads[0], bare, "override-requests", GO)
    assert (missing.status_code, missing.json()["detail"]) == (404, "No release decision found for this run.")
    # An administrator passes the project check without the run being looked up.
    nobodys, administrator = uuid.uuid4(), await make_user(sessions, UserRole.ADMIN)
    asked = await _post(client, administrator, nobodys, "override-requests", GO)
    assert (asked.status_code, asked.json()["detail"]) == (404, "Run not found.")
    shown = await client.get(f"/api/v1/release-readiness/{nobodys}", headers=auth(administrator))
    assert (shown.status_code, shown.json()["detail"]) == (
        404, "No release decision found. Trigger deep investigation first.")
    assert await _rows(sessions, ReleaseOverrideRequest) == [] and await _rows(sessions, ProjectActivityEvent) == []


async def test_a_verdict_nobody_reviewed_is_shown_as_pending_except_to_a_lead_who_asks(
        client, sessions, project, leads, run, monkeypatch):
    monkeypatch.setattr(settings, "REVIEW_GATE_ENFORCED", True)
    path, draft = f"/api/v1/release-readiness/{run.id}", {"allow_advisory": "true"}
    engineer = await make_user(sessions, UserRole.QA_ENGINEER, project)
    for person in (engineer, leads[0]):
        shown = await client.get(path, headers=auth(person))
        assert (shown.status_code, shown.json()["recommendation"]) == (200, "PENDING_REVIEW"), shown.text
    refused = await client.get(path, headers=auth(engineer), params=draft)
    assert (refused.status_code, refused.json()["detail"]) == (403, "Advisory release values require the QA Lead role.")
    assert await _rows(sessions, AccessAuditLog) == []

    shown = await client.get(path, headers=auth(leads[0]), params=draft)
    assert (shown.status_code, shown.json()["recommendation"]) == (200, "ADVISORY_NO_GO")
    [audited] = await _rows(sessions, AccessAuditLog)  # who read an unreviewed verdict is on record
    assert (audited.actor_user_id, audited.action) == (leads[0].id, "ai_report.distributed_unreviewed")


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "BUG: app/routers/release_readiness.py request_release_override: the address in the answer is not filled in, "
    "it reads '{run_id}'"))
async def test_a_request_nobody_has_to_approve_names_the_route_to_use_instead(client, sessions, leads, run):
    refused = await _post(client, leads[0], run, "override-requests", GO)
    if refused.status_code != 409 or await _rows(sessions, ReleaseOverrideRequest):
        pytest.fail(f"not refused: {refused.text}")
    assert f"/api/v1/release-readiness/{run.id}/override." in refused.json()["detail"]


# -- waiting for other people -----------------------------------------------------


@pytest.fixture
def two_approvals(client, monkeypatch):
    monkeypatch.setattr(settings, "RELEASE_OVERRIDE_REQUIRED_APPROVALS", 2)


async def _ask(client, user, run):
    asked = await _post(client, user, run, "override-requests", GO)
    assert asked.status_code == 201, asked.text
    return f"override-requests/{asked.json()['id']}"


async def _requests(client, user, run):
    listed = await client.get(f"/api/v1/release-readiness/{run.id}/override-requests", headers=auth(user))
    assert listed.status_code == 200, listed.text
    return listed.json()


async def test_the_decision_changes_with_the_last_approval(
        client, sessions, ledger, leads, run, announced, two_approvals):
    asker, second, third = leads
    request = await _ask(client, asker, run)
    first = await _post(client, second, run, f"{request}/approve", {"note": " Agreed. "})
    assert (first.status_code, first.json()["status"], first.json()["approvals"]) == (200, "pending", 1)
    assert await _unchanged(sessions, run, announced)

    last = await _post(client, third, run, f"{request}/approve", {})
    assert (last.status_code, last.json()["status"], last.json()["approvals"]) == (200, "applied", 2), last.text
    row = await _decision(sessions, run)
    assert (row.recommendation, row.human_override, row.overridden_by) == ("GO", GO["reason"], asker.id)
    assert set(row.override_audit[0]["approved_by"]) == {str(second.id), str(third.id)}
    assert ("webhook", str(run.id), "GO") in announced

    shown = await _requests(client, asker, run)
    assert (shown["required_approvals"], [i["status"] for i in shown["items"]]) == (2, ["applied"])
    assert {(a["approver_user_id"], a["decision"], a["note"]) for a in shown["items"][0]["answers"]} == {
        (str(second.id), "approved", "Agreed."), (str(third.id), "approved", None)}
    assert [(e.event_type, e.entity_label) for e in await _rows(sessions, ProjectActivityEvent)] == [
        ("release.override_requested", "41"), ("release.override_request_answered", "41"),
        ("release.override_request_answered", "41")]
    assert [e.actor_id for e in await _rows(ledger, ProjectActivityEvent)] == [asker.id]


async def test_who_may_not_answer_or_ask_again(client, sessions, leads, run, announced, two_approvals):
    asker, second, _third = leads
    request = await _ask(client, asker, run)
    assert (await _post(client, second, run, "override-requests", GO)).status_code == 409  # one at a time
    assert (await _post(client, asker, run, f"{request}/approve", {})).status_code == 403
    assert (await _post(client, second, run, f"{request}/approve", {})).status_code == 200
    assert (await _post(client, second, run, f"{request}/approve", {})).status_code == 409
    assert (await _post(client, second, run, f"{request}/withdraw")).status_code == 403
    other = await save(sessions, TestRun(id=uuid.uuid4(), project_id=run.project_id, build_number="9", status="FAILED"))
    for target, path in ((other, request), (run, f"override-requests/{uuid.uuid4()}")):
        for action in ("approve", "reject", "withdraw"):
            assert (await _post(client, second, target, f"{path}/{action}", {})).status_code == 404
    assert (await _requests(client, asker, other))["items"] == []
    [item] = (await _requests(client, asker, run))["items"]
    assert (item["status"], item["approvals"]) == ("pending", 1)
    assert await _unchanged(sessions, run, announced)


async def test_one_rejection_or_a_withdrawal_settles_the_request(client, sessions, leads, run, announced, two_approvals):
    asker, second, third = leads
    request = await _ask(client, asker, run)
    rejected = await _post(client, second, run, f"{request}/reject", {"note": "Not an outage."})
    assert (rejected.status_code, rejected.json()["status"]) == (200, "rejected")
    assert (await _post(client, third, run, f"{request}/approve", {})).status_code == 409

    request = await _ask(client, asker, run)
    withdrawn = await _post(client, asker, run, f"{request}/withdraw")
    assert (withdrawn.status_code, withdrawn.json()["status"]) == (200, "withdrawn")
    assert (await _post(client, asker, run, f"{request}/withdraw")).status_code == 409
    assert {i["status"] for i in (await _requests(client, asker, run))["items"]} == {"rejected", "withdrawn"}
    assert (await _rows(sessions, ProjectActivityEvent))[-1].event_type == "release.override_request_withdrawn"
    assert await _unchanged(sessions, run, announced)


async def test_an_override_is_not_applied_for_an_account_that_is_gone(
        client, sessions, leads, run, announced, two_approvals):
    asker, second, third = leads
    request = await _ask(client, asker, run)
    await _post(client, second, run, f"{request}/approve", {})
    async with sessions() as db:
        await db.delete(await db.get(User, asker.id))
        await db.commit()
    refused = await _post(client, third, run, f"{request}/approve", {})
    assert (refused.status_code, "ask for it again" in refused.json()["detail"]) == (409, True)
    [item] = (await _requests(client, second, run))["items"]
    assert (item["status"], item["approvals"]) == ("pending", 1)
    assert await _unchanged(sessions, run, announced)


async def test_a_request_waits_only_as_long_as_the_setting_says(client, sessions, leads, run, announced, two_approvals):
    request = await _ask(client, leads[0], run)
    async with sessions() as db:
        await db.execute(text("UPDATE release_override_requests SET expires_at = '2026-01-01 00:00:00.000000'"))
        await db.commit()
    assert (await _post(client, leads[1], run, f"{request}/approve", {})).status_code == 409
    assert [i["status"] for i in (await _requests(client, leads[0], run))["items"]] == ["expired"]
    await _ask(client, leads[1], run)
    assert await _unchanged(sessions, run, announced)


async def test_overrides_are_for_leads_of_the_project(client, sessions, project, leads, run, announced, two_approvals):
    request = await _ask(client, leads[0], run)
    engineer = await make_user(sessions, UserRole.QA_ENGINEER, project)
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    for path, body in (("override", GO), ("override-requests", GO), (f"{request}/approve", {}),
                       (f"{request}/reject", {}), (f"{request}/withdraw", None)):
        assert (await _post(client, engineer, run, path, body)).status_code == 403
        assert (await _post(client, outsider, run, path, body)).status_code == 404
    url = f"/api/v1/release-readiness/{run.id}/override-requests"
    assert (await client.get(url, headers=auth(engineer))).status_code == 200
    assert (await client.get(url, headers=auth(outsider))).status_code == 404
    [item] = (await _requests(client, leads[0], run))["items"]
    assert (item["status"], item["answers"]) == ("pending", [])
    assert await _unchanged(sessions, run, announced)
